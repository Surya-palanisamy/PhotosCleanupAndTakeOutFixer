"""Regression tests for duplicates."""
import unittest, tempfile, json, zipfile
from unittest.mock import patch
from pathlib import Path
import engine
from app import State, config
import io, json, os, tempfile, unittest, zipfile
import app, analysis_tools, engine, exif_setup, path_browser
import io,json,os,tempfile,unittest,uuid,zipfile
import app,engine,preview_tools,path_browser
import tempfile, unittest, zipfile, hashlib, io, os
from PIL import Image
import app, engine, duplicate_tools as D, portable_exif as P, exif_setup
import unittest, tempfile, json, zipfile, shutil, os, sys, csv
import engine as E, journal, intelligence, recovery, analysis_tools, workers
from app import State,config


class EngineDuplicatesTests(unittest.TestCase):
    def test_scan_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); src=base/'source'; src.mkdir(); out=base/'report';out.mkdir()
            (src/'a.jpg').write_bytes(b'test'); (src/'a-edited.jpg').write_bytes(b'test')
            (src/'a.jpg.supplemental-metad.json').write_text(json.dumps({'title':'a.jpg','photoTakenTime':{'timestamp':'1747280000'},'geoData':{'latitude':13.1,'longitude':80.2},'geoDataExif':{'latitude':12.1,'longitude':77.2}}))
            # edited matching needs an exact original sidecar; test that separately
            (src/'b.jpg').write_bytes(b'test2'); (src/'b-edited.jpg').write_bytes(b'test2'); (src/'b.jpg.json').write_text(json.dumps({'title':'b.jpg','photoTakenTime':{'timestamp':'1747280000'}}))
            c=config({'sources':[str(src)],'embedded':False}); s=State(); engine.scan(out,c,s)
            rows=engine.read_csv(out/'plan.csv'); self.assertEqual(len(rows),4); self.assertEqual(next(r for r in rows if r['path'].endswith('a.jpg'))['json_latitude'],'13.1'); self.assertEqual(next(r for r in rows if r['path'].endswith('b-edited.jpg'))['match_method'],'edited')
            engine.duplicates(out,c,s); self.assertEqual(len(engine.read_csv(out/'duplicates.csv')),4)


class ArchiveReportsAndExifDuplicatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.d=self.root/'report';self.d.mkdir()

    def archive(self):
        z=self.root/'takeout.zip'
        with zipfile.ZipFile(z,'w') as f:
            f.writestr('a.jpg',b'\xff\xd8\xff'+b'x'*100+b'\xff\xd9');f.writestr('b.jpg',b'\xff\xd8\xff'+b'x'*100+b'\xff\xd9');f.writestr('c.png',b'\x89PNG\r\n\x1a\n')
        return z

    def cfg(self,z): return app.config({'sources':[str(z)],'workers':4,'embedded':False})

    def test_duplicate_summary(self):
        q=engine.duplicates(self.d,self.cfg(self.archive()),app.State());self.assertEqual(q['media'],3);self.assertEqual(q['duplicate_files'],2);self.assertEqual(q['duplicate_groups'],1);self.assertEqual(q['reclaimable_bytes'],105)


class SourceScopeAndCompletionDuplicatesTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.src=self.root/'2012';self.src.mkdir();self.data=self.root/'data';self.data.mkdir()

    def report(self):
        sid=str(uuid.uuid4());d=self.data/sid;d.mkdir();return sid,d

    def cfg(self,paths):return app.config({'sources':[str(p) for p in paths],'embedded':False,'repair_media':False,'workers':2})

    def images(self):
        try:from PIL import Image
        except ImportError:self.skipTest('Pillow optional')
        buf=io.BytesIO();Image.new('RGB',(200,100),'red').save(buf,'JPEG');raw=buf.getvalue()
        (self.src/'original.jpg').write_bytes(raw);(self.src/'renamed-copy.jpg').write_bytes(raw);(self.src/'unique.jpg').write_bytes(b'other media')
        return raw

    def test_independent_duplicate_scope_and_counts(self):
        raw=self.images();z=self.root/'original.zip'
        with zipfile.ZipFile(z,'w') as f:f.writestr('original.jpg',raw)
        c=app.duplicate_sources(self.cfg([self.src]),'folder');self.assertEqual(c['output'],'');self.assertEqual(c['sources'],[str(self.src)])
        sid,d=self.report();q=engine.duplicates(d,c,app.State());self.assertEqual((q['media'],q['duplicate_files'],q['duplicate_groups'],q['extra_copies']),(3,2,1,1));self.assertEqual(q['reclaimable_bytes'],len(raw))
        with self.assertRaises(ValueError):app.duplicate_sources(self.cfg([self.src,z]),'folder')
        with self.assertRaises(ValueError):app.duplicate_sources(self.cfg([self.src,z]),'zip')
        sid,d=self.report();q=engine.duplicates(d,app.duplicate_sources(self.cfg([self.src,z]),'all'),app.State());self.assertEqual((q['media'],q['duplicate_files'],q['duplicate_groups'],q['extra_copies']),(4,3,1,2))

    def test_overlapping_directories_not_double_counted(self):
        self.images();sid,d=self.report();q=engine.duplicates(d,self.cfg([self.root,self.src]),app.State());self.assertEqual(q['media'],3)

    def test_two_local_comparison_previews(self):
        self.images();sid,d=self.report();c=self.cfg([self.src]);engine.save_json(d/'config.json',c);engine.duplicates(d,c,app.State())
        with patch.object(app,'DATA',self.data):
            a,b=app.comparison_pair(sid,'duplicates',0);self.assertNotEqual(a,b)
            x,y=[preview_tools.picture({},app.report_preview(sid,'duplicates',0,n)) for n in (0,1)];self.assertEqual(x,y)
            outside=self.root/'outside.jpg';outside.write_bytes(b'bad')
            with patch.object(app,'comparison_pair',return_value=[str(outside)]):
                with self.assertRaises(ValueError):app.report_preview(sid,'duplicates',0,0)


class ContentHashAndPortableToolDuplicatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.src=self.root/'photos';self.src.mkdir();self.idx=0

    def image(self, date, size=(64,48), quality=95):
        with Image.new('RGB',size) as im:
            for x in range(size[0]):
                for y in range(size[1]):im.putpixel((x,y),((x*3)%256,(y*4)%256,((x+y)*2)%256))
            ex=Image.Exif();ex[36867]=date;out=io.BytesIO();im.save(out,format='JPEG',exif=ex,quality=quality);return out.getvalue()

    def runscan(self,mode='content',source=None,threshold=95):
        self.idx+=1;d=self.root/f'report{self.idx}';d.mkdir();c=app.config(dict(sources=[str(source or self.src)],workers=4,embedded=False));c.update(duplicate_mode=mode,similarity=threshold);return d,engine.duplicates(d,c,app.State())

    def copies(self):
        a=self.image('2022:11:22 12:00:00');b=self.image('2026:11:22 12:00:00');self.assertNotEqual(a,b);(self.src/'original.jpg').write_bytes(a);(self.src/'20261122.jpg').write_bytes(b);return a,b

    def test_metadata_only(self):
        a,b=self.copies();_,q=self.runscan('exact');self.assertEqual(q['duplicate_files'],0);d,q=self.runscan();self.assertEqual((q['duplicate_files'],q['duplicate_groups'],q['extra_copies'],q['reclaimable_bytes']),(2,1,1,0));self.assertEqual({r['method'] for r in engine.read_csv(d/'duplicates.csv')},{'Identical pixels'});self.assertEqual((self.src/'original.jpg').read_bytes(),a);self.assertEqual((self.src/'20261122.jpg').read_bytes(),b)

    def test_mixed_group_no_double_count(self):
        a,b=self.copies();(self.src/'exact.jpg').write_bytes(a);_,q=self.runscan('all');self.assertEqual((q['duplicate_files'],q['duplicate_groups'],q['extra_copies'],q['exact_groups'],q['pixel_groups'],q['reclaimable_bytes']),(3,1,2,1,1,len(a)))

    def test_zip_content(self):
        a,b=self.copies();z=self.root/'source.zip'
        with zipfile.ZipFile(z,'w') as f:f.writestr('a.jpg',a);f.writestr('b.jpg',b)
        _,q=self.runscan(source=z);self.assertEqual(q['duplicate_files'],2)

    def test_cache(self):
        self.copies();self.runscan();_,q=self.runscan();self.assertEqual(q['hash_cache_hits'],2);(self.src/'20261122.jpg').write_bytes(self.image('2026:11:22 12:00:00',size=(80,60)));_,q=self.runscan();self.assertEqual(q['hash_cache_hits'],1);self.assertEqual(q['duplicate_files'],0)

    def test_similar_separate(self):
        self.copies();(self.src/'compressed.jpg').write_bytes(self.image('2022:11:22 12:00:00',quality=40));d,q=self.runscan('all',threshold=85);self.assertGreater(q['similar_pairs'],0);self.assertEqual(q['duplicate_files'],2);self.assertEqual(q['reclaimable_bytes'],0);self.assertTrue(engine.read_csv(d/'similar.csv'))

    def test_video_exact(self):
        for n in ['a.mp4','b.mp4']:(self.src/n).write_bytes(b'abc')
        _,q=self.runscan();self.assertEqual(q['duplicate_files'],2);self.assertEqual(q['pixel_unavailable'],0)

    def test_decode_failure_reported(self):
        (self.src/'bad.jpg').write_bytes(b'not an image');_,q=self.runscan();self.assertEqual(q['pixel_unavailable'],1);self.assertEqual(q['issues'],1)


class JournalAndLibraryDuplicatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name);self.src=self.root/'src';self.src.mkdir();self.d=self.root/'session';self.d.mkdir()

    def cfg(self,**kw):return dict(config(dict(sources=[str(self.src)],embedded=False,repair_media=False,**kw)),allow_posix=True)

    def media(self,name,content=b'example'):
        p=self.src/name;p.write_bytes(content); (self.src/(name+'.json')).write_text(json.dumps({'title':name,'photoTakenTime':{'timestamp':'1747699200'},'description':'description'}));return p

    def test_cross_zip_duplicate(self):
        self.media('a.jpg',b'a'*70000);z=self.root/'z.zip';
        with zipfile.ZipFile(z,'w') as f:f.writestr('a.jpg',b'a'*70000);f.writestr('b.jpg',b'a'*65536+b'b'*(70000-65536))
        c=dict(self.cfg(),sources=[str(self.src),str(z)]);r=E.duplicates(self.d,c,State());self.assertEqual(r['duplicate_files'],2);self.assertEqual(r['reclaimable_bytes'],70000)


class DuplicateComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.src=self.root/'source';self.src.mkdir();self.data=self.root/'data';self.data.mkdir()
        self.sid=str(uuid.uuid4());self.report=self.data/self.sid;self.report.mkdir()
    def make(self,path,color,size=(1800,900)):
        with Image.new('RGB',size,color) as im:im.save(path,'JPEG',quality=96)
    def report_for(self,paths,source=None):
        engine.save_json(self.report/'config.json',app.config(dict(sources=[str(source or self.src)],embedded=False)))
        engine.append(self.report/'similar.csv',['path','similar_to','distance','similarity'],[dict(path=str(paths[0]),similar_to=str(paths[1]),distance=12,similarity=95.31)])
    def test_visual_fingerprint_256_and_colour(self):
        with Image.new('RGB',(80,80),'red') as a, Image.new('RGB',(80,80),'blue') as b:
            x,y=D.visual_fingerprint(a),D.visual_fingerprint(b)
        self.assertEqual(len(x),64);self.assertEqual(D.VISUAL_BITS,256);self.assertGreater((int(x,16)^int(y,16)).bit_count(),0)
    def test_vertical_features(self):
        with Image.new('RGB',(64,64)) as a:
            for y in range(64):
                a.paste((y*4,)*3,(0,y,64,y+1))
            with a.transpose(Image.Transpose.FLIP_TOP_BOTTOM) as b:
                self.assertNotEqual(D.visual_fingerprint(a),D.visual_fingerprint(b))
    def test_safety_limit_retained(self):
        self.assertEqual(D.MAX_PIXELS,40_000_000)
        p=self.src/'test.jpg';self.make(p,'red',(20,20))
        e=engine.collect(app.config(dict(sources=[str(self.src)],embedded=False)),app.State(),[])[0]
        with patch.object(D,'MAX_PIXELS',399):
            with self.assertRaisesRegex(ValueError,'40 megapixel'):D.image_hashes(e)
    def test_old_cache_key_not_reused(self):
        p=self.src/'test.jpg';self.make(p,'red',(20,20));c=app.config(dict(sources=[str(self.src)],embedded=False));c['duplicate_mode']='all';e=engine.collect(c,app.State(),[])[0]
        import sqlite3
        k=json.loads(D.cache_key(e));k[0]='rgba-icc-v1'
        from contextlib import closing
        with closing(sqlite3.connect(self.data/'duplicate_hash_cache.sqlite')) as db, db:
            db.execute('CREATE TABLE hashes(k TEXT PRIMARY KEY,p TEXT,d TEXT)');db.execute('INSERT INTO hashes VALUES(?,?,?)',(json.dumps(k,ensure_ascii=False),'bad','0'*16))
        q=engine.duplicates(self.report,c,app.State());self.assertEqual(q['hash_cache_hits'],0);self.assertEqual(q['visual_hash_bits'],256)
    def test_preview_quality_modes(self):
        p=self.src/'a.jpg';self.make(p,'red',(2800,1400))
        for mode,expected in [('thumbnail',(96,48)),('comparison',(1600,800)),('expanded',(2560,1280))]:
            with Image.open(io.BytesIO(preview_tools.picture({},p,quality_mode=mode))) as im:self.assertEqual(im.size,expected)
    def test_report_member_zip_and_local_scope(self):
        p=self.src/'a.jpg';self.make(p,'red',(1800,900));z=self.root/'source.zip'
        with zipfile.ZipFile(z,'w') as f:f.write(p,'folder/a.jpg');f.write(p,'folder/b.jpg')
        self.report_for([str(z)+'!/folder/a.jpg',str(z)+'!/folder/b.jpg'],z)
        with patch.object(app,'DATA',self.data):
            j,local=app.report_member(self.sid,'similar',0,0);self.assertIsNone(local);self.assertEqual(j['member'],'folder/a.jpg')
            with Image.open(io.BytesIO(preview_tools.picture(j,local,quality_mode='comparison'))) as im:self.assertEqual(im.size,(1600,800))
            with self.assertRaises(ValueError):app.report_member(self.sid,'similar',0,2)
            with patch.object(app,'comparison_pair',return_value=[str(self.root/'outside.zip')+'!/a.jpg']):
                with self.assertRaises(ValueError):app.report_member(self.sid,'similar',0,0)
    def test_real_similarity_distance(self):
        self.make(self.src/'a.jpg','red',(50,50));self.make(self.src/'b.jpg','blue',(60,60));c=app.config(dict(sources=[str(self.src)],embedded=False));c.update(duplicate_mode='all',similarity=70)
        q=engine.duplicates(self.report,c,app.State());self.assertEqual(q['visual_hash_bits'],256)
        row=engine.read_csv(self.report/'similar.csv')[0];d=int(row['distance']);self.assertGreater(d,0);self.assertEqual(float(row['similarity']),round(100*(256-d)/256,2))
