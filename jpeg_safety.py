"""Conservative staged JPEG editing. No user-specific paths or file hashes."""
import hashlib, os, shutil, tempfile, json, warnings
from pathlib import Path

VIVO_FOOTER=bytes.fromhex('0000001b0000000200000000ffffffff1b2a39485766758493a2b1')

def payload(p):
    """Digest non-APP header segments, scan data and all appended bytes."""
    with open(p,'rb') as f:
        if f.read(2)!=b'\xff\xd8': raise ValueError('Not a JPEG')
        h=hashlib.sha256(b'\xff\xd8')
        while True:
            if f.read(1)!=b'\xff': raise ValueError('Malformed JPEG header')
            m=f.read(1)
            while m==b'\xff': m=f.read(1)
            if not m: raise ValueError('No JPEG scan')
            if m==b'\xda':
                h.update(b'\xff\xda')
                for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
                return h.hexdigest()
            if m in (b'\x00',b'\xd8',b'\xd9') or 0xd0<=m[0]<=0xd7: raise ValueError('Unexpected JPEG marker')
            if m==b'\x01': h.update(b'\xff'+m); continue
            raw=f.read(2); n=int.from_bytes(raw,'big'); data=f.read(n-2) if n>=2 else b''
            if len(raw)!=2 or n<2 or len(data)!=n-2: raise ValueError('Truncated JPEG segment')
            # Preserve ICC and non-EXIF/non-XMP APP segments except IPTC (written by engine).
            editable=(m==b'\xe1' and data.startswith((b'Exif\0\0',b'http://ns.adobe.com/xap/1.0/\0',b'http://ns.adobe.com/xmp/extension/\0'))) or m in (b'\xed',b'\xfe')
            if not editable: h.update(b'\xff'+m+raw+data)

def invariant(p,require_vivo=False):
    from PIL import Image
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore',message='Tag data larger than file.*',category=UserWarning,module=r'PIL\.TiffImagePlugin')
        warnings.filterwarnings('ignore',message='Image appears to be a malformed MPO file.*',category=UserWarning,module=r'PIL\.JpegImagePlugin')
        with Image.open(p) as im:
            ex=im.getexif(); sub=ex.get_ifd(34665)
            if require_vivo and (str(ex.get(271,'')).strip().lower()!='vivo' or max(im.size)<2*min(im.size)):
                raise ValueError('Unknown Vivo image structure; automatic trailer repair refused')
            primary=tuple(ex.get(k) for k in (256,257,271,272,274)); camera=tuple(sub.get(k) for k in (37384,37385,37510,41988))
            im.load()
            return im.size,im.mode,primary,camera,im.info.get('icc_profile'),hashlib.sha256(im.tobytes()).hexdigest()

def known_vivo(p):
    with open(p,'rb') as f:
        if f.seek(0,2)<len(VIVO_FOOTER)+2: return False
        f.seek(-len(VIVO_FOOTER)-2,2); return f.read()==b'\xff\xd9'+VIVO_FOOTER

def strip_footer(p):
    if not known_vivo(p): raise ValueError('Unknown Vivo trailer; left untouched')
    with open(p,'r+b') as f: f.seek(-len(VIVO_FOOTER),2); f.truncate()

def copy_bytes(src,dst,mode):
    with open(src,'rb') as a,open(dst,mode) as b:
        shutil.copyfileobj(a,b,1024*1024); b.truncate(); b.flush(); os.fsync(b.fileno())

def staged_edit(E,c,j,b):
    p=Path(j['path']); original=E.long(p); identity=b['file_identity']
    def same():
        if E.linked(p) or E.identity(p)!=identity or os.stat(original).st_nlink!=1: raise ValueError('File identity or link state changed')
    same(); initial=E.times(p)
    root=Path(j['_session'])/'jpeg_recovery'/str(j['id']); root.mkdir(parents=True,exist_ok=True)
    # A crash during in-place commit leaves a durable backup and a blocking marker.
    for marker in root.glob('*/pending.json'):
        raise ValueError('Interrupted JPEG commit; preserve original before-copy and review '+str(marker.parent))
    folder=Path(tempfile.mkdtemp(prefix='attempt-',dir=root)); before=folder/'before.jpg'; stage=folder/'stage.jpg'; pending=folder/'pending.json'
    committed=False; success=False
    try:
        digest=E.intelligence.hash_path(original); copy_bytes(original,before,'xb'); same()
        if E.intelligence.hash_path(before)!=digest or E.intelligence.hash_path(original)!=digest: raise ValueError('Media changed during backup')
        old_payload=payload(before); copy_bytes(before,stage,'xb')
        sj=dict(j,path=str(stage)); note=''
        try: note=E.edit(c,sj)
        except RuntimeError as exc:
            if 'Error rewriting Vivo trailer' not in str(exc) or not c.get('repair_media') or not known_vivo(before): raise
            # Never generalize an unrecognized proprietary trailer.
            old_pixels=invariant(before,True); copy_bytes(before,stage,'wb'); strip_footer(stage)
            note=E.edit(dict(c,repair_media=False),sj)
            with stage.open('rb') as f: f.seek(-2,2); ending=f.read()
            if ending!=b'\xff\xd9': raise ValueError('Unexpected staged JPEG ending')
            with stage.open('ab') as f: f.write(VIVO_FOOTER); f.flush(); os.fsync(f.fileno())
            if invariant(stage,True)!=old_pixels: raise ValueError('Panorama pixel, ICC or camera metadata changed')
            note='Vivo panorama trailer preserved'+('; '+note if note else '')
        if payload(stage)!=old_payload: raise ValueError('JPEG scan, protected headers or appended data changed; original preserved')
        E.verify_embedded(c,sj)
        edited=E.intelligence.hash_path(stage); same()
        if E.intelligence.hash_path(original)!=digest: raise ValueError('Media changed during staging')
        # Keep both original bytes and rollback information before touching the target.
        with pending.open('x',encoding='utf8') as f:
            json.dump(dict(path=str(p),identity=identity,sha256=digest,staged_sha256=edited,times_ns=initial),f); f.flush(); os.fsync(f.fileno())
        committed=True; copy_bytes(stage,original,'r+b'); same()
        if E.intelligence.hash_path(original)!=edited: raise ValueError('Committed file hash mismatch')
        E.verify_embedded(c,j)
        t=int(j['target_timestamp'])*10**9; E.retry(lambda:E.set_times(p,t,t,t)); E.verify_times(p,(t,t,t))
        pending.unlink(); success=True
        return note
    except BaseException:
        if committed:
            try:
                same(); copy_bytes(before,original,'r+b')
                if E.intelligence.hash_path(original)!=digest: raise ValueError('Rollback hash mismatch')
                E.retry(lambda:E.set_times(p,*initial)); E.verify_times(p,initial); pending.unlink()
            except BaseException as rollback: raise RuntimeError('Rollback not verified. Preserve '+str(folder)+': '+str(rollback)) from rollback
        raise
    finally:
        if not pending.exists():
            stage.unlink(missing_ok=True)
            # Keep before copies for committed edits; failed trials did not change image bytes.
            if not success: before.unlink(missing_ok=True)
            if success:
                E.save_json(folder/'verified.json',dict(path=str(p),identity=identity,sha256=digest,times_ns=initial))
            else:
                try: folder.rmdir()
                except OSError: pass
