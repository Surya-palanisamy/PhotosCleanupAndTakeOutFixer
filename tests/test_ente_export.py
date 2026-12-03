"""Regression coverage of Ente restore, using generated media only."""
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import app
import destination
import engine

TAKEN = 1700000000


class EnteExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / 'Ente'
        self.src.mkdir()
        self.out = self.root / 'Restored'
        self.data = self.root / 'sessions'
        self.data.mkdir()
        self.sid = '5cd3daa1-4bc1-45c2-8cfe-9b0c3902cc25'
        self.report = self.data / self.sid
        self.report.mkdir()

    def config(self, **changes):
        c = app.config(dict(dict(sources=[str(self.src)], source_type='ente',
                                 output=str(self.out), embedded=False,
                                 workers=2), **changes))
        return dict(c, allow_posix=True)

    def write(self, relative, content):
        file = self.src / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            file.write_bytes(content)
        else:
            file.write_text(json.dumps(content), encoding='utf-8')
        return file

    def sidecar(self, relative, timestamp=TAKEN, directory='metadata', **fields):
        path = Path(relative)
        return self.write(path.parent / directory / (path.name + '.json'),
                          dict(photoTakenTime={'timestamp': str(timestamp)}, **fields))

    def scan(self, c):
        engine.save_json(self.report / 'config.json', c)
        return engine.scan(self.report, c, app.State())

    def plans(self):
        return engine.read_csv(self.report / 'plan.csv')

    def test_folder_metadata_preview_copy_resume_and_undo(self):
        a = self.write('Trip/a.jpg', b'trip picture')
        b = self.write('Family/a.jpg', b'family picture')
        json_a = self.sidecar('Trip/a.jpg', title='a.jpg', description='Pond',
                              creationTime={'timestamp': '1500000000'},
                              geoData={'latitude': 12, 'longitude': 79})
        json_b = self.write('Family/.meta/a.jpg.json', {'creationTime': {'timestamp': TAKEN+60},
                            'geoDataExif': {'latitude': 11, 'longitude': 77}})
        self.write('export.json', {'userID': 100})
        self.write('Family/metadata.json', {'title': 'Family', 'ente': {'albumID': 1}})
        self.write('Trash/Unused/z.jpg', b'ignored')
        self.sidecar('Trash/Unused/z.jpg')
        c = self.config(cleanup='delete', rename_mismatch=True, force_rename=True, repair_media=True)
        self.assertEqual(destination.check(c)['media'], 2)
        self.assertEqual(self.scan(c)['planned'], 2)
        p = {Path(row['relative_path']).parts[0]: row for row in self.plans()}
        self.assertEqual((p['Trip']['match_method'], p['Trip']['target_timestamp']), ('ente_exact', str(TAKEN)))
        self.assertEqual((p['Family']['match_method'], p['Family']['target_timestamp']), ('ente_creation_time', str(TAKEN+60)))
        self.assertEqual(p['Family']['json_latitude'], '11.0')
        self.assertEqual(p['Trip']['description'], 'Pond')
        self.assertEqual(engine.read_csv(self.report/'issues.csv'), [])
        self.assertFalse(self.out.exists())
        with patch.object(app,'DATA',self.data):
            self.assertEqual(app.preview_path(self.sid,p['Trip']['id']),a)
        before = {f: (f.read_bytes(),f.stat().st_mtime_ns) for f in (a,b,json_a,json_b)}
        self.assertEqual(engine.apply(self.report,c,app.State())['verified'], 2)
        for name, original, ts in [('Trip',a,TAKEN),('Family',b,TAKEN+60)]:
            copy = self.out / name / 'a.jpg'
            self.assertEqual(copy.read_bytes(),before[original][0])
            self.assertEqual(copy.stat().st_mtime_ns,ts*10**9)
            self.assertFalse(copy.samefile(original))
            if os.name=='nt': self.assertEqual(engine.times(copy)[0],ts*10**9)
        self.assertEqual(engine.apply(self.report,c,app.State())['verified'], 2)
        self.assertEqual(engine.undo(self.report,c,app.State())['undone'],2)
        self.assertEqual({f:(f.read_bytes(),f.stat().st_mtime_ns) for f in before},before)

    def test_zip_pair_preserves_filenames_and_ignores_archive_trash(self):
        source = self.root / 'backup.zip'
        with zipfile.ZipFile(source,'w') as z:
            for name in ('same.heic', 'same.mov'):
                z.writestr('Ente/Family/'+name,b'media')
                z.writestr('Ente/Family/metadata/'+name+'.json',
                           json.dumps({'title':'Original name', 'photoTakenTime':{'timestamp':TAKEN}}))
            z.writestr('Ente/Trash/Family/no.jpg',b'trash')
            z.writestr('../outside.jpg',b'unsafe')
        c = self.config(sources=[str(source)])
        self.assertEqual(self.scan(c)['planned'],2)
        self.assertEqual(engine.apply(self.report,c,app.State())['verified'],2)
        self.assertEqual(sorted(p.name for p in (self.out/'Ente'/'Family').iterdir()),['same.heic','same.mov'])
        self.assertFalse((self.out/'Ente'/'Trash').exists())
        self.assertFalse((self.root/'outside.jpg').exists())

    def test_wrong_album_conflicting_and_invalid_sidecars_do_not_guess(self):
        for name in ('A/a.jpg','B/a.jpg','C/a.jpg','D/a.jpg'):
            self.write(name,b'picture')
        self.sidecar('A/a.jpg')
        self.sidecar('C/a.jpg')
        self.sidecar('C/a.jpg', directory='.meta')
        self.write('D/metadata/a.jpg.json',b'invalid')
        self.assertEqual(self.scan(self.config())['planned'],1)
        kinds = [row['kind'] for row in engine.read_csv(self.report/'issues.csv')]
        self.assertIn('invalid_json',kinds)
        self.assertEqual(kinds.count('unresolved'),3)

    def test_requires_separate_destination_and_never_reuses_existing(self):
        self.write('Album/a.jpg',b'picture')
        self.sidecar('Album/a.jpg')
        for output in ('',str(self.root),str(self.src/'nested')):
            with self.subTest(output=output),self.assertRaises(ValueError):
                destination.validate(self.config(output=output))
        with self.assertRaises(ValueError): self.config(existing_policy='reuse')
        existing=self.out/'Album'/'a.jpg'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b'do not touch')
        c=self.config(existing_policy='skip')
        self.assertEqual(destination.check(c)['conflicts'],1)
        self.assertEqual(self.scan(c)['planned'],0)
        self.assertEqual(existing.read_bytes(),b'do not touch')

    def test_changed_sidecar_after_preview_blocks_copy(self):
        self.write('Album/a.jpg',b'media')
        path=self.sidecar('Album/a.jpg')
        c=self.config()
        self.assertEqual(self.scan(c)['planned'],1)
        path.write_text('{}')
        self.assertEqual(engine.apply(self.report,c,app.State())['failed'],1)
        self.assertFalse(self.out.exists())

    def test_hardlinked_source_creates_independent_output_files(self):
        a=self.write('A/a.jpg',b'shared content')
        b=self.src/'B'/'a.jpg'
        b.parent.mkdir()
        try: os.link(a,b)
        except OSError as exc: self.skipTest(str(exc))
        self.sidecar('A/a.jpg')
        self.sidecar('B/a.jpg',TAKEN+60)
        c=self.config()
        self.assertEqual(self.scan(c)['planned'],2)
        self.assertEqual(engine.apply(self.report,c,app.State())['verified'],2)
        o1,o2=(self.out/d/'a.jpg' for d in ('A','B'))
        self.assertTrue(a.samefile(b))
        self.assertFalse(o1.samefile(a))
        self.assertFalse(o1.samefile(o2))
        self.assertNotEqual(o1.stat().st_mtime_ns,o2.stat().st_mtime_ns)

    def test_destination_appears_after_preview_is_not_overwritten(self):
        self.write('Album/a.jpg',b'media')
        self.sidecar('Album/a.jpg')
        c=self.config()
        self.assertEqual(self.scan(c)['planned'],1)
        dest=self.out/'Album'/'a.jpg'
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b'occupied')
        self.assertEqual(engine.apply(self.report,c,app.State())['failed'],1)
        self.assertEqual(dest.read_bytes(),b'occupied')

    @unittest.skipUnless(shutil.which('exiftool'),'ExifTool not installed')
    def test_embedded_dates_gps_caption_only_on_output(self):
        original=self.src/'Album'/'a.jpg'
        original.parent.mkdir()
        Image.new('RGB',(20,20),'green').save(original)
        before=original.read_bytes()
        self.sidecar('Album/a.jpg',description='Test caption',
                     geoData={'latitude':12.5,'longitude':79.5})
        c=self.config(embedded=True,descriptions=True,exiftool=shutil.which('exiftool'))
        self.assertEqual(self.scan(c)['planned'],1)
        r=engine.apply(self.report,c,app.State())
        self.assertEqual(r['verified'],1,engine.read_csv(self.report/'results.csv'))
        self.assertEqual(original.read_bytes(),before)
        out=self.out/'Album'/'a.jpg'
        self.assertNotEqual(out.read_bytes(),before)
        self.assertEqual(engine.embedded(c,str(out))['XMP-dc:Description'],'Test caption')
