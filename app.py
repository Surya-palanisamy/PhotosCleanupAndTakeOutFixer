"""Local-only Takeout Manager server; Python 3.10+, no mandatory web dependencies."""
import os, json, time, threading, secrets, uuid, webbrowser, traceback, subprocess, shutil, sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
import engine, recovery, analysis_tools, workers, intelligence, journal
import mimetypes, re, warnings
# Only suppress these two noisy Pillow preview diagnostics; actual decode errors still propagate.
warnings.filterwarnings("ignore", message="Tag data larger than file.*", category=UserWarning, module=r"PIL\.TiffImagePlugin")
warnings.filterwarnings("ignore", message="Image appears to be a malformed MPO file.*", category=UserWarning, module=r"PIL\.JpegImagePlugin")
from collections import deque
import preview_tools
import path_browser
import exif_setup, portable_exif
import zipfile
import tempfile, stat
import destination
from version import VERSION
import native_picker

RESOURCE_ROOT=Path(__file__).resolve().parent
# In a packaged Windows build, writable data/tools must not live inside the bundle.
ROOT=(Path(os.environ.get('LOCALAPPDATA') or Path.home())/'TakeoutManager') if getattr(sys,'frozen',False) else RESOURCE_ROOT
ROOT.mkdir(parents=True,exist_ok=True)
DATA=ROOT/'data'; DATA.mkdir(exist_ok=True)
TOKEN=secrets.token_hex(32); ADDRESS='127.0.0.1'; PORT=8765
REPORTS={'plan.csv','backup.csv','results.csv','issues.csv','summary.json','duplicates.csv','undo.csv','rename.csv','errors.log','health.csv','similar.csv','benchmark.csv','inventory.csv'}
class State:
    def __init__(self):
        self.lock=threading.RLock(); self.stop=threading.Event(); self.pause=threading.Event(); self.busy=False; self.p=self.initial(''); self.start=time.monotonic(); self.resources=deque(maxlen=900); self.completions=deque(maxlen=32)
    def initial(self,sid): return dict(session=sid,phase='Idle',total=0,done=0,ok=0,failed=0,skipped=0,message='',speed=0.,eta=0.,cpu=None,ram=None,logs=[])
    def phase(self,name,total):
        with self.lock:
            self.p.update(phase=name,total=total,done=0,ok=0,failed=0,skipped=0,speed=0.,eta=0.); self.start=time.monotonic()
    def tick(self,status):
        with self.lock:
            self.p['done']+=1; self.p[status]+=1; speed=self.p['done']/max(.01,time.monotonic()-self.start); self.p.update(speed=speed,eta=max(0,self.p['total']-self.p['done'])/speed)
    def log(self,msg):
        with self.lock:
            self.p['message']=str(msg); self.p['logs']=(self.p['logs']+[str(msg)])[-100:]
    def waiting(self):
        while self.pause.is_set() and not self.stop.wait(.15): pass
        return not self.stop.is_set()
    def snapshot(self):
        with self.lock: return dict(progress=dict(self.p,logs=self.p['logs'][:]),busy=self.busy,paused=self.pause.is_set(),completions=list(self.completions))
S=State()
INSTALL_LOCK=threading.Lock()

def config(c):
    if not isinstance(c,dict): raise ValueError('Invalid configuration')
    defaults=dict(source_type='google',persistent=True,adaptive=False,descriptions=False,recovery_hashes=True,manual_matches={},rename_mismatch=True,rename_undated=True,rename_time=True,strict_filename=True,force_rename=False,repair_media=True,sources=[],output='',workers=8,timezone='Asia/Kolkata',embedded=True,location=True,clear_missing_gps=False,filename_fallback=False,cleanup='keep',existing_policy='reject',exiftool='exiftool.exe')
    defaults.update({k:c[k] for k in defaults if k in c}); c=defaults
    if not isinstance(c['sources'],list) or not c['sources'] or not all(isinstance(x,str) and Path(x).is_absolute() for x in c['sources']): raise ValueError('Select absolute source paths')
    if c['output'] and not Path(c['output']).is_absolute(): raise ValueError('Choose absolute output path')
    c['workers']=max(1,min(32,int(c['workers']))); engine.tz(c)
    if not isinstance(c['manual_matches'],dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in c['manual_matches'].items()): raise ValueError('Invalid manual matching overrides')
    if c['force_rename']: c['rename_mismatch']=True
    if c['adaptive']: c['workers']=min(c['workers'],max(2,min(12,os.cpu_count() or 4)))
    if c['existing_policy'] not in ('reject','skip','reuse'): raise ValueError('Invalid destination policy')
    if c['cleanup'] not in ('keep','delete','archive'): raise ValueError('Invalid cleanup mode')
    if c['source_type'] not in ('google','ente'): raise ValueError('Invalid source type')
    if c['source_type']=='ente':
        # An Ente run only edits independently copied media, not its backup.
        c.update(cleanup='keep',rename_mismatch=False,force_rename=False,repair_media=False,
                 clear_missing_gps=False,filename_fallback=False,manual_matches={})
        if c['existing_policy']=='reuse': raise ValueError('Choose a new Ente destination or skip existing files')
    if c['location'] and not c['embedded']: c['location']=False
    if not isinstance(c['exiftool'],str) or not c['exiftool']: raise ValueError('Enter ExifTool executable')
    if c['exiftool']=='exiftool.exe':
        for p in (ROOT/'tools'/'exiftool'/'exiftool.exe',ROOT/'exiftool.exe'):
            if p.is_file():c['exiftool']=str(p);break
    return c

def session(s):
    if not isinstance(s,str) or str(uuid.UUID(s))!=s: raise ValueError('Invalid session')
    return DATA/s

def duplicate_sources(c,scope):
    if scope not in ('folder','zip','all'): raise ValueError('Invalid duplicate scan scope')
    sources=[]; seen=set()
    for raw in c['sources']:
        p=Path(raw); is_folder=p.is_dir(); is_zip=p.is_file() and p.suffix.lower()=='.zip'
        if not (is_folder or is_zip): raise ValueError('Invalid duplicate source: '+raw)
        if scope=='folder' and not is_folder or scope=='zip' and not is_zip:
            raise ValueError('Source does not match duplicate scan scope: '+raw)
        key=engine.path_key(p)
        if key not in seen: sources.append(str(p)); seen.add(key)
    if not sources: raise ValueError('Select sources for duplicate scanning')
    return dict(c,sources=sources,output='',duplicate_scope=scope)

def job(sid,action,c,options=None):
    options=options or {}
    d=session(sid); summary={}; phase='Error'; run_id=S.p.get('run_id','')
    try:
        if action in ('scan','duplicates','health','benchmark','import_csv'):
            d.mkdir(exist_ok=False); engine.save_json(d/'config.json',c)
        else:
            c=json.loads((d/'config.json').read_text(encoding='utf8'))
            if options.get('verified_exiftool'): c['exiftool']=options['verified_exiftool']; engine.save_json(d/'config.json',c)
        # Runtime consent is never persisted in session configuration.
        c['_require_exif_permission']=True
        c['_exiftool_allowed']=bool(c.get('embedded')) or action=='undo_embedded'
        if action in ('scan','apply','reapply','apply_selected','retry_failed','undo_embedded') and c['_exiftool_allowed']:
            c['exiftool']=exif_setup.require(c['exiftool'])
        if action=='scan':
            destination.validate(c)
            if c.get('adaptive'):
                probe=analysis_tools.benchmark(d,c,S); c['workers']=probe['recommended_workers'] or c['workers']; engine.save_json(d/'config.json',{k:v for k,v in c.items() if not k.startswith('_')}); S.log('Read-only benchmark selected '+str(c['workers'])+' workers')
            summary=engine.scan(d,c,S)
        elif action=='health': summary=analysis_tools.health(d,c,S)
        elif action=='benchmark': summary=analysis_tools.benchmark(d,dict(c,benchmark_max=min(32,os.cpu_count() or 4)),S)
        elif action=='import_csv': summary=recovery.import_csv(d,c,S)
        elif action=='duplicates': summary=engine.duplicates(d,c,S)
        elif action in ('apply','reapply','apply_selected'):
            if action=='apply_selected': c['selected_ids']=options['ids']
            summary=engine.apply(d,c,S,action=='reapply')
        elif action=='retry_failed': summary=engine.retry_failed(d,c,S)
        elif action=='undo': summary=engine.undo(d,c,S)
        elif action=='fix_names': summary=engine.fix_names(d,c,S)
        elif action in ('undo_names','undo_embedded'): summary=recovery.undo_full(d,c,S,action.removeprefix('undo_'))
        elif action=='restore_json': summary=recovery.restore_json(d,c,S)
        phase='Stopped' if S.stop.is_set() else 'Finished with errors' if summary.get('failed') else 'Finished with issues' if summary.get('issues') or summary.get('warnings') else 'Finished'
    except InterruptedError as e: S.log(str(e)); phase='Stopped'
    except Exception as e:
        S.log('ERROR: '+str(e)); phase='Error'; summary['error']=str(e)
        if d.exists():
            with (d/'errors.log').open('a',encoding='utf8') as f: f.write(traceback.format_exc()+'\n')
    finally:
        try:
            workers.close()
            if d.exists(): engine.save_json(d/'summary.json',dict(summary,phase=phase,action=action,run_id=run_id,updated=time.strftime('%Y-%m-%d %H:%M:%S')))
        except Exception as e:
            phase='Error'; summary['error']=str(e); S.log('Could not finalize job: '+str(e))
        finally:
            with S.lock:
                S.p['phase']=phase; S.busy=False; S.pause.clear()
                if run_id:
                    S.completions.append(dict(run_id=run_id,session=sid,action=action,phase=phase,verified=summary.get('verified',0),failed=summary.get('failed',0)))

def history():
    out=[]
    for d in sorted(DATA.iterdir(),key=lambda p:p.stat().st_mtime,reverse=True):
        try: session(d.name)
        except (ValueError,TypeError): continue
        def load(name):
            try: return json.loads((d/name).read_text(encoding='utf8'))
            except (OSError,ValueError): return None
        out.append(dict(id=d.name,config=load('config.json'),summary=load('summary.json'),plan=(d/'plan.csv').exists(),backup=(d/'backup.csv').exists(),duplicates=(d/'duplicates.csv').exists()))
    return out

# Paginated file browser. Cache parsed CSVs until the session files change.
_file_cache={}; _file_lock=threading.Lock()
def files_view(q):
    def param(k,default=''): return q.get(k,[default])[0]
    sid=param('session'); d=session(sid)
    names=('plan.csv','results.csv','issues.csv','backup.csv','inventory.csv')
    def sig():
        return tuple((p.stat().st_mtime_ns,p.stat().st_size) if p.exists() else (0,0) for p in (d/n for n in names))
    with _file_lock:
        stamp=sig(); cached=_file_cache.get(sid)
        if cached is None or cached[0]!=stamp:
            plan=engine.read_csv(d/'plan.csv'); result=journal.latest(d,'results.csv'); issues=engine.read_csv(d/'issues.csv'); backups=engine.read_csv(d/'backup.csv')
            inventory=engine.read_csv(d/'inventory.csv'); inv={r['path']:r for r in inventory}; planned_labels={r['source']+('!/'+r['member'] if r['member'] else '') for r in plan}; represented=set();
            latest={r['id']:r for r in result}; sequence={r['id']:i for i,r in enumerate(result)}; saved={r['id']:r for r in backups}; items=[]
            for r in plan:
                v=latest.get(r['id'],{}); b=saved.get(r['id'],{}); path=v.get('path') or r['path']; typ='videos' if engine.ext(b.get('planned_path') or path) in engine.VIDEO_NAMES else 'images'
                outcome={'ok':'completed','failed':'errors','undone':'pending'}.get(v.get('status'),'pending')
                items.append(dict(id=r['id'],path=path,original=r['member'] or r['source'],description=r.get('description',''),proposed=b.get('planned_path') or r.get('proposed_path',''),health=r.get('health',''),detected_type=r.get('detected_type',''),relative=r['relative_path'],source=r['source'] if r['member'] else str(Path(r['source']).parent),size=int(r['size']),type=typ,outcome=outcome,message=v.get('message',''),date=r['target_date_local'],latitude=r['json_latitude'],longitude=r['json_longitude'],match=r['match_method'],rename=False,seq=sequence.get(r['id'],-1)))
            c=json.loads((d/'config.json').read_text(encoding='utf8')) if (d/'config.json').exists() else {}
            for item,r in zip(items,plan): item['rename']=engine.name_mismatch(c,r)
            for i,r in enumerate(issues):
                if r['kind'] not in ('unresolved','scan_error','unsafe_zip_path','invalid_json','unmatched_json','non_media_json','hash_error','existing_skipped'): continue
                path=r['path']; entry=inv.get(path);
                if entry and (path in planned_labels or path in represented): continue
                if entry: represented.add(path)
                suffix=engine.ext(path); typ='videos' if suffix in engine.VIDEO_NAMES else 'images' if suffix in engine.MEDIA else 'other'
                outcome='skipped' if r['kind']=='existing_skipped' else 'no_metadata' if r['kind']=='unresolved' and 'Missing photoTakenTime' in r['detail'] else 'metadata_issues' if r['kind'] in ('invalid_json','unmatched_json','non_media_json') or r['kind']=='unresolved' and ('match' in r['detail'].lower() or 'sidecar' in r['detail'].lower()) else 'errors'
                items.append(dict(id=entry['id'] if entry else 'issue-'+str(i),path=path,original=path,relative=entry['relative_path'] if entry else path,source=path.split('!/')[0] if '!/' in path else str(Path(path).parent),size=int(entry['size']) if entry else 0,type=typ,outcome=outcome,message=r['detail'],date='',latitude='',longitude='',match=r['kind'],seq=-1))
            if (d/'plan.csv').exists():
                for entry in inventory:
                    path=entry['path']
                    if path in planned_labels or path in represented: continue
                    items.append(dict(id=entry['id'],path=path,original=path,relative=entry['relative_path'],source=entry['source'] if entry['member'] else str(Path(entry['source']).parent),size=int(entry['size']),type='videos' if engine.ext(path) in engine.VIDEO_NAMES else 'images',outcome='no_metadata',message='No restoration target; original media preserved',date='',latitude='',longitude='',match='',seq=-1))
            counts={k:sum(x['outcome']==k for x in items) for k in ('completed','pending','errors','no_metadata','metadata_issues','skipped')}; counts['warnings']=sum(x['outcome']=='completed' and 'Verified warning:' in x['message'] for x in items); counts['retryable']=sum(latest.get(r['id'],{}).get('status')=='failed' for r in plan); sources={}
            for x in items: sources[x['source']]=sources.get(x['source'],0)+1
            stats=dict(counts=counts,images=sum(x['type']=='images' for x in items),videos=sum(x['type']=='videos' for x in items),size=sum(x['size'] for x in items),sources=sorted(sources.items()),total=len(items))
            cached=(stamp,items,stats); _file_cache.clear(); _file_cache[sid]=cached
    _,items,stats=cached
    outcome=param('outcome','all'); kind=param('type','all'); search=param('search').casefold(); source=param('source'); page=max(1,int(param('page','1')))
    rows=[x for x in items if (outcome=='all' or outcome=='recent' and x['seq']>=0 or x['outcome']==outcome) and (kind=='all' or x['type']==kind) and (not source or x['source']==source) and (not search or search in (x['path']+' '+x['original']+' '+x.get('proposed','')).casefold())]
    if outcome=='recent': rows.sort(key=lambda x:x['seq'],reverse=True)
    else: rows.sort(key=lambda x:(x['source'].casefold(),x['path'].casefold()))
    revision=str(hash((cached[0],outcome,kind,search,source,page)))
    if param('revision')==revision: return {'unchanged':True,'revision':revision}
    return dict(stats,rows=rows[(page-1)*30:page*30],filtered=len(rows),page=page,revision=revision)

_detail_cache={}; _detail_lock=threading.Lock()
def detail(sid,id):
    d=session(sid); names=('plan.csv','backup.csv','results.csv','inventory.csv')
    stamp=tuple((p.stat().st_mtime_ns,p.stat().st_size) if p.exists() else (0,0) for p in (d/n for n in names))
    with _detail_lock:
        cached=_detail_cache.get(sid)
        if cached is None or cached[0]!=stamp:
            maps=[{r['id']:r for r in engine.read_csv(d/n)} for n in names]
            cached=(stamp,*maps); _detail_cache.clear(); _detail_cache[sid]=cached
        _,plans,backups,results,inventory=cached
        if id in inventory: return inventory[id],{},{}
        if id not in plans: raise ValueError('File is not in saved media inventory or plan')
        return plans[id],backups.get(id,{}),results.get(id,{})

def comparison_pair(sid,kind,offset):
    if kind not in ('duplicates','similar'):raise ValueError('Select a duplicate or similarity report')
    d=session(sid); rows=engine.read_csv(d/(kind+'.csv'))
    if not 0<=offset<len(rows):raise ValueError('Report row unavailable')
    row=rows[offset]
    if kind=='similar':return [row['path'],row['similar_to']]
    other=next((x['path'] for x in rows if x['group']==row['group'] and x['path']!=row['path']),None)
    return [row['path'],other] if other else [row['path']]

def report_preview(sid,kind,offset,side):
    pair=comparison_pair(sid,kind,offset)
    if side not in range(len(pair)):raise ValueError('Missing comparison side')
    raw=pair[side]; p=Path(engine.ordinary_path(raw)); c=json.loads((session(sid)/'config.json').read_text(encoding='utf8'))
    # Compare canonical names with the same namespace on both sides; use extended paths for I/O.
    io=Path(engine.long(p)); candidate=engine.path_key(os.path.realpath(io))
    def within(src):
        root=Path(engine.long(engine.ordinary_path(src)))
        if not root.is_dir() or engine.linked(root): return False
        try:
            key=engine.path_key(os.path.realpath(root)); return os.path.commonpath([candidate,key])==key
        except (ValueError,OSError): return False
    if not io.is_file() or engine.linked(io) or not any(within(src) for src in c['sources']):raise ValueError('Local preview unavailable or outside the selected scan sources')
    return io

def report_member(sid,kind,offset,side):
    pair=comparison_pair(sid,kind,offset)
    if side not in range(len(pair)):raise ValueError('Missing comparison side')
    raw=pair[side]
    if '!/' not in raw:return {},report_preview(sid,kind,offset,side)
    source,member=raw.split('!/',1)
    c=json.loads((session(sid)/'config.json').read_text(encoding='utf8'))
    p=Path(engine.long(source))
    if source not in c['sources'] or engine.linked(p) or not p.is_file() or not engine.safe_member(member):raise ValueError('Unsafe archive path')
    with zipfile.ZipFile(p) as z:
        found=[(i,info) for i,info in enumerate(z.infolist()) if info.filename==member]
        if len(found)!=1:raise ValueError('Archive member missing or ambiguous')
        i,info=found[0]
        if stat.S_ISLNK(info.external_attr>>16):raise ValueError('Linked archive member not allowed')
        return dict(source=source,member=member,zip_index=i,size=info.file_size,archive_mtime_ns=p.stat().st_mtime_ns),None

# Only explicit user actions may open a file. Temporary archive copies are isolated from media destinations.
_report_temp=None
_report_temp_lock=threading.Lock()
def open_report_item(sid,kind,offset,side,action):
    global _report_temp
    if action not in ('open','reveal'):raise ValueError('Unknown file action')
    if os.name!='nt':raise ValueError('Windows file actions require Windows')
    j,p=report_member(sid,kind,offset,side)
    if p is None:
        if action=='reveal':p=Path(engine.long(j['source']))
        else:
            if engine.ext(j['member']) not in engine.MEDIA:raise ValueError('Unsupported media extension')
            if j['size']>512*1024*1024:raise ValueError('Temporary open limited to 512 MB; open the archive instead')
            with _report_temp_lock:
                if _report_temp is None:_report_temp=tempfile.TemporaryDirectory(prefix='TakeoutPreview-',ignore_cleanup_errors=True)
                root=Path(_report_temp.name)
                used=sum(f.stat().st_size for f in root.glob('*/*') if f.is_file())
                if used+j['size']>1024*1024*1024:raise ValueError('Temporary preview storage limit reached; close viewers and restart the application')
                folder=Path(tempfile.mkdtemp(dir=root))
                p=folder/('preview'+Path(j['member']).suffix.lower())
                try:
                    if Path(engine.long(j['source'])).stat().st_mtime_ns!=j['archive_mtime_ns']:raise ValueError('Archive changed')
                    with zipfile.ZipFile(engine.long(j['source'])) as z:
                        info=z.infolist()[j['zip_index']]
                        if info.filename!=j['member'] or info.file_size!=j['size']:raise ValueError('Archive changed')
                        with z.open(info) as src,p.open('xb') as dst:shutil.copyfileobj(src,dst,1024*1024)
                except Exception:
                    shutil.rmtree(folder,ignore_errors=True);raise
    if action=='reveal':return path_browser.select_explorer(p)
    if engine.ext(p.name) not in engine.MEDIA:raise ValueError('Unsupported media extension')
    os.startfile(engine.ordinary_path(p))
    return {'requested':True,'temporary':bool(j)}

def comparison_metadata(sid,kind,offset):
    c=json.loads((session(sid)/'config.json').read_text(encoding='utf8'))
    result=[]
    for side,path in enumerate(comparison_pair(sid,kind,offset)):
        try:
            if '!/' in path:
                source,member=path.split('!/',1)
                if source not in c['sources'] or engine.linked(Path(source)) or not engine.safe_member(member):raise ValueError('Unsafe archive path')
                with zipfile.ZipFile(engine.long(source)) as z:
                    found=[(i,info) for i,info in enumerate(z.infolist()) if info.filename==member]
                    if len(found)!=1:raise ValueError('Archive member missing or ambiguous')
                    i,info=found[0]
                    j=dict(source=source,member=member,zip_index=i,size=info.file_size)
                result.append(preview_tools.metadata(j,None,c))
            else:
                p=report_preview(sid,kind,offset,side)
                result.append(preview_tools.metadata(dict(size=p.stat().st_size),p,c))
        except Exception as exc:result.append(dict(error=str(exc)))
    return result

def preview_path(sid,id):
    j,b,v=detail(sid,id)
    if b:
        c=json.loads((session(sid)/'config.json').read_text(encoding='utf8')); p=engine.locate_media(c,j,b)
    elif not j['member']: p=Path(j['source'] or j['path'])
    else: raise ValueError('Preview is available after ZIP extraction')
    if engine.linked(p) or not p.is_file(): raise ValueError('Media unavailable')
    return p

def reset_data(action):
    if action not in ('current','cache','history','preferences','all','restore_history'): raise ValueError('Unknown reset action')
    with S.lock:
        if S.busy or INSTALL_LOCK.locked(): raise ValueError('Wait for the current operation to finish')
        count=0
        if action in ('history','all','restore_history'):
            archive=DATA/'recovery_archive'
            if engine.linked(archive): raise ValueError('Unsafe recovery archive location')
            archive.mkdir(exist_ok=True)
            source,target=(archive,DATA) if action=='restore_history' else (DATA,archive)
            for d in list(source.iterdir()):
                try: session(d.name)
                except (ValueError,TypeError): continue
                if not d.is_dir() or engine.linked(d): continue
                dest=target/d.name
                if dest.exists(): raise ValueError('Recovery session already exists: '+d.name)
                os.rename(d,dest); count+=1
        if action in ('preferences','all'):
            exif_setup.revoke()
            p=DATA/'settings.json'
            if p.exists(): p.unlink()
        if action in ('cache','history','all','restore_history'):
            with preview_tools._lock: preview_tools._cache.clear()
            (DATA/'duplicate_hash_cache.sqlite').unlink(missing_ok=True)
            with _file_lock: _file_cache.clear()
            with _detail_lock: _detail_cache.clear()
        if action in ('current','history','all','restore_history'):
            S.p=S.initial(''); S.completions.clear(); S.stop.clear(); S.pause.clear()
        return dict(ok=True,archived=count)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,status,data,kind='application/json; charset=utf-8',filename=None):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode('utf8') if kind.startswith('application/json') else str(data).encode('utf8')
        self.send_response(status); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY'); self.send_header('Referrer-Policy','no-referrer')
        if filename: self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers(); self.wfile.write(data)
    def authorized(self):
        return self.headers.get('Host') in (f'{ADDRESS}:{PORT}',f'localhost:{PORT}') and secrets.compare_digest(self.headers.get('x-takeout-token',''),TOKEN)
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/' and self.headers.get('Host') in (f'{ADDRESS}:{PORT}',f'localhost:{PORT}'):
            return self.send(200,((RESOURCE_ROOT if getattr(sys,'frozen',False) else ROOT)/'web'/'index.html').read_text(encoding='utf8').replace('__TOKEN__',TOKEN).replace('__APP_VERSION__','V'+VERSION),'text/html; charset=utf-8')
        q=parse_qs(urlsplit(self.path).query)
        media_auth=path in ('/api/media','/api/thumbnail','/api/image-preview','/api/report-thumbnail') and self.headers.get('Host') in (f'{ADDRESS}:{PORT}',f'localhost:{PORT}') and secrets.compare_digest(q.get('token',[''])[0],TOKEN)
        if not (self.authorized() or media_auth): return self.send(403,'Forbidden','text/plain')
        try:
            if path in ('/api/thumbnail','/api/image-preview'):
                sid=q['session'][0]; fid=q['id'][0]; j,b,v=detail(sid,fid)
                try: media=preview_path(sid,fid)
                except (ValueError,OSError): media=None
                blob=preview_tools.picture(j,media,path=='/api/thumbnail')
                return self.send(200,blob,'image/jpeg')
            if path=='/api/exiftool': return self.send(200,exif_setup.status(q['path'][0]) if 'path' in q else exif_setup.detect(ROOT,DATA))
            if path=='/api/report-thumbnail':
                j,p=report_member(q['session'][0],q['kind'][0],int(q['offset'][0]),int(q['side'][0]))
                mode=q.get('quality',['comparison'])[0]
                if mode not in ('thumbnail','comparison','expanded'):raise ValueError('Invalid preview quality')
                blob=preview_tools.picture(j,p,quality_mode=mode)
                return self.send(200,blob,'image/jpeg')
            if path=='/api/resources':
                with S.lock: samples=list(S.resources)
                return self.send(200,{'samples':samples})
            if path=='/api/media':
                if 'report' in q:return self.media(report_preview(q['session'][0],q['report'][0],int(q['offset'][0]),int(q['side'][0])))
                return self.media(preview_path(q['session'][0],q['id'][0]))
            if path=='/api/pair-metadata':return self.send(200,comparison_metadata(q['session'][0],q['kind'][0],int(q['offset'][0])))
            if path=='/api/pair':return self.send(200,comparison_pair(q['session'][0],q['kind'][0],int(q['offset'][0])))
            if path=='/api/detail':
                sid=q['session'][0]; j,b,v=detail(sid,q['id'][0]); current={}
                if q.get('id',[''])[0].startswith('media-'):
                    try:
                        try: p=preview_path(sid,q['id'][0])
                        except (ValueError,OSError): p=None
                        c=json.loads((session(sid)/'config.json').read_text(encoding='utf8')); current=preview_tools.metadata(j,p,c)
                    except Exception as e: current={'error':str(e)}
                return self.send(200,dict(plan=j,backup=b,result=v,current=current))
            if path=='/api/comparison':
                d=session(q['session'][0]); name=q.get('kind',['duplicates'])[0]; name={'duplicates':'duplicates.csv','similar':'similar.csv','health':'health.csv','benchmark':'benchmark.csv','issues':'issues.csv'}[name]; rows=engine.read_csv(d/name); start=max(0,int(q.get('offset',['0'])[0])); return self.send(200,dict(total=len(rows),rows=rows[start:start+100]))
            if path=='/api/browse':
                return self.send(200,path_browser.browse(q.get('path',[''])[0],q.get('mode',['folder'])[0],q.get('q',[''])[0],q.get('offset',['0'])[0]))
            if path.startswith('/api/session-folder/'):
                c=json.loads((session(path.rsplit('/',1)[1])/'config.json').read_text(encoding='utf8'))
                return self.send(200,{'path':path_browser.session_folder(c)})
            if path=='/api/status': return self.send(200,S.snapshot())
            if path=='/api/history': return self.send(200,history())
            if path=='/api/files': return self.send(200,files_view(parse_qs(urlsplit(self.path).query)))
            if path.startswith('/api/report/'):
                _,_,_,sid,name=path.split('/')
                if name not in REPORTS: raise ValueError('Unknown report')
                p=session(sid)/name
                if not p.is_file(): return self.send(404,'Report not available','text/plain')
                # Stream large CSVs instead of loading them into RAM.
                with p.open('rb') as f:
                    size=os.fstat(f.fileno()).st_size; self.send_response(200); self.send_header('Content-Type','application/octet-stream'); self.send_header('Content-Length',str(size)); self.send_header('Content-Disposition',f'attachment; filename="{name}"'); self.send_header('Cache-Control','no-store'); self.end_headers()
                    while size:
                        chunk=f.read(min(size,1024*1024))
                        if not chunk: break
                        self.wfile.write(chunk); size-=len(chunk)
                return
            self.send(404,'Not found','text/plain')
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception as e: self.send(400,str(e),'text/plain')
    def media(self,p):
        # Only known browser-safe image/video formats; range streaming for large videos.
        types={'jpg':'image/jpeg','jpeg':'image/jpeg','jpe':'image/jpeg','png':'image/png','gif':'image/gif','webp':'image/webp','bmp':'image/bmp','avif':'image/avif','mp4':'video/mp4','m4v':'video/mp4','mov':'video/quicktime','webm':'video/webm'}
        kind=types.get(engine.ext(p))
        if not kind:return self.send(415,'Browser preview unavailable for this format','text/plain')
        with open(engine.long(p),'rb') as f:
            size=os.fstat(f.fileno()).st_size; lo=0; hi=size-1; status=200
            r=self.headers.get('Range')
            if r:
                m=re.fullmatch(r'bytes=(\d*)-(\d*)',r)
                if not m:return self.send(416,'Invalid range','text/plain')
                a,b=m.groups()
                if a:lo=int(a);hi=min(hi,int(b)) if b else hi
                elif b:lo=max(0,size-int(b))
                else:return self.send(416,'Invalid range','text/plain')
                if not 0<=lo<=hi<size:return self.send(416,'Invalid range','text/plain')
                status=206
            self.send_response(status); self.send_header('Content-Type',kind); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Cache-Control','no-store'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Accept-Ranges','bytes'); self.send_header('Content-Length',str(max(0,hi-lo+1)))
            if status==206:self.send_header('Content-Range',f'bytes {lo}-{hi}/{size}')
            self.end_headers(); f.seek(lo); left=hi-lo+1
            while left>0:
                chunk=f.read(min(left,1024*1024))
                if not chunk:break
                self.wfile.write(chunk);left-=len(chunk)

    def do_POST(self):
        if not self.authorized(): return self.send(403,'Forbidden','text/plain')
        path=urlsplit(self.path).path
        try:
            if path in ('/api/reset-data','/api/destination-check'):
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=1024*1024: raise ValueError('Invalid request')
                body=json.loads(self.rfile.read(n))
                return self.send(200,reset_data(body.get('action')) if path.endswith('reset-data') else destination.check(config(body)))
            if path in ('/api/exiftool-install','/api/exiftool','/api/exiftool-revoke'):
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=32768: raise ValueError('Invalid ExifTool request')
                body=json.loads(self.rfile.read(n))
                if not isinstance(body,dict): raise ValueError('Invalid ExifTool request')
                if path!='/api/exiftool-revoke' and body.get('allow_execution') is not True: raise ValueError('Explicit ExifTool permission is required')
            if path=='/api/exiftool-revoke':
                with S.lock:
                    if S.busy or INSTALL_LOCK.locked():raise ValueError('Wait for processing or installation to finish')
                    exif_setup.revoke()
                return self.send(200,exif_setup.detect(ROOT,DATA))
            if path=='/api/exiftool-install':
                if body.get('allow_download') is not True: raise ValueError('Explicit download permission is required')
                with S.lock:
                    if S.busy or not INSTALL_LOCK.acquire(blocking=False):raise ValueError('Wait for processing or installation to finish')
                try:
                    installed=portable_exif.install(ROOT)
                    result=dict(exif_setup.grant(installed['path']),origin='portable')
                    if body.get('remember'): exif_setup.remember(DATA,result['path'])
                finally: INSTALL_LOCK.release()
                return self.send(200,result)
            if path=='/api/exiftool':
                with S.lock:
                    if S.busy or INSTALL_LOCK.locked():raise ValueError('Wait for processing or installation to finish')
                    result=exif_setup.grant(body.get('path',''))
                    if body.get('remember'): exif_setup.remember(DATA,result['path'])
                return self.send(200,result)
            if path.startswith('/api/open-folder/'):
                c=json.loads((session(path.rsplit('/',1)[1])/'config.json').read_text(encoding='utf8'))
                return self.send(200,path_browser.open_explorer(path_browser.session_folder(c)))
            if path=='/api/find-drop':
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=1024*1024: raise ValueError('Invalid drop request')
                body=json.loads(self.rfile.read(n)); recent=[]
                for row in history()[:20]:
                    c=row.get('config') or {}; recent.extend(c.get('sources') or []); recent.append(c.get('output') or '')
                recent.extend(body.get('sources') or [])
                return self.send(200,preview_tools.find_drop(body['items'],recent))
            if path=='/api/resolve-drop':
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=1024*1024: raise ValueError('Invalid drop request')
                body=json.loads(self.rfile.read(n)); return self.send(200,{'paths':preview_tools.resolve_drop(body['parent'],body['items'])})
            if path=='/api/report-open':
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=32768:raise ValueError('Invalid file action')
                body=json.loads(self.rfile.read(n))
                return self.send(200,open_report_item(body['session'],body['kind'],int(body['offset']),int(body['side']),body['action']))
            if path=='/api/explorer':
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=32768: raise ValueError('Invalid path request')
                body=json.loads(self.rfile.read(n))
                return self.send(200,path_browser.open_explorer(body['path']))
            if path.startswith('/api/pick/'):
                n=int(self.headers.get('Content-Length',0))
                if not 0<n<=32768: raise ValueError('Invalid picker request')
                body=json.loads(self.rfile.read(n)); return self.send(200,native_picker.choose(path.rsplit('/',1)[1],body.get('initial','')))
            if path.startswith('/api/control/'):
                action=path.rsplit('/',1)[1]
                if action=='pause': S.pause.set()
                elif action=='resume': S.pause.clear()
                elif action=='stop': S.stop.set(); S.pause.clear()
                else: raise ValueError('Unknown control')
                return self.send(200,{'ok':True})
            if path!='/api/start': return self.send(404,'Not found','text/plain')
            n=int(self.headers.get('Content-Length',0))
            if not 0<n<=1024*1024: raise ValueError('Invalid body size')
            r=json.loads(self.rfile.read(n)); action=r['action']
            if action not in ('scan','duplicates','health','benchmark','import_csv','apply','reapply','apply_selected','retry_failed','undo','fix_names','undo_names','undo_embedded','restore_json'): raise ValueError('Unknown action')
            new=action in ('scan','duplicates','health','benchmark','import_csv')
            raw=r.get('config')
            c=config(dict(raw,source_type='google') if action!='scan' and isinstance(raw,dict) else raw) if new else None
            if action=='duplicates':
                opts=r.get('options',{}); c=duplicate_sources(c,opts.get('scope','all'))
                mode=opts.get('mode','exact'); threshold=int(opts.get('similarity',95))
                if mode not in ('exact','content','similar','all') or not 70<=threshold<=100:raise ValueError('Invalid duplicate detection mode or threshold')
                c.update(duplicate_mode=mode,similarity=threshold)
            if action=='import_csv':
                for key in ('import_csv','results_csv','recovery_root'):
                    value=r.get('options',{}).get(key,'');
                    if value and not Path(value).is_absolute():raise ValueError('Use absolute recovery paths')
                    c[key]=value
                if not c['import_csv'] or not c['recovery_root']:raise ValueError('Choose backup CSV and recovery root')
                c['sources']=[c['recovery_root']]; c['cleanup']='keep'
            sid=str(uuid.uuid4()) if new else r.get('session'); d=session(sid)
            if not new and not (d/('backup.csv' if action in ('undo','fix_names','undo_names','undo_embedded') else 'plan.csv')).is_file(): raise ValueError('Session report missing')
            opts=r.get('options',{})
            if not isinstance(opts,dict):raise ValueError('Invalid options')
            opts.pop('verified_exiftool',None)  # only the server may supply a verified executable
            r['options']=opts
            required=None
            if action=='scan' and c.get('embedded'):
                required=c['exiftool']
            if action in ('apply','reapply','apply_selected','retry_failed','undo_embedded'):
                saved=json.loads((d/'config.json').read_text(encoding='utf8'))
                if saved.get('embedded') or action=='undo_embedded':
                    required=opts.get('exiftool') or saved.get('exiftool','')
            if action in ('apply','reapply','apply_selected','retry_failed') and not engine.read_csv(d/'plan.csv'): raise ValueError('No eligible media in this plan; scan another destination or source')
            if action=='retry_failed' and not any(r['status']=='failed' for r in journal.latest(d,'results.csv')): raise ValueError('No failed restoration files in this session')
            if action=='apply_selected':
                ids=r.get('options',{}).get('ids');
                if not isinstance(ids,list) or not ids or not all(isinstance(i,str) and i.isdigit() for i in ids):raise ValueError('Select planned files')
            with S.lock:
                if S.busy or INSTALL_LOCK.locked(): return self.send(409,'Job or dependency installation already running','text/plain')
                if required is not None:
                    approved=exif_setup.require(required)
                    if action=='scan': c['exiftool']=approved
                    else: opts['verified_exiftool']=approved
                S.busy=True; S.stop.clear(); S.pause.clear(); S.p=S.initial(sid); S.p['phase']='Starting'; S.p['action']=action; S.p['run_id']=uuid.uuid4().hex; run_id=S.p['run_id']
            threading.Thread(target=job,args=(sid,action,c,r.get('options',{})),daemon=False).start(); self.send(200,{'session':sid,'run_id':run_id})
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception as e: self.send(400,str(e),'text/plain')

def monitor():
    try: import psutil
    except ImportError: return
    while True:
        cpu=psutil.cpu_percent(interval=1); ram=psutil.virtual_memory().percent
        with S.lock:
            S.p.update(cpu=cpu,ram=ram); S.resources.append(dict(time=time.time(),cpu=cpu,ram=ram))

def main():
    server=ThreadingHTTPServer((ADDRESS,PORT),Handler)
    threading.Thread(target=monitor,daemon=True).start()
    url=f'http://{ADDRESS}:{PORT}'; print(f'\033[96mTakeout Manager V{VERSION} / Python\033[0m'); print(url+' — keep this window open. Ctrl+C to stop.'); threading.Timer(.4,lambda:webbrowser.open(url)).start()
    try: server.serve_forever()
    except KeyboardInterrupt: S.stop.set(); S.pause.clear(); print('\nStopping safely…')
    finally: server.server_close()
if __name__=='__main__': main()
