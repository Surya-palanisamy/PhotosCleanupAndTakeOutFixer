"""Explicit recovery operations; never delete or overwrite user media."""
import os, re, json, hashlib, zipfile, csv, shutil
from pathlib import Path
from collections import defaultdict
import engine as E
import intelligence as I

DATE_TAGS=set('DateTimeOriginal CreateDate ModifyDate OffsetTimeOriginal OffsetTimeDigitized OffsetTime SubSecTimeOriginal SubSecTimeDigitized SubSecTime DateCreated TimeCreated CreationTime CreationDate TrackCreateDate TrackModifyDate MediaCreateDate MediaModifyDate'.split())
GPS_TAGS=set('GPSLatitude GPSLongitude GPSAltitude GPSLatitudeRef GPSLongitudeRef GPSAltitudeRef GPSCoordinates'.split())
TEXT_TAGS=set('Description ImageDescription Comment Caption-Abstract'.split())

def restore_embedded(c,p,b):
    old=json.loads(b.get('original_embedded_metadata') or '{}')
    if not old: raise ValueError('No original embedded backup available')
    # Exact group names, not arbitrary arguments from imported CSV. Avoid composite and file tags.
    allowed=lambda k: bool(re.fullmatch(r'(?:IFD0|ExifIFD|GPS|XMP-[A-Za-z0-9-]+|IPTC|PNG|QuickTime|Keys|ItemList|UserData|File):[A-Za-z][A-Za-z0-9-]*',k)) and k.split(':')[-1] in DATE_TAGS|GPS_TAGS|(TEXT_TAGS if c.get('descriptions') else set()) and (not k.startswith('File:') or k=='File:Comment')
    current=E.embedded(c,p); tags={k:old.get(k,'') for k in set(old)|set(current) if allowed(k)}
    # Multi-track QuickTime metadata cannot be reconstructed safely from group-1 JSON.
    track=set(k for k in set(old)|set(current) if k.startswith('Track') and k.split(':')[-1] in DATE_TAGS)
    if track: raise ValueError('Per-track original dates cannot be safely restored from this CSV; use original ZIP')
    if not tags: return
    args=['-overwrite_original_in_place','-n']
    for k,v in sorted(tags.items()):
        if not isinstance(v,(str,int,float)): raise ValueError('Unsupported original metadata value: '+k)
        args.append(f'-{k}={v}')
    _,warning=E.exif(c,args,p)
    if 'Warning:' in warning: raise ValueError(warning)
    got=E.embedded(c,p)
    for k,v in tags.items():
        if v=='':
            if k in got and got[k]!='': raise ValueError('Original absent tag not cleared: '+k)
        elif str(got.get(k))!=str(v):
            try:
                if abs(float(got[k])-float(v))<1e-6: continue
            except (KeyError,TypeError,ValueError): pass
            raise ValueError('Original metadata verification failed: '+k)

def undo_full(d,c,app,mode):
    rows=E.read_csv(d/'backup.csv'); latest={r['id']:r for r in E.read_csv(d/'results.csv')}; app.phase('Recovering original '+mode,len(rows)); results=[]
    for b in rows:
        if not app.waiting(): break
        try:
            orig=Path(b['path']); p=orig if mode=='names' and orig.exists() and E.identity(orig)==b['file_identity'] and not E.linked(orig) else E.locate_media(c,b,b); ident=E.identity(p)
            if mode=='names':
                if b.get('match_method')=='csv_import': raise ValueError('Imported session has remapped paths; use original session to undo filenames')
                if p!=orig:
                    if orig.exists(): raise FileExistsError('Original filename occupied: '+str(orig))
                    # write destination before move; locate_media accepts old and planned path
                    E.move_no_clobber(p,orig); p=orig
                # reset pointers only after successful move; original path remains in old backup
                b['rename_from']=''; E.rewrite_backup(d,rows)
            elif mode=='embedded':
                restore_embedded(c,p,b)
            t=tuple(int(b[k]) for k in ('original_created_ns','original_modified_ns','original_accessed_ns')) if mode=='embedded' else E.times(p)
            h=I.hash_path(E.long(p)); E.set_times(p,*t); E.verify_times(p,t)
            r=E.record(dict(b,path=str(p),sha256=h),'undone','Original '+mode+' restored'); results.append(r); E.append(d/'results.csv',E.RESULT,[r]); app.tick('ok')
        except Exception as ex: results.append(E.record(b,'failed',str(ex))); app.tick('failed'); app.log(str(ex))
    E.append(d/'undo.csv',E.RESULT,results);return dict(undone=sum(r['status']=='undone' for r in results),failed=sum(r['status']=='failed' for r in results))

def restore_json(d,c,app):
    # Only paths and hashes that belong to the saved plan are eligible.
    allowed={r['json_source']:r['json_hash'] for r in E.read_csv(d/'plan.csv') if r.get('json_source') and not r.get('json_member')}
    jobs=[]
    for a in sorted(d.glob('metadata-*.zip')):
        with zipfile.ZipFile(a) as z:
            manifest=json.loads(z.read('manifest.json'))
            for member,p in manifest.items():
                if p in allowed: jobs.append((a,member,p,allowed[p]))
    app.phase('Restoring archived JSON',len(jobs));ok=failed=0
    for a,m,p,h in jobs:
        if not app.waiting():break
        try:
            if E.linked(p): raise ValueError('Unsafe destination')
            with zipfile.ZipFile(a) as z:
                if z.getinfo(m).file_size>4*1024*1024: raise ValueError('Sidecar too large')
                data=z.read(m)
            if hashlib.sha256(data).hexdigest()!=h: raise ValueError('Archive does not match plan')
            path=Path(p)
            if path.exists():
                if I.hash_path(E.long(path))!=h: raise FileExistsError('Different sidecar already exists')
            else:
                path.parent.mkdir(parents=True,exist_ok=True)
                with open(E.long(path),'xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
            ok+=1;app.tick('ok')
        except Exception as ex:failed+=1;app.tick('failed');app.log(str(ex))
    return dict(restored=ok,failed=failed)

def import_csv(d,c,app):
    """Read portable backup + optional results, locate files by identity or unique hash.
    New session is a preview; no media changes. Explicit root restricts the search.
    """
    p=Path(c['import_csv']); root=Path(c['recovery_root']); rp=c.get('results_csv')
    if not root.is_dir() or E.linked(root): raise ValueError('Choose a real recovery root')
    backups=E.read_csv(p); results={r['id']:r for r in E.read_csv(Path(rp))} if rp else {}
    if not backups or not set(E.PLAN[:22]+['original_created_ns','original_modified_ns','original_accessed_ns','file_identity']).issubset(backups[0]):raise ValueError('Expected Takeout Manager backup.csv with original and target timestamps')
    if len({b['id'] for b in backups})!=len(backups):raise ValueError('Repeated backup ID')
    entries=E.collect(dict(sources=[str(root)]),app,[]); files=[Path(e['source']) for e in entries if E.ext(e['name']) in E.MEDIA]
    by_identity=defaultdict(list); by_name=defaultdict(list)
    for x in files:
        by_identity[E.identity(x)].append(x); by_name[x.name.casefold()].append(x)
    # Calculate full hashes once, only if relocation by identity fails.
    hash_index=None; accepted=[]; plan=[]; issues=[]; used=set(); app.phase('Matching portable backup',len(backups))
    for b in backups:
        if not app.waiting(): raise InterruptedError('CSV import stopped')
        try:
            for key in ('target_timestamp','original_created_ns','original_modified_ns','original_accessed_ns'):int(b[key])
            E.date(b['target_timestamp'],c)
            r=results.get(b['id'],{}); expected={x for x in (r.get('sha256'),b.get('original_sha256')) if x and re.fullmatch(r'[0-9a-f]{64}',x)}
            candidates=by_identity[b['file_identity']]
            if not candidates and expected:
                if hash_index is None:
                    hash_index=defaultdict(list)
                    for x in files:
                        if not app.waiting():raise InterruptedError('CSV import stopped')
                        try:hash_index[I.hash_path(E.long(x))].append(x)
                        except OSError:pass
                candidates=list({x for h in expected for x in hash_index[h]})
            if len(candidates)!=1:raise ValueError('No unique identity/hash match; supply matching results.csv or original source')
            x=candidates[0]
            if x in used:raise ValueError('One file matches multiple backup rows')
            if expected and I.hash_path(E.long(x)) not in expected:raise ValueError('File hash differs from backup')
            used.add(x); j={k:b.get(k,'') for k in E.PLAN}; j.update(path=str(x),source=str(x),member='',zip_index='',size=x.stat().st_size,relative_path=str(x.relative_to(root)),scan_mtime_ns=x.stat().st_mtime_ns,proposed_path=str(x),json_source='',json_member='',json_hash='',match_method='csv_import')
            accepted.append(dict({**b,**j},planned_path=str(x),rename_from='',file_identity=E.identity(x))); plan.append(j);app.tick('ok')
        except InterruptedError:raise
        except Exception as ex:issues.append(E.issue(b.get('path',''),'unresolved',ex));app.tick('failed')
    E.append(d/'plan.tmp',E.PLAN,plan);os.replace(d/'plan.tmp',d/'plan.csv');E.append(d/'backup.csv',E.BACKUP,accepted);E.append(d/'issues.csv',E.ISSUE,issues)
    return dict(planned=len(plan),issues=len(issues))
