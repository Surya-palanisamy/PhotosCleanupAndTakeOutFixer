"""Read-only local path picker. No desktop dialogs or PowerShell required."""
import os
import stat
import subprocess
from pathlib import Path
from engine import ordinary_path

PAGE_SIZE = 200


def roots():
    if os.name == 'nt':
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f'{chr(65+i)}:\\' for i in range(26) if mask & (1 << i)]
    return ['/']


def absolute(value):
    if not isinstance(value, str) or not value or '\x00' in value:
        raise ValueError('Enter an absolute folder path.')
    value = ordinary_path(value) if os.name=='nt' else value
    p = Path(value)
    if not p.is_absolute():
        raise ValueError('Enter an absolute folder path.')
    # Device namespaces are not ordinary folders; do not browse them.
    if os.name == 'nt' and value.startswith(('\\\\.\\', '\\\\?\\')):
        raise ValueError('Use an ordinary drive or folder path.')
    return p


def browse(path='', mode='folder', query='', offset=0):
    if mode not in ('folder', 'zip', 'view', 'exif'):
        raise ValueError('Invalid browser mode.')
    offset = max(0, int(offset))
    if not path:
        items = [{'name': r, 'path': r, 'kind': 'folder', 'size': None} for r in roots()]
        return dict(path='', parent='', entries=items, total=len(items), offset=0)
    p = absolute(path)
    # scandir is nonrecursive; do not read media contents or follow file links.
    entries = []
    with os.scandir(p) as scan:
        for e in scan:
            if query.casefold() not in e.name.casefold():
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    kind, size = 'folder', None
                elif e.is_file(follow_symlinks=False):
                    if mode == 'folder' or (mode == 'zip' and not e.name.lower().endswith('.zip')) or (mode=='exif' and e.name.lower() not in ('exiftool','exiftool.exe','exiftool(-k).exe')):
                        continue
                    kind, size = 'file', e.stat(follow_symlinks=False).st_size
                else:
                    continue
                entries.append(dict(name=e.name, path=str(p/e.name), kind=kind, size=size))
            except OSError:
                continue
    entries.sort(key=lambda e: (e['kind'] != 'folder', e['name'].casefold(), e['name']))
    return dict(path=str(p), parent=str(p.parent) if p.parent != p else '', entries=entries[offset:offset+PAGE_SIZE], total=len(entries), offset=offset)


def session_folder(config):
    sources = config.get('sources') or []
    if any(Path(s).suffix.lower() == '.zip' for s in sources) and config.get('output'):
        p = absolute(config['output'])
        if not p.is_dir():
            raise ValueError('The ZIP output folder does not exist yet. Apply restoration first, or choose a different folder.')
        return str(p)
    if not sources:
        raise ValueError('This session has no source folder.')
    p = absolute(sources[0])
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        raise ValueError('The saved source folder no longer exists. Browse to its new location.')
    return str(p)


def open_explorer(path):
    p = absolute(path)
    if not p.is_dir():
        raise ValueError('The selected folder does not exist.')
    if os.name != 'nt':
        raise ValueError('Windows Explorer is available only on Windows. Use the in-page browser instead.')
    # No shell and no waiting for the Explorer window to close.
    systemroot = os.environ.get('SystemRoot', r'C:\Windows')
    subprocess.Popen([str(Path(systemroot)/'explorer.exe'), str(p)], shell=False,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {'requested': True, 'path': str(p)}


def select_explorer(path):
    """Reveal a validated file in Explorer without invoking a shell."""
    import engine
    p=Path(engine.long(path))
    if not p.is_file() or engine.linked(p):raise ValueError('File is unavailable')
    if os.name!='nt':raise ValueError('Windows Explorer is available only on Windows')
    systemroot=os.environ.get('SystemRoot',r'C:\Windows')
    subprocess.Popen([str(Path(systemroot)/'explorer.exe'),'/select,'+engine.ordinary_path(p)],shell=False,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return {'requested':True,'path':engine.ordinary_path(p)}
