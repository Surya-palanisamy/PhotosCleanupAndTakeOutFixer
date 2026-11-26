"""Regression tests for file browser."""
import json, tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch
import path_browser as B
import app
from io import BytesIO
import unittest, tempfile, zipfile, io, json
import engine, app, preview_tools
import io,json,os,tempfile,unittest,uuid,zipfile
import app,engine,preview_tools,path_browser
import tempfile,unittest,uuid,json,zipfile,os
import app,engine,destination,preview_tools
import io, json, os, tempfile, unittest, uuid, zipfile
from PIL import Image
import app, engine, destination, preview_tools, native_picker


class PathBrowserFileBrowserTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root=Path(t.name)
        (self.root/'Folder').mkdir(); (self.root/'Photo.jpg').write_bytes(b'a'); (self.root/'one.ZIP').write_bytes(b'123'); (self.root/'two.zip').write_bytes(b'12')

    def test_filter_modes(self):
        self.assertEqual([e['name'] for e in B.browse(str(self.root),'folder')['entries']],['Folder'])
        self.assertEqual([e['name'] for e in B.browse(str(self.root),'zip')['entries']],['Folder','one.ZIP','two.zip'])
        self.assertEqual(B.browse(str(self.root),'view','photo')['entries'][0]['size'],1)
        self.assertEqual(B.browse(str(self.root),'zip')['parent'],str(self.root.parent))

    def test_page(self):
        with patch.object(B,'PAGE_SIZE',2):
            self.assertEqual(B.browse(str(self.root),'view')['total'],4)
            self.assertEqual(len(B.browse(str(self.root),'view',offset=2)['entries']),2)

    def test_invalid_paths(self):
        with self.assertRaises(ValueError): B.browse('relative','zip')
        with self.assertRaises(ValueError): B.browse(str(self.root),'bad')
        with self.assertRaises(OSError): B.browse(str(self.root/'missing'))

    def test_saved_folder(self):
        self.assertEqual(B.session_folder({'sources':[str(self.root/'one.ZIP')],'output':str(self.root/'Folder')}),str(self.root/'Folder'))
        self.assertEqual(B.session_folder({'sources':[str(self.root)]}),str(self.root))
        with self.assertRaises(ValueError): B.session_folder({'sources':[str(self.root/'one.ZIP')],'output':str(self.root/'missing')})

    def test_handler_auth_and_browse(self):
        from urllib.parse import urlencode
        h=app.Handler.__new__(app.Handler); h.path='/api/browse?'+urlencode({'path':str(self.root),'mode':'zip'}); h.headers={'Host':f'{app.ADDRESS}:{app.PORT}','x-takeout-token':'bad'}; calls=[];h.send=lambda *args,**kwargs:calls.append(args)
        h.do_GET();self.assertEqual(calls[-1][0],403)
        h.headers['x-takeout-token']=app.TOKEN;h.do_GET();self.assertEqual(calls[-1][0],200);self.assertEqual(calls[-1][1]['total'],3)
        h.path='/api/pick/zip';h.rfile=BytesIO(b'{}');h.headers['Content-Length']='2'
        with patch.object(app.native_picker,'choose',return_value={'supported':True,'paths':[str(self.root/'one.ZIP')]}):
            h.do_POST();self.assertEqual(calls[-1][0],200);self.assertEqual(calls[-1][1]['paths'],[str(self.root/'one.ZIP')])


class DefaultsAndDropFileBrowserTests(unittest.TestCase):
    def test_resolve_drop(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); (p/'photos').mkdir(); (p/'takeout.zip').write_bytes(b'abc')
            self.assertEqual(preview_tools.resolve_drop(tmp,[{'name':'photos','kind':'folder'},{'name':'takeout.zip','kind':'zip','size':3}]),[str(p/'photos'),str(p/'takeout.zip')])
            for item in [{'name':'../takeout.zip','kind':'zip','size':3},{'name':'takeout.zip','kind':'zip','size':4}]:
                with self.assertRaises(ValueError):preview_tools.resolve_drop(tmp,[item])

    def test_real_zip_thumbnail(self):
        try:from PIL import Image
        except ImportError:self.skipTest('Pillow optional')
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'takeout.zip';buf=io.BytesIO();Image.new('RGB',(300,200),'red').save(buf,'PNG')
            with zipfile.ZipFile(p,'w') as z:z.writestr('photo.png',buf.getvalue())
            j={'source':str(p),'member':'photo.png','zip_index':0,'archive_mtime_ns':p.stat().st_mtime_ns}
            with Image.open(io.BytesIO(preview_tools.picture(j,None))) as im:self.assertEqual(im.size,(96,64));self.assertGreater(im.getpixel((1,1))[0],240)
            self.assertFalse((Path(tmp)/'photo.png').exists())


class SourceScopeAndCompletionFileBrowserTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.src=self.root/'2012';self.src.mkdir();self.data=self.root/'data';self.data.mkdir()

    def test_path_prefix_normalization(self):
        self.assertEqual(engine.ordinary_path(r'\\?\D:\Takeout\a.jpg'),r'D:\Takeout\a.jpg');self.assertEqual(engine.ordinary_path(r'\\?\UNC\server\share\a.jpg'),r'\\server\share\a.jpg');self.assertEqual(engine.ordinary_path(r'\\?\GLOBALROOT\Device'),r'\\?\GLOBALROOT\Device')

    def test_drop_unique_sample_and_ambiguous(self):
        z=self.root/'takeout.zip';z.write_bytes(b'archive data'*10000);item={'name':z.name,'kind':'zip','size':z.stat().st_size,'fingerprint':preview_tools.sample_fingerprint(z)}
        with patch.object(path_browser,'roots',return_value=[]):
            r=preview_tools.find_drop([item],[str(z)]);self.assertEqual(r['paths'],[str(z)]);self.assertEqual(r['unresolved'],[])
            other=self.root/'other';other.mkdir();copy=other/z.name;copy.write_bytes(z.read_bytes());r=preview_tools.find_drop([item],[str(z),str(copy)]);self.assertFalse(r['paths']);self.assertEqual(r['unresolved'],[item])
            copy.write_bytes(b'x'*z.stat().st_size);r=preview_tools.find_drop([item],[str(z),str(copy)]);self.assertEqual(r['paths'],[str(z)])
            with self.assertRaises(ValueError):preview_tools.resolve_drop(str(other),[item])
            folder={'name':'2012','kind':'folder'};self.assertEqual(preview_tools.find_drop([folder],[str(self.root)])['unresolved'],[folder])


class DestinationAndStateFileBrowserTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.data=self.root/'data';self.data.mkdir();self.out=self.root/'out';self.out.mkdir();self.z=self.root/'takeout.zip';self.raw=b'\xff\xd8\xff'+b'original image'+b'\xff\xd9'
        with zipfile.ZipFile(self.z,'w') as z:
            z.writestr('Photos/custom.jpg',self.raw);z.writestr('Photos/custom.jpg.json',json.dumps({'title':'custom.jpg','photoTakenTime':{'timestamp':'1700000000'}}))
        self.dest=self.out/'Photos'/'custom.jpg';self.dest.parent.mkdir()

    def cfg(self,**kw):
        c=app.config(dict(sources=[str(self.z)],output=str(self.out),embedded=False,repair_media=False,workers=1,**kw));c['allow_posix']=True;return c

    def report(self,c):
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();engine.save_json(d/'config.json',c);return sid,d

    def test_page_size_30(self):
        c=self.cfg();sid,d=self.report(c);rows=[]
        for i in range(1001):rows.append(dict(id=i+1,path=str(self.out/f'{i:04d}.jpg'),source=str(self.out/f'{i:04d}.jpg'),size=10,relative_path=f'{i:04d}.jpg'))
        engine.append(d/'plan.csv',engine.PLAN,rows)
        with patch.object(app,'DATA',self.data):
            a=app.files_view({'session':[sid]});b=app.files_view({'session':[sid],'page':['2']});last=app.files_view({'session':[sid],'page':['34']});self.assertEqual((len(a['rows']),len(b['rows']),len(last['rows']),a['total']),(30,30,11,1001));self.assertNotEqual(a['rows'][0]['id'],b['rows'][0]['id'])


class InventoryAndPickerFileBrowserTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root=Path(t.name); self.data=self.root/'data'; self.data.mkdir(); self.out=self.root/'Py'; self.out.mkdir(); self.folder=self.root/'old'; self.folder.mkdir(); self.z=self.root/'takeout.zip'
        b=io.BytesIO(); im=Image.new('RGB',(40,32),'blue'); ex=im.getexif(); ex[36867]='2021:07:26 08:15:39'; im.save(b,'JPEG',exif=ex); self.raw=b.getvalue()
        with zipfile.ZipFile(self.z,'w') as z:
            z.writestr('Photos/a.jpg',self.raw); z.writestr('Photos/a.jpg.json',json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1700000000'}})); z.writestr('Photos/b.jpg',self.raw)
        self.addCleanup(patch.stopall); patch.object(app,'DATA',self.data).start()

    def cfg(self,src=None):return app.config(dict(sources=[str(src or self.z)],output=str(self.out),embedded=False,repair_media=False,workers=1))

    def scan(self,c):
        sid=str(uuid.uuid4()); d=self.data/sid; d.mkdir(); engine.save_json(d/'config.json',c); q=engine.scan(d,c,app.State()); return sid,d,q

    def test_folder_no_json_previews_and_metadata(self):
        p=self.folder/'a.jpg'; p.write_bytes(self.raw); before=p.stat().st_mtime_ns
        sid,d,q=self.scan(self.cfg(self.folder)); self.assertEqual((q['planned'],q['issues'],q['no_metadata']),(0,0,1)); r=app.files_view({'session':[sid]}); self.assertEqual((r['total'],r['size'],r['counts']['no_metadata']),(1,len(self.raw),1)); x=r['rows'][0]; self.assertTrue(x['id'].startswith('media-')); j,_,_=app.detail(sid,x['id']); media=app.preview_path(sid,x['id']); self.assertEqual(media,p); self.assertTrue(preview_tools.picture(j,media).startswith(b'\xff\xd8')); m=preview_tools.metadata(j,media,self.cfg(self.folder)); self.assertEqual(m['date_taken'],'2021:07:26 08:15:39'); self.assertEqual(m['size'],len(self.raw)); self.assertEqual(p.read_bytes(),self.raw); self.assertEqual(p.stat().st_mtime_ns,before)

    def test_zip_mixed_with_missing_json(self):
        sid,d,q=self.scan(self.cfg()); self.assertEqual((q['planned'],q['no_metadata'],q['media']),(1,1,2)); r=app.files_view({'session':[sid]}); self.assertEqual(r['total'],2); self.assertEqual(r['size'],2*len(self.raw)); x=next(x for x in r['rows'] if x['outcome']=='no_metadata'); j,_,_=app.detail(sid,x['id']); self.assertTrue(preview_tools.picture(j,None).startswith(b'\xff\xd8')); self.assertEqual(preview_tools.metadata(j,None,self.cfg())['date_taken'],'2021:07:26 08:15:39'); self.assertEqual(q['archive_bytes'],self.z.stat().st_size)

    def test_picker_nonwindows_contract(self):
        with patch.object(native_picker.os,'name','posix'): self.assertEqual(native_picker.choose('zip'),{'supported':False,'paths':[]}); self.assertRaises(ValueError,native_picker.choose,'bad')
