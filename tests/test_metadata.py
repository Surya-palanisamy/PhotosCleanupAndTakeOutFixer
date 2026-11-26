"""Regression tests for metadata."""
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


class EngineMetadataTests(unittest.TestCase):
    def test_thumbnail_retry_is_specific(self):
        c={'repair_media':True,'timezone':'UTC','location':False,'clear_missing_gps':False}
        j={'path':'a.jpg','target_timestamp':'1747280000','json_latitude':'','json_longitude':'','json_altitude':''}
        # Generate the expected readback from the actual write arguments.
        calls=[]; values={}
        def fake(c,args,p):
            calls.append(args)
            if len(calls)==1: raise RuntimeError('Error reading ThumbnailImage data in IFD1')
            for arg in args:
                if '=' in arg and arg.startswith('-'):
                    tag,val=arg[1:].split('=',1); fam,key=tag.split(':'); values[(('IFD0' if key=='ModifyDate' else 'ExifIFD') if fam=='EXIF' else 'XMP-exif' if fam=='XMP' else fam)+':'+key]=val
            return '1 image files updated',''
        with patch.object(engine,'exif',side_effect=fake),patch.object(engine,'embedded',return_value=values):
            self.assertEqual(engine.edit(c,j),'Removed damaged IFD1 thumbnail')
        self.assertIn('-IFD1:all=',calls[1]); self.assertEqual(len(calls),2)
        with patch.object(engine,'exif',side_effect=RuntimeError('Other corruption')) as ex:
            with self.assertRaises(RuntimeError): engine.edit(c,j)
            self.assertEqual(ex.call_count,1)


class SafeJpegAndRetryMetadataTests(unittest.TestCase):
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

    def readback(self):
        tags,expected=E.target_tags(self.c,self.j); v={}
        for k,value in expected.items():
            fam,tag=k.split(':'); v[('IFD0' if tag=='ModifyDate' else 'ExifIFD')+':'+tag if fam=='EXIF' else ('XMP-exif:'+tag if fam=='XMP' else k)]=value
        return v

    def test_primary_modify_date_not_thumbnail(self):
        v=self.readback();v['IFD1:ModifyDate']=''
        with patch.object(E,'embedded',return_value=v):E.verify_embedded(self.c,self.j)
        del v['IFD0:ModifyDate'];v['IFD1:ModifyDate']='2025:05:15 00:00:00'
        with patch.object(E,'embedded',return_value=v),self.assertRaisesRegex(ValueError,'EXIF:ModifyDate'):E.verify_embedded(self.c,self.j)

    def test_recoverable_warning_only_after_verification(self):
        warning='Warning: [minor] Entries in IFD0 were out of sequence. Fixed. - a.jpg'
        with patch.object(E,'exif',return_value=('1 image files updated',warning)),patch.object(E,'embedded',return_value=self.readback()):
            self.assertIn('Verified warning:',E.edit(self.c,self.j))
        with patch.object(E,'exif',return_value=('1 image files updated',warning)),patch.object(E,'embedded',return_value={}):
            with self.assertRaisesRegex(ValueError,'verification failed'):E.edit(self.c,self.j)
        with patch.object(E,'exif',return_value=('1 image files updated','Warning: unknown corruption')):
            with self.assertRaisesRegex(ValueError,'Unapproved'):E.edit(self.c,self.j)

    def test_exif_stdout_error_is_failure(self):
        with patch.object(E.workers,'run',return_value=(0,'Error: broken metadata','')):
            with self.assertRaises(RuntimeError): E.exif(self.c,[],self.p)

    def test_verified_existing_skips_rewrite(self):
        b=self.picture();b['planned_path']=str(self.p)
        before=self.p.read_bytes()
        with patch.object(E,'verify_embedded',return_value={}),patch.object(E,'edit') as edit,patch.object(J,'staged_edit') as staged:
            result=E.apply_one(self.c,self.j,b)
            self.assertIn('no rewrite',result['message']);edit.assert_not_called();staged.assert_not_called()
        self.assertEqual(self.p.read_bytes(),before)

    def test_vivo_staged_roundtrip(self):
        b=self.picture(J.VIVO_FOOTER,True); raw=self.p.read_bytes(); old=J.invariant(self.p,True); calls=[]
        def edit(c,j):
            p=Path(j['path']);calls.append(p)
            if J.known_vivo(p):raise RuntimeError('Error: [minor] Error rewriting Vivo trailer')
            # Simulate adding editable XMP/EXIF metadata without recompression.
            data=p.read_bytes(); p.write_bytes(data[:2]+b'\xff\xfe\x00\x06test'+data[2:])
            return ''
        with patch.object(E,'edit',side_effect=edit),patch.object(E,'verify_embedded',return_value={}):
            self.assertIn('Vivo panorama trailer preserved',J.staged_edit(E,self.c,self.j,b))
        self.assertEqual(len(calls),2); self.assertNotEqual(self.p.read_bytes(),raw);self.assertTrue(J.known_vivo(self.p));self.assertEqual(J.invariant(self.p,True),old)
        self.assertEqual(next(self.d.glob('jpeg_recovery/1/*/before.jpg')).read_bytes(),raw)
        self.assertFalse(list(self.d.glob('jpeg_recovery/1/*/pending.json')))

    def test_unknown_trailer_refused(self):
        b=self.picture(b'unknown footer',True);raw=self.p.read_bytes()
        with patch.object(E,'edit',side_effect=RuntimeError('Error rewriting Vivo trailer')):
            with self.assertRaisesRegex(RuntimeError,'Vivo'):J.staged_edit(E,self.c,self.j,b)
        self.assertEqual(self.p.read_bytes(),raw)

    def test_changed_scan_or_trailer_refused(self):
        b=self.picture(b'protected');raw=self.p.read_bytes()
        def edit(c,j):
            with open(j['path'],'ab') as f:f.write(b'changed')
            return ''
        with patch.object(E,'edit',side_effect=edit):
            with self.assertRaisesRegex(ValueError,'appended data changed'):J.staged_edit(E,self.c,self.j,b)
        self.assertEqual(self.p.read_bytes(),raw)
