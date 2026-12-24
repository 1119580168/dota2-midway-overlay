"""Regression cases for local troubleshooting, independent of a running game."""
import json
import os
from pathlib import Path
from queue import Empty
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import main
from diagnosis_ui import capture
from diagnostics import (SAMPLE, SAMPLE_TARGETS, clean_regions, inspect_frame,
                         load_picture, position, profile_issue, public_report,
                         sample_picture, scan_shop)
from roundocr import RoundOcr, RoundReading
from screen import DEFAULT_PROFILE, valid_profile

ROOT=Path(__file__).resolve().parents[1]
DATA=json.loads((ROOT/'data.json').read_text(encoding='utf8'))
EXPECTED=('item_sange','item_yasha','item_oblivion_staff')


def replay(picture=None,**kw):
    opts=dict(hero='lina',slots=3,profile=None,regions={},language='auto',enabled=False,
              targets=SAMPLE_TARGETS)
    return inspect_frame(DATA,picture if picture is not None else load_picture(SAMPLE),
                         **{**opts,**kw})


class DiagnosisChecks(unittest.TestCase):
    def test_7052_snapshot(self):
        self.assertEqual((DATA['client'],DATA['affixClient'],DATA['build']),(7052,7052,27633763))
        self.assertEqual(len({x['id'] for x in DATA['affixes']}),852)
        descriptions={x['id']:x['description'] for x in DATA['affixes']}
        self.assertIn('不朽 +175%',descriptions['item_dark_carnival_affix_item_stat_bonus'])
        self.assertIn('1.50 秒',descriptions['item_dark_carnival_affix_troll_warlord_whirling_axes_AbilityCooldown_AbilityManaCost'])
        self.assertEqual(len(DATA['heroes']),31)
        self.assertEqual(len(DATA['relicDetails']),184)
        self.assertIn('item_dc_vermillion_robe',DATA['heroes']['bex']['antique'])
        self.assertNotIn('item_falcon_blade',DATA['heroes']['troll_warlord']['normal'])
        self.assertIn('item_monkey_king_bar',DATA['heroes']['gyrocopter']['normal'])
        for h in DATA['heroes'].values():
            self.assertFalse((set(h['relic'])|set(h['flex']))-DATA['relicDetails'].keys())
            for item in h['normal']+h['antique']:
                self.assertIn(item,DATA['items'])
                self.assertTrue((ROOT/'assets'/(item+'.png')).is_file(),item)

    def test_sample_and_live_route_colours(self):
        engine=Mock()
        r=replay(sample_picture(),ocr_factory=engine)
        engine.assert_not_called()
        self.assertEqual(r.result.items,EXPECTED)
        self.assertEqual([i.status for i in r.checks],['通过']*3)
        self.assertEqual([(i.item,star) for i,star in r.matches],
                         [('item_sange',True),('item_ogre_axe',False)])
        self.assertTrue(all(i.best and i.runner and i.error<=.12 and i.gap>=.023 for i in r.checks))
        self.assertEqual(replay(targets={}).matches,[])

    def test_engine_failure_does_not_block_icons(self):
        for exc in (FileNotFoundError(),PermissionError(),Empty(),OSError('internal path')):
            with self.subTest(exc=type(exc)):
                r=replay(enabled=True,ocr_factory=Mock(side_effect=exc))
                self.assertTrue(r.error)
                self.assertNotIn('internal path',r.error)
                self.assertEqual(r.result.items,EXPECTED)

    def test_occlusion_and_dark_frame(self):
        r=replay(blocked=(226,75,276,146))
        self.assertEqual(r.checks[0].status,'被遮挡')
        self.assertEqual(r.result.items,EXPECTED[1:])
        self.assertFalse(r.matches)
        engine=Mock()
        r=replay(Image.new('RGB',(960,540)),enabled=True,ocr_factory=engine)
        self.assertTrue(r.dark)
        self.assertFalse(r.result.items)
        engine.assert_not_called()

    def test_manual_calibration_four_offers(self):
        image=load_picture(SAMPLE)
        image.paste(image.crop((230,88,277,124)),(683,88))
        profile=[position((x,106,x,106),960,540,icon=True) for x in (253,404,555,706)]
        self.assertTrue(valid_profile(profile,4))
        self.assertFalse(profile_issue(None,4))
        self.assertTrue(profile_issue(profile,3))
        self.assertTrue(profile_issue(profile[::-1],4))
        self.assertEqual(replay(image,slots=4,profile=profile).result.items,EXPECTED+EXPECTED[:1])
        self.assertFalse(replay(slots=4).result.items)

    def test_regions_and_wide_client(self):
        self.assertEqual(position((530,50,450,10),1000,500),[.45,.02,.53,.1])
        for b in ((1,0,1,0),(-9,50,3,1),(0,0,990,300)):
            with self.assertRaises(ValueError):
                position(b,1000,500)
        self.assertEqual(clean_regions({'path':'x','title':[0,0,1,1],'next':[.4,0,.6,.05]}),
                        {'next':[.4,0,.6,.05]})
        wide=Image.new('RGB',(1280,540))
        wide.paste(load_picture(SAMPLE),(160,0))
        self.assertFalse(replay(wide).result.items)
        coords=[[(x*960+160)/1280,y,w*960/1280] for x,y,w in DEFAULT_PROFILE]
        self.assertEqual(replay(wide,profile=coords).result.items,EXPECTED)

    def test_capture_requires_unchanged_foreground_game(self):
        box=(-960,0,0,540)
        with patch('diagnosis_ui.grab_player_view',return_value=load_picture(SAMPLE)) as grab:
            with patch('diagnosis_ui.foreground_dota_rect',return_value=None):
                with self.assertRaises(ValueError):capture()
            grab.assert_not_called()
            for rects in ((box,None),(box,(0,0,960,540)),((0,0,640,480),)*2):
                with patch('diagnosis_ui.foreground_dota_rect',side_effect=rects):
                    with self.assertRaises(ValueError):capture()
            with patch('diagnosis_ui.foreground_dota_rect',return_value=box):
                self.assertEqual(capture()[1],box)
                grab.assert_called_with(box)

    def test_live_combat_gate(self):
        matcher=Mock()
        r=scan_shop(matcher,None,None,3,[],None,{},RoundReading('1-1','combat'))
        self.assertFalse(r.items)
        matcher.scan.assert_not_called()

    def test_report_leaves_out_private_text(self):
        r=replay()
        self.assertEqual([DATA['items'][i]['name'] for i in r.relics],['龙翼','维生素软糖'])
        sensitive='DO-NOT-SHARE'
        r.trace['title']=[sensitive]
        context=dict(hero='lina',dpi=125,hotkeys=4,gsi='未连接',obs='已关闭',auto=True,
                     highlight=True,manual=False,hud_only=False,watched=1,needed=2,
                     state='未开始',token=sensitive,game=sensitive)
        st=dict(slots=3,profile=None,regions={},enabled=False,language='zh')
        report=public_report(DATA,context,'截图',(960,540),'lina',st,r)
        self.assertNotIn(sensitive,report)
        self.assertIn('预计高亮 2',report)
        self.assertIn('散华',report)

    def test_apply_keeps_watchlist_and_inventory(self):
        st=dict(slots=3,profile=DEFAULT_PROFILE,regions={'title':[.4,0,.6,.05]},
                language='zh',enabled=False)
        original=dict(watchlist={'lina':['item_sange']},token='r'*48)
        app=SimpleNamespace(settings=dict(original),view=Mock(),slots=Mock(),work=Mock(),
                            auto_scan=Mock(),reset_ocr=Mock(),inventory=['item_ogre_axe'],update_status=Mock())
        with tempfile.TemporaryDirectory() as d,patch.object(main,'SETTINGS',Path(d)/'test.json'):
            main.Overlay.configure_scanner(app,st,True,True)
            saved=main.read_settings()
            for key,value in original.items():
                self.assertEqual(saved[key],value)
            self.assertEqual(app.inventory,['item_ogre_axe'])
            self.assertEqual(saved['ocr_regions'],st['regions'])
            self.assertFalse(saved['ocr_enabled'])
            self.assertEqual(saved['ocr_language'],'zh')
            self.assertEqual(saved['profile'],DEFAULT_PROFILE)

    @unittest.skipUnless(os.name=='nt','Requires Windows OCR')
    def test_real_ocr_in_sample_and_relocated_header(self):
        original=sample_picture()
        r=replay(original,enabled=True,language='zh')
        self.assertEqual(r.reading,RoundReading('1-1','backstage'),r.error)
        self.assertTrue(r.trace['next'])
        shifted=Image.new('RGB',original.size)
        shifted.paste(original,(160,90))
        regions={'title':[.545,.1,.655,.146],'next':[.570,.159,.630,.180]}
        ocr=RoundOcr(ROOT/'round-ocr.ps1','zh')
        try:
            self.assertEqual(ocr.read_round(shifted,regions),r.reading)
        finally:
            ocr.close()


if __name__=='__main__':
    unittest.main()
