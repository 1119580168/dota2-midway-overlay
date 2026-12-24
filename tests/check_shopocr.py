"""Visible shop labels. No game or desktop capture required."""
from pathlib import Path
import json
import os
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

from diagnostics import (NAME_SAMPLE_ITEMS, clean_regions, inspect_frame, name_sample_picture,
                         position, public_report)
from main import Overlay
from model import ShopModel
from roundocr import RoundOcr
from screen import DEFAULT_PROFILE, FOUR_PROFILE, Matcher
from shopocr import ShopNames, effective_mode, name_boxes, normalize, resolve, shop_mode, valid_name_region

ROOT=Path(__file__).resolve().parents[1]
DATA=json.loads((ROOT/'data.json').read_bytes())
HERO=DATA['heroes']['sniper']
POOL=HERO['normal']+HERO['antique']+ShopModel(DATA).intermediate(HERO)
KEEN,KAYA,CRIT=NAME_SAMPLE_ITEMS
TARGETS={KEEN:(KEEN,)}
SETTINGS=dict(enabled=False,slots=3,profile=None,regions={},language='zh',shop_mode='hybrid')


def recognizer(*answers):
    engine=Mock(recognizer='zh-Hans-CN',languages='zh-Hans-CN')
    engine.recognize.side_effect=answers
    return engine


def replay(engine,**kwargs):
    return inspect_frame(DATA,name_sample_picture(),hero='sniper',targets=TARGETS,
                         ocr_factory=Mock(return_value=engine),**{**SETTINGS,**kwargs})


QUAD=('item_yasha','item_aether_lens','item_pipe','item_lesser_crit')
QUAD_NAMES=('夜叉','以太透镜','洞察烟斗','水晶剑')
WRONG=(QUAD[0],'item_dc_quickening_charm','item_dc_vambrace',QUAD[3])
VOID=DATA['heroes']['void_spirit']
FORECAST=VOID['normal']+VOID['antique']+ShopModel(DATA).intermediate(VOID)


def four_shop(height,icons,*,labels=False):
    """Controlled 16:9 four-column fixture, independent of the selected hero."""
    width=round(height*16/9)
    frame=Image.new('RGB',(width,height),(17,14,24))
    draw=ImageDraw.Draw(frame)
    if labels:
        font=ImageFont.truetype('msyh.ttc',round(height*9/540))
    for (rx,ry,rw),key,name in zip(FOUR_PROFILE,icons,QUAD_NAMES):
        x,y,w=round(width*rx),round(height*ry),round(width*rw)
        cy=round(y-height*41/540)
        draw.rectangle((x-1.18*w,cy-.22*w,x+1.18*w,cy+.24*w),fill=(74,55,50))
        if labels:
            draw.text((x,cy),name,font=font,anchor='mm',fill=(247,243,242))
        else:
            # Distinct pixels are important: identical plates share a cached read.
            draw.text((x,cy),'slot '+str(QUAD_NAMES.index(name)),fill='white',anchor='mm')
        if key:
            with Image.open(ROOT/'assets'/(key+'.png')) as src:
                art=src.convert('RGBA').resize((w,round(w*.68)),Image.Resampling.LANCZOS)
                frame.paste(art,(x-w//2,y-art.height//2),art)
    return frame


class MatchingTests(unittest.TestCase):
    def test_full_name_only_and_candidates(self):
        self.assertEqual(shop_mode(None),'auto')
        self.assertEqual(shop_mode('unexpected'),'auto')
        labels=ShopNames(DATA['items'])
        self.assertIn('item_cyclone',labels.index[normalize("ＥＵＬ’S Scepter of Divinity")])
        self.assertIn(KEEN,labels.index[normalize(' 基 恩\n镜 片 ')])
        for wrong in ['基恩镜','基恩镜片2','基恩镜片 982','夜又']:
            self.assertNotIn(normalize(wrong),labels.index)
        box=name_boxes((2560,1440),DEFAULT_PROFILE)[0]
        pic=name_sample_picture()
        engine=recognizer('Keen Optic')
        self.assertEqual(labels.read(engine,pic,box,{KAYA})[1],set())
        self.assertEqual(labels.read(engine,pic,box,POOL)[1],{KEEN})
        engine.recognize.assert_called_once()
        self.assertEqual(labels.read(engine,pic,box,POOL,box),('',set()))

    def test_full_dictionary_is_independent_of_hero_forecast(self):
        matcher=Matcher(ROOT/'assets',DATA['items'],DATA)
        self.assertNotIn(QUAD[1],FORECAST)
        self.assertNotIn(QUAD[2],FORECAST)
        self.assertEqual(len(matcher.shop_ids),184)
        self.assertFalse(matcher.shop_ids.intersection(DATA['relicDetails']))
        items=matcher.scan(four_shop(1080,QUAD),FOUR_PROFILE,FORECAST,mode='icon').items
        self.assertEqual(items,QUAD)
        for hero in DATA['heroes'].values():
            forecast=hero['normal']+hero['antique']+ShopModel(DATA).intermediate(hero)
            self.assertTrue(set(QUAD)<=matcher.offer_ids(forecast))
        self.assertNotIn(QUAD[2],FORECAST)

    def test_auto_resolution_and_duplicate_art(self):
        self.assertEqual(effective_mode('auto',1079),'hybrid')
        self.assertEqual(effective_mode('auto',1080),'name')
        self.assertEqual(effective_mode('hybrid',2160),'hybrid')
        self.assertEqual(effective_mode('icon',1440),'icon')
        matcher=Matcher(ROOT/'assets',DATA['items'],DATA)
        boots={'item_dc_tranquil_boots','item_tranquil_boots'}
        self.assertEqual(matcher.offer_ids([])&boots,boots)
        for key in boots:
            self.assertEqual(matcher.offer_ids([key])&boots,{key})
        self.assertEqual(len([x for x in matcher.offer_ids(['item_dagon']) if x.startswith('item_dagon')]),5)

    def test_four_names_survive_outside_pool_and_conflicting_icons(self):
        # Simulate exactly what was in the two diagnostic columns. The
        # scanned item names are valid even though the hero forecast differs.
        for hero in ('void_spirit',None):
            engine=recognizer(*QUAD_NAMES)
            rec=inspect_frame(DATA,four_shop(1080,WRONG),hero=hero,slots=4,profile=None,
                              regions={},language='zh',targets={k:(k,) for k in QUAD[1:3]},
                              enabled=False,ocr_factory=Mock(return_value=engine),shop_mode='auto')
            self.assertEqual(rec.result.items,QUAD)
            self.assertEqual(rec.outside,QUAD[1:3] if hero else ())
            self.assertEqual([ck.method for ck in rec.checks],['图文一致','名称优先','名称优先','图文一致'])
            self.assertEqual([(i.item,i.slot,star) for i,star in rec.matches],
                             [(QUAD[1],1,True),(QUAD[2],2,True)])

    def test_ambiguous_dagon(self):
        options=ShopNames(DATA['items']).index[normalize('达贡之神力')]
        self.assertEqual(len(options),5)
        for mode in ('hybrid','name'):
            self.assertEqual(resolve('',options,mode),('','','同名待定'))
            self.assertEqual(resolve('item_dagon_4',options,mode),('item_dagon_4','图标辨级',''))
            self.assertEqual(resolve(KAYA,options,mode)[0],'')

    def test_competing_answers(self):
        for mode,second in [('hybrid',''),('name',CRIT)]:
            result=replay(recognizer('基恩镜片','水晶剑','水晶剑'),shop_mode=mode)
            self.assertEqual(result.checks[1].chosen,second)
            self.assertEqual(result.checks[1].best,KAYA)
            if not second:
                self.assertEqual(result.checks[1].status,'图文冲突')
                self.assertEqual([i.slot for i in result.result.icons],[0,2])
            else:
                self.assertEqual(result.checks[1].method,'名称优先')

    def test_icon_mode_and_hidden_areas(self):
        engine=Mock()
        result=replay(engine,shop_mode='icon')
        self.assertEqual(result.result.items,(KAYA,CRIT))
        self.assertFalse(engine.method_calls)
        for box in [(535,155,789,210),(610,238,745,330)]:
            engine=recognizer('慧光','水晶剑')
            result=replay(engine,blocked=box)
            self.assertEqual(result.result.items,(KAYA,CRIT))
            self.assertEqual(engine.recognize.call_count,2)
            self.assertEqual(result.checks[0].raw_name,'')
            self.assertFalse(result.matches)

    def test_separate_round_switch_and_failure(self):
        engine=recognizer('基恩镜片','慧光','水晶剑')
        result=replay(engine)
        engine.read_round.assert_not_called()
        engine.close.assert_called_once()
        self.assertEqual(result.result.items,NAME_SAMPLE_ITEMS)
        self.assertTrue(result.matches[0][1])
        for failure in (OSError('private-path'),ValueError('private-path')):
            engine=recognizer('基恩镜片',failure)
            result=replay(engine)
            self.assertTrue(result.error)
            self.assertNotIn('private-path',result.error)
            self.assertEqual(result.result.items,(KAYA,CRIT))
            self.assertEqual(len(result.checks),3)
            self.assertFalse(result.matches)
            engine.close.assert_called_once()

    def test_privacy(self):
        secret='private-chat-text'
        result=replay(recognizer(secret,secret,secret,'慧光','水晶剑'))
        self.assertEqual(result.checks[0].raw_name,secret)
        context=dict(hero='sniper',dpi=100,hotkeys=4,gsi='未连接',obs='已关闭',auto=True,
                     highlight=True,manual=False,hud_only=False,watched=1,needed=1,state='未开始')
        report=public_report(DATA,context,'截图',(2560,1440),'sniper',SETTINGS,result)
        self.assertNotIn(secret,report)
        self.assertIn('图文一致',report)
        self.assertIn('图文互校',report)

    def test_four_columns_and_manual_offset(self):
        profile=DEFAULT_PROFILE+[[706/960,106/540,38/960]]
        region=position((545,151,803,201),2560,1440,item=True)
        self.assertTrue(valid_name_region(region,profile))
        self.assertFalse(valid_name_region([.10,.1,.15,.12],profile))
        self.assertFalse(valid_name_region([.22,.1,.44,.12],profile))
        self.assertEqual(clean_regions({'item':region,'next':None}),{'item':region})
        boxes=name_boxes((2560,1440),profile,region)
        self.assertEqual(boxes[0],(545,151,803,201))
        self.assertEqual(boxes[3],(1753,151,2011,201))
        image=name_sample_picture()
        image.paste(image.crop((532,132,812,376)),(1740,132))
        m=Matcher(ROOT/'assets',DATA['items'],DATA)
        engine=recognizer('基恩镜片','慧光','水晶剑')
        result=m.scan(image,profile,POOL,name_region=region,engine=engine)
        self.assertEqual(result.items,(*NAME_SAMPLE_ITEMS,KEEN))
        self.assertEqual(result.icons[-1].slot,3)
        self.assertEqual(engine.recognize.call_count,3)

    def test_single_glyph_is_not_a_replacement(self):
        self.assertEqual(resolve('',set(),'hybrid')[0],'')
        m=Matcher(ROOT/'assets',DATA['items'],DATA)
        m.names.index['极']={KEEN}
        result=m.scan(name_sample_picture(),None,POOL,partial=True,engine=recognizer('极','慧光','水晶剑'))
        self.assertEqual(result.items,(KAYA,CRIT))


@unittest.skipUnless(os.name=='nt','Requires Windows Chinese OCR')
class WindowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=RoundOcr(ROOT/'round-ocr.ps1','zh')
        cls.addClassCleanup(cls.engine.close)
        cls.matcher=Matcher(ROOT/'assets',DATA['items'],DATA)

    @unittest.skipUnless((Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/msyh.ttc').exists(),
                         'Test font not available')
    def test_real_ocr_four_offers_at_hd_and_above(self):
        for height in (1080,1440,2160):
            for icons in ((QUAD[0],None,None,QUAD[3]),WRONG):
                frame=four_shop(height,icons,labels=True)
                result=self.matcher.scan(frame,FOUR_PROFILE,FORECAST,engine=self.engine,mode='auto')
                self.assertEqual(result.items,QUAD,(height,icons))

    def test_hover_real_nameplates(self):
        frame=name_sample_picture()
        for w,h in ((2560,1440),(1920,1080),(3840,2160)):
            checks=[]
            result=self.matcher.scan(frame.resize((w,h)),None,POOL,engine=self.engine,checks=checks)
            self.assertEqual(result.items,NAME_SAMPLE_ITEMS)
            self.assertEqual(checks[0].method,'名称补认')
            self.assertEqual([i.method for i in checks[1:]],['图文一致']*2)

    def test_hidden_components_and_limited(self):
        frame=Image.new('RGB',(2560,1440))
        for name,pos in [('offer-components',(488,132)),('offer-limited',(1710,200))]:
            with Image.open(ROOT/'tests/fixtures'/(name+'.png')) as source:
                frame.paste(source,pos)
        for rect in [(504,608,599,685),(504,386,599,456),(1725,574,1795,627)]:
            frame.paste('black',rect)
        wanted={'item_mithril_hammer','item_ogre_axe','item_aether_lens'}
        result=self.matcher.scan(frame,None,POOL,partial=True,wanted=wanted,engine=self.engine)
        extras=[i for i in result.icons if i.kind!='offer']
        self.assertEqual({i.item for i in extras},wanted)
        self.assertEqual([i.kind for i in extras],['part','part','limited'])
        self.assertTrue(all(i.method=='名称补认' for i in extras))
        result=self.matcher.scan(frame,None,POOL,partial=True,wanted=wanted,
                                 engine=self.engine,blocked=(599,617,800,640))
        self.assertNotIn('item_ogre_axe',{i.item for i in result.icons})

    def test_worker_without_round_ocr(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
            app=Overlay(root,DATA,dict(token='a'*48,auto_scan=False,ocr_enabled=False,ocr_language='zh'))
        self.addCleanup(app.work.shutdown)
        self.addCleanup(app.reset_ocr)
        app.hero.set(HERO['name'])
        app.view.show('hidden')
        app.receiver.get.return_value=(None,0)
        app.hotkeys.take.return_value=set()
        self.assertEqual(app.shop_ocr_mode,'auto')
        with patch('main.foreground_dota_rect',return_value=(0,0,2560,1440)), \
                patch('main.grab_player_view',return_value=name_sample_picture()):
            for pass_no in (1,2):
                app.scan_visible()
                result,reading,relics,phase=app.future[3].result(timeout=20)
                self.assertEqual(result.items,NAME_SAMPLE_ITEMS)
                self.assertEqual(reading.phase,'unknown')
                app.poll()
                self.assertEqual(app.shop_capture is not None,pass_no==2)
            with patch('main.write_settings') as write:
                app.configure_scanner(dict(SETTINGS,shop_mode='icon'),False,True)
                self.assertEqual(write.call_args.args[0]['shop_ocr_mode'],'icon')
            app.scan_visible(manual=True)
            self.assertEqual(app.future[3].result(timeout=20)[0].items,(KAYA,CRIT))
            self.assertIsNone(app.ocr)


if __name__=='__main__':
    unittest.main()
