"""Regression tests for library analysis."""
import io, json, os, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
import app, analysis_tools, engine, exif_setup, path_browser
import unittest, tempfile, json, zipfile, shutil, os, sys, csv
import engine as E, journal, intelligence, recovery, analysis_tools, workers
from app import State,config


class ArchiveReportsAndExifLibraryAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.d=self.root/'report';self.d.mkdir()

    def archive(self):
        z=self.root/'takeout.zip'
        with zipfile.ZipFile(z,'w') as f:
            f.writestr('a.jpg',b'\xff\xd8\xff'+b'x'*100+b'\xff\xd9');f.writestr('b.jpg',b'\xff\xd8\xff'+b'x'*100+b'\xff\xd9');f.writestr('c.png',b'\x89PNG\r\n\x1a\n')
        return z

    def cfg(self,z): return app.config({'sources':[str(z)],'workers':4,'embedded':False})

    def test_zip_benchmark(self):
        state=app.State();q=analysis_tools.benchmark(self.d,self.cfg(self.archive()),state)
        self.assertEqual(q['sampled_files'],3);self.assertEqual(q['archive_media'],3);self.assertIn(q['recommended_workers'],[1,2,4]);self.assertEqual(state.p['total'],state.p['done']);self.assertEqual(len(engine.read_csv(self.d/'benchmark.csv')),3)

    def test_empty_benchmark(self):
        q=analysis_tools.benchmark(self.d,self.cfg(self.d),app.State());self.assertIsNone(q['recommended_workers']);self.assertEqual(q['sampled_files'],0);self.assertGreater(q['issues'],0)

    def test_health_archive(self):
        q=analysis_tools.health(self.d,self.cfg(self.archive()),app.State());self.assertEqual(q['media'],3);self.assertEqual(q['images'],3);self.assertEqual(q['inspected'],3);self.assertEqual(q['bytes'],q['image_bytes']);self.assertEqual(len(engine.read_csv(self.d/'health.csv')),3)


class JournalAndLibraryLibraryAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name);self.src=self.root/'src';self.src.mkdir();self.d=self.root/'session';self.d.mkdir()

    def cfg(self,**kw):return dict(config(dict(sources=[str(self.src)],embedded=False,repair_media=False,**kw)),allow_posix=True)

    def media(self,name,content=b'example'):
        p=self.src/name;p.write_bytes(content); (self.src/(name+'.json')).write_text(json.dumps({'title':name,'photoTakenTime':{'timestamp':'1747699200'},'description':'description'}));return p

    def test_extension_signature_and_health(self):
        p=self.media('a.gif',b'\x89PNG\r\n\x1a\n'+b'bad');c=dict(self.cfg(),repair_media=True);E.scan(self.d,c,State());j=E.read_csv(self.d/'plan.csv')[0];self.assertEqual(Path(j['proposed_path']).suffix,'.png');self.assertEqual(E.apply(self.d,c,State())['verified'],1)

    def test_health_visual_and_storage(self):
        try:from PIL import Image
        except ImportError:self.skipTest('Pillow unavailable')
        for n in ('a.jpg','b.jpg'):Image.new('RGB',(20,20),(100,100,100)).save(self.src/n)
        (self.src/'a.mov').write_bytes(b'\0\0\0\x10ftypqt  '+b'bad')
        r=analysis_tools.health(self.d,self.cfg(),State());self.assertEqual(r['media'],3);self.assertGreaterEqual(r['similar_pairs'],1);self.assertGreaterEqual(r['live_candidates'],2);self.assertTrue(any('invalid_video_box_length' in x['health'] for x in E.read_csv(self.d/'health.csv')));self.assertGreater(analysis_tools.benchmark(self.d,self.cfg(),State())['sampled_files'],0)
