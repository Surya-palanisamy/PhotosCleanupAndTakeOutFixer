"""Windows Explorer IFileOpenDialog via the system COM API; no extra packages."""
import os, threading, uuid
from pathlib import Path
_lock=threading.Lock()
_last={}

def choose(mode, initial=''):
    if mode not in ('folder','zip','exif','csv','parent'): raise ValueError('Unknown picker mode')
    if os.name!='nt': return {'supported':False,'paths':[]}
    if not _lock.acquire(blocking=False): raise ValueError('A Windows selection dialog is already open')
    try:
        paths=_windows(mode,initial or _last.get(mode,''))
        if paths: _last[mode]=str(Path(paths[0]) if mode in ('folder','parent') else Path(paths[0]).parent)
        return {'supported':True,'paths':paths}
    finally: _lock.release()

def _windows(mode,initial):
    import ctypes as C
    from ctypes import wintypes as W
    P=C.c_void_p; U=C.c_uint32; H=C.c_long
    class GUID(C.Structure):
        _fields_=[('bytes',C.c_ubyte*16)]
        @classmethod
        def from_string(cls,s): return cls.from_buffer_copy(uuid.UUID(s).bytes_le)
    class Filter(C.Structure): _fields_=[('name',C.c_wchar_p),('spec',C.c_wchar_p)]
    def method(obj,index,restype,*types):
        table=C.cast(obj,C.POINTER(C.POINTER(P))).contents
        return C.WINFUNCTYPE(restype,P,*types)(table[index])
    def call(obj,index,types,*args):
        hr=method(obj,index,H,*types)(obj,*args)
        if hr<0: raise OSError(f'Windows file dialog error 0x{hr & 0xffffffff:08X}')
    def release(obj):
        if obj: method(obj,2,U)(obj)
    def check(hr):
        if hr<0: raise OSError(f'Windows file dialog error 0x{hr & 0xffffffff:08X}')
    ole=C.WinDLL('ole32'); shell=C.WinDLL('shell32'); user=C.windll.user32
    ole.CoInitializeEx.argtypes=[P,U]; ole.CoInitializeEx.restype=H
    ole.CoCreateInstance.argtypes=[C.POINTER(GUID),P,U,C.POINTER(GUID),C.POINTER(P)]; ole.CoCreateInstance.restype=H
    ole.CoTaskMemFree.argtypes=[P]; ole.CoTaskMemFree.restype=None
    shell.SHCreateItemFromParsingName.argtypes=[C.c_wchar_p,P,C.POINTER(GUID),C.POINTER(P)]; shell.SHCreateItemFromParsingName.restype=H
    user.GetForegroundWindow.restype=W.HWND
    ole.CoUninitialize.restype=None
    check(ole.CoInitializeEx(None,2))
    dialog=P(); array=P(); start=P()
    try:
        cls=GUID.from_string('DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7'); iid=GUID.from_string('D57C7288-D4AD-4768-BE02-9D969532D960'); itemid=GUID.from_string('43826D1E-E718-42EE-BC55-A1E261C37BFE')
        check(ole.CoCreateInstance(C.byref(cls),None,1,C.byref(iid),C.byref(dialog)))
        flags=U(); call(dialog,10,[C.POINTER(U)],C.byref(flags))
        # FORCEFILESYSTEM, PATHMUSTEXIST, NOCHANGEDIR; folder pick or filtered files.
        flags.value |= 0x40|0x800|0x8
        if mode in ('folder','parent'): flags.value |= 0x20
        else: flags.value |= 0x1000
        if mode=='zip': flags.value |= 0x200
        call(dialog,9,[U],flags)
        if mode not in ('folder','parent'):
            names={'zip':('ZIP archives','*.zip'),'exif':('ExifTool executable','*.exe'),'csv':('CSV files','*.csv')}
            filt=(Filter*1)(Filter(*names[mode])); call(dialog,4,[U,C.POINTER(Filter)],1,filt)
        title={'folder':'Select folder','parent':'Select parent folder of dropped files','zip':'Select ZIP archives','exif':'Select ExifTool executable','csv':'Select CSV backup'}[mode]
        call(dialog,17,[C.c_wchar_p],title)
        if initial:
            try:
                p=Path(initial); p=p if p.is_dir() else p.parent
                if p.is_absolute() and p.is_dir():
                    check(shell.SHCreateItemFromParsingName(str(p),None,C.byref(itemid),C.byref(start))); call(dialog,12,[P],start)
            except OSError: pass
        hr=method(dialog,3,H,W.HWND)(dialog,user.GetForegroundWindow())
        if hr & 0xffffffff==0x800704C7: return []
        if hr<0: raise OSError(f'Windows dialog failed: 0x{hr & 0xffffffff:08X}')
        call(dialog,27,[C.POINTER(P)],C.byref(array)); count=U(); call(array,7,[C.POINTER(U)],C.byref(count)); paths=[]
        for i in range(count.value):
            item=P(); raw=P()
            try:
                call(array,8,[U,C.POINTER(P)],i,C.byref(item)); call(item,5,[U,C.POINTER(P)],0x80058000,C.byref(raw)); paths.append(C.wstring_at(raw))
            finally:
                if raw: ole.CoTaskMemFree(raw)
                release(item)
        return paths
    finally:
        release(start); release(array); release(dialog); ole.CoUninitialize()
