"""Local ExifTool configuration. Executable validation and local detection; installer is separate."""
import json, os, re, shutil, subprocess, threading
from pathlib import Path

_lock=threading.RLock()
_names={'exiftool','exiftool.exe','exiftool(-k).exe'}

def resolve(value):
    if not isinstance(value,str) or not value.strip() or '\x00' in value:
        raise ValueError('Choose the ExifTool executable.')
    p=Path(value.strip().strip('"'))
    if p.name.casefold() not in _names:
        raise ValueError('Choose exiftool.exe or exiftool(-k).exe.')
    if not p.is_absolute():
        if p.name!=str(p): raise ValueError('Use an absolute executable path.')
        found=shutil.which(str(p))
        if not found: raise ValueError('ExifTool was not found on PATH.')
        p=Path(found)
    if p.name.casefold()=='exiftool(-k).exe':
        # This Windows distribution pauses at exit, which breaks persistent workers.
        raise ValueError('Rename exiftool(-k).exe to exiftool.exe first; keep its companion files in the same folder.')
    if not p.is_file(): raise ValueError('The selected executable no longer exists.')
    return p.resolve(strict=True)

def validate(value):
    p=resolve(value)
    opts={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
    try:
        r=subprocess.run([str(p),'-ver'],stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=6,**opts)
    except (OSError,subprocess.TimeoutExpired) as e: raise ValueError('ExifTool could not start: '+str(e)) from e
    version=r.stdout.strip()
    if r.returncode or not re.fullmatch(r'\d+(?:\.\d+)+',version):
        raise ValueError('ExifTool version check failed. '+(r.stderr.strip()[:500] or 'Check the installation and companion files.'))
    return dict(available=True,path=str(p),version=version)

def saved(data):
    try: return json.loads((data/'settings.json').read_text(encoding='utf8')).get('exiftool','')
    except (OSError,ValueError,AttributeError): return ''

# Permission is intentionally process-local. Saved paths are not saved permission.
_approved={}

def fingerprint(p):
    st=p.stat()
    return (str(p),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)

def grant(value):
    with _lock:
        p=resolve(value); before=fingerprint(p)
        result=validate(str(p))
        if fingerprint(p)!=before: raise ValueError('Executable changed during validation; approve it again.')
        _approved[str(p)]=(before,result['version'])
        return dict(result,found=True,permission=True)

def revoke():
    with _lock: _approved.clear()

def require(value):
    with _lock:
        p=resolve(value); record=_approved.get(str(p))
        if not record or record[0]!=fingerprint(p):
            _approved.pop(str(p),None)
            raise ValueError('ExifTool permission required. Open Configure ExifTool and choose Allow & verify.')
        return str(p)

def status(value):
    try:
        with _lock:
            p=resolve(value)
            try: require(str(p)); version=_approved[str(p)][1]
            except ValueError: version=''
            return dict(found=True,available=bool(version),permission=bool(version),path=str(p),version=version,message='' if version else 'ExifTool found. Permission is required before it can run.')
    except (OSError,ValueError) as e:
        return dict(found=False,available=False,permission=False,path=value or '',version='',message=str(e))

def detect(root,data):
    old=saved(data); candidates=[old,str(root/'tools'/'exiftool'/'exiftool.exe'),str(root/'exiftool.exe'),str(root/'exiftool'),shutil.which('exiftool.exe'),shutil.which('exiftool')]
    seen=set()
    for candidate in candidates:
        if not candidate or candidate in seen: continue
        seen.add(candidate)
        r=status(candidate)
        if r['found']:
            r['origin']='portable' if Path(r['path'])==root/'tools'/'exiftool'/'exiftool.exe' else 'configured' if candidate==old else 'local'
            return r
    return dict(available=False,found=False,permission=False,path=old,version='',message='ExifTool not found. Choose its executable or continue with filesystem dates only.')

def remember(data,value):
    with _lock:
        p=data/'settings.json'
        try: obj=json.loads(p.read_text(encoding='utf8'))
        except (OSError,ValueError): obj={}
        if not isinstance(obj,dict):obj={}
        obj['exiftool']=value
        tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(obj,indent=2),encoding='utf8');os.replace(tmp,p)
