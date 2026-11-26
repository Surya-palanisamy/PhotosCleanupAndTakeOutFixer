"""Regression tests for recovery."""
import unittest, tempfile, json, zipfile
from unittest.mock import patch
from pathlib import Path
import engine
from app import State, config
import tempfile, unittest, json, os, re
import engine as E, jpeg_safety as J, app, journal
try:
    from PIL import Image
except ImportError: Image=None
import unittest, tempfile, json, zipfile, shutil, os, sys, csv
import engine as E, journal, intelligence, recovery, analysis_tools, workers
from app import State,config


class EngineRecoveryTests(unittest.TestCase):
    def test_upgrade_saved_names_without_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);src=base/'src';src.mkdir();out=base/'report';out.mkdir()
            names=['28c1b30a-6b02-471c-9e2a-bbfbb0950781.mp4','VID_20250520.mp4','IMG_20250520123.jpg']
            for i,n in enumerate(names):
                (src/n).write_bytes(bytes([i])*5)
                (src/(n+'.json')).write_text(json.dumps({'title':n,'photoTakenTime':{'timestamp':'1747699200'}}))
            c=config({'sources':[str(src)],'embedded':False,'repair_media':False,'rename_mismatch':False,'cleanup':'delete','strict_filename':False});c['allow_posix']=True
            engine.scan(out,c,State());self.assertEqual(engine.apply(out,c,State())['verified'],3)
            self.assertFalse(list(src.glob('*.json')))
            self.assertEqual(engine.fix_names(out,c,State())['renamed'],3)
            self.assertTrue((src/'VID_20250520_053000.mp4').exists());self.assertTrue((src/'VID_20250520_053000_001.mp4').exists());self.assertTrue((src/'IMG_20250520_053000.jpg').exists())
            self.assertEqual(engine.fix_names(out,c,State())['renamed'],0)
            self.assertEqual(engine.apply(out,c,State())['verified'],3)
            self.assertEqual(engine.undo(out,c,State())['undone'],3)

    def test_upgrade_interrupted_before_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);src=base/'src';src.mkdir();out=base/'report';out.mkdir();p=src/'VID_20250520.mp4';p.write_bytes(b'video')
            (src/(p.name+'.json')).write_text(json.dumps({'title':p.name,'photoTakenTime':{'timestamp':'1747699200'}}))
            c=config({'sources':[str(src)],'embedded':False,'repair_media':False,'rename_mismatch':False,'strict_filename':False});c['allow_posix']=True
            engine.scan(out,c,State());engine.apply(out,c,State())
            real=engine.locate_media
            def fail(c,j,b,rename=False):
                if rename: raise OSError('simulated interrupted rename')
                return real(c,j,b,rename)
            with patch.object(engine,'locate_media',side_effect=fail): self.assertEqual(engine.fix_names(out,c,State())['failed'],1)
            self.assertTrue(p.exists());self.assertEqual(engine.fix_names(out,c,State())['renamed'],1)
            self.assertTrue((src/'VID_20250520_053000.mp4').exists())


class SafeJpegAndRetryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.d=self.root/'run';self.d.mkdir(); self.p=self.root/'a.jpg'
        self.c=dict(app.config(dict(sources=[str(self.root)],embedded=True,location=False,repair_media=True)),allow_posix=True,timezone='UTC')
        self.j=dict(id='1',path=str(self.p),target_timestamp='1747280000',json_latitude='',json_longitude='',json_altitude='',_session=str(self.d))

    def picture(self,footer=b'',vivo=False):
        if Image is None:self.skipTest('Pillow unavailable')
        im=Image.new('RGB',(20,60),(31,52,73)); ex=im.getexif()
        if vivo: ex[271]='vivo'; ex[272]='Test panorama';ex[274]=1
        im.save(self.p,exif=ex)
        with self.p.open('ab') as f: f.write(footer)
        return dict(file_identity=E.identity(self.p))

    def test_commit_failure_rolls_back(self):
        b=self.picture();raw=self.p.read_bytes(); call_count=0
        def edit(c,j):
            # Insert harmless comment segment, which is intentionally editable.
            p=Path(j['path']); data=p.read_bytes(); p.write_bytes(data[:2]+b'\xff\xfe\x00\x06test'+data[2:]); return ''
        def verify(c,j):
            if Path(j['path'])==self.p: raise ValueError('Simulated commit verification failure')
        with patch.object(E,'edit',side_effect=edit),patch.object(E,'verify_embedded',side_effect=verify):
            with self.assertRaisesRegex(ValueError,'commit verification'):J.staged_edit(E,self.c,self.j,b)
        self.assertEqual(self.p.read_bytes(),raw); self.assertFalse(list(self.d.glob('jpeg_recovery/1/*/pending.json')))

    def test_interrupted_commit_blocks_retry(self):
        b=self.picture();folder=self.d/'jpeg_recovery'/'1'/'attempt-old';folder.mkdir(parents=True);(folder/'pending.json').write_text('{}');raw=self.p.read_bytes()
        with self.assertRaisesRegex(ValueError,'Interrupted JPEG commit'):J.staged_edit(E,self.c,self.j,b)
        self.assertEqual(self.p.read_bytes(),raw)

    def test_retry_only_failed_and_aggregate(self):
        for i in range(1,4): E.append(self.d/'plan.csv',E.PLAN,[dict(id=str(i),path=str(self.root/f'{i}.jpg'))])
        E.append(self.d/'results.csv',E.RESULT,[dict(id='1',status='ok'),dict(id='2',status='failed')])
        def fake(d,c,a):
            self.assertEqual(c['selected_ids'],{'2'});self.assertEqual(c['cleanup'],'keep')
            E.append(d/'results.csv',E.RESULT,[dict(id='2',status='ok',message='Verified warning: repaired')]);return dict(verified=1,failed=0,issues=0)
        with patch.object(E,'apply',side_effect=fake): result=E.retry_failed(self.d,self.c,app.State())
        self.assertEqual((result['planned'],result['verified'],result['failed'],result['pending'],result['warnings']),(3,2,0,1,1))

    def test_retry_real_ledger_and_filesystem(self):
        src=self.root/'media';src.mkdir()
        for name in ('a.jpg','b.jpg'):
            p=src/name;p.write_bytes(name.encode());(src/(name+'.json')).write_text(json.dumps({'title':name,'photoTakenTime':{'timestamp':'1747280000'}}))
        c=dict(app.config(dict(sources=[str(src)],embedded=False,repair_media=False,rename_undated=False,cleanup='keep')),allow_posix=True)
        E.scan(self.d,c,app.State());jobs=E.read_csv(self.d/'plan.csv');bad=jobs[1]['id']; good=jobs[0]['id'];real=E.apply_one
        def first(c,j,b):
            if j['id']==bad:raise ValueError('Simulated failure after backup')
            return real(c,j,b)
        with patch.object(E,'apply_one',side_effect=first):r=E.apply(self.d,c,app.State())
        self.assertEqual((r['verified'],r['failed']),(1,1))
        good_file=Path(next(r['path'] for r in journal.latest(self.d,'results.csv') if r['id']==good));before=E.times(good_file)
        with patch.object(E,'apply_one',wraps=real) as call:r=E.retry_failed(self.d,c,app.State())
        self.assertEqual((r['verified'],r['failed'],r['retried']),(2,0,1));self.assertEqual(call.call_count,1);self.assertEqual(call.call_args.args[1]['id'],bad);self.assertEqual(E.times(good_file),before)


class JournalAndLibraryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name);self.src=self.root/'src';self.src.mkdir();self.d=self.root/'session';self.d.mkdir()

    def cfg(self,**kw):return dict(config(dict(sources=[str(self.src)],embedded=False,repair_media=False,**kw)),allow_posix=True)

    def media(self,name,content=b'example'):
        p=self.src/name;p.write_bytes(content); (self.src/(name+'.json')).write_text(json.dumps({'title':name,'photoTakenTime':{'timestamp':'1747699200'},'description':'description'}));return p

    def test_preview_selection_undo_reapply(self):
        a=self.media('a.jpg');b=self.media('b.jpg',b'other');c=self.cfg(cleanup='delete',rename_undated=True);E.scan(self.d,c,State());plan=E.read_csv(self.d/'plan.csv');self.assertEqual(len({x['proposed_path'] for x in plan}),2);self.assertTrue(a.exists())
        j=next(x for x in plan if x['path']==str(a));c['selected_ids']=[j['id']];self.assertEqual(E.apply(self.d,c,State())['verified'],1);self.assertTrue(Path(j['proposed_path']).exists());self.assertTrue(b.exists());self.assertTrue((self.src/'a.jpg.json').exists())
        self.assertEqual(recovery.undo_full(self.d,c,State(),'names')['undone'],1);self.assertTrue(a.exists());self.assertFalse(Path(j['proposed_path']).exists());self.assertEqual(E.apply(self.d,c,State(),True)['verified'],1);self.assertTrue(Path(j['proposed_path']).exists())

    def test_zip_pending_and_committed_recovery(self):
        z=self.root/'takeout.zip';out=self.root/'output'
        with zipfile.ZipFile(z,'w') as f:f.writestr('a.jpg',b'abc');f.writestr('a.jpg.json',json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1747699200'}}))
        c=dict(self.cfg(),sources=[str(z)],output=str(out));E.scan(self.d,c,State());j=E.read_csv(self.d/'plan.csv')[0];j['_session']=str(self.d);out.mkdir();stage=out/'.takeout-stage-partial.part';stage.write_bytes(b'ab');journal.extraction(self.d,j['id'],stage,E.identity(stage),'pending');E.extract(j);self.assertFalse(stage.exists());self.assertEqual(Path(j['path']).read_bytes(),b'abc');E.extract(j);self.assertEqual(E.apply(self.d,c,State())['verified'],1)

    def test_archive_roundtrip(self):
        self.media('a.jpg');c=self.cfg(cleanup='archive');E.scan(self.d,c,State());E.apply(self.d,c,State());self.assertFalse((self.src/'a.jpg.json').exists());self.assertEqual(recovery.restore_json(self.d,c,State())['restored'],1);self.assertEqual(json.loads((self.src/'a.jpg.json').read_text())['title'],'a.jpg')

    def test_portable_hash_import(self):
        self.media('a.jpg');c=self.cfg();E.scan(self.d,c,State());E.apply(self.d,c,State());j=E.read_csv(self.d/'results.csv')[0];new=self.root/'new';new.mkdir();p=new/'renamed.jpg';shutil.copyfile(j['path'],p);report=self.root/'import';report.mkdir();cc=dict(c,import_csv=str(self.d/'backup.csv'),results_csv=str(self.d/'results.csv'),recovery_root=str(new));r=recovery.import_csv(report,cc,State());self.assertEqual(r['planned'],1);self.assertEqual(E.read_csv(report/'plan.csv')[0]['path'],str(p));self.assertEqual(E.apply(report,cc,State())['verified'],1)
        shutil.copyfile(p,new/'other.jpg');report2=self.root/'ambiguous';report2.mkdir();self.assertEqual(recovery.import_csv(report2,cc,State())['planned'],0)

    def test_sqlite_rebuild(self):
        p=self.d/'results.csv';E.append(p,E.RESULT,[dict(id='1',path='a',status='ok')]);self.assertEqual(journal.latest(self.d,'results.csv')[0]['status'],'ok')
        with p.open('a',newline='') as f:csv.DictWriter(f,E.RESULT).writerow(dict(id='1',path='a',status='failed'))
        self.assertEqual(journal.latest(self.d,'results.csv')[0]['status'],'failed')

    def test_original_embedded_restore_mock(self):
        p=self.src/'a.jpg';p.write_bytes(b'a');before={'ExifIFD:DateTimeOriginal':'2025:01:01 01:02:03','GPS:GPSLatitude':12.0};after={'ExifIFD:DateTimeOriginal':'2026:01:01 00:00:00','GPS:GPSLatitude':13.0,'XMP-exif:GPSLongitude':80.0}
        with patch.object(E,'embedded',side_effect=[after,before]),patch.object(E,'exif',return_value=('1 image files updated','')) as x:
            recovery.restore_embedded({},p,{'original_embedded_metadata':json.dumps(before)});self.assertIn('-XMP-exif:GPSLongitude=',x.call_args.args[1]);self.assertIn('-GPS:GPSLatitude=12.0',x.call_args.args[1])
