"""Read-only media inspection, streaming hashes, and benchmark helpers."""
import os,hashlib,zipfile,io,time,statistics,struct
from pathlib import Path
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

def head_type(h):
    if h.startswith(b'\xff\xd8\xff'): return 'JPEG'
    if h.startswith(b'\x89PNG\r\n\x1a\n'): return 'PNG'
    if h.startswith((b'GIF87a',b'GIF89a')): return 'GIF'
    if h[:4]==b'RIFF' and h[8:12]==b'WEBP': return 'WEBP'
    if h[:4]==b'RIFF' and h[8:12]==b'AVI ': return 'AVI'
    if h[:2]==b'BM': return 'BMP'
    if h[:4] in (b'II*\x00',b'MM\x00*'): return 'TIFF' # may actually be RAW; do not rename based on this alone
    if h[:4]==b'\x1aE\xdf\xa3': return '' # MKV/WebM ambiguous
    if h[4:8]==b'ftyp':
        brand=h[8:12]
        if brand in (b'avif',b'avis'): return 'AVIF'
        if brand in (b'heic',b'heix',b'hevc',b'hevx'): return 'HEIC'
        if brand in (b'mif1',b'msf1'): return 'HEIF'
        if brand==b'qt  ': return 'MOV'
        if brand.startswith(b'3g'): return '3GP'
        if brand in (b'isom',b'iso2',b'mp41',b'mp42',b'avc1',b'dash',b'M4V '): return 'MP4'
    return ''

def open_entry(e):
    # The caller closes both stream and archive via the context manager.
    from contextlib import contextmanager
    from engine import long
    @contextmanager
    def cm():
        if e.get('member'):
            with zipfile.ZipFile(long(e['source'])) as z:
                with z.open(z.infolist()[int(e['zip_index'])]) as f: yield f
        else:
            with open(long(e['source']),'rb') as f: yield f
    return cm()

def hash_stream(f):
    h=hashlib.sha256()
    for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()
def hash_path(p):
    with open(p,'rb') as f:return hash_stream(f)
def partial(e):
    with open_entry(e) as f:
        h=hashlib.sha256(f.read(65536))
        return h.hexdigest()
def full(e):
    with open_entry(e) as f:return hash_stream(f)
def inspect(e,deep=False):
    size=int(e['size']); flags=[]; typ=''; ph=''; pair=''
    if not size: flags.append('zero_byte')
    with open_entry(e) as f:
        head=f.read(65536);typ=head_type(head)
        if not typ: flags.append('unrecognized_header')
        extensions={'JPEG':{'jpg','jpeg','jpe'},'PNG':{'png'},'GIF':{'gif'},'WEBP':{'webp'},'BMP':{'bmp'},'AVI':{'avi'},'AVIF':{'avif'},'HEIC':{'heic','heif'},'HEIF':{'heic','heif'},'MOV':{'mov','qt'},'MP4':{'mp4','m4v','mov'},'3GP':{'3gp','3g2'}}
        suffix=Path(e['name']).suffix.lower().lstrip('.')
        if typ in extensions and suffix not in extensions[typ]: flags.append('extension_mismatch:'+typ)
        if typ=='JPEG' and (b'MotionPhoto' in head or b'MicroVideo' in head): flags.append('motion_photo_candidate')
        if typ=='JPEG':
            f.seek(max(0,size-2));end=f.read(2)
            if end!=b'\xff\xd9' and 'motion_photo_candidate' not in flags: flags.append('jpeg_trailer_missing_or_appended')
        if deep and typ in ('MP4','MOV','3GP') and not e.get('member'):
            # Validate top-level ISO BMFF box boundaries; not a codec/decode test.
            pos=0;count=0
            while pos<size and count<100000:
                f.seek(pos); h=f.read(8)
                if len(h)<8:flags.append('truncated_video_box_header');break
                n=int.from_bytes(h[:4],'big');minimum=8
                if n==1:
                    raw=f.read(8);minimum=16
                    if len(raw)<8:flags.append('truncated_extended_box');break
                    n=int.from_bytes(raw,'big')
                elif n==0:n=size-pos
                if n<minimum or pos+n>size:flags.append('invalid_video_box_length');break
                pos+=n;count+=1
            if count>=100000:flags.append('box_check_limit')
        if deep and typ in ('JPEG','PNG','GIF','WEBP','BMP','TIFF'):
            try:
                from PIL import Image,ImageOps
                f.seek(0)
                with Image.open(f) as im: im.verify()
                f.seek(0)
                with Image.open(f) as im:
                    im=ImageOps.exif_transpose(im).convert('L').resize((9,8));px=list(im.getdata());ph=f'{sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8)):016x}'
            except ImportError: flags.append('pillow_unavailable')
            except Exception as ex: flags.append('image_decode_error:'+str(ex))
    return dict(detected_type=typ,health='; '.join(flags) or 'header_ok',visual_hash=ph)

def benchmark(entries,maximum=16,progress=None):
    # Read-only sample; cache can bias measurements. Never writes user media.
    sample=[e for e in entries if int(e['size'])>0][:64]
    if not sample:return []
    candidates=sorted(set(min(maximum,n) for n in (1,2,4,8,16,32)))
    rows=[]
    for n in candidates:
        if progress is not None and not progress.waiting(): raise InterruptedError('Benchmark stopped')
        measurements=[]
        for _ in range(2):
            t=time.perf_counter()
            with ThreadPoolExecutor(n) as pool:list(pool.map(partial,sample))
            measurements.append(time.perf_counter()-t)
            if progress is not None and not progress.waiting(): raise InterruptedError('Benchmark stopped')
        sec=max(.000001,statistics.median(measurements));rows.append(dict(workers=n,files=len(sample),seconds=round(sec,6),files_per_second=round(len(sample)/sec,2)))
        if progress is not None: progress.tick('ok')
    return rows
