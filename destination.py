"""Read-only ZIP destination preflight. Never overwrite existing files."""
import os, shutil, stat, zipfile
from pathlib import Path, PurePosixPath
import engine


def validate(c):
    archives=[Path(p) for p in c['sources'] if Path(p).suffix.lower()=='.zip' and Path(p).is_file()]
    if not archives: return [],None
    if not c.get('output'): raise ValueError('Choose a ZIP destination folder first')
    root=Path(c['output'])
    if engine.linked(root) or (root.exists() and not root.is_dir()): raise ValueError('Destination must be a regular folder, not a link or file')
    key=engine.path_key(root)
    for s in c['sources']:
        p=Path(s)
        if not p.is_dir(): continue
        src=engine.path_key(p)
        try: overlap=os.path.commonpath([src,key]) in (src,key)
        except ValueError: overlap=False
        if overlap: raise ValueError('ZIP destination overlaps a selected source folder. Choose a separate output folder.')
    return archives,root


def check(c):
    archives,root=validate(c)
    if not archives: return dict(required=False)
    existing=0; unrelated=0; conflicts=0; unsafe=0; needed=0; media=0; seen=set(); samples=[]
    if root.exists():
        for parent,dirs,files in os.walk(engine.long(root),followlinks=False):
            dirs[:]=[d for d in dirs if not engine.linked(Path(parent)/d)]
            existing+=len(files)
    for a in archives:
        if engine.linked(a): raise ValueError('Linked archive is not supported')
        with zipfile.ZipFile(engine.long(a)) as z:
            for info in z.infolist():
                if info.is_dir() or not engine.safe_member(info.filename) or stat.S_ISLNK(info.external_attr>>16) or engine.ext(info.filename) not in engine.MEDIA: continue
                p=root.joinpath(*PurePosixPath(info.filename).parts); key=engine.path_key(p).casefold()
                if key in seen: continue
                seen.add(key); media+=1
                if engine.linked(p) or os.path.lexists(engine.long(p)) or any(a.exists() and not a.is_dir() for a in p.parents):
                    conflicts+=1
                    if engine.linked(p) or not p.is_file(): unsafe+=1
                    if len(samples)<5: samples.append(info.filename)
                else: needed+=info.file_size
    ancestor=root
    while not ancestor.exists() and ancestor!=ancestor.parent: ancestor=ancestor.parent
    free=shutil.disk_usage(ancestor).free
    n=1
    while True:
        candidate=root/('Takeout-restored' if n==1 else f'Takeout-restored-{n}')
        if not os.path.lexists(engine.long(candidate)) and not engine.linked(candidate): break
        n+=1
    return dict(required=True,output=str(root),existing_files=existing,conflicts=conflicts,unsafe=unsafe,media=media,needed_bytes=needed,free_bytes=free,insufficient=needed>free,samples=samples,suggested_output=str(candidate))
