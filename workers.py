"""Reusable ExifTool processes. One worker per pool thread, bounded lifetime."""
import os, subprocess, threading, queue, time, secrets
from pathlib import Path

class Worker:
    def __init__(self, exe):
        opts={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        self.p=subprocess.Popen([exe,'-stay_open','True','-@','-'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**opts)
        self.out=queue.Queue(); self.err=queue.Queue(); self.exe=exe
        for stream,q in ((self.p.stdout,self.out),(self.p.stderr,self.err)):
            threading.Thread(target=self.reader,args=(stream,q),daemon=True).start()
    @staticmethod
    def reader(stream,q):
        try:
            for line in iter(stream.readline,b''): q.put(line.decode('utf8','replace'))
        finally: q.put(None)
    def run(self,args,timeout=300):
        ident=str(secrets.randbelow(10**14)); marker='__TAKEOUT_'+ident+':'; end='{ready'+ident+'}'
        packet='\n'.join([*args,'-echo4',marker+'${status}','-execute'+ident,'']).encode('utf8')
        self.p.stdin.write(packet); self.p.stdin.flush(); deadline=time.monotonic()+timeout
        def read(q,stop):
            lines=[]
            while True:
                line=q.get(timeout=max(.001,deadline-time.monotonic()))
                if line is None: raise RuntimeError('ExifTool process closed unexpectedly')
                if stop(line.rstrip('\r\n')): return ''.join(lines),line.strip()
                lines.append(line)
        out,_=read(self.out,lambda x:x==end); err,status=read(self.err,lambda x:x.startswith(marker))
        return int(status[len(marker):]),out,err
    def close(self):
        try:
            if self.p.poll() is None:
                self.p.stdin.write(b'-stay_open\nFalse\n'); self.p.stdin.flush(); self.p.wait(timeout=3)
        except Exception:
            self.p.kill(); self.p.wait()
        finally:
            for s in (self.p.stdin,self.p.stdout,self.p.stderr): s.close()

_local=threading.local()

def close():
    w=getattr(_local,'worker',None)
    if w:
        _local.worker=None; w.close()

def run(exe,args,p,persistent=True):
    args=['-charset','filename=UTF8','-api','LargeFileSupport=1',*args,str(Path(p).absolute())]
    # Argument-file protocol cannot safely represent arbitrary multiline values.
    if not persistent or any('\n' in a or '\r' in a for a in args):
        opts=dict(capture_output=True,encoding='utf-8',errors='replace',timeout=300)
        if os.name=='nt': opts['creationflags']=subprocess.CREATE_NO_WINDOW
        r=subprocess.run([exe,*args],**opts); return r.returncode,r.stdout,r.stderr
    w=getattr(_local,'worker',None)
    if w is None or w.exe!=exe or w.p.poll() is not None:
        close(); w=Worker(exe); _local.worker=w
    try: return w.run(args)
    except Exception:
        close(); raise  # never silently retry a write whose outcome is unknown
