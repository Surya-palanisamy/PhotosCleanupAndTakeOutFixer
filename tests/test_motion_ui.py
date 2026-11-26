import unittest
from pathlib import Path
import app

class MotionUISourceTests(unittest.TestCase):
    def setUp(self):
        self.html=(app.ROOT/'web/index.html').read_text(encoding='utf8')
    def test_live_state_driven_panel(self):
        self.assertIn('updateMotion(p,r,initial)',self.html)
        self.assertIn('fmt(p.done)',self.html)
        self.assertIn('r.completions||[]',self.html)
        self.assertIn('motionRun=r.run_id||r.session',self.html)
    def test_toast_stack_contract(self):
        self.assertIn('id="toastStack"',self.html)
        self.assertIn('while(toastItems.length>3)',self.html)
        self.assertIn('remaining:7000',self.html)
        self.assertIn('toastHover||toastFocus',self.html)
    def test_resource_preference(self):
        self.assertIn('Number(motionResource.cpu)>=85',self.html)
        self.assertIn('document.hidden',self.html)
        self.assertIn('id="motionMode"',self.html)
    def test_paths_presentation_only(self):
        self.assertIn('function displayText(value)',self.html)
        self.assertIn("k==='detail'?diagnosticText(v,x.path):displayText(v)",self.html)
        self.assertIn("navigator.clipboard.writeText(displayPath(x.path))",self.html)
    def test_windows_packaging_source(self):
        script=(app.ROOT/'build_windows.bat').read_text()
        self.assertIn('--onedir',script)
        self.assertIn('--onefile',script)
        self.assertIn('unittest discover',script)
        launcher=(app.ROOT/'desktop.py').read_text()
        self.assertIn('app.S.busy or app.INSTALL_LOCK.locked()',launcher)
        self.assertIn('edgechromium',launcher)

if __name__=='__main__':unittest.main()
