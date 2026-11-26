"""Bounded, read-only image previews and local drag/drop path resolution."""
import io, os, shutil, subprocess, tempfile, threading, zipfile, hashlib, re
from collections import OrderedDict
from pathlib import Path
import engine

MAX_IMAGE=64*1024*1024
_cache=OrderedDict(); _lock=threading.Lock(); _slots=threading.BoundedSemaphore(3)

def resolve_drop(parent,items):
    root=Path(parent)
    if not root.is_absolute() or not root.is_dir() or engine.linked(root): raise ValueError('Choose the actual parent directory of the dropped files')
    if not isinstance(items,list) or not 0<len(items)<=1000: raise ValueError('Select up to 1000 sources at a time')
    paths=[]
    for item in items:
        name=item['name']; kind=item['kind']
        if not isinstance(name,str) or not engine.safe_member(name) or '/' in name: raise ValueError('Invalid source name')
        p=root/name
        if engine.linked(p): raise ValueError('Linked sources are not supported')
        if kind=='folder' and p.is_dir(): pass
        elif kind=='zip' and p.is_file() and p.suffix.lower()=='.zip' and p.stat().st_size==item.get('size'):
            if item.get('fingerprint') and sample_fingerprint(p)!=item['fingerprint']: raise ValueError('Dropped archive content does not match: '+name)
        else: raise ValueError('Source not found or size differs: '+name+' — choose its correct parent or use the file picker')
        paths.append(str(p))
    return paths

DROP_SAMPLE=65536

def sample_fingerprint(path):
    with open(engine.long(path),'rb') as f:
        head=f.read(DROP_SAMPLE); f.seek(max(0,os.fstat(f.fileno()).st_size-DROP_SAMPLE)); tail=f.read(DROP_SAMPLE)
    return hashlib.sha256(head+tail).hexdigest()

def find_drop(items, recent=(), extra_parents=()):
    """Nonrecursive, bounded search; only auto-resolve uniquely matching ZIP samples.
    Folders and unverified or ambiguous ZIPs always require user confirmation.
    """
    if not isinstance(items,list) or not 0<len(items)<=1000: raise ValueError('Invalid dropped sources')
    import path_browser
    roots=[]; seen=set()
    def add(p):
        try:
            p=Path(engine.ordinary_path(p))
            if not p.is_absolute(): return
            if p.is_file(): p=p.parent
            if not p.is_dir() or engine.linked(p): return
            key=engine.path_key(p)
            if key not in seen: seen.add(key);roots.append(p)
        except (OSError,ValueError,TypeError): pass
    for x in extra_parents: add(x)
    for x in recent[:80]:
        if x: add(x); add(Path(engine.ordinary_path(x)).parent)
    for x in ('Downloads','Desktop','Documents'): add(Path.home()/x)
    for x in path_browser.roots(): add(x)
    roots=roots[:48]; paths=[]; unresolved=[]
    for item in items:
        if not isinstance(item,dict): raise ValueError('Invalid dropped item')
        name=item.get('name',''); fp=item.get('fingerprint','')
        if not isinstance(name,str) or not engine.safe_member(name) or '/' in name: raise ValueError('Invalid source name')
        hits=[]
        if item.get('kind')=='zip' and name.lower().endswith('.zip') and isinstance(fp,str) and re.fullmatch('[0-9a-f]{64}',fp):
            for root in roots:
                p=root/name
                try:
                    if p.is_file() and not engine.linked(p) and p.stat().st_size==item.get('size') and sample_fingerprint(p)==fp: hits.append(str(p))
                except OSError: pass
        if len(hits)==1: paths.append(hits[0])
        else: unresolved.append(item)
    return dict(paths=paths,unresolved=unresolved)


def picture(j,media,thumb=True,quality_mode=None):
    """Never modify or extract into the user's destination just to display a preview."""
    from PIL import Image, ImageOps
    p=Path(engine.long(media if media is not None else j['source']))
    if engine.linked(p) or not p.is_file(): raise ValueError('Preview source is unavailable')
    st=p.stat(); member='' if media is not None else j.get('member','')
    if media is None and not member: raise ValueError('Media unavailable')
    mode=quality_mode or ('thumbnail' if thumb else 'detail')
    settings={'thumbnail':(96,78),'detail':(1280,88),'comparison':(1600,95),'expanded':(2560,98)}
    edge,quality=settings[mode]
    key=(str(p),st.st_mtime_ns,st.st_size,member,j.get('zip_index') if member else '',mode)
    with _lock:
        if key in _cache: _cache.move_to_end(key); return _cache[key]
    with _slots:
        temp=None
        try:
            data=None
            if member:
                if not engine.safe_member(member): raise ValueError('Unsafe archive member')
                if j.get('archive_mtime_ns') and st.st_mtime_ns!=int(j['archive_mtime_ns']): raise ValueError('Archive changed since scan')
                with zipfile.ZipFile(p) as z:
                    info=z.infolist()[int(j['zip_index'])]
                    if info.filename!=member or info.file_size>MAX_IMAGE: raise ValueError('Archive preview unavailable or above 64 MB')
                    data=z.read(info)
                suffix=Path(member).suffix
            else:
                suffix=p.suffix
            video=engine.ext(suffix and ('x'+suffix)) in engine.VIDEO_NAMES or j.get('detected_type') in ('MOV','MP4','M4V','AVI','3GP','MKV','WEBM')
            if video:
                ffmpeg=shutil.which('ffmpeg')
                if not ffmpeg: raise ValueError('Install FFmpeg for video thumbnails')
                if data is not None:
                    with tempfile.NamedTemporaryFile(suffix=suffix,delete=False) as f: f.write(data); temp=f.name
                proc=subprocess.run([ffmpeg,'-nostdin','-hide_banner','-loglevel','error','-i',temp or str(p),'-frames:v','1','-vf','scale=320:320:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','mjpeg','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15,check=True)
                data=proc.stdout
            source=io.BytesIO(data) if data is not None else p
            with Image.open(source) as im:
                if mode in ('comparison','expanded') and im.width*im.height>40_000_000: raise ValueError('Comparison preview exceeds 40 MP safety limit; open original instead')
                im=ImageOps.exif_transpose(im); im.thumbnail((edge,edge)); im=im.convert('RGB'); out=io.BytesIO(); im.save(out,'JPEG',quality=quality); result=out.getvalue()
            with _lock:
                _cache[key]=result; _cache.move_to_end(key)
                while len(_cache)>512 or sum(map(len,_cache.values()))>32*1024*1024: _cache.popitem(last=False)
            return result
        finally:
            if temp:
                try: os.unlink(temp)
                except OSError: pass

def metadata(j, media, c):
    """Read existing metadata on demand. Never use it as a restoration target."""
    from datetime import datetime, timezone
    def stamp(n): return datetime.fromtimestamp(n,timezone.utc).astimezone(engine.tz(c)).isoformat()
    result={'size':int(j['size']), 'source':'Existing media (read-only)'}
    p=Path(engine.long(media if media is not None else j['source']))
    if engine.linked(p) or not p.is_file(): raise ValueError('Media source is unavailable')
    source=Path(engine.long(p)); data=None
    if media is None:
        if not j.get('member'): raise ValueError('Media unavailable')
        if not engine.safe_member(j['member']): raise ValueError('Unsafe archive member')
        if j.get('archive_mtime_ns') and source.stat().st_mtime_ns!=int(j['archive_mtime_ns']): raise ValueError('Archive changed since scan')
        with zipfile.ZipFile(source) as z:
            info=z.infolist()[int(j['zip_index'])]
            if info.filename!=j['member'] or info.file_size>MAX_IMAGE: raise ValueError('Archive metadata preview is unavailable above 64 MB')
            data=z.read(info)
    else:
        st=source.stat(); result.update(modified=stamp(st.st_mtime),accessed=stamp(st.st_atime),size=st.st_size)
        if hasattr(st,'st_birthtime'): result['created']=stamp(st.st_birthtime)
        elif os.name=='nt': result['created']=stamp(st.st_ctime)
        # Use the installed ExifTool if available, but do not require it to read images.
        executable=c.get('exiftool','')
        # Read-only metadata preview still requires permission before running the executable.
        if executable:
            try:
                import exif_setup
                executable=exif_setup.require(executable)
                opts={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
                r=subprocess.run([executable,'-j','-n','-DateTimeOriginal','-CreateDate','-GPSLatitude','-GPSLongitude','-GPSAltitude',str(source)],capture_output=True,timeout=8,check=True,**opts)
                import json
                tags=json.loads(r.stdout)[0]
                result.update(date_taken=tags.get('DateTimeOriginal') or tags.get('CreateDate'),latitude=tags.get('GPSLatitude'),longitude=tags.get('GPSLongitude'),altitude=tags.get('GPSAltitude'))
            except (OSError,ValueError,subprocess.SubprocessError,IndexError): pass
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data) if data is not None else source) as im:
            ex=im.getexif(); sub=ex.get_ifd(34665); gps=ex.get_ifd(34853)
            if not result.get('date_taken'): result['date_taken']=sub.get(36867) or ex.get(36867) or sub.get(36868)
            result.update(width=im.width,height=im.height)
            def coordinate(values,ref):
                if not values: return None
                d,m,s=map(float,values); return (d+m/60+s/3600)*(-1 if ref in ('S','W',b'S',b'W') else 1)
            if result.get('latitude') is None: result['latitude']=coordinate(gps.get(2),gps.get(1))
            if result.get('longitude') is None: result['longitude']=coordinate(gps.get(4),gps.get(3))
            if result.get('altitude') is None and gps.get(6) is not None: result['altitude']=float(gps[6])*(-1 if gps.get(5) in (1,b'\x01') else 1)
    except Exception as e:
        if not result.get('date_taken'): result['metadata_note']='Embedded image tags unavailable: '+str(e)
    return result
