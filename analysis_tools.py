"""Read-only library analysis and benchmark reports."""
from collections import defaultdict
from pathlib import Path
import engine as E
import intelligence as I

def benchmark(d,c,app):
    issues=[]; app.phase('Indexing benchmark sources',0)
    entries=[e for e in E.collect(c,app,issues) if E.ext(e['name']) in E.MEDIA]
    maximum=max(1,min(32,int(c.get('benchmark_max',c['workers']))))
    choices=sorted(set(min(maximum,n) for n in (1,2,4,8,16,32)))
    app.phase('Read-only sample benchmark',len(choices))
    rows=I.benchmark(entries,maximum,app)
    E.append(d/'benchmark.csv',['workers','files','seconds','files_per_second'],rows)
    E.append(d/'issues.csv',E.ISSUE,issues)
    best=max(rows,key=lambda r:r['files_per_second'])['workers'] if rows else None
    if not rows: app.log('No non-empty media available for benchmarking.')
    return dict(recommended_workers=best,sampled_files=rows[0]['files'] if rows else 0,media=len(entries),bytes=sum(e['size'] for e in entries),archive_media=sum(bool(e['member']) for e in entries),issues=len(issues)+int(not rows),benchmark_note='Read-only partial hashes; includes archive open/decompression overhead and OS cache effects. Not metadata-write throughput.')

def health(d,c,app):
    issues=[]; app.phase('Indexing library',0); entries=E.collect(c,app,issues); media=[e for e in entries if E.ext(e['name']) in E.MEDIA]; app.phase('Inspecting media',len(media)); rows=[]; groups=defaultdict(list)
    for e in media: groups[(e['group'],Path(e['name']).stem.casefold())].append(e)
    for e,v,err in E.parallel(media,lambda x:I.inspect(x,True),app,c['workers']):
        v=v or dict(detected_type='',health=err,visual_hash=''); group=groups[(e['group'],Path(e['name']).stem.casefold())]
        pair=any(E.ext(x['name']) in E.VIDEO_NAMES for x in group) and any(E.ext(x['name']) not in E.VIDEO_NAMES for x in group)
        rows.append(dict(path=E.label(e),size=e['size'],**v,live_photo_candidate=pair));app.tick('failed' if err else 'ok')
    E.append(d/'health.csv',['path','size','detected_type','health','visual_hash','live_photo_candidate'],rows)
    # dHash near matches, indexed by 4 bit bands; hamming <= 4 guaranteed one equal band when using 5 bands.
    buckets=defaultdict(list); pairs=[]; truncated=False
    for row_index,r in enumerate(rows):
        if not r['visual_hash']:continue
        x=int(r['visual_hash'],16); candidates={i for n in range(5) for i in buckets[n,(x>>(n*13))&8191]}
        for i in candidates:
            y=rows[i];dist=(x^int(y['visual_hash'],16)).bit_count()
            if dist<=4:pairs.append(dict(path=r['path'],similar_to=y['path'],distance=dist))
            if len(pairs)>=10000:truncated=True;break
        if truncated:break
        for n in range(5):buckets[n,(x>>(n*13))&8191].append(row_index)
    E.append(d/'similar.csv',['path','similar_to','distance'],pairs);E.append(d/'issues.csv',E.ISSUE,issues)
    video=[e for e in media if E.ext(e['name']) in E.VIDEO_NAMES]; flags=sum(r['health']!='header_ok' for r in rows)
    return dict(media=len(media),inspected=len(rows),bytes=sum(e['size'] for e in media),images=len(media)-len(video),videos=len(video),image_bytes=sum(e['size'] for e in media if E.ext(e['name']) not in E.VIDEO_NAMES),video_bytes=sum(e['size'] for e in video),json_bytes=sum(e['size'] for e in entries if E.ext(e['name'])=='json'),similar_pairs=len(pairs),similar_truncated=truncated,health_flags=flags,header_ok=sum(r['health']=='header_ok' for r in rows),motion_candidates=sum('motion_photo_candidate' in r['health'] for r in rows),live_candidates=sum(r['live_photo_candidate'] for r in rows),issues=len(issues)+flags+int(not media),failed=sum('decode_error' in r['health'] or 'zero_byte' in r['health'] or 'invalid_video_box' in r['health'] for r in rows))
