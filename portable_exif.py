"""Opt-in installer for official Windows x64 ExifTool, pinned to published SHA-256."""
import hashlib, os, shutil, stat, tempfile, urllib.request, zipfile, platform
from pathlib import Path, PurePosixPath
import exif_setup
VERSION='13.64'
ARCHIVE=f'exiftool-{VERSION}_64.zip'
SHA256='72c29c44d1e860eebcaefa71692d979af9858fe9a6d7d791a5e7f1dac77804af'
URL='https://downloads.sourceforge.net/project/exiftool/'+ARCHIVE
MAX_DOWNLOAD=25*1024*1024
MAX_UNPACK=150*1024*1024

def supported():return os.name=='nt' and platform.machine().lower() in ('amd64','x86_64')

def install(root,archive=None):
    if not supported():raise ValueError('Automatic setup supports Windows x64 only. Use Browse executable on other systems.')
    root=Path(root); target=root/'tools'/'exiftool'; target.parent.mkdir(exist_ok=True)
    if target.exists():return exif_setup.validate(str(target/'exiftool.exe'))
    with tempfile.TemporaryDirectory(prefix='exiftool-',dir=target.parent) as td:
        temp=Path(td); zpath=temp/'official.zip'; h=hashlib.sha256(); total=0
        source=open(archive,'rb') if archive else urllib.request.urlopen(urllib.request.Request(URL,headers={'User-Agent':'TakeoutManager/3.1'}),timeout=20)
        with source, zpath.open('wb') as out:
            while True:
                chunk=source.read(1024*1024)
                if not chunk:break
                total+=len(chunk)
                if total>MAX_DOWNLOAD:raise ValueError('ExifTool archive exceeds expected size')
                h.update(chunk);out.write(chunk)
        if h.hexdigest()!=SHA256:raise ValueError('Official archive checksum mismatch. No executable was installed.')
        staging=temp/'package';staging.mkdir(); prefix=f'exiftool-{VERSION}_64'
        with zipfile.ZipFile(zpath) as z:
            if sum(i.file_size for i in z.infolist())>MAX_UNPACK:raise ValueError('Unexpected unpacked archive size')
            for info in z.infolist():
                p=PurePosixPath(info.filename)
                if p.is_absolute() or '..' in p.parts or '\\' in info.filename or ':' in info.filename or stat.S_ISLNK(info.external_attr>>16):raise ValueError('Unsafe archive entry')
                if not p.parts or p.parts[0]!=prefix:raise ValueError('Unexpected official archive structure')
                rel=p.parts[1:]
                if not rel:continue
                dest=staging.joinpath(*rel)
                if info.is_dir():dest.mkdir(parents=True,exist_ok=True);continue
                dest.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as src,dest.open('xb') as dst:shutil.copyfileobj(src,dst)
        (staging/'exiftool(-k).exe').rename(staging/'exiftool.exe')
        if not (staging/'exiftool_files').is_dir():raise ValueError('Missing ExifTool companion directory')
        verified=exif_setup.validate(str(staging/'exiftool.exe'))
        if verified['version']!=VERSION:raise ValueError('Unexpected ExifTool version')
        os.rename(staging,target)
    return dict(exif_setup.validate(str(target/'exiftool.exe')),origin='portable')

if __name__=='__main__':
    import sys
    try:
        if len(sys.argv)>2:raise ValueError('Pass one official ZIP path or no arguments to download')
        if input('Allow portable ExifTool setup (download if needed, then execute version check)? Type ALLOW: ').strip()!='ALLOW':
            print('Cancelled. No download or executable launch.');sys.exit(0)
        print(install(Path(__file__).resolve().parent,sys.argv[1] if len(sys.argv)==2 else None))
    except Exception as exc:print('Setup failed:',exc);sys.exit(1)
