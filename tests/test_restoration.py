"""Regression tests for restoration."""
import unittest, tempfile, json, zipfile
from unittest.mock import patch
from pathlib import Path
import engine
from app import State, config
import unittest, tempfile, zipfile, io, json
import engine, app, preview_tools
import io,json,os,tempfile,unittest,uuid,zipfile
import app,engine,preview_tools,path_browser
import tempfile,unittest,uuid,json,zipfile,os
import app,engine,destination,preview_tools
import io, json, os, tempfile, unittest, uuid, zipfile
from PIL import Image
import app, engine, destination, preview_tools, native_picker
import unittest, tempfile, json, zipfile, shutil, os, sys, csv
import engine as E, journal, intelligence, recovery, analysis_tools, workers
from app import State,config


class EngineRestorationTests(unittest.TestCase):
    def test_zip_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); z1=base/'one.zip';z2=base/'two.zip';d=base/'report';d.mkdir();dest=base/'output'
            with zipfile.ZipFile(z1,'w') as z:z.writestr('Takeout/Photos/a.jpg',b'abc');z.writestr('../bad.jpg',b'bad')
            with zipfile.ZipFile(z2,'w') as z:z.writestr('Takeout/Photos/a.jpg.json',json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1747280000'}}))
            c=config({'sources':[str(z1),str(z2)],'output':str(dest),'embedded':False});engine.scan(d,c,State()); j=engine.read_csv(d/'plan.csv')[0]; self.assertFalse(dest.exists()); engine.extract(j);self.assertEqual(Path(j['path']).read_bytes(),b'abc'); self.assertRaises(FileExistsError,engine.extract,j)

    def test_ambiguity(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);src=base/'src';src.mkdir();out=base/'out';out.mkdir();(src/'a.jpg').write_bytes(b'a')
            for n in ('a.jpg.json','a.jpg.supplemental-metadata.json'):(src/n).write_text(json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1747280000'}}))
            engine.scan(out,config({'sources':[str(src)],'embedded':False}),State());self.assertEqual(engine.read_csv(out/'plan.csv'),[])

    def test_format_repair_resume_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'a.jpg'; src.write_bytes(b'png'); c={'repair_media':True}; j={'path':str(src)}
            b={'file_identity':engine.identity(src),'original_embedded_metadata':json.dumps({'File:FileType':'PNG'})}
            dst=src.with_suffix('.png'); dst.write_bytes(b'existing')
            with self.assertRaises(FileExistsError): engine.locate_media(c,j,b,True)
            self.assertEqual(src.read_bytes(),b'png'); self.assertEqual(dst.read_bytes(),b'existing'); dst.unlink()
            self.assertEqual(engine.locate_media(c,j,b,True),dst); self.assertFalse(src.exists()); self.assertEqual(dst.read_bytes(),b'png')
            self.assertEqual(engine.locate_media(c,j,b,True),dst)

    def test_date_rename_and_resume(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); src=base/'src'; src.mkdir(); out=base/'report'; out.mkdir()
            t=int(datetime(2025,5,20,1,0,tzinfo=timezone.utc).timestamp())
            names=['IMG_20240109_123.jpg','VID_20240109_123.mp4','VID_20240110_123.mp4','IMG_20250520_123.jpg','no-date.jpg']
            for i,n in enumerate(names):
                (src/n).write_bytes(bytes([i])*5)
                (src/(n+'.json')).write_text(json.dumps({'title':n,'photoTakenTime':{'timestamp':str(t)}}))
            (src/'VID_20250520_063000.mp4').write_bytes(b'existing')
            c=config({'sources':[str(src)],'embedded':False,'repair_media':False,'strict_filename':False,'rename_undated':True});c['allow_posix']=True
            engine.scan(out,c,State()); result=engine.apply(out,c,State())
            self.assertEqual(result['verified'],5)
            backup={Path(b['path']).name:b for b in engine.read_csv(out/'backup.csv')}
            self.assertRegex(Path(backup[names[0]]['planned_path']).name,r'^IMG_20250520_063000(?:_\d{3})?\.jpg$')
            for n in names[1:3]: self.assertRegex(Path(backup[n]['planned_path']).name,r'^VID_20250520_063000_\d{3}\.mp4$')
            self.assertEqual(len(set(b['planned_path'] for b in backup.values())),5)
            self.assertFalse((src/names[3]).exists()); self.assertFalse((src/names[4]).exists()); self.assertEqual((src/'VID_20250520_063000.mp4').read_bytes(),b'existing')
            self.assertEqual(engine.apply(out,c,State())['verified'],5)
            self.assertEqual(engine.undo(out,c,State())['undone'],5)

    def test_format_repair_and_date_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'IMG_20240101.jpg'; p.write_bytes(b'mov')
            c={'timezone':'UTC','repair_media':True,'rename_mismatch':True}; j={'path':str(p),'json_photo_taken_time':'1747699200'}
            b={'original_embedded_metadata':json.dumps({'File:FileType':'MOV'}),'file_identity':engine.identity(p)}
            dest=engine.reserve_name(c,j,b,set());self.assertEqual(dest.name,'VID_20250520_000000.mov')
            b['planned_path']=str(dest); self.assertEqual(engine.locate_media(c,j,b,True),dest);self.assertEqual(engine.locate_media(c,j,b),dest)

    def test_filename_date_rules(self):
        c={'timezone':'Asia/Kolkata','rename_mismatch':True};j={'path':'IMG_20250519.jpg','json_photo_taken_time':'1747699200'}
        self.assertTrue(engine.name_mismatch(c,j))
        j['path']='IMG_20250520123.jpg';self.assertTrue(engine.name_mismatch(c,j))
        j['path']='IMG_20250520_053000.jpg';self.assertFalse(engine.name_mismatch(c,j))
        j['path']='IMG_20250520_053000_001.jpg';self.assertFalse(engine.name_mismatch(c,j))
        j['path']='holiday.jpg';self.assertTrue(engine.name_mismatch(c,j))
        c['rename_undated']=False;self.assertFalse(engine.name_mismatch(c,j))
        j['path']='IMG_20250520.jpg';c['rename_time']=False;self.assertFalse(engine.name_mismatch(c,j))
        j['json_photo_taken_time']='';self.assertFalse(engine.name_mismatch(c,j))


class DefaultsAndDropRestorationTests(unittest.TestCase):
    def test_mismatch_defaults(self):
        c=app.config({'sources':[str(Path.cwd())]});self.assertFalse(c['force_rename']);self.assertTrue(c['rename_undated']);self.assertTrue(c['strict_filename'])
        j={'json_photo_taken_time':'1747699200'}
        for n,want in [('IMG_20250519.jpg',True),('IMG_20250520.jpg',False),('IMG_20250520_053000.jpg',False),('IMG_20250520_053001.jpg',True),('IMG_20250520123.jpg',False),('holiday.jpg',True),('VID_20250520.mp4',False)]:
            with self.subTest(n=n):self.assertEqual(engine.name_mismatch(c,dict(j,path=n)),want)
        self.assertTrue(engine.name_mismatch(dict(c,force_rename=True),dict(j,path='holiday.jpg')))


class SourceScopeAndCompletionRestorationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.src=self.root/'2012';self.src.mkdir();self.data=self.root/'data';self.data.mkdir()

    def report(self):
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();return sid,d

    def cfg(self,paths):return app.config({'sources':[str(p) for p in paths],'embedded':False,'repair_media':False,'workers':2})

    def test_scan_issue_category_and_counts(self):
        (self.src/'a.jpg').write_bytes(b'a');(self.src/'copy.jpg').write_bytes(b'a');(self.src/'a.jpg.json').write_text(json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1700000000'}}));(self.src/'orphan.jpg.json').write_text(json.dumps({'title':'orphan.jpg','photoTakenTime':{'timestamp':'1700000000'}}));sid,d=self.report();c=self.cfg([self.src]);engine.save_json(d/'config.json',c);q=engine.scan(d,c,app.State());self.assertEqual((q['media'],q['planned']),(2,1))
        with patch.object(app,'DATA',self.data):
            stats=app.files_view({'session':[sid]});self.assertEqual(stats['counts']['no_metadata'],1);self.assertEqual(stats['counts']['metadata_issues'],1);self.assertEqual(stats['counts']['errors'],0);self.assertEqual(stats['images'],2)


class DestinationAndStateRestorationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.data=self.root/'data';self.data.mkdir();self.out=self.root/'out';self.out.mkdir();self.z=self.root/'takeout.zip';self.raw=b'\xff\xd8\xff'+b'original image'+b'\xff\xd9'
        with zipfile.ZipFile(self.z,'w') as z:
            z.writestr('Photos/custom.jpg',self.raw);z.writestr('Photos/custom.jpg.json',json.dumps({'title':'custom.jpg','photoTakenTime':{'timestamp':'1700000000'}}))
        self.dest=self.out/'Photos'/'custom.jpg';self.dest.parent.mkdir()

    def cfg(self,**kw):
        c=app.config(dict(sources=[str(self.z)],output=str(self.out),embedded=False,repair_media=False,workers=1,**kw));c['allow_posix']=True;return c

    def report(self,c):
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();engine.save_json(d/'config.json',c);return sid,d

    def test_preflight_conflict_and_new_subfolder(self):
        self.dest.write_bytes(self.raw);(self.out/'other.txt').write_text('keep');r=destination.check(self.cfg());self.assertEqual((r['existing_files'],r['conflicts'],r['media']),(2,1,1));self.assertFalse(Path(r['suggested_output']).exists());self.assertFalse(destination.check(dict(self.cfg(),output=r['suggested_output']))['conflicts'])

    def test_preflight_inplace_and_overlap(self):
        self.assertFalse(destination.check(dict(self.cfg(),sources=[str(self.out)],output=''))['required']);
        with self.assertRaises(ValueError):destination.validate(dict(self.cfg(),sources=[str(self.z),str(self.out)],output=str(self.out/'nested')))

    def test_safe_reuse_and_rename(self):
        self.dest.write_bytes(self.raw);c=self.cfg(existing_policy='reuse');sid,d=self.report(c);q=engine.scan(d,c,app.State());self.assertEqual(q['planned'],1);j=engine.read_csv(d/'plan.csv')[0];self.assertEqual(j['reuse_existing'],'1');self.assertTrue(Path(j['proposed_path']).name.startswith('IMG_'));q=engine.apply(d,c,app.State());self.assertEqual(q['verified'],1);self.assertEqual(Path(j['proposed_path']).read_bytes(),self.raw)

    def test_reuse_rejects_changed_content(self):
        self.dest.write_bytes(b'x'*len(self.raw));c=self.cfg(existing_policy='reuse');sid,d=self.report(c);self.assertEqual(engine.scan(d,c,app.State())['planned'],0);self.assertEqual(self.dest.read_bytes(),b'x'*len(self.raw))

    def test_reuse_rechecks_before_apply(self):
        self.dest.write_bytes(self.raw);c=self.cfg(existing_policy='reuse');sid,d=self.report(c);self.assertEqual(engine.scan(d,c,app.State())['planned'],1);self.dest.write_bytes(b'z'*len(self.raw));self.assertEqual(engine.apply(d,c,app.State())['failed'],1);self.assertEqual(self.dest.read_bytes(),b'z'*len(self.raw))

    def test_skip_does_not_touch_existing(self):
        self.dest.write_bytes(self.raw);c=self.cfg(existing_policy='skip');sid,d=self.report(c);self.assertEqual(engine.scan(d,c,app.State())['planned'],0);self.assertEqual(engine.read_csv(d/'issues.csv')[0]['kind'],'existing_skipped');self.assertEqual(self.dest.read_bytes(),self.raw)
        with patch.object(app,'DATA',self.data):self.assertEqual(app.files_view({'session':[sid]})['counts']['skipped'],1)


class InventoryAndPickerRestorationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root=Path(t.name); self.data=self.root/'data'; self.data.mkdir(); self.out=self.root/'Py'; self.out.mkdir(); self.folder=self.root/'old'; self.folder.mkdir(); self.z=self.root/'takeout.zip'
        b=io.BytesIO(); im=Image.new('RGB',(40,32),'blue'); ex=im.getexif(); ex[36867]='2021:07:26 08:15:39'; im.save(b,'JPEG',exif=ex); self.raw=b.getvalue()
        with zipfile.ZipFile(self.z,'w') as z:
            z.writestr('Photos/a.jpg',self.raw); z.writestr('Photos/a.jpg.json',json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1700000000'}})); z.writestr('Photos/b.jpg',self.raw)
        self.addCleanup(patch.stopall); patch.object(app,'DATA',self.data).start()

    def cfg(self,src=None):return app.config(dict(sources=[str(src or self.z)],output=str(self.out),embedded=False,repair_media=False,workers=1))

    def scan(self,c):
        sid=str(uuid.uuid4()); d=self.data/sid; d.mkdir(); engine.save_json(d/'config.json',c); q=engine.scan(d,c,app.State()); return sid,d,q

    def test_unrelated_python_files(self):
        for n in ('fix_google_photos_date.py','Folder_automate_same_img_files.py'): (self.out/n).write_text('unchanged')
        (self.out/'a.jpg').write_bytes(self.raw)
        r=destination.check(self.cfg()); self.assertEqual(r['conflicts'],0); self.assertEqual(r['existing_files'],3); self.assertEqual(self.scan(self.cfg())[2]['planned'],1); self.assertEqual((self.out/'fix_google_photos_date.py').read_text(),'unchanged')

    def test_actual_path_conflict(self):
        p=self.out/'Photos';p.mkdir();(p/'a.jpg').write_bytes(self.raw); self.assertEqual(destination.check(self.cfg())['conflicts'],1)

    def test_parent_file_conflict(self):
        (self.out/'Photos').write_text('block'); r=destination.check(self.cfg()); self.assertEqual(r['conflicts'],2); self.assertEqual(r['unsafe'],2)


class JournalAndLibraryRestorationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name);self.src=self.root/'src';self.src.mkdir();self.d=self.root/'session';self.d.mkdir()

    def cfg(self,**kw):return dict(config(dict(sources=[str(self.src)],embedded=False,repair_media=False,**kw)),allow_posix=True)

    def media(self,name,content=b'example'):
        p=self.src/name;p.write_bytes(content); (self.src/(name+'.json')).write_text(json.dumps({'title':name,'photoTakenTime':{'timestamp':'1747699200'},'description':'description'}));return p

    def test_manual_match(self):
        p=self.media('a.jpg');q=self.src/'a.jpg.supplemental-metadata.json';q.write_text((self.src/'a.jpg.json').read_text());c=self.cfg(manual_matches={str(p):str(q)});E.scan(self.d,c,State());self.assertEqual(E.read_csv(self.d/'plan.csv')[0]['match_method'],'manual')
