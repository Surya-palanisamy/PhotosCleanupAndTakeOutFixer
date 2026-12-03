"""Local Takeout processing engine. Windows Python 3.10+."""
import csv, json, os, re, time, hashlib, shutil, zipfile, stat, threading, subprocess, tempfile, zlib
from pathlib import Path, PurePosixPath
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import workers, journal, intelligence, jpeg_safety, exif_setup
from contextlib import contextmanager

MEDIA = set('jpg jpeg jpe png gif webp heic heif avif tif tiff bmp dng cr2 cr3 nef arw raf rw2 orf pef srw raw mp4 mov m4v 3gp avi mkv webm mpg mpeg mts m2ts wmv flv asf vob ts'.split())
PHOTO = set('jpg jpeg jpe png webp heic heif avif tif tiff dng cr2 cr3 nef arw rw2 orf pef srw'.split())
VIDEO = {'mp4','mov','m4v','3gp'}
DUPE = re.compile(r'^(.*)\((\d+)\)(\.[^.]+)$')
EDIT = re.compile(r'^(.*)-edited(\.[^.]+)$', re.I)
FILENAME = re.compile(r'(?<!\d)(20\d{6})[_ -](\d{6})(?!\d)')
PLAN = 'id path source member zip_index relative_path size scan_mtime_ns archive_mtime_ns json_source json_member json_hash match_method json_photo_taken_time json_creation_time target_timestamp target_date_local json_latitude json_longitude json_altitude json_exif_latitude json_exif_longitude json_exif_altitude description proposed_path detected_type health reuse_existing'.split()
BACKUP = PLAN + 'original_created_ns original_modified_ns original_accessed_ns original_embedded_metadata file_identity planned_path rename_from original_sha256'.split()
RESULT = 'id path status message sha256'.split()
ISSUE = 'path kind detail'.split()
INVENTORY = 'id path source member zip_index relative_path size scan_mtime_ns archive_mtime_ns'.split()

def ext(name): return Path(name).suffix.lower().lstrip('.')
def tz(c):
    name=c.get('timezone','Asia/Kolkata')
    if name=='Asia/Kolkata': return timezone(timedelta(hours=5,minutes=30),'IST')
    if name=='UTC': return timezone.utc
    return ZoneInfo(name)
def date(ts,c): return datetime.fromtimestamp(int(ts),timezone.utc).astimezone(tz(c))
def long(p):
    p=os.path.abspath(p)
    if os.name!='nt' or p.startswith('\\\\?\\'): return p
    return '\\\\?\\UNC\\'+p[2:] if p.startswith('\\\\') else '\\\\?\\'+p

def ordinary_path(p):
    """Remove only ordinary extended Windows drive/UNC prefixes, not device paths."""
    value=os.fspath(p)
    prefix=chr(92)*2+'?'+chr(92)
    if value[:len(prefix)].lower()==prefix.lower():
        tail=value[len(prefix):]
        if tail[:4].lower()=='unc'+chr(92): return chr(92)*2+tail[4:]
        if re.match(r'^[A-Za-z]:[\\/]',tail): return tail
    return value

def path_key(p):
    return os.path.normcase(os.path.abspath(ordinary_path(p)))


def linked(p):
    for x in (Path(p),*Path(p).parents):
        if x.is_symlink(): return True
        try:
            if getattr(x.lstat(),'st_file_attributes',0)&0x400: return True
        except (FileNotFoundError,NotADirectoryError): pass
    return False

def safe_member(name):
    p=PurePosixPath(name)
    return bool(p.parts) and not p.is_absolute() and all(x not in ('','.','..') for x in name.split('/')) and all(x not in ('.','..') and not any(y in x for y in '\\:<>"|?*\x00') and x.rstrip(' .')==x and not re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)',x,re.I) for x in p.parts)
def save_json(p,obj):
    tmp=p.with_suffix(p.suffix+'.tmp'); tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8'); os.replace(tmp,p)
def append(p,fields,rows):
    rows=list(rows); before=journal.fingerprint(p)
    with open(p,'a',newline='',encoding='utf-8') as f:
        # Preserve old session CSV layouts when resuming a V2 session.
        if f.tell():
            with open(p,encoding='utf-8',newline='') as old: fields=next(csv.reader(old))
        w=csv.DictWriter(f,fields,extrasaction='ignore')
        if f.tell()==0: w.writeheader()
        w.writerows(rows); f.flush(); os.fsync(f.fileno())
    if p.name in ('backup.csv','results.csv','undo.csv','rename.csv','plan.tmp'):
        journal.add(p.parent,p.name,rows,before)
def read_csv(p):
    if not p.exists(): return []
    with p.open(encoding='utf-8',newline='') as f: return list(csv.DictReader(f))
def issue(p,k,d): return dict(path=str(p),kind=k,detail=str(d))
def label(e): return e['source']+('!/'+e['member'] if e['member'] else '')
def timestamp(v,k):
    try:
        t=int(v[k]['timestamp']); datetime.fromtimestamp(t,timezone.utc); return t
    except (KeyError,TypeError,ValueError,OverflowError,OSError): return None
def gps(v,k):
    try:
        g=v[k]; a,b=float(g['latitude']),float(g['longitude']); h=g.get('altitude'); h=float(h) if h is not None else None
        if -90<=a<=90 and -180<=b<=180 and (a or b): return a,b,h if h is None or abs(h)<100000 else None
    except (KeyError,TypeError,ValueError): pass
    return None,None,None

ENTE_SIDECAR_DIRS={'metadata','.meta'}

def entry_parts(e):
    path=PurePosixPath(e['relative_path']) if e['member'] else Path(e['relative_path'])
    return path.parts

def ente_include(parts):
    dirs={p.casefold() for p in parts[:-1]}
    if 'trash' in dirs: return False
    name=parts[-1].casefold()
    if ext(name)=='json':
        return len(parts)>1 and parts[-2].casefold() in ENTE_SIDECAR_DIRS and ext(name[:-5]) in MEDIA
    return not (dirs & ENTE_SIDECAR_DIRS)

def collect(c,app,issues):
    entries=[]; seen=set(); ente=c.get('source_type')=='ente'
    for raw in c['sources']:
        if not app.waiting(): raise InterruptedError('Scan stopped')
        p=Path(raw).absolute()
        if linked(p): raise ValueError(f'Reparse point not allowed: {p}')
        if p.is_dir():
            if ente and p.name.casefold()=='trash': continue
            def err(e): issues.append(issue(p,'scan_error',e))
            for root,dirs,files in os.walk(long(p),onerror=err,followlinks=False):
                if not app.waiting(): raise InterruptedError('Scan stopped')
                dirs[:]=[d for d in dirs if not linked(Path(root)/d) and not (ente and d.casefold()=='trash')]
                for name in files:
                    if ext(name) not in MEDIA|{'json'}: continue
                    f=Path(root)/name
                    rel=f.relative_to(Path(long(p)))
                    if ente and not ente_include(rel.parts): continue
                    try:
                        if f.is_symlink() or getattr(f.lstat(),'st_file_attributes',0)&0x400: continue
                        s=f.stat(); key=path_key(f)
                        if not stat.S_ISREG(s.st_mode) or key in seen: continue
                        seen.add(key); entries.append(dict(source=str(f),member='',zip_index='',relative_path=str(rel),group=os.path.normcase(str(f.parent)),name=name,size=s.st_size,mtime=s.st_mtime_ns,archive_mtime=''))
                    except OSError as e: issues.append(issue(f,'scan_error',e))
        elif p.is_file() and ext(p.name)=='zip':
            key=path_key(p)
            if key in seen: continue
            seen.add(key); mtime=p.stat().st_mtime_ns
            with zipfile.ZipFile(long(p)) as z:
                for i,info in enumerate(z.infolist()):
                    if info.is_dir(): continue
                    if not safe_member(info.filename) or stat.S_ISLNK(info.external_attr>>16):
                        issues.append(issue(info.filename,'unsafe_zip_path','Skipped')); continue
                    rel=PurePosixPath(info.filename); name=rel.name
                    if ente and not ente_include(rel.parts): continue
                    if ext(name) in MEDIA|{'json'}: entries.append(dict(source=str(p),member=info.filename,zip_index=i,relative_path=info.filename,group='ZIP:'+str(rel.parent).casefold(),name=name,size=info.file_size,mtime='',archive_mtime=mtime))
        else: raise ValueError(f'Invalid source: {p}')
    return entries

_local=threading.local()
def archive(p):
    z=getattr(_local,'zip',None)
    if z is None or z.filename!=long(p):
        if z is not None: z.close()
        z=zipfile.ZipFile(long(p)); _local.zip=z
    return z

def read_meta(e,ente=False):
    if e['size']>4*1024*1024: raise ValueError('JSON exceeds 4 MiB')
    if e['member']:
        z=archive(e['source']); data=z.read(z.infolist()[e['zip_index']])
    else:
        with open(long(e['source']),'rb') as f: data=f.read(4*1024*1024+1)
    if len(data)>4*1024*1024: raise ValueError('JSON exceeds 4 MiB')
    v=json.loads(data.decode('utf-8-sig'))
    if not isinstance(v,dict) or not ('photoTakenTime' in v or 'geoData' in v or ('creationTime' in v and (ente or ext(str(v.get('title',''))) in MEDIA))): return None
    return dict(e=e,title=str(v.get('title','')),taken=timestamp(v,'photoTakenTime'),created=timestamp(v,'creationTime'),gps=gps(v,'geoData'),original_gps=gps(v,'geoDataExif'),description=str(v.get('description','')),hash=hashlib.sha256(data).hexdigest())

def match(e,idx,metas):
    n=e['name'].casefold(); g=e['group']; suffix='supplemental-metadata'
    def lookup(names): return {i for name in names for i in idx.get((g,name),())}
    tiers=[('exact',lookup([n+'.json',n+'.'+suffix+'.json']))]
    m=DUPE.match(n)
    if m:
        a,b,x=m.groups(); tiers.append(('duplicate',lookup([f'{a}{x}.{suffix}({b}).json',f'{a}{x}({b}).json'])))
    tiers += [('title',lookup(['title:'+n])),('truncated',lookup([n+'.'+suffix[:i]+'.json' for i in range(1,len(suffix))]))]
    m=EDIT.match(n)
    if m:
        orig=''.join(m.groups()); tiers.append(('edited',lookup([orig+'.json',orig+'.'+suffix+'.json','title:'+orig])))
    for method,ids in tiers:
        if not ids: continue
        if len(ids)!=1: raise ValueError('Multiple '+method+' matches')
        i=next(iter(ids)); title=metas[i]['title'].casefold()
        if method in ('exact','truncated') and title and title!=n: raise ValueError('Sidecar title disagrees: '+title)
        if method=='truncated' and not title: raise ValueError('Uncorroborated truncated sidecar')
        if method in ('edited','duplicate') and title:
            expected=''.join(EDIT.match(n).groups()) if method=='edited' else DUPE.match(n).group(1)+DUPE.match(n).group(3)
            if title not in (n,expected): raise ValueError('Sidecar title disagrees: '+title)
        return i,method
    return None,''

@contextmanager
def pool_scope(app,count):
    old=getattr(app,'_engine_pool',None)
    if old is not None:
        yield old; return
    pool=ThreadPoolExecutor(max_workers=count); resources={}; app._engine_pool=(pool,resources)
    try: yield app._engine_pool
    finally:
        pool.shutdown(wait=True)
        for worker,z in resources.values():
            if worker: worker.close()
            if z: z.close()
        app._engine_pool=None

def parallel(items,fn,app,workers_count):
    with pool_scope(app,workers_count) as (pool,resources):
        def run(x):
            try:return fn(x)
            finally: resources[threading.get_ident()]=(getattr(workers._local,'worker',None),getattr(_local,'zip',None))
        for k in range(0,len(items),max(16,workers_count*4)):
            if not app.waiting():break
            futures={pool.submit(run,x):x for x in items[k:k+max(16,workers_count*4)]}
            for f in as_completed(futures):
                x=futures[f]
                try:yield x,f.result(),None
                except Exception as e:yield x,None,str(e)

def scan(d,c,app):
    ente=c.get('source_type')=='ente'
    if ente:
        from destination import validate
        validate(c)
    issues=[]; app.phase('Indexing',0); entries=collect(c,app,issues)
    media=[e for e in entries if ext(e['name']) in MEDIA];
    inventory=[dict(id='media-'+str(i),path=label(e),source=e['source'],member=e['member'],zip_index=e['zip_index'],relative_path=e['relative_path'],size=e['size'],scan_mtime_ns=e['mtime'],archive_mtime_ns=e['archive_mtime']) for i,e in enumerate(media)]
    append(d/'inventory.tmp',INVENTORY,inventory); os.replace(d/'inventory.tmp',d/'inventory.csv')
    js=[e for e in entries if ext(e['name'])=='json']; metas=[]
    ente_candidates=defaultdict(int)
    if ente:
        for e in js: ente_candidates[entry_parts(e)[:-2],e['name'].casefold()]+=1
    app.phase('Reading JSON',len(js))
    for e,m,err in parallel(js,lambda e:read_meta(e,ente),app,c['workers']):
        if err: issues.append(issue(label(e),'invalid_json',err))
        elif m is None: issues.append(issue(label(e),'non_media_json','Not a photo sidecar'))
        else: metas.append(m)
        app.tick('failed' if err else 'ok')
    if app.stop.is_set(): raise InterruptedError('Scan stopped')
    idx=defaultdict(list)
    for i,m in enumerate(metas):
        e=m['e']
        if ente:
            idx[entry_parts(e)[:-2],e['name'].casefold()].append(i)
        else:
            idx[e['group'],e['name'].casefold()].append(i)
            if m['title']: idx[e['group'],'title:'+m['title'].casefold()].append(i)
    used=set(); jobs=[]; dest=defaultdict(int)
    for e in media:
        if e['member'] or ente: dest[tuple(part.casefold() for part in entry_parts(e))]+=1
    app.phase('Matching',len(media))
    for e in media:
        if not app.waiting(): raise InterruptedError('Scan stopped')
        try:
            override=c.get('manual_matches',{}).get(label(e))
            if ente:
                # Ente may sanitize a physical filename while preserving the original title.
                # Match by exported filename and album, not by title across albums.
                key=entry_parts(e)[:-1],e['name'].casefold()+'.json'
                if ente_candidates[key]>1: raise ValueError('Multiple Ente sidecar matches')
                hits=idx[key]
                i,method=(hits[0],'ente_exact') if hits else (None,'')
            elif override:
                hits=[n for n,v in enumerate(metas) if label(v['e'])==override]
                if len(hits)!=1: raise ValueError('Manual sidecar not found or ambiguous')
                i,method=hits[0],'manual'
            else: i,method=match(e,idx,metas)
            m=metas[i] if i is not None else None
            if i is not None: used.add(i)
            ts=m['taken'] if m else None
            if ente and ts is None and m and m['created'] is not None:
                ts=m['created']; method='ente_creation_time'
            if ts is None and not ente and c['filename_fallback']:
                f=FILENAME.search(e['name'])
                if f: ts=int(datetime.strptime(''.join(f.groups()),'%Y%m%d%H%M%S').replace(tzinfo=tz(c)).timestamp()); method='filename_fallback'
            if ts is None: raise ValueError('Missing photoTakenTime')
            if e['member'] or ente:
                if not c['output']: raise ValueError('Output folder required')
                parts=entry_parts(e)
                if dest[tuple(part.casefold() for part in parts)]>1: raise ValueError('Multiple media files share output path')
                if ente and not safe_member('/'.join(parts)): raise ValueError('Invalid Ente output path')
                p=Path(c['output']).absolute().joinpath(*parts)
                reuse=False
                if linked(p): raise ValueError('Output is a reparse point')
                if os.path.lexists(long(p)):
                    policy=c.get('existing_policy','reject')
                    if policy=='skip':
                        issues.append(issue(label(e),'existing_skipped','Existing destination preserved')); app.tick('skipped'); continue
                    if policy!='reuse' or ente: raise ValueError('Output already exists; choose a new destination or review conflicts')
                    verify_existing(e,p); reuse=True
            else: p=Path(e['source']); reuse=False
            g=m['gps'] if m else (None,)*3; og=m['original_gps'] if m else (None,)*3
            if ente and g[0] is None: g=og
            jobs.append(dict(id=len(jobs)+1,reuse_existing='1' if reuse else '',path=str(p),source=e['source'],member=e['member'],zip_index=e['zip_index'],relative_path=e['relative_path'],size=e['size'],scan_mtime_ns=e['mtime'],archive_mtime_ns=e['archive_mtime'],json_source=m['e']['source'] if m else '',json_member=m['e']['member'] if m else '',json_hash=m['hash'] if m else '',match_method=method,json_photo_taken_time=m['taken'] if m else None,json_creation_time=m['created'] if m else None,target_timestamp=ts,target_date_local=date(ts,c).isoformat(),json_latitude=g[0],json_longitude=g[1],json_altitude=g[2],json_exif_latitude=og[0],json_exif_longitude=og[1],json_exif_altitude=og[2],description=m['description'] if m else ''))
            app.tick('ok')
        except Exception as ex: issues.append(issue(label(e),'unresolved',ex)); app.tick('skipped')
    for i,m in enumerate(metas):
        if i not in used: issues.append(issue(label(m['e']),'unmatched_json','No matching media'))
    # Read only the signature; no extraction or metadata writing in preview.
    by_label={label(e):e for e in media}; reserved={os.path.normcase(os.path.abspath(j['path'])).casefold() for j in jobs}
    app.phase('Planning filenames',len(jobs))
    inspected={}
    def preview(j):
        e=by_label[j['source']+('!/'+j['member'] if j['member'] else '')]; info=intelligence.inspect(e)
        if not ente and c.get('_exiftool_allowed',True) and c.get('repair_media') and not j['member'] and (shutil.which(c['exiftool']) or Path(c['exiftool']).is_file()):
            out,_=exif(c,['-j','-G1','-FileType'],j['path']); typ=json.loads(out)[0].get('File:FileType'); info['detected_type']=typ or info['detected_type']; info['confirmed']=bool(typ)
        return info
    for j,info,err in parallel(jobs,preview,app,c['workers']):
        inspected[str(j['id'])]=info or {'health':err or 'unavailable'}; app.tick('failed' if err else 'ok')
    if app.stop.is_set(): raise InterruptedError('Scan stopped')
    for j in jobs:
        info=inspected.get(str(j['id']),{}); j.update({k:info.get(k,'') for k in ('detected_type','health')})
        # TIFF signature is not enough to distinguish camera RAW files.
        typ=j['detected_type'] if j['detected_type']!='TIFF' or info.get('confirmed') else ''
        b={'original_embedded_metadata':json.dumps({'File:FileType':typ})}
        j['proposed_path']=str(reserve_name(c,j,b,reserved))
        reserved.add(os.path.normcase(os.path.abspath(j['proposed_path'])).casefold())
    append(d/'issues.csv',ISSUE,issues); append(d/'plan.tmp',PLAN,jobs); os.replace(d/'plan.tmp',d/'plan.csv')
    app.log(f'Preview ready: {len(jobs)} planned, {len(issues)} issues')
    return dict(planned=len(jobs),archive_bytes=sum(Path(long(x)).stat().st_size for x in dict.fromkeys(c['sources']) if Path(x).suffix.lower()=='.zip' and Path(long(x)).is_file()),issues=sum(not (i['kind']=='unresolved' and i['detail']=='Missing photoTakenTime') for i in issues),no_metadata=sum(i['kind']=='unresolved' and i['detail']=='Missing photoTakenTime' for i in issues),media=len(media),images=sum(ext(e['name']) not in VIDEO_NAMES for e in media),videos=sum(ext(e['name']) in VIDEO_NAMES for e in media),bytes=sum(e['size'] for e in media))

# Native Windows timestamps, preserving 100 ns precision.
def set_times(p,c,m,a):
    if os.name!='nt':
        os.utime(p,ns=(int(a),int(m))); return
    import ctypes as ct
    from ctypes import wintypes as w
    if not hasattr(_local,'winapi'):
        k=ct.WinDLL('kernel32',use_last_error=True)
        class FT(ct.Structure): _fields_=[('lo',w.DWORD),('hi',w.DWORD)]
        k.CreateFileW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE]; k.CreateFileW.restype=w.HANDLE
        k.SetFileTime.argtypes=[w.HANDLE,ct.POINTER(FT),ct.POINTER(FT),ct.POINTER(FT)]; k.SetFileTime.restype=w.BOOL
        k.CloseHandle.argtypes=[w.HANDLE]; k.CloseHandle.restype=w.BOOL
        _local.winapi=k,FT
    k,FT=_local.winapi
    def ft(n):
        v=int(n)//100+116444736000000000
        if not 0<=v<2**64: raise ValueError('Timestamp outside Windows range')
        return FT(v&0xffffffff,v>>32)
    h=k.CreateFileW(long(p),0x100,7,None,3,0x80,None)
    if h in (None,ct.c_void_p(-1).value): raise ct.WinError(ct.get_last_error())
    try:
        x,y,z=ft(c),ft(a),ft(m)
        if not k.SetFileTime(h,ct.byref(x),ct.byref(y),ct.byref(z)): raise ct.WinError(ct.get_last_error())
    finally: k.CloseHandle(h)
def times(p):
    s=os.stat(long(p)); return (getattr(s,'st_birthtime_ns',s.st_ctime_ns),s.st_mtime_ns,s.st_atime_ns)
def verify_times(p,expected):
    actual=times(p)
    if any(abs(a-b)>1000 for a,b in zip(actual if os.name=='nt' else actual[1:],expected if os.name=='nt' else expected[1:])): raise ValueError(f'Filesystem time verification failed: {actual}')
def retry(fn):
    for i in range(3):
        try: return fn()
        except OSError:
            if i==2: raise
            time.sleep(.15*2**i)

def exif(c,args,p):
    exe=c['exiftool']
    if c.get('_require_exif_permission'):
        if not c.get('_exiftool_allowed'): raise ValueError('ExifTool is disabled for this operation')
        exe=exif_setup.require(exe)
    rc,out,err=workers.run(exe,args,p,c.get('persistent',True))
    if rc or re.search(r'(?m)^\s*Error:',err+'\n'+out): raise RuntimeError((err or out).strip())
    return out,err

def embedded(c,p):
    out,_=exif(c,['-j','-G1','-a','-s','-n','-FileType','-FileTypeExtension','-time:all','-gps:all','-GPSLatitude','-GPSLongitude','-GPSAltitude','-GPSAltitudeRef','-GPSLatitudeRef','-GPSLongitudeRef','-GPSCoordinates','-GPSPosition','-Description','-ImageDescription','-Comment','-UserComment','-Caption-Abstract','-Validate','-Warning','-Error'],p)
    v=json.loads(out)[0]; v.pop('SourceFile',None); return v

# Only change extensions for confirmed, unambiguous file formats.
REPAIR_TYPES={'MOV':'mov','MP4':'mp4','PNG':'png','WEBP':'webp','GIF':'gif','HEIC':'heic','HEIF':'heif','AVIF':'avif','JPEG':'jpg','JPG':'jpg','TIFF':'tif','BMP':'bmp','AVI':'avi','M4V':'m4v','3GP':'3gp','MKV':'mkv','WEBM':'webm','DNG':'dng','CR2':'cr2','CR3':'cr3','NEF':'nef','ARW':'arw','RAF':'raf','RW2':'rw2','ORF':'orf','PEF':'pef'}

def corrected_path(c,j,b):
    if b.get('planned_path'): return Path(b['planned_path'])
    p=Path(j['path'])
    if not c.get('repair_media',False): return p
    v=json.loads(b.get('original_embedded_metadata') or '{}')
    typ=str(v.get('File:FileType','')).upper()
    new=REPAIR_TYPES.get(typ)
    if not new or new==ext(p) or new=='jpg' and ext(p) in {'jpg','jpeg','jpe'} or new=='tif' and ext(p) in {'tif','tiff'} or new=='tif' and ext(p) in PHOTO-{'jpg','jpeg','jpe','png','webp','heic','heif','avif','tif','tiff'}: return p
    return p.with_suffix('.'+new)

VIDEO_NAMES=MEDIA-PHOTO-{'gif','bmp','raw'}
NAME_DATE=re.compile(r'(?<!\d)((?:19|20)\d{2})[-_]?([01]\d)[-_]?([0-3]\d)')

def filename_dates(name):
    found=set()
    for m in NAME_DATE.finditer(Path(name).stem):
        try: found.add(datetime.strptime(''.join(m.groups()),'%Y%m%d').date())
        except ValueError: pass
    return found

def canonical_name(c,j,p):
    prefix='VID_' if ext(p) in VIDEO_NAMES else 'IMG_'
    stamp=date(j['json_photo_taken_time'],c).strftime('%Y%m%d_%H%M%S')
    return prefix+stamp

def name_mismatch(c,j):
    if not c.get('rename_mismatch') or j.get('json_photo_taken_time') in ('',None): return False
    p=Path(j['path']); target=date(j['json_photo_taken_time'],c).date()
    # A canonical name (including collision suffix) is already correct.
    if re.fullmatch(re.escape(canonical_name(c,j,p))+r'(?:_\d{3,})?',p.stem,re.I): return False
    if c.get('force_rename'): return True
    dates=filename_dates(p.name)
    if len(dates)>1: return False  # ambiguous, never guess
    if not dates: return c.get('rename_undated',True)
    if target not in dates: return True
    # Normalize old date-only/random names and incorrect time components.
    # Other names containing the right date are retained when a full correct
    # timestamp can be recognized, otherwise the new format is used.
    if not c.get('rename_time',True): return False
    dt=date(j['json_photo_taken_time'],c)
    times=set()
    for m in re.finditer(r'(?<!\d)(\d{8})[_ -]?(\d{6})(?!\d)',p.stem):
        try: parsed=datetime.strptime(''.join(m.groups()),'%Y%m%d%H%M%S')
        except ValueError: continue
        if parsed.date()==target: times.add(parsed.time())
    if c.get('strict_filename'):
        return len(times)==1 and dt.time().replace(tzinfo=None) not in times
    return dt.time().replace(tzinfo=None) not in times

def reserve_name(c,j,b,reserved):
    p=corrected_path(c,j,b)
    def key(q): return os.path.normcase(os.path.abspath(q)).casefold()
    # Use the repaired extension/type for naming and for the prefix check.
    if not name_mismatch(c,dict(j,path=str(p))):
        if p==Path(j['path']): return p
        if key(p) not in reserved and not os.path.lexists(long(p)): return p
        stem=p.stem
        for i in range(1,1000000):
            q=p.with_name(stem+f'_{i:03d}'+p.suffix)
            if key(q) not in reserved and not os.path.lexists(long(q)): return q
        raise ValueError('No free corrected extension filename')
    stem=canonical_name(c,j,p)
    for i in range(1000000):
        q=p.with_name(stem+(f'_{i:03d}' if i else '')+p.suffix)
        if key(q) not in reserved and not os.path.lexists(long(q)):
            reserved.add(key(q)); return q
    raise ValueError('No free timestamp-based filename')

def locate_media(c,j,b,rename=False):
    src=Path(b.get('rename_from') or j['path']); dest=corrected_path(c,j,b); ident=b['file_identity']
    if linked(src) or linked(dest): raise ValueError('Reparse point detected')
    if src==dest:
        if identity(src)!=ident: raise ValueError('Media identity changed since backup')
        return src
    src_exists=os.path.lexists(long(src)); dst_exists=os.path.lexists(long(dest))
    if dst_exists:
        if identity(dest)!=ident: raise FileExistsError('Corrected filename already exists: '+str(dest))
        if src_exists:
            if identity(src)!=ident: raise ValueError('Original path now belongs to another file')
            # Recovery if interrupted between link and unlink on POSIX.
            if rename and os.name!='nt': os.unlink(long(src))
            else: raise ValueError('Both original and corrected names exist; inspect before continuing')
        return dest
    if not src_exists or identity(src)!=ident: raise ValueError('Media identity changed since backup')
    if not rename: return src
    # Windows rename fails if destination exists. POSIX link is likewise no-clobber.
    if os.name=='nt': os.rename(long(src),long(dest))
    else:
        os.link(long(src),long(dest)); os.unlink(long(src))
    return dest

def target_tags(c,j):
    p=j['path']; x=ext(p); video=x in VIDEO; photo=x in PHOTO
    if not(video or photo or x=='gif'): raise ValueError('Embedded writing unsupported for .'+x+'; choose filesystem-only mode')
    dt=date(j['target_timestamp'],c); local=dt.strftime('%Y:%m:%d %H:%M:%S'); off=dt.strftime('%z'); off=off[:3]+':'+off[3:]; zoned=local+off; utc=dt.astimezone(timezone.utc).strftime('%Y:%m:%d %H:%M:%S')
    tags={}; expected={}
    def put(tag,value,verify=True):
        tags[tag]=value
        if verify: expected[tag]=value
    if video:
        for t in ('CreateDate','ModifyDate','TrackCreateDate','TrackModifyDate','MediaCreateDate','MediaModifyDate'): put('QuickTime:'+t,utc)
        put('Keys:CreationDate',zoned)
    elif photo:
        for t in ('DateTimeOriginal','CreateDate','ModifyDate'): put('EXIF:'+t,local)
        for t in ('OffsetTimeOriginal','OffsetTimeDigitized','OffsetTime'): put('EXIF:'+t,off)
        for t in ('SubSecTimeOriginal','SubSecTimeDigitized','SubSecTime'): put('EXIF:'+t,'0',False)
    for t in ('DateTimeOriginal','CreateDate','ModifyDate','DateCreated'): put('XMP:'+t,zoned)
    if x=='png': put('PNG:CreationTime',zoned)
    if x in {'jpg','jpeg','jpe','tif','tiff'}:
        put('IPTC:DateCreated',dt.strftime('%Y:%m:%d')); put('IPTC:TimeCreated',dt.strftime('%H:%M:%S')+off)
    lat=j['json_latitude']; lon=j['json_longitude']; alt=j['json_altitude']
    if c['location'] and lat!='' and lon!='':
        a,b=float(lat),float(lon)
        if video:
            coords=f'{a} {b}'+(' '+alt if alt!='' else '')
            for t in ('Keys','ItemList','UserData'): put(t+':GPSCoordinates',coords,False)
        if photo:
            for t,v in [('GPSLatitude',abs(a)),('GPSLatitudeRef','S' if a<0 else 'N'),('GPSLongitude',abs(b)),('GPSLongitudeRef','W' if b<0 else 'E'),('GPSAltitude',abs(float(alt)) if alt!='' else ''),('GPSAltitudeRef',int(float(alt)<0) if alt!='' else '')]: put('EXIF:'+t,v,False)
        for t,v in [('GPSLatitude',a),('GPSLongitude',b),('GPSAltitude',abs(float(alt)) if alt!='' else ''),('GPSAltitudeRef',int(float(alt)<0) if alt!='' else '')]: put('XMP:'+t,v,False)
    elif c['location'] and c['clear_missing_gps']:
        for t in ('Keys','ItemList','UserData') if video else (): put(t+':GPSCoordinates','',False)
        if photo: put('GPS:All','',False)
        for t in ('GPSLatitude','GPSLongitude','GPSAltitude','GPSAltitudeRef'): put('XMP:'+t,'',False)
    if c.get('descriptions') and j.get('description'):
        put('XMP-dc:Description',j['description'])
        if video: put('Keys:Description',j['description'])
        elif x in {'jpg','jpeg','jpe','tif','tiff'}:
            put('IFD0:ImageDescription',j['description']); put('IPTC:Caption-Abstract',j['description'])
            if x in {'jpg','jpeg','jpe'}: put('Comment',j['description'])
    return tags,expected

def edit(c,j):
    p=j['path']; x=ext(p); tags,expected=target_tags(c,j)
    args=['-overwrite_original_in_place','-n',*[f'-{k}={v}' for k,v in tags.items()]]
    repaired=False
    try:
        _,warning=exif(c,args,p)
    except RuntimeError as e:
        # Only repair the known thumbnail failure; do not suppress arbitrary errors.
        if not (c.get('repair_media',False) and x in {'jpg','jpeg','jpe'} and 'Error reading ThumbnailImage data in IFD1' in str(e)): raise
        _,warning=exif(c,['-IFD1:all=',*args],p)
        repaired=True
    diagnostics=[line.strip() for line in warning.splitlines() if line.strip()]
    if any(not re.fullmatch(r'Warning: \[minor\] Entries in IFD0 were out of sequence\. Fixed\.(?:\s+-\s+.*)?',line) for line in diagnostics):
        raise ValueError('Unapproved ExifTool diagnostic: '+warning.strip())
    verify_embedded(c,j)
    return '; '.join(x for x in ('Removed damaged IFD1 thumbnail' if repaired else '', 'Verified warning: '+warning.strip() if diagnostics else '') if x)

def verify_embedded(c,j):
    p=j['path']; x=ext(p); video=x in VIDEO; photo=x in PHOTO
    lat=j['json_latitude']; lon=j['json_longitude']; alt=j['json_altitude']
    tags,expected=target_tags(c,j)
    v=embedded(c,p)
    if any(k.endswith(':Error') and value for k,value in v.items()): raise ValueError('ExifTool read reported an error')
    def vals(tag):
        fam,_,t=tag.rpartition(':')
        if fam=='EXIF':
            key=('IFD0' if t=='ModifyDate' else 'ExifIFD')+':'+t
            return [str(v[key])] if key in v else []
        return [str(value) for k,value in v.items() if k.split(':')[-1]==t and (not fam or k.split(':')[0]==fam or fam=='EXIF' and k.split(':')[0] in ('ExifIFD','IFD0','IFD1') or fam=='XMP' and k.startswith('XMP-') or fam=='QuickTime' and (k.startswith('Track') or k.startswith('QuickTime')))]
    for tag,want in expected.items():
        got=vals(tag)
        # date tags may include additional timezone/subsecond representation; verify requested prefix.
        if not got or not all((s==str(want) if tag.endswith(('Description','Comment','Caption-Abstract')) else re.sub(r'(?<=\d{2}:\d{2}:\d{2})\.0+(?=$|[+\-Z])','',s.replace('T',' '))==str(want)) for s in got): raise ValueError(f'Embedded verification failed {tag}: {got} != {want}')
    if c['location'] and lat!='' and lon!='':
        # Verify all written coordinate families, not just a Composite tag.
        def family_values(fam,tag):
            return [str(value) for k,value in v.items() if k.split(':')[-1]==tag and (k.split(':')[0]==fam or fam=='XMP' and k.startswith('XMP-') or fam=='GPS' and k.startswith('GPS:'))]
        def numeric(fam,tag,want,tolerance=1e-5):
            got=family_values(fam,tag)
            if not got or any(abs(float(x)-want)>tolerance for x in got):raise ValueError(f'GPS verification failed {fam}:{tag}: {got}')
        if photo:
            numeric('GPS','GPSLatitude',abs(float(lat))); numeric('GPS','GPSLongitude',abs(float(lon)))
            for tag,want in [('GPSLatitudeRef','S' if float(lat)<0 else 'N'),('GPSLongitudeRef','W' if float(lon)<0 else 'E')]:
                if family_values('GPS',tag)!=[want]:raise ValueError('GPS hemisphere verification failed: '+tag)
            if alt!='':numeric('GPS','GPSAltitude',abs(float(alt)),.01)
        numeric('XMP','GPSLatitude',float(lat));numeric('XMP','GPSLongitude',float(lon))
        if alt!='':
            numeric('XMP','GPSAltitude',abs(float(alt)),.01)
            for key in (('GPS:GPSAltitudeRef','XMP-exif:GPSAltitudeRef') if photo else ('XMP-exif:GPSAltitudeRef',)):
                if str(v.get(key))!=str(int(float(alt)<0)): raise ValueError('Altitude reference verification failed: '+key)
        if video:
            for fam in ('Keys','ItemList','UserData'):
                coords=family_values(fam,'GPSCoordinates')
                if not coords:raise ValueError('GPS coordinate group missing: '+fam)
                for value in coords:
                    a,b,*height=map(float,value.split())
                    if abs(a-float(lat))>1e-5 or abs(b-float(lon))>1e-5 or alt!='' and (not height or abs(height[0]-float(alt))>.1):raise ValueError('GPS coordinate verification failed: '+fam)
        def near(t,n):
            for k,value in v.items():
                if k.split(':')[-1]==t:
                    try:
                        if abs(float(value)-n)<1e-5: return True
                    except (ValueError,TypeError): pass
            return False
        if video:
            found=False
            for k,value in v.items():
                if k.endswith(':GPSCoordinates'):
                    try:
                        a,b,*_=map(float,str(value).split()); found|=abs(a-float(lat))<1e-5 and abs(b-float(lon))<1e-5
                    except ValueError: pass
            if not found: raise ValueError('Video GPS verification failed')
        elif not (near('GPSLatitude',float(lat)) and near('GPSLongitude',float(lon))): raise ValueError('GPS verification failed')
    elif c['location'] and c['clear_missing_gps'] and any(k.split(':')[-1] in ('GPSLatitude','GPSLongitude','GPSCoordinates','GPSAltitude','GPSAltitudeRef','GPSLatitudeRef','GPSLongitudeRef') for k in v): raise ValueError('GPS clearing incomplete')
    return v

def identity(p):
    s=os.stat(long(p)); return f'{s.st_dev}:{s.st_ino}'
def verify_existing(e,p):
    """Reuse only exact original bytes, with no links or hard-linked media."""
    if linked(p) or not Path(p).is_file(): raise ValueError('Existing destination is not a regular file')
    st=os.stat(long(p))
    if st.st_nlink>1 or st.st_size!=int(e['size']): raise ValueError('Existing destination differs from original archive member')
    archive_mtime=e.get('archive_mtime_ns') or e.get('archive_mtime')
    if os.stat(long(e['source'])).st_mtime_ns!=int(archive_mtime): raise ValueError('ZIP changed since scan')
    z=archive(e['source']); info=z.infolist()[int(e['zip_index'])]
    if info.filename!=e['member'] or info.file_size!=int(e['size']): raise ValueError('ZIP entry changed')
    h=hashlib.sha256()
    with z.open(info) as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    if intelligence.hash_path(long(p))!=h.hexdigest(): raise ValueError('Existing destination differs from original archive member; no overwrite')
    after=os.stat(long(p))
    if (st.st_size,st.st_mtime_ns,st.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino): raise ValueError('Existing destination changed during verification')

def extract(j):
    p=Path(j['path']); src=j['source']; session_dir=j.get('_session')
    if linked(p) or linked(src): raise ValueError('Reparse point detected')
    if os.stat(long(src)).st_mtime_ns!=int(j['archive_mtime_ns']): raise ValueError('ZIP changed since scan')
    z=archive(src); info=z.infolist()[int(j['zip_index'])]
    if info.filename!=j['member'] or info.file_size!=int(j['size']): raise ValueError('ZIP entry changed')
    def validate_stage(path):
        if os.stat(long(path)).st_size!=info.file_size:raise ValueError('Extracted file size changed')
        crc=0
        with open(long(path),'rb') as f:
            for chunk in iter(lambda:f.read(1024*1024),b''):crc=zlib.crc32(chunk,crc)
        if crc!=info.CRC:raise ValueError('Extracted file CRC changed')
    commit_copy(p,session_dir,j['id'],lambda:z.open(info),validate_stage)

def copy_ente(j):
    p=Path(j['path']); src=Path(j['source'])
    if linked(src) or path_key(src).casefold()==path_key(p).casefold(): raise ValueError('Unsafe Ente source')
    def fingerprint(s): return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns
    source=os.stat(long(src))
    if not stat.S_ISREG(source.st_mode) or (source.st_size,source.st_mtime_ns)!=(int(j['size']),int(j['scan_mtime_ns'])):
        raise ValueError('Ente source changed since preview')
    @contextmanager
    def open_source():
        with open(long(src),'rb') as f:
            if fingerprint(os.fstat(f.fileno()))!=fingerprint(source): raise ValueError('Ente source changed')
            yield f
            if fingerprint(os.fstat(f.fileno()))!=fingerprint(source) or fingerprint(os.stat(long(src)))!=fingerprint(source):
                raise ValueError('Ente source changed while copying')
    def validate_stage(path):
        if intelligence.hash_path(long(path))!=intelligence.hash_path(long(src)):
            raise ValueError('Recovered Ente copy differs from source')
    commit_copy(p,j.get('_session'),j['id'],open_source,validate_stage)

def verify_ente_sidecar(j):
    source=j['json_source']; member=j['json_member']; limit=4*1024*1024
    if not source or linked(source): raise ValueError('Ente sidecar missing or linked')
    if member:
        if os.stat(long(source)).st_mtime_ns!=int(j['archive_mtime_ns']): raise ValueError('Ente ZIP changed since preview')
        z=archive(source); info=z.getinfo(member)
        if info.file_size>limit: raise ValueError('Ente sidecar exceeds 4 MiB')
        with z.open(info) as f: data=f.read(limit+1)
    else:
        if not stat.S_ISREG(os.stat(long(source)).st_mode): raise ValueError('Invalid Ente sidecar file')
        with open(long(source),'rb') as f: data=f.read(limit+1)
    if len(data)>limit or hashlib.sha256(data).hexdigest()!=j['json_hash']:
        raise ValueError('Ente sidecar changed since preview; scan again')

def commit_copy(p,session_dir,job_id,open_source,validate_stage):
    saved=journal.extraction(session_dir,job_id) if session_dir else None
    if saved:
        stage=Path(saved[0]); ident=saved[1]
        if stage.parent!=p.parent or not stage.name.startswith('.takeout-stage-') or linked(stage):raise ValueError('Unsafe copy staging journal')
        if saved[2]=='pending':
            if stage.exists() and identity(stage)==ident:stage.unlink()
        elif p.exists() and identity(p)==ident:
            validate_stage(p)
            if stage.exists() and identity(stage)==ident: stage.unlink()
            return
        if saved[2]=='ready' and stage.exists() and identity(stage)==ident and not p.exists():
            validate_stage(stage)
            move_no_clobber(stage,p); return
    if p.exists(): raise FileExistsError('Output already exists; inspect before rescanning')
    p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.takeout-stage-',suffix='.part',dir=p.parent); stage=Path(tmp)
    committed=False
    try:
        with os.fdopen(fd,'wb') as f:
            if session_dir:journal.extraction(session_dir,job_id,stage,identity(stage),'pending')
            with open_source() as r: shutil.copyfileobj(r,f,1024*1024)
            f.flush(); os.fsync(f.fileno())
        if session_dir: journal.extraction(session_dir,job_id,stage,identity(stage)); committed=True
        move_no_clobber(stage,p)
    except Exception:
        if not committed: stage.unlink(missing_ok=True)
        raise

def move_no_clobber(src,dest):
    if linked(src) or linked(dest): raise ValueError('Unsafe path')
    if os.name=='nt': os.rename(long(src),long(dest))
    else: os.link(long(src),long(dest)); os.unlink(long(src))

def prepare(c,j):
    p=j['path']
    if linked(p): raise ValueError('Reparse point detected')
    ente=c.get('source_type')=='ente'
    if ente:
        from destination import validate
        _,root=validate(c)
        rel=entry_parts(j)
        if not safe_member('/'.join(rel)) or path_key(root.joinpath(*rel))!=path_key(p):
            raise ValueError('Invalid Ente destination; scan again')
        verify_ente_sidecar(j)
    if j['member']:
        if j.get('reuse_existing')=='1' and not ente: verify_existing(j,p)
        else: extract(j)
    elif ente:
        copy_ente(j)
    else:
        s=os.stat(long(p))
        if s.st_nlink>1: raise ValueError('Hard-linked file; separate copies before editing')
        if s.st_size!=int(j['size']) or s.st_mtime_ns!=int(j['scan_mtime_ns']): raise ValueError('Media changed since scan')
    original=times(p); ident=identity(p)
    v=embedded(c,p) if c['embedded'] or (c.get('_exiftool_allowed',True) and c.get('repair_media') and (shutil.which(c['exiftool']) or Path(c['exiftool']).is_file())) else ({'File:FileType':j.get('detected_type','')} if j.get('detected_type')!='TIFF' else {})
    return dict(j,original_created_ns=original[0],original_modified_ns=original[1],original_accessed_ns=original[2],original_embedded_metadata=json.dumps(v,ensure_ascii=False,separators=(',',':')),file_identity=ident,original_sha256=intelligence.hash_path(long(p)) if c.get('recovery_hashes',True) else '')
def wants_embedded(c,path):
    return c['embedded'] and (c.get('source_type')!='ente' or ext(path) in PHOTO|VIDEO|{'gif'})

def apply_one(c,j,b):
    p=locate_media(c,j,b,rename=True)
    if linked(p) or os.stat(long(p)).st_nlink!=1: raise ValueError('Unsafe linked media')
    note='Verified warning: embedded tags are not supported for this format' if c['embedded'] and not wants_embedded(c,p) else ''
    if wants_embedded(c,p):
        actual=dict(j,path=str(p)); is_jpeg=ext(p) in {'jpg','jpeg','jpe'}
        if is_jpeg:
            for marker in (Path(j['_session'])/'jpeg_recovery'/str(j['id'])).glob('*/pending.json'):
                raise ValueError('Interrupted JPEG commit; review before-copy '+str(marker.parent))
        try: verify_embedded(c,actual)
        except Exception:
            note=jpeg_safety.staged_edit(__import__(__name__),c,actual,b) if is_jpeg else edit(c,actual)
        else: note='Existing embedded metadata verified; no rewrite' 
    if identity(p)!=b['file_identity']: raise ValueError('Media identity changed during embedded write; inspect file before retry')
    digest=intelligence.hash_path(long(p)) if c.get('recovery_hashes',True) else ''
    t=int(j['target_timestamp'])*10**9; retry(lambda:set_times(p,t,t,t)); verify_times(p,(t,t,t))
    return dict(path=str(p),sha256=digest,message='; '.join(x for x in (('Renamed from '+j['path']) if str(p)!=j['path'] else '',note) if x))

def record(j,status,msg=''): return dict(id=j['id'],path=j['path'],status=status,message=msg,sha256=j.get('sha256',''))
def cleanup(d,c,jobs,app):
    if c.get('source_type')=='ente' or c['cleanup']=='keep': return
    if any(j['match_method']=='filename_fallback' for j in jobs) or any(r['kind'] not in ('non_media_json','unmatched_json') for r in read_csv(d/'issues.csv')): app.log('JSON cleanup blocked: unresolved scan issues'); return
    paths={j['json_source']:j['json_hash'] for j in jobs if j['json_source'] and not j['json_member']}
    verified=[]
    for p,h in paths.items():
        if not os.path.exists(long(p)): continue
        if linked(p): raise ValueError('Sidecar reparse point')
        with open(long(p),'rb') as f: data=f.read(4*1024*1024+1)
        if hashlib.sha256(data).hexdigest()!=h: raise ValueError('JSON changed: '+p)
        verified.append((p,h))
    if c['cleanup']=='archive' and verified:
        out=d/('metadata-'+str(time.time_ns())+'.zip'); manifest={}
        with zipfile.ZipFile(out,'x',zipfile.ZIP_DEFLATED) as z:
            for i,(p,h) in enumerate(verified):
                name=f'{i:08d}/{Path(p).name}'; z.write(long(p),name); manifest[name]=p
            z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
        with zipfile.ZipFile(out) as z:
            if z.testzip() is not None: raise ValueError('Metadata archive verification failed')
            for (name,p),(_,h) in zip(manifest.items(),verified):
                if hashlib.sha256(z.read(name)).hexdigest()!=h: raise ValueError('Archived JSON changed: '+p)
        with out.open('r+b') as f: os.fsync(f.fileno())
    for p,h in verified:
        if not app.waiting(): break
        with open(long(p),'rb') as f: data=f.read(4*1024*1024+1)
        if hashlib.sha256(data).hexdigest()!=h: raise ValueError('JSON changed before cleanup: '+p)
        os.remove(long(p))
    app.log('JSON cleanup completed')

def apply(d,c,app,again=False):
    try:
        with pool_scope(app,c['workers']):return _apply(d,c,app,again)
    finally:workers.close()

def _apply(d,c,app,again=False):
    if os.name!='nt' and not c.get('allow_posix'): raise OSError('Timestamp application requires Windows (or explicit POSIX CLI mode)')
    jobs=read_csv(d/'plan.csv'); all_jobs=jobs; selected=c.get('selected_ids'); jobs=[j for j in jobs if j['id'] in selected] if selected is not None else jobs
    for j in jobs: j['_session']=str(d)
    backup={r['id']:r for r in read_csv(d/'backup.csv')}; previous={r['id']:r['status'] for r in journal.latest(d,'results.csv')}
    if c['embedded'] and not (shutil.which(c['exiftool']) or Path(c['exiftool']).is_file()): raise FileNotFoundError('ExifTool not found; set executable path and rescan')
    app.phase('Restoring',len(jobs)); success=set(); failures=0
    reserved={os.path.normcase(os.path.abspath(j['path'])).casefold() for j in jobs}
    reserved.update(os.path.normcase(os.path.abspath(b['planned_path'])).casefold() for b in backup.values() if b.get('planned_path'))
    for k in range(0,len(jobs),max(8,c['workers']*2)):
        if not app.waiting(): break
        batch=jobs[k:k+max(8,c['workers']*2)]; ready=[]; rows=[]; new=[]
        for j in batch:
            if not again and previous.get(j['id'])=='ok':
                try:
                    t=int(j['target_timestamp'])*10**9
                    p=locate_media(c,j,backup[j['id']]);
                    if any((Path(d)/'jpeg_recovery'/str(j['id'])).glob('*/pending.json')): raise ValueError('Interrupted JPEG commit; review before-copy')
                    if wants_embedded(c,p): verify_embedded(c,dict(j,path=str(p))); set_times(p,t,t,t)
                    verify_times(p,(t,t,t)); success.add(j['id']); app.tick('skipped')
                except Exception:
                    if j['id'] in backup: ready.append(j)
                    else: previous.pop(j['id'],None)
            elif j['id'] in backup: ready.append(j)
        pending=[j for j in batch if j['id'] not in backup and j['id'] not in success]
        for j,b,err in parallel(pending,lambda j:prepare(c,j),app,c['workers']):
            if err: rows.append(record(j,'failed',err)); failures+=1; app.tick('failed'); app.log(err)
            else:
                try:
                    if j.get('proposed_path'):
                        actual=corrected_path(c,j,b); planned=Path(j['proposed_path'])
                        if ext(actual)!=ext(planned): raise ValueError('Actual format differs from preview; rescan or review')
                        if planned!=Path(j['path']) and os.path.lexists(long(planned)): raise FileExistsError('Preview destination now occupied')
                        b['planned_path']=str(planned)
                    elif c.get('rename_mismatch') or c.get('repair_media'): b['planned_path']=str(reserve_name(c,j,b,reserved))
                    new.append(b); backup[j['id']]=b; ready.append(j)
                except Exception as e:
                    rows.append(record(j,'failed',str(e))); failures+=1; app.tick('failed'); app.log(str(e))
        if new: append(d/'backup.csv',BACKUP,new) # durable before writes
        for j,result,err in parallel(ready,lambda j:apply_one(c,j,backup[j['id']]),app,c['workers']):
            if err:
                failed_job=j
                try: failed_job=dict(j,path=str(locate_media(c,j,backup[j['id']])))
                except Exception: pass
                rows.append(record(failed_job,'failed',err)); failures+=1; app.log(err)
            else:
                rows.append(record(dict(j,path=result['path'],sha256=result['sha256']),'ok',result['message'])); success.add(j['id'])
                if result['message']: app.log(result['message'])
            app.tick('failed' if err else 'ok')
        if rows:
            append(d/'results.csv',RESULT,rows)
            with (d/'errors.log').open('a',encoding='utf8') as f:
                for r in rows:
                    if r['status']=='failed': f.write(json.dumps(r,ensure_ascii=False)+'\n')
    if not app.stop.is_set() and len(success)==len(jobs) and not failures and len(jobs)==len(all_jobs): cleanup(d,c,jobs,app)
    return dict(planned=len(jobs),verified=len(success),failed=failures,warnings=sum(r['id'] in success and 'Verified warning:' in r.get('message','') for r in journal.latest(d,'results.csv')),issues=len([r for r in read_csv(d/'issues.csv') if r['kind']!='non_media_json']))

def retry_failed(d,c,app):
    jobs=read_csv(d/'plan.csv'); ids={j['id'] for j in jobs}
    before={r['id']:r for r in journal.latest(d,'results.csv')}
    failed={i for i,r in before.items() if i in ids and r['status']=='failed'}
    if not failed: raise ValueError('No failed restoration files in this session')
    result=apply(d,dict(c,selected_ids=failed,cleanup='keep'),app)
    latest={r['id']:r for r in journal.latest(d,'results.csv') if r['id'] in ids}
    return dict(result,planned=len(jobs),verified=sum(r['status']=='ok' for r in latest.values()),failed=sum(r['status']=='failed' for r in latest.values()),pending=sum(latest.get(i,{}).get('status') not in ('ok','failed') for i in ids),retried=len(failed),retry_verified=result['verified'],warnings=sum(r['status']=='ok' and 'Verified warning:' in r.get('message','') for r in latest.values()))

def rewrite_backup(d,rows):
    p=d/'backup.csv'; tmp=d/'backup.rename.tmp'
    with p.open(encoding='utf8',newline='') as f: old=next(csv.reader(f))
    fields=list(dict.fromkeys(old+BACKUP))
    with tmp.open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp,p); journal.add(d,'backup.csv',rows)

def fix_names(d,c,app):
    """Upgrade previously verified media from saved JSON timestamps, even if sidecars are gone.
    Never edit embedded media, never guess the identity of a moved/replaced file.
    Journal new destination in backup.csv before any rename, so restart is safe.
    """
    if c.get('source_type')=='ente': raise ValueError('Ente exports keep their original filenames and Live Photo pairs')
    jobs={r['id']:r for r in read_csv(d/'plan.csv')}
    backups=read_csv(d/'backup.csv'); latest={r['id']:r for r in read_csv(d/'results.csv')}
    settings=dict(c,rename_mismatch=True) if c.get('strict_filename') else dict(c,rename_mismatch=True,rename_undated=True,rename_time=True)
    candidates=[b for b in backups if b['id'] in jobs and latest.get(b['id'],{}).get('status')=='ok']
    app.phase('Correcting saved filenames',len(candidates))
    reserved={os.path.normcase(os.path.abspath(p)).casefold() for b in backups for p in (b.get('path'),b.get('planned_path'),b.get('rename_from')) if p}
    ready=[]; report=[]; results=[]; skipped=0; failures=0
    for b in candidates:
        if not app.waiting(): break
        j=jobs[b['id']]
        try:
            if j.get('json_photo_taken_time') in ('',None):
                skipped+=1; app.tick('skipped'); continue
            p=locate_media(c,j,b)
            # If an earlier rename was journaled but not completed, retain its destination.
            if b.get('rename_from') and b.get('planned_path') and p!=Path(b['planned_path']):
                ready.append((j,b)); continue
            if not name_mismatch(settings,dict(j,path=str(p))):
                # Repair the displayed results path after a crash between move and result logging.
                if latest[b['id']].get('path')!=str(p): results.append(record(dict(j,path=str(p),sha256=latest[b['id']].get('sha256','')),'ok','Filename correction recovered'))
                skipped+=1; app.tick('skipped'); continue
            dest=reserve_name(settings,dict(j,path=str(p)),{},reserved)
            if dest==p: skipped+=1; app.tick('skipped'); continue
            b['rename_from']=str(p); b['planned_path']=str(dest); ready.append((j,b))
        except Exception as e:
            failures+=1; report.append(record(j,'failed',str(e))); app.tick('failed'); app.log(str(e))
    if ready: rewrite_backup(d,backups)
    renamed=0
    for j,b in ready:
        if not app.waiting(): break
        try:
            p=locate_media(c,j,b,rename=True)
            r=record(dict(j,path=str(p),sha256=latest[b['id']].get('sha256','')),'ok','Filename corrected from '+b['rename_from'])
            results.append(r); report.append(r); renamed+=1; app.tick('ok'); app.log(r['message'])
        except Exception as e:
            failures+=1; report.append(record(j,'failed',str(e))); app.tick('failed'); app.log(str(e))
    if results: append(d/'results.csv',RESULT,results)
    append(d/'rename.csv',RESULT,report)
    return dict(planned=len(candidates),renamed=renamed,skipped=skipped,failed=failures)


def undo(d,c,app):
    rows=read_csv(d/'backup.csv'); app.phase('Undo filesystem dates',len(rows))
    def one(b):
        p=locate_media(c,b,b); t=tuple(int(b[k]) for k in ('original_created_ns','original_modified_ns','original_accessed_ns'))
        if linked(p) or identity(p)!=b['file_identity']: raise ValueError('File identity changed')
        retry(lambda:set_times(p,*t)); verify_times(p,t)
    results=[]
    for b,_,err in parallel(rows,one,app,c['workers']):
        results.append(record(b,'failed' if err else 'ok',err or '')); app.tick('failed' if err else 'ok')
    append(d/'undo.csv',RESULT,results); append(d/'results.csv',RESULT,[dict(r,status='undone') for r in results if r['status']=='ok']); return dict(undone=sum(x['status']=='ok' for x in results))

def duplicates(d,c,app):
    issues=[]; app.phase('Indexing',0); entries=collect(c,app,issues); groups=defaultdict(list)
    for e in entries:
        if ext(e['name']) in MEDIA: groups[e['size']].append(e)
    candidates=[e for g in groups.values() if len(g)>1 for e in g]; app.phase('Partial hashes',len(candidates)); hashes=defaultdict(list)
    for e,h,err in parallel(candidates,intelligence.partial,app,c['workers']):
        if err: issues.append(issue(label(e),'hash_error',err))
        else: hashes[e['size'],h].append(e)
        app.tick('failed' if err else 'ok')
    candidates=[e for g in hashes.values() if len(g)>1 for e in g]; app.phase('Full SHA-256',len(candidates)); hashes=defaultdict(list)
    for e,h,err in parallel(candidates,intelligence.full,app,c['workers']):
        if err: issues.append(issue(label(e),'hash_error',err))
        else: hashes[e['size'],h].append(e)
        app.tick('failed' if err else 'ok')
    if app.stop.is_set():raise InterruptedError('Duplicate scan stopped')
    exact=[(h,sorted(g,key=label)) for (_,h),g in hashes.items() if len(g)>1]
    import duplicate_tools as D
    media=[e for g in groups.values() for e in g]
    matches,pairs,stats,truncated=D.scan(d,c,app,media,exact,issues)
    matches.sort(key=lambda x:min(label(e) for e in x[1]))
    rows=[dict(group=i,path=label(e),size=e['size'],hash=h,method='Identical pixels' if h.startswith('pixel:') else 'Exact SHA-256') for i,(h,g) in enumerate(matches,1) for e in sorted(g,key=label)]
    append(d/'duplicates.csv',['group','path','size','hash','method'],rows)
    if c.get('duplicate_mode') in ('similar','all'):append(d/'similar.csv',['path','similar_to','distance','similarity'],pairs)
    append(d/'issues.csv',ISSUE,issues)
    # Only byte-identical groups count toward safe potential savings; pixel matches can have distinct metadata/trailers.
    return dict(duplicate_mode=c.get('duplicate_mode','exact'),duplicate_files=len(rows),duplicate_groups=len(matches),extra_copies=len(rows)-len(matches),media=len(media),bytes=sum(e['size'] for e in media),reclaimable_bytes=sum(g[0]['size']*(len(g)-1) for h,g in exact),exact_groups=len(exact),issues=len(issues)+int(truncated),failed=sum(r['kind']=='hash_error' for r in issues),**stats)
