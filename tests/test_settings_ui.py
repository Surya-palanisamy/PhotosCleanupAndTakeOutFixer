"""Regression checks for the native settings dropdown presentation contract."""
import unittest
from html.parser import HTMLParser
from pathlib import Path

class Selects(HTMLParser):
    def __init__(self):
        super().__init__(); self.current=None; self.values={}; self.labels=set()
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='label' and 'for' in a:self.labels.add(a['for'])
        if tag=='select':
            self.current=a.get('id');self.values[self.current]=[]
        elif tag=='option' and self.current:self.values[self.current].append(a.get('value'))
    def handle_endtag(self,tag):
        if tag=='select':self.current=None

class SettingsSelectTests(unittest.TestCase):
    def setUp(self):
        self.html=(Path(__file__).resolve().parents[1]/'web'/'index.html').read_text(encoding='utf8')
    def test_native_options_and_labels_preserved(self):
        parser=Selects();parser.feed(self.html)
        self.assertEqual(parser.values['motionMode'],['full','balanced','minimal','off'])
        self.assertEqual(parser.values['celebrationMode'],['always','system','never'])
        self.assertTrue({'motionMode','celebrationMode'}.issubset(parser.labels))
    def test_select_theme_layout_and_accessibility(self):
        for value in ['.settings-select-field>label','.settings-select-row>select','appearance:none','min-height:42px',':root[data-theme=dark] .settings-select-row>select','@media(max-width:560px)','@media(forced-colors:active)','.settings-select-row>select:focus-visible']:
            self.assertIn(value,self.html)
        self.assertEqual(self.html.count('class="settings-select-field"'),2)
    def test_preference_handlers_unchanged(self):
        for key in ['takeout-motion','takeout-celebration','$(\'celebrationMode\').onchange','$(\'motionMode\').value']:
            self.assertIn(key,self.html)
