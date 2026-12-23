"""Game phase switches, user overrides and a native 720p two-icon fixture."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import Image

from display_layout import Monitor
from gsi import decode
from main import Overlay, read_settings
from roundocr import RoundOcr, RoundReading, hud_phase
from screen import Recognition
from souvenirs import RelicMatcher

ROOT=Path(__file__).resolve().parents[1]
DATA=json.loads((ROOT/'data.json').read_text(encoding='utf8'))
GAME=(0,0,1920,1080)
BACK=RoundReading('1-1','backstage')
FIGHT=RoundReading('1-1','combat','1-2')
BLANK=Recognition(None,'')
UNKNOWN=RoundReading(None,'unknown')


class NativeChecks(unittest.TestCase):
    def test_title_and_battle_stars_without_ocr(self):
        with Image.open(ROOT/'tests/fixtures/shop.png') as im:
            self.assertEqual(hud_phase(im),'backstage')
        frame=Image.new('RGB',(1280,720))
        self.assertEqual(hud_phase(frame),'unknown')
        with Image.open(ROOT/'tests/fixtures/phase-star.png') as star:
            frame.paste(star,(656,42))
        self.assertEqual(hud_phase(frame),'combat')
        with Image.open(ROOT/'tests/fixtures/phase-countdown.png') as timer:
            frame.paste(timer,(621,1))
        self.assertEqual(hud_phase(frame),'backstage')

    def test_real_activator_only_does_not_add_a_relic(self):
        s=decode({'map':{'name':'camp'},'hero':{'name':'npc_dota_hero_lina'},
                  'items':{'slot0':{'name':'item_boots'},'slot1':{'name':'item_branches'},
                           'neutral0':{'name':'item_dark_carnival_souvenir_activator'},
                           'neutral1':{'name':'empty'},'preserved_neutral6':{'name':'empty'}}})
        self.assertTrue(s.souvenir_activator)
        self.assertEqual(s.items,('item_boots','item_branches'))
        self.assertEqual(s.relics,())

    def test_individually_rounded_icons_in_native_720p(self):
        source=Image.new('RGB',(1280,720))
        with Image.open(ROOT/'tests/fixtures/held-720.png') as crop:
            source.paste(crop,(944,622))
        m=RelicMatcher(ROOT/'assets',DATA['relicDetails'])
        hero=DATA['heroes']['lina']
        names=m.scan(source,hero['relic']+hero['flex'])
        self.assertEqual([DATA['items'][key]['name'] for key in names],['龙翼','维生素软糖'])
        self.assertIsNone(m.scan(source,hero['relic'],(1044,665,1100,710)))

    def test_combat_timer_does_not_invent_a_round(self):
        reader=RoundOcr.__new__(RoundOcr)
        frame=Image.new('RGB',(1280,720))
        with patch.object(reader,'recognize',side_effect=['关 卡 1 1 ： 09','关 卡 1','']):
            self.assertEqual(reader.read_round(frame),RoundReading(None,'combat'))
        with patch.object(reader,'recognize',side_effect=['关 卡 1 ． ， 057','关 卡 1-2']):
            self.assertEqual(reader.read_round(frame),FIGHT)
        with patch.object(reader,'recognize',return_value='接下来 关卡 1'):
            self.assertEqual(reader.read_round(frame),UNKNOWN)


class PhaseTests(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.enterContext(patch('main.SETTINGS',Path(folder)/'settings.json'))
        self.enterContext(patch('main.GsiReceiver'))
        self.enterContext(patch('main.OverlayHotkeys'))
        self.enterContext(patch('overlay_ui.set_click_through'))
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app=a=Overlay(self.root,DATA,{'token':'x'*48},start_rect=GAME)
        self.addCleanup(a.work.shutdown)
        a.hero.set(DATA['heroes']['lina']['name'])
        self.view=v=a.view
        v.go('pool','古董')
        a.render()

    def change(self,reading,capture=BLANK):
        self.app.apply_screen(capture,reading,False)
        self.app.render()
        self.root.update_idletasks()
        return self.view.mode

    def test_backstage_without_opening_shop_and_focus_return(self):
        v=self.view
        self.assertTrue(v.auto_backstage.get())
        self.assertEqual(self.change(FIGHT),'hud')
        self.assertEqual(self.change(BACK),'panel')
        self.assertFalse(self.app.shop_visible)
        self.assertEqual(v.tab,'古董')
        self.assertEqual(self.change(UNKNOWN),'panel')
        v.follow_game(None)
        v.follow_game(GAME)
        self.assertEqual(v.mode,'panel')
        self.assertEqual(self.change(FIGHT),'hud')
        self.assertEqual(self.change(RoundReading(None,'combat')),'hud')
        self.assertEqual(self.app.active_stage,'1-2')
        self.assertEqual(self.app.last_combat_round,'1-2')

    def test_same_phase_does_not_undo_hotkey_or_hidden_mode(self):
        v=self.view
        self.assertEqual(self.change(BACK),'panel')
        v.show('hud')
        self.assertEqual(self.change(BACK),'hud')
        self.change(FIGHT)
        v.show('panel')
        self.assertEqual(self.change(FIGHT),'panel')
        v.show('hidden')
        self.assertEqual(self.change(BACK),'hidden')
        self.assertEqual(self.change(FIGHT),'hidden')
        self.assertEqual(self.root.state(),'withdrawn')

    def test_preference_is_saved_and_the_old_focus_switch_still_works(self):
        v=self.view
        v.phase_check.invoke()
        self.assertFalse(read_settings()['auto_backstage'])
        self.assertEqual(self.change(BACK),'hud')
        v.show('panel')
        self.assertEqual(self.change(FIGHT),'panel')
        v.follow_game(None)
        v.follow_game(GAME)
        self.assertEqual(v.mode,'hud')
        v.phase_check.invoke()
        self.assertTrue(read_settings()['auto_backstage'])
        self.assertEqual(self.change(BACK),'panel')

    def test_no_switch_when_unfocused_paused_or_configuring(self):
        v=self.view
        v.follow_game(None)
        self.assertEqual(self.change(BACK),'hud')
        v.follow_game(GAME)
        self.app.auto_scan.set(False)
        self.assertEqual(self.change(BACK),'hud')
        self.app.auto_scan.set(True)
        self.assertEqual(self.change(BACK),'panel')
        v.go('settings')
        self.assertEqual(self.change(FIGHT),'panel')
        v.go('pool')
        self.assertEqual(self.change(FIGHT),'hud')

    def test_confirmed_shop_can_open_panel_when_header_is_unreadable(self):
        shop=Recognition(('item_yasha','item_sange','item_oblivion_staff'),'')
        self.assertEqual(self.change(UNKNOWN,shop),'hud')
        self.assertEqual(self.change(UNKNOWN,shop),'panel')
        self.assertEqual(self.change(UNKNOWN),'panel')
        self.assertEqual(self.change(FIGHT),'hud')

    def test_fallback_phase_switches_without_setting_a_round(self):
        self.app.apply_screen(BLANK,UNKNOWN,False,'backstage')
        self.assertEqual(self.view.mode,'panel')
        self.app.shop_visible=True
        self.app.apply_screen(BLANK,UNKNOWN,False,'combat')
        self.assertEqual(self.view.mode,'hud')
        self.assertFalse(self.app.shop_visible)
        self.assertEqual(self.app.stage.get(),'未确认')

    def test_separate_screen_setting_has_priority(self):
        v=self.view
        v.show('panel')
        v.panel_screen=Monitor('Other',(-1920,0,0,1080),(-1920,0,0,1040),96)
        v.keep_separate=True
        self.assertEqual(self.change(BACK),'panel')
        self.assertEqual(self.change(FIGHT),'panel')


if __name__=='__main__':
    unittest.main()
