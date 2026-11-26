"""Read-only metadata-independent duplicate detection. No media writes."""
import hashlib, json, os, sqlite3, warnings
from pathlib import Path
from collections import defaultdict
import intelligence as I

MODES=('exact','content','similar','all')
MAX_PIXELS=40_000_000
VISUAL_BITS=256
HASH_VERSION="rgba-icc-v2-hv-color256"
MAX_PAIRS=10_000
MAX_COMPARISONS=2_000_000

def image_hashes(e):
    from PIL import Image, ImageOps
    with I.open_entry(e) as f, warnings.catch_warnings():
        warnings.simplefilter('ignore',UserWarning)
        with Image.open(f) as im:
            if im.width*im.height>MAX_PIXELS: raise ValueError('Image exceeds 40 megapixel safety limit')
            if getattr(im,'n_frames',1)!=1: raise ValueError('Multi-frame image: exact file hashing only')
            im=ImageOps.exif_transpose(im)
            rgba=im.convert('RGBA'); im.close()
            try:
                h=hashlib.sha256(f'{rgba.width}x{rgba.height}:RGBA:'.encode())
                # Include ICC profile; identical raw pixels with different colour profiles are not identical content.
                h.update(hashlib.sha256(rgba.info.get('icc_profile') or b'').digest())
                for y in range(0,rgba.height,128):
                    with rgba.crop((0,y,rgba.width,min(y+128,rgba.height))) as strip: h.update(strip.tobytes())
                return h.hexdigest(),visual_fingerprint(rgba)
            finally: rgba.close()

def visual_fingerprint(im):
    """112 horizontal + 112 vertical luminance bits + 32 coarse colour bits."""
    from PIL import Image
    def values(image): return list(image.get_flattened_data() if hasattr(image,'get_flattened_data') else image.getdata())
    bits=[]
    with im.convert('L') as gray:
        with gray.resize((15,8),Image.Resampling.LANCZOS) as small:
            p=values(small);bits.extend(p[y*15+x]>p[y*15+x+1] for y in range(8) for x in range(14))
        with gray.resize((8,15),Image.Resampling.LANCZOS) as small:
            p=values(small);bits.extend(p[y*8+x]>p[(y+1)*8+x] for y in range(14) for x in range(8))
    with im.resize((2,2),Image.Resampling.BOX) as tiny, tiny.convert('RGB') as small:
        for r,g,b in values(small):
            lum=(r+g+b)/3
            bits.extend((r>g+12,g>b+12,b>r+12,r>b+12,g>r+12,b>g+12,lum>85,lum>170))
    return f'{sum(int(b)<<i for i,b in enumerate(bits)):064x}'

def cache_key(e):
    s=os.stat(e['source']); return json.dumps([HASH_VERSION,e['source'],e['member'],e['zip_index'],e['size'],s.st_size,s.st_mtime_ns,s.st_ctime_ns],ensure_ascii=False)

def scan(d,c,app,media,exact_groups,issues):
    import engine as E
    mode=c.get('duplicate_mode','exact'); threshold=c.get('similarity',95)
    # Keep exact groups even if image decoding is unavailable. Similarity is a separate candidate report.
    groups=list(exact_groups)
    if mode=='exact': return groups,[],{},False
    images=[e for e in media if E.ext(e['name']) not in E.VIDEO_NAMES]
    decoded={}; misses=[]; keys={}; hits=0
    # Cache stores small hashes, not thumbnails or image bytes; cap size and fall back to uncached work.
    db=None
    try:
        db=sqlite3.connect(d.parent/'duplicate_hash_cache.sqlite',timeout=3)
        db.execute('CREATE TABLE IF NOT EXISTS hashes (k TEXT PRIMARY KEY,p TEXT,d TEXT)')
        if db.execute('SELECT count(*) FROM hashes').fetchone()[0]>100000: db.execute('DELETE FROM hashes');db.commit()
    except sqlite3.Error:
        if db: db.close()
        db=None
    try:
        app.phase('Checking image hash cache',len(images))
        for e in images:
            if not app.waiting():raise InterruptedError('Duplicate scan stopped')
            path=E.label(e)
            try:
                k=cache_key(e);keys[path]=k
                cached=db.execute('SELECT p,d FROM hashes WHERE k=?',(k,)).fetchone() if db else None
                if cached and all(cached) and len(cached[1])==64:decoded[path]=(e,*cached);hits+=1
                else:misses.append(e)
            except (OSError,sqlite3.Error):misses.append(e)
            app.tick('ok')
        app.phase('Decoding image content',len(misses))
        for e,v,err in E.parallel(misses,image_hashes,app,min(2,c['workers'])):
            path=E.label(e)
            if err:issues.append(E.issue(path,'image_hash_unavailable',err))
            else:
                try:
                    if path in keys and cache_key(e)!=keys[path]:raise ValueError('File changed during scan')
                    decoded[path]=(e,*v)
                    if db and path in keys:
                        try:db.execute('INSERT OR REPLACE INTO hashes VALUES(?,?,?)',(keys[path],*v))
                        except sqlite3.Error:pass
                except (OSError,ValueError) as exc:issues.append(E.issue(path,'image_hash_unavailable',exc))
            app.tick('failed' if err else 'ok')
        if app.stop.is_set():raise InterruptedError('Duplicate scan stopped')
        if db:db.commit()
    finally:
        if db:db.close()
    pixel=defaultdict(list)
    for path,(e,p,h) in decoded.items():pixel[p].append(e)
    pg=[(h,g) for h,g in pixel.items() if len(g)>1]
    # Merge overlapping equivalence groups; never double count a path.
    if mode in ('content','all'):
        parent={}; bypath={}; exact_sets={frozenset(E.label(e) for e in g):h for h,g in exact_groups}
        def find(x):
            parent.setdefault(x,x)
            while parent[x]!=x:
                parent[x]=parent[parent[x]];x=parent[x]
            return x
        for h,g in exact_groups+pg:
            for e in g:bypath[E.label(e)]=e
            first=find(E.label(g[0]))
            for e in g[1:]:parent[find(E.label(e))]=first
        merged=defaultdict(list)
        for path,e in bypath.items():merged[find(path)].append(e)
        groups=[]
        for g in merged.values():
            paths=frozenset(E.label(e) for e in g)
            h=exact_sets.get(paths)
            if h is None:h='pixel:'+next(decoded[p][1] for p in sorted(paths) if p in decoded)
            groups.append((h,g))
    # For similar-only mode, exact matches remain in the exact report; visually similar candidates are distinct.
    pairs=[]; truncated=False; checked=0
    if mode in ('similar','all'):
        limit=(100-threshold)*VISUAL_BITS//100; bands=limit+1; buckets=defaultdict(list); seen=[]
        app.phase('Comparing visual fingerprints',len(decoded))
        for path,(e,p,dh) in sorted(decoded.items()):
            if not app.waiting():raise InterruptedError('Duplicate scan stopped')
            x=int(dh,16); keys2=[]
            for n in range(bands):
                lo=n*VISUAL_BITS//bands; hi=(n+1)*VISUAL_BITS//bands; keys2.append((n,(x>>lo)&((1<<(hi-lo))-1)))
            candidates=set(i for k in keys2 for i in buckets[k])
            for i in sorted(candidates):
                checked+=1
                if checked>MAX_COMPARISONS or len(pairs)>=MAX_PAIRS:truncated=True;break
                other,op,ox=seen[i]; dist=(x^ox).bit_count()
                if p!=op and dist<=limit:pairs.append(dict(path=path,similar_to=other,distance=dist,similarity=round(100*(VISUAL_BITS-dist)/VISUAL_BITS,2)))
            if truncated:break
            for k in keys2:buckets[k].append(len(seen))
            seen.append((path,p,x));app.tick('ok')
    stats=dict(pixel_groups=len(pg),pixel_scanned=len(decoded),pixel_unavailable=len(images)-len(decoded),hash_cache_hits=hits,similar_pairs=len(pairs),similar_truncated=truncated,similarity_threshold=threshold,visual_hash_bits=VISUAL_BITS,visual_hash_version=HASH_VERSION)
    return groups,pairs,stats,truncated
