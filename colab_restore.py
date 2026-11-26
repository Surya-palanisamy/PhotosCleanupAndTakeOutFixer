"""Command-line preview/apply for extracted Takeout folders or ZIPs on Colab/Linux.
Linux supports modified/accessed timestamps, not Windows creation timestamps.
"""
import argparse, json, os, time
from pathlib import Path
import engine, exif_setup
from app import State, config

class Console(State):
    def phase(self,name,total):
        super().phase(name,total); self.last=0; print(f'\n{name}: {total}',flush=True)
    def tick(self,status):
        super().tick(status); now=time.monotonic()
        if now-self.last>=1 or self.p['done']==self.p['total']:
            p=self.p; print(f"\r{p['done']}/{p['total']} | ok {p['ok']} | failed {p['failed']} | {p['speed']:.1f}/s",end='',flush=True); self.last=now
    def log(self,msg):
        super().log(msg); print('\n'+str(msg),flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('sources',nargs='*'); p.add_argument('--session',required=True); p.add_argument('--output',default=''); p.add_argument('--workers',type=int,default=4); p.add_argument('--exiftool',default='exiftool'); p.add_argument('--allow-exiftool',action='store_true',help='Explicitly allow local ExifTool execution for this command'); p.add_argument('--filesystem-only',action='store_true',help='Create a new plan without embedded metadata writes'); m=p.add_mutually_exclusive_group(); m.add_argument('--apply',action='store_true',help='Apply/resume a previously previewed session'); m.add_argument('--fix-names',action='store_true',help='Correct names of previously verified files using saved JSON timestamps')
    a=p.parse_args(); d=Path(a.session).absolute(); state=Console()
    if a.apply or a.fix_names:
        c=json.loads((d/'config.json').read_text(encoding='utf8'))
        if not (d/'plan.csv').is_file(): p.error('Preview plan is missing')
        if a.apply and c.get('embedded') and not a.allow_exiftool:p.error('Embedded restoration requires --allow-exiftool. Existing plans are not silently downgraded.')
        c['allow_posix']=True; c['_require_exif_permission']=True; c['_exiftool_allowed']=bool(a.apply and c.get('embedded'))
        if c['_exiftool_allowed']:c['exiftool']=exif_setup.grant(c['exiftool'])['path']
        result=engine.fix_names(d,c,state) if a.fix_names else engine.apply(d,c,state)
    else:
        if not a.sources: p.error('Provide one or more source paths')
        if d.exists(): p.error('Choose a new session folder for preview')
        c=config(dict(sources=[str(Path(x).absolute()) for x in a.sources],output=str(Path(a.output).absolute()) if a.output else '',workers=a.workers,exiftool=a.exiftool,embedded=not a.filesystem_only,repair_media=True,cleanup='keep'))
        if c['embedded'] and not a.allow_exiftool:p.error('Choose --allow-exiftool or --filesystem-only for a new plan.')
        if c['embedded']:c['exiftool']=exif_setup.grant(c['exiftool'])['path']
        c['allow_posix']=True; d.mkdir(parents=True); engine.save_json(d/'config.json',c)
        c['_require_exif_permission']=True; c['_exiftool_allowed']=c['embedded']; result=engine.scan(d,c,state)
    engine.save_json(d/'summary.json',result); print('\n'+json.dumps(result,indent=2)); print('Reports:',d)
    if os.name!='nt': print('Linux: original_created_ns is ctime for reference, not a recoverable creation date. Only modified/accessed filesystem dates are set.')
if __name__=='__main__': main()
