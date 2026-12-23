"""Self GSI, actual shop screenshot, simulated HUD layouts and the Tk views."""
import json
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener

from PIL import Image

from diagnostics import live_context
from gsi import GsiReceiver, ROUTE, decode
from main import Overlay
from souvenirs import RelicMatcher, Souvenirs

ROOT=Path(__file__).resolve().parents[1]
DATA=json.loads((ROOT/'data.json').read_text(encoding='utf8'))
WING='item_dark_carnival_relic_dancing_dragon'
BEAR='item_dark_carnival_relic_gummy_vitamin'
HEART='item_dark_carnival_relic_eldwurms_heart'
LINA=DATA['heroes']['lina']
POOL=LINA['relic']+LINA['flex']


def packet(items,hero='lina',match='45',state='DOTA_GAMERULES_STATE_GAME_IN_PROGRESS'):
    return decode({'map':{'name':'dark_carnival','matchid':match,'game_state':state},
                   'hero':{'name':'npc_dota_hero_'+hero},'player':{'gold':1600},
                   'items':{k:{'name':v} for k,v in items.items()},
                   'previously':{'items':{'slot2':{'name':HEART}}}})


class PossessionTests(unittest.TestCase):
    def test_direct_player_items_only_and_no_gear_pollution(self):
        s=packet({'slot0':'item_relic','slot1':BEAR,'neutral0':WING,'relic0':BEAR,
                  'stash2':'item_boots','backpack0':'item_boots','tp':'item_tpscroll'})
        self.assertEqual(s.items,('item_relic','item_boots','item_boots'))
        self.assertEqual(s.relics,(BEAR,WING))
        self.assertIsNone(packet({'neutral0':HEART}).items)
        self.assertEqual(packet({'slot0':'item_reaver'}).relics,())
        nested={'team2':{'player0':{'slot0':{'name':BEAR}}}}
        self.assertIsNone(decode({'items':nested}).relics)
        self.assertFalse(decode({'hero':{'name':'npc_dota_hero_lina'},'items':nested}).relics)

    def test_catalog_join_and_current_values(self):
        book=Souvenirs(DATA)
        self.assertEqual(len(book.by_item),184)
        self.assertEqual(len(book.owner),238)
        self.assertTrue(all(rows for rows in book.by_item.values()))
        self.assertEqual(sum(map(len,book.by_item.values())),len(book.owner))
        self.assertEqual(book.by_item[WING][0]['stats'][0]['values'],[0,0,250,500])
        self.assertIn('每3秒',DATA['relicDetails']['item_dark_carnival_relic_wild_raptors'])
        for item,rows in book.by_item.items():
            for row in rows:
                self.assertIn(item,row['keys'])
                self.assertTrue(row['stats'])
                for stat in row['stats']:
                    self.assertEqual(len(stat['values']),4)

    def test_receipt_confirmation_correction_and_reset(self):
        b=Souvenirs(DATA)
        b.receive(('item_dark_carnival_relic_unknown',))
        b.observe((WING,BEAR))
        self.assertFalse(b.held)
        b.observe(None)
        b.observe((WING,BEAR))
        self.assertFalse(b.held)
        b.observe((WING,BEAR))
        self.assertEqual((b.held,b.source,b.total()),((WING,BEAR),'图标',3))
        for _ in range(3):
            b.observe(None)
        self.assertEqual((b.held,b.source),((WING,BEAR),'上次图标'))
        b.receive((HEART,))
        self.assertEqual(b.held,(HEART,))
        b.toggle(BEAR)
        b.toggle(HEART)
        b.receive((WING,))
        self.assertEqual((b.held,b.source),((BEAR,),'手动'))
        b.manual=None
        self.assertEqual((b.held,b.source),((WING,),'GSI'))
        b.observe((WING,BEAR),manual=True)
        self.assertEqual(b.source,'GSI + 图标')
        b.receive(())
        self.assertFalse(b.held)
        b.reset()
        self.assertEqual((b.held,b.source),((),'待识别'))


class IconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader=RelicMatcher(ROOT/'assets',DATA['relicDetails'])

    def test_actual_native_hud_and_scaling(self):
        with Image.open(ROOT/'tests/fixtures/shop.png') as im:
            for w,h in ((960,540),(1280,720),(1600,900),(1920,1080),(2560,1440),(3840,2160)):
                with self.subTest(size=(w,h)):
                    self.assertEqual(self.reader.scan(im.resize((w,h)),POOL),(WING,BEAR))
            self.assertIsNone(self.reader.scan(im,POOL,(765,505,784,528)))
            self.assertIsNone(self.reader.scan(im,POOL,(690,480,820,540)))
        self.assertIsNone(self.reader.scan(Image.new('RGB',(960,540),'white'),POOL))

    @staticmethod
    def layout(names):
        im=Image.new('RGB',(2400,1080))
        for i,name in enumerate(names):
            x=2050-22*(min(4,len(names))-1)+44*(i%4)
            y=1034-72*((len(names)-1)//4-i//4)
            with Image.open(ROOT/'assets'/(name+'.png')) as icon:
                im.paste(icon.convert('RGB').resize((44,44)),(x-22,y-22))
        return im

    def test_centered_odd_even_and_wrapped_rows(self):
        for n in range(1,10):
            expected=tuple(POOL[:n])
            with self.subTest(slots=n):
                self.assertEqual(self.reader.scan(self.layout(expected),POOL),expected)

    def test_shared_art_requires_unambiguous_pool(self):
        mine='item_dark_carnival_relic_proximity_mine'
        other='item_dark_carnival_relic_bombastic_ordnance'
        im=self.layout([mine])
        self.assertEqual(self.reader.scan(im,[mine]),(mine,))
        self.assertEqual(self.reader.scan(im,[other]),(other,))
        self.assertIsNone(self.reader.scan(im,[mine,other]))
        self.assertIsNone(self.reader.scan(im,[]))


class PanelTests(unittest.TestCase):
    def setUp(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
            self.app=app=Overlay(root,DATA,{'token':'a'*48,'auto_scan':False,'ocr_enabled':False})
        self.addCleanup(app.work.shutdown)
        app.receiver.get.return_value=(None,0)
        app.hotkeys.take.return_value=set()
        app.hero.set(LINA['name'])
        self.v=app.view
        self.v.go('pool','纪念品')
        app.render()

    def send(self,snapshot,count):
        self.app.receiver.get.return_value=(snapshot,count)
        with patch('main.foreground_dota_rect',return_value=None):
            self.app.poll()
        self.app.render()

    def test_gsi_in_panel_reset_hero_match_and_disconnect(self):
        a=self.app
        self.send(packet({'slot0':WING,'slot1':'item_boots','neutral':BEAR}),1)
        self.assertEqual(a.inventory,('item_boots',))
        self.assertEqual(a.souvenirs.held,(WING,BEAR))
        self.assertIn('上报 2 件',live_context(a)['souvenirs'])
        a.change_souvenir(HEART)
        a.next_stage()
        self.assertIn(HEART,a.souvenirs.held)
        self.send(packet({'slot0':'item_boots'},match='46'),2)
        self.assertFalse(a.souvenirs.held)
        a.change_souvenir(WING)
        self.send(packet({},hero='axe',match='46'),3)
        self.assertFalse(a.souvenirs.held)
        self.send(packet({'slot1':WING},hero='axe',match='46'),4)
        self.assertEqual(a.souvenirs.held,(WING,))
        self.send(packet({},state='DOTA_GAMERULES_STATE_POST_GAME'),5)
        self.assertFalse(a.souvenirs.held)

    def test_personal_loopback_to_panel_and_obs_then_shop_takes_priority(self):
        a,v=self.app,self.v
        receiver=GsiReceiver('t'*48,port=0)
        self.addCleanup(receiver.close)
        url=f'http://127.0.0.1:{receiver.server.server_address[1]}{ROUTE}'
        message={'auth':{'token':'t'*48},'map':{'name':'camp','matchid':'8'},
                 'hero':{'name':'npc_dota_hero_lina'},'player':{'gold':4123},
                 'items':{'slot1':{'name':'item_boots'},'slot12':{'name':WING},'neutral':{'name':BEAR}}}
        client=build_opener(ProxyHandler({}))
        with client.open(Request(url,data=json.dumps(message).encode()),timeout=3) as response:
            self.assertEqual(response.status,200)
        self.send(*receiver.get())
        self.assertEqual((a.souvenirs.held,a.souvenirs.source),((WING,BEAR),'GSI'))
        self.assertEqual((a.inventory,a.gold.get()),(('item_boots',),'4123'))
        v.open_souvenirs('镶嵌强化',True)
        v.obs_enabled.set(True)
        v.last_rect=(0,0,2560,1440)
        v.game_active=True
        a.render()
        frame=v.obs_frame().decode('utf8')
        for text in ['专属强化','传说','施法距离加成','僵尸攻击力']:
            self.assertIn(text,frame)
        self.assertNotIn('t'*48,frame)
        a.shop_visible=True
        self.assertNotIn('专属强化',v.obs_frame().decode('utf8'))

    def test_background_capture_without_ocr_and_with_no_shop(self):
        a=self.app
        self.send(packet({'slot0':'item_boots'}),1)
        with Image.open(ROOT/'tests/fixtures/shop.png') as source:
            image=source.convert('RGB')
        image.paste('black',(0,0,960,470))
        with patch('main.foreground_dota_rect',return_value=(0,0,960,540)), \
                patch('main.grab_player_view',return_value=image):
            for _ in range(2):
                a.scan_visible()
                a.future[3].result(timeout=10)
                a.poll()
        self.assertEqual(a.souvenirs.held,(WING,BEAR))
        self.assertFalse(a.shop_visible)
        self.assertEqual(a.inventory,('item_boots',))

    def test_owned_and_exclusive_order_search_manual_and_demo(self):
        a,v=self.app,self.v
        a.souvenirs.receive((BEAR,WING))
        a.render()
        self.assertEqual([row[0] for row in v.rows[:2]],[BEAR,WING])
        v.open_souvenirs('镶嵌强化',True)
        a.render()
        self.assertEqual([a.souvenirs.owner[r[0]] for r in v.rows],[BEAR,BEAR,WING])
        self.assertTrue(v.show_held_hud())
        self.assertEqual(len(a.rows_for('镶嵌强化','龙翼',only_owned=True)),1)
        self.assertEqual(len({r[0] for r in a.rows_for('镶嵌强化')}),len(a.rows_for('镶嵌强化')))
        v.open_souvenirs('纪念品')
        a.render()
        v.listing.actions[1][3]()
        a.render()
        self.assertEqual(a.souvenirs.held,(WING,))
        a.change_souvenir()
        self.assertEqual(a.souvenirs.held,(BEAR,WING))
        a.demo()
        a.render()
        self.assertEqual(a.souvenirs.source,'演示')
        self.assertFalse(v.show_held_hud())
        self.send(packet({'slot1':WING}),1)
        self.assertEqual(a.souvenirs.held,(WING,))

    def test_off_pool_gift_is_included_but_not_other_heroes(self):
        a=self.app
        gift='item_dark_carnival_relic_warped_saw'
        self.assertNotIn(gift,POOL)
        a.souvenirs.receive((gift,))
        rows=a.rows_for('镶嵌强化',only_owned=True)
        self.assertTrue(rows)
        self.assertTrue(all(a.souvenirs.owner[r[0]]==gift for r in rows))
        self.assertEqual(a.rows_for('纪念品')[0][0],gift)
        self.assertNotIn('item_dark_carnival_relic_bombastic_ordnance',
                         {r[0] for r in a.rows_for('纪念品')})


if __name__=='__main__':
    unittest.main()
