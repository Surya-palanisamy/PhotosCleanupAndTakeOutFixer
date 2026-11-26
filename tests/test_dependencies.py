"""Regression tests for dependencies."""
import io, json, os, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
import app, analysis_tools, engine, exif_setup, path_browser
import tempfile, unittest, zipfile, hashlib, io, os
from PIL import Image
import app, engine, duplicate_tools as D, portable_exif as P, exif_setup
import unittest, tempfile, json, zipfile, shutil, os, sys, csv
import engine as E, journal, intelligence, recovery, analysis_tools, workers
from app import State,config


class ArchiveReportsAndExifDependenciesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.d=self.root/'report';self.d.mkdir()

    def test_exif_picker(self):
        for n in ('exiftool.exe','other.exe','exiftool(-k).exe'):(self.root/n).touch()
        names={r['name'] for r in path_browser.browse(str(self.root),'exif')['entries']};self.assertIn('exiftool.exe',names);self.assertNotIn('other.exe',names)
        with self.assertRaises(ValueError):exif_setup.validate(str(self.root/'exiftool(-k).exe'))

    def test_exif_persist_and_validation(self):
        p=self.root/'exiftool.exe';p.touch()
        with patch('exif_setup.subprocess.run') as run:
            run.return_value.returncode=0;run.return_value.stdout='13.62\n';run.return_value.stderr='';r=exif_setup.validate(str(p));self.assertEqual(r['version'],'13.62');exif_setup.remember(self.d,r['path']);self.assertEqual(exif_setup.detect(self.root,self.d)['path'],str(p));run.return_value.stdout='bad';self.assertRaises(ValueError,exif_setup.validate,str(p))


class ContentHashAndPortableToolDependenciesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.src=self.root/'photos';self.src.mkdir();self.idx=0

    def test_portable_detection(self):
        p=self.root/'tools'/'exiftool';p.mkdir(parents=True);(p/'exiftool.exe').touch()
        with patch('exif_setup.validate',return_value=dict(path=str(p/'exiftool.exe'),version='13.64',available=True)):
            self.assertEqual(exif_setup.detect(self.root,self.src)['origin'],'portable')

    def test_checksum_rejection(self):
        z=self.root/'fake.zip';z.write_bytes(b'bad bytes')
        with patch('portable_exif.supported',return_value=True):
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):P.install(self.root,z)
        self.assertFalse((self.root/'tools'/'exiftool').exists())

    def test_verified_archive_install(self):
        z=self.root/'fixture.zip';prefix='exiftool-'+P.VERSION+'_64/'
        with zipfile.ZipFile(z,'w') as f:
            f.writestr(prefix+'exiftool(-k).exe',b'fixture');f.writestr(prefix+'exiftool_files/license.txt','fixture notice')
        def verify(path):return dict(available=True,path=path,version=P.VERSION)
        with patch('portable_exif.supported',return_value=True),patch('portable_exif.SHA256',hashlib.sha256(z.read_bytes()).hexdigest()),patch('exif_setup.validate',side_effect=verify):
            result=P.install(self.root,z)
        self.assertEqual(result['origin'],'portable');self.assertTrue(Path(result['path']).is_file());self.assertTrue((Path(result['path']).parent/'exiftool_files'/'license.txt').is_file())


class JournalAndLibraryDependenciesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name);self.src=self.root/'src';self.src.mkdir();self.d=self.root/'session';self.d.mkdir()

    @unittest.skipIf(os.name=='nt','Fake executable test is POSIX-only')
    def test_persistent_protocol(self):
        p=self.root/'fake-exif';p.write_text('#!'+sys.executable+'\n'+'''import sys
args=[]
for line in sys.stdin:
 line=line.rstrip('\\r\\n')
 if line.startswith('-execute'):
  print('result',flush=True)
  marker=args[args.index('-echo4')+1].replace('${status}','0')
  print(marker,file=sys.stderr,flush=True)
  print('{ready'+line[8:]+'}',flush=True)
  args=[]
 elif line=='False':break
 else:args.append(line)
''');p.chmod(0o755)
        try:
            self.assertEqual(workers.run(str(p),['-j'],self.src/'a.jpg')[0],0);first=workers._local.worker.p.pid;self.assertEqual(workers.run(str(p),['-j'],self.src/'b.jpg')[0],0);self.assertEqual(workers._local.worker.p.pid,first)
        finally:workers.close()


class ExifExecutionConsentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.data=self.root/'data';self.data.mkdir()
        self.exe=self.root/'exiftool.exe';self.exe.write_bytes(b'trusted test fixture')
        exif_setup.revoke();self.addCleanup(exif_setup.revoke)
        self.mock=patch('exif_setup.subprocess.run').start();self.addCleanup(patch.stopall)
        self.mock.return_value.returncode=0;self.mock.return_value.stdout='13.64\n';self.mock.return_value.stderr=''
        patch.object(app,'ROOT',self.root).start();patch.object(app,'DATA',self.data).start();patch.object(app,'S',app.State()).start()

    def request(self,path,body=None):
        h=app.Handler.__new__(app.Handler);h.path=path
        raw=json.dumps(body).encode() if body is not None else b''
        h.headers={'Host':f'{app.ADDRESS}:{app.PORT}','x-takeout-token':app.TOKEN,'Content-Length':str(len(raw))}
        h.rfile=io.BytesIO(raw);calls=[];h.send=lambda *a,**k:calls.append(a)
        (h.do_GET if body is None else h.do_POST)();return calls[-1]

    def test_discovery_and_saved_path_never_execute(self):
        exif_setup.remember(self.data,str(self.exe))
        code,status=self.request('/api/exiftool');self.assertEqual(code,200);self.assertTrue(status['found']);self.assertFalse(status['available']);self.mock.assert_not_called()

    def test_missing_or_false_permission_is_rejected(self):
        for value in (None,False,'true',1):
            self.assertEqual(self.request('/api/exiftool',{'path':str(self.exe),'allow_execution':value})[0],400)
        self.mock.assert_not_called()

    def test_allow_and_revoke_and_remember(self):
        code,status=self.request('/api/exiftool',{'path':str(self.exe),'allow_execution':True,'remember':True});self.assertEqual(code,200);self.assertTrue(status['permission']);self.mock.assert_called_once()
        self.assertTrue(self.request('/api/exiftool')[1]['permission']);self.mock.assert_called_once()
        self.assertEqual(exif_setup.require(str(self.exe)),str(self.exe))
        self.assertEqual(self.request('/api/exiftool-revoke',{})[0],200)
        self.assertFalse(self.request('/api/exiftool')[1]['permission']);self.assertEqual(exif_setup.saved(self.data),str(self.exe));self.mock.assert_called_once()

    def test_modified_executable_requires_new_permission(self):
        exif_setup.grant(str(self.exe));self.exe.write_bytes(b'replacement fixture, different length')
        self.assertFalse(exif_setup.status(str(self.exe))['permission']);self.assertRaises(ValueError,exif_setup.require,str(self.exe));self.mock.assert_called_once()

    def test_download_requires_both_permissions(self):
        with patch('portable_exif.install') as install:
            for body in ({},{'allow_execution':True},{'allow_download':True}):self.assertEqual(self.request('/api/exiftool-install',body)[0],400)
            install.assert_not_called();self.mock.assert_not_called()

    def test_embedded_scan_requires_consent_before_job_starts(self):
        body={'action':'scan','config':{'sources':[str(self.root)],'exiftool':str(self.exe),'embedded':True},'options':{'verified_exiftool':str(self.exe)}}
        with patch('app.threading.Thread') as thread:
            self.assertEqual(self.request('/api/start',body)[0],400);thread.assert_not_called();self.mock.assert_not_called()
            exif_setup.grant(str(self.exe));self.assertEqual(self.request('/api/start',body)[0],200);thread.assert_called_once()

    def test_filesystem_only_scan_without_consent(self):
        body={'action':'scan','config':{'sources':[str(self.root)],'exiftool':str(self.exe),'embedded':False}}
        with patch('app.threading.Thread') as thread:
            self.assertEqual(self.request('/api/start',body)[0],200);thread.assert_called_once();self.mock.assert_not_called()

    def test_preview_without_permission_uses_pillow(self):
        p=self.root/'image.jpg';im=Image.new('RGB',(12,8));ex=im.getexif();ex[36867]='2021:07:26 08:15:39';im.save(p,exif=ex)
        import preview_tools
        result=preview_tools.metadata({'size':p.stat().st_size},p,{'exiftool':str(self.exe)})
        self.assertEqual(result['date_taken'],'2021:07:26 08:15:39');self.mock.assert_not_called()

    def test_worker_invocation_checks_permission(self):
        c={'exiftool':str(self.exe),'_require_exif_permission':True,'_exiftool_allowed':True}
        with patch('workers.run',return_value=(0,'ok','')) as run:
            self.assertRaises(ValueError,engine.exif,c,['-ver'],self.root/'a.jpg');run.assert_not_called()
            exif_setup.grant(str(self.exe));self.assertEqual(engine.exif(c,['-ver'],self.root/'a.jpg'),('ok',''));run.assert_called_once()
            exif_setup.revoke();self.assertRaises(ValueError,engine.exif,c,['-ver'],self.root/'a.jpg');self.assertEqual(run.call_count,1)

    def test_filesystem_only_actual_scan_skips_optional_exiftool(self):
        src=self.root/'photos';src.mkdir();p=src/'a.jpg';Image.new('RGB',(12,8)).save(p)
        (src/'a.jpg.json').write_text(json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1700000000'}}))
        import uuid
        sid=str(uuid.uuid4());c=app.config({'sources':[str(src)],'embedded':False,'exiftool':str(self.exe),'repair_media':True,'workers':1})
        with patch('workers.run') as run:
            app.job(sid,'scan',c);run.assert_not_called();self.mock.assert_not_called()
        summary=json.loads((self.data/sid/'summary.json').read_text());self.assertEqual(summary['planned'],1);self.assertEqual(summary['phase'],'Finished')

    def test_saved_embedded_plan_cannot_bypass_consent(self):
        import uuid
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();engine.save_json(d/'config.json',{'embedded':True,'exiftool':str(self.exe)});(d/'plan.csv').write_text('id\n1\n')
        body={'action':'apply','session':sid,'options':{'verified_exiftool':str(self.exe),'allow_execution':True}}
        with patch('app.threading.Thread') as thread:
            code,message,*_=self.request('/api/start',body);self.assertEqual(code,400);self.assertIn('permission required',message);thread.assert_not_called();self.mock.assert_not_called()
