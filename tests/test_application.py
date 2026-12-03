"""Regression tests for application."""
import unittest, tempfile, zipfile, io, json
from pathlib import Path
import engine, app, preview_tools
import io, json, os, tempfile, unittest, zipfile
from unittest.mock import patch
import app, analysis_tools, engine, exif_setup, path_browser
import io,json,os,tempfile,unittest,uuid,zipfile
import app,engine,preview_tools,path_browser
import tempfile,unittest,uuid,json,zipfile,os
import app,engine,destination,preview_tools
import io, json, os, tempfile, unittest, uuid, zipfile
from PIL import Image
import app, engine, destination, preview_tools, native_picker
import tempfile, unittest, json, os, re
import engine as E, jpeg_safety as J, app, journal
try:
    from PIL import Image
except ImportError: Image=None
import tempfile, unittest, zipfile, hashlib, io, os
import app, engine, duplicate_tools as D, portable_exif as P, exif_setup


class DefaultsAndDropApplicationTests(unittest.TestCase):
    def test_no_demo_code(self):
        s=(Path(app.ROOT)/'web/index.html').read_text(); self.assertNotIn('window.fetch=',s);self.assertNotIn('samplePhotos',s);self.assertIn('id="dropZone"',s);self.assertIn("'resources'",s);self.assertIn('7000',s)


class ArchiveReportsAndExifApplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.d=self.root/'report';self.d.mkdir()

    def test_approved_ui_kept(self):
        s=(app.ROOT/'web/index.html').read_text();self.assertIn('id="dropZone"',s);self.assertIn('id="toolResult"',s);self.assertIn('id="exifSetup"',s);self.assertIn('id="toastStack"',s);self.assertIn('7000',s);self.assertIn('sideCannons',s);self.assertNotIn('window.fetch=',s)


class SourceScopeAndCompletionApplicationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.src=self.root/'2012';self.src.mkdir();self.data=self.root/'data';self.data.mkdir()

    def report(self):
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();return sid,d

    def cfg(self,paths):return app.config({'sources':[str(p) for p in paths],'embedded':False,'repair_media':False,'workers':2})

    def test_completion_event_retained_after_fast_job(self):
        sid,d=self.report();engine.save_json(d/'config.json',self.cfg([self.src]));state=app.State();state.busy=True;state.p.update(session=sid,run_id='unique-id',action='apply')
        with patch.object(app,'DATA',self.data),patch.object(app,'S',state),patch.object(engine,'apply',return_value={'verified':2,'failed':0,'issues':1}):app.job(sid,'apply',None)
        snap=state.snapshot();self.assertFalse(snap['busy']);self.assertEqual(snap['completions'],[{'run_id':'unique-id','session':sid,'action':'apply','phase':'Finished with issues','verified':2,'failed':0}]);self.assertEqual(json.loads((d/'summary.json').read_text())['run_id'],'unique-id')

    def test_ui_integration_contract(self):
        s=(app.ROOT/'web/index.html').read_text();self.assertIn("options.scope=$('duplicateScope').value",s);self.assertIn('r.completions',s);self.assertIn('scanDone?100',s);self.assertIn("browseRequest('find-drop'",s);self.assertIn('id="newRestoration"',s);self.assertNotIn('window.fetch=',s)


class DestinationAndStateApplicationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.data=self.root/'data';self.data.mkdir();self.out=self.root/'out';self.out.mkdir();self.z=self.root/'takeout.zip';self.raw=b'\xff\xd8\xff'+b'original image'+b'\xff\xd9'
        with zipfile.ZipFile(self.z,'w') as z:
            z.writestr('Photos/custom.jpg',self.raw);z.writestr('Photos/custom.jpg.json',json.dumps({'title':'custom.jpg','photoTakenTime':{'timestamp':'1700000000'}}))
        self.dest=self.out/'Photos'/'custom.jpg';self.dest.parent.mkdir()

    def cfg(self,**kw):
        c=app.config(dict(sources=[str(self.z)],output=str(self.out),embedded=False,repair_media=False,workers=1,**kw));c['allow_posix']=True;return c

    def report(self,c):
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();engine.save_json(d/'config.json',c);return sid,d

    def test_clear_archive_restore(self):
        sid,d=self.report(self.cfg());(d/'backup.csv').write_text('backup');(d/'journal.sqlite').write_bytes(b'journal');state=app.State();state.p['session']=sid;state.completions.append({'run_id':'old'});self.dest.write_bytes(self.raw)
        with patch.object(app,'DATA',self.data),patch.object(app,'S',state):
            app.reset_data('current');self.assertFalse(state.p['session']);self.assertFalse(state.completions);self.assertEqual(len(app.history()),1);app.reset_data('history');self.assertFalse(app.history());self.assertEqual((self.data/'recovery_archive'/sid/'backup.csv').read_text(),'backup');app.reset_data('restore_history');self.assertEqual(len(app.history()),1);self.assertEqual((d/'journal.sqlite').read_bytes(),b'journal');self.assertEqual(self.dest.read_bytes(),self.raw)

    def test_reset_busy_and_preferences(self):
        state=app.State();state.busy=True;(self.data/'settings.json').write_text('{}')
        with patch.object(app,'DATA',self.data),patch.object(app,'S',state):
            with self.assertRaises(ValueError):app.reset_data('all')
            state.busy=False;app.reset_data('preferences');self.assertFalse((self.data/'settings.json').exists())

    def test_ui_contract(self):
        s=(app.ROOT/'web/index.html').read_text();self.assertIn("let celebrationMode='always'",s);self.assertIn("celebrationMode==='system'&&matchMedia",s);self.assertIn('IntersectionObserver',s);self.assertIn('filePage*30',s);self.assertNotIn('if(!selected&&rows.length)selected=rows[0].id',s);self.assertIn('destination-check',s)


class InventoryAndPickerApplicationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root=Path(t.name); self.data=self.root/'data'; self.data.mkdir(); self.out=self.root/'Py'; self.out.mkdir(); self.folder=self.root/'old'; self.folder.mkdir(); self.z=self.root/'takeout.zip'
        b=io.BytesIO(); im=Image.new('RGB',(40,32),'blue'); ex=im.getexif(); ex[36867]='2021:07:26 08:15:39'; im.save(b,'JPEG',exif=ex); self.raw=b.getvalue()
        with zipfile.ZipFile(self.z,'w') as z:
            z.writestr('Photos/a.jpg',self.raw); z.writestr('Photos/a.jpg.json',json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1700000000'}})); z.writestr('Photos/b.jpg',self.raw)
        self.addCleanup(patch.stopall); patch.object(app,'DATA',self.data).start()

    def cfg(self,src=None):return app.config(dict(sources=[str(src or self.z)],output=str(self.out),embedded=False,repair_media=False,workers=1))

    def scan(self,c):
        sid=str(uuid.uuid4()); d=self.data/sid; d.mkdir(); engine.save_json(d/'config.json',c); q=engine.scan(d,c,app.State()); return sid,d,q

    def test_separate_sessions(self):
        for i in range(35): (self.folder/f'{i}.jpg').write_bytes(self.raw)
        a,_,q=self.scan(self.cfg(self.folder)); b,_,r=self.scan(self.cfg()); self.assertEqual((q['media'],r['media']),(35,2)); self.assertEqual(len(app.files_view({'session':[a]})['rows']),30); self.assertEqual(app.files_view({'session':[b]})['total'],2); self.assertEqual(app.files_view({'session':[a]})['total'],35)

    def test_ui_contract(self):
        s=(app.ROOT/'web/index.html').read_text(); self.assertNotIn('id="gpsTimezone"',s); self.assertNotIn('id="separateMissing"',s); self.assertIn('if(!r.conflicts)return c;',s); self.assertIn("if(action==='scan')clearSourceForm()",s); self.assertIn("id=\"clearSources\"",s); self.assertIn("fetch('/api/pick/'+kind",s); self.assertIn("startsWith('media-')",s)


class SafeJpegAndRetryApplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.d=self.root/'run';self.d.mkdir(); self.p=self.root/'a.jpg'
        self.c=dict(app.config(dict(sources=[str(self.root)],embedded=True,location=False,repair_media=True)),allow_posix=True,timezone='UTC')
        self.j=dict(id='1',path=str(self.p),target_timestamp='1747280000',json_latitude='',json_longitude='',json_altitude='',_session=str(self.d))

    def test_ui_and_routes(self):
        html=(app.ROOT/'web/index.html').read_text();py=(app.ROOT/'app.py').read_text()
        self.assertIn('id="retryFailed"',html);self.assertIn('id="warningCount"',html);self.assertIn("start('retry_failed')",html);self.assertIn('__APP_VERSION__',html);self.assertIn("elif action=='retry_failed'",py)


class ContentHashAndPortableToolApplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.src=self.root/'photos';self.src.mkdir();self.idx=0

    def test_ui(self):
        text=(app.ROOT/'web/index.html').read_text();self.assertIn('id="duplicateMode"',text);self.assertIn('id="exifInstall"',text);self.assertIn('pair-metadata?',text);self.assertIn('__APP_VERSION__',text)


class ReleaseVersionTests(unittest.TestCase):
    def test_served_version_matches_release(self):
        from version import VERSION
        h=app.Handler.__new__(app.Handler)
        h.path='/'
        h.headers={'Host':f'{app.ADDRESS}:{app.PORT}'}
        calls=[]
        h.send=lambda *args,**kwargs:calls.append(args)
        h.do_GET()
        self.assertEqual(calls[-1][0],200)
        html=calls[-1][1]
        self.assertIn(f'<title>Takeout Manager V{VERSION}</title>',html)
        self.assertIn(f'Google &amp; Ente Photos · V{VERSION}</small>',html)
        self.assertNotIn('__APP_VERSION__',html)
