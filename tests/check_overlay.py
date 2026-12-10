import json
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

from PIL import Image

from gsi import GsiReceiver, ROUTE, decode
from main import Overlay
from model import ShopModel
from overlay_ui import hud_bounds, TABS
from screen import DEFAULT_PROFILE, Matcher, Recognition, OverlayHotkeys, ShopIcon
from roundocr import RoundOcr, RoundReading, parse_round

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT/'data.json').read_text(encoding='utf-8'))


class EstimateTests(unittest.TestCase):
    def setUp(self):
        self.model = ShopModel(DATA)

    def rows(self, owned=(), gold=4600, seen=frozenset(), skipped=frozenset(), pinned=frozenset()):
        return {offer.item:offer for offer,kind in self.model.regular(
            'axe',owned,gold,'2-2',seen,skipped,{'item_black_king_bar'},pinned,3,True
        )}

    def test_shared_component_and_observation_multipliers(self):
        baseline = self.rows()
        owned = self.rows(('item_reaver',))
        self.assertGreater(owned['item_satanic'].weight,baseline['item_satanic'].weight)
        self.assertGreater(owned['item_satanic'].probability,baseline['item_satanic'].probability)
        skipped = self.rows(skipped={'item_black_king_bar'})
        self.assertLess(skipped['item_black_king_bar'].probability,baseline['item_black_king_bar'].probability)
        self.assertAlmostEqual(sum(row.probability or 0 for row in owned.values()),3)
        locked = self.rows(pinned={'item_black_king_bar'})
        self.assertEqual(locked['item_black_king_bar'].probability,1)
        self.assertAlmostEqual(sum(row.probability or 0 for row in locked.values()),3)

    def test_unknown_values_do_not_turn_into_zero_probabilities(self):
        self.assertTrue(all(row.probability is None for row in self.rows(gold=None).values()))
        self.assertTrue(all(row.probability is None for row in self.rows(owned=None).values()))

    def test_missing_components_account_for_copies_and_held_scrolls(self):
        plan=self.model.component_plan
        self.assertIsNone(plan('item_black_king_bar',None))
        self.assertEqual(plan('item_moon_shard',()).parts,('item_hyperstone',)*2)
        self.assertEqual(plan('item_moon_shard',('item_hyperstone',)).parts,('item_hyperstone',))
        self.assertEqual(plan('item_moon_shard',('item_hyperstone',)*2).parts,())
        self.assertEqual(plan('item_moon_shard',('item_moon_shard',)).costs,())
        hammer=('item_mithril_hammer',)
        bkb=plan('item_black_king_bar',hammer)
        self.assertEqual((bkb.parts,bkb.direct_scroll,sum(bkb.costs)),(('item_ogre_axe',),1450,2450))
        scroll=plan('item_black_king_bar',hammer+('item_ogre_axe',))
        self.assertEqual((scroll.parts,scroll.costs),((),(1450,)))
        self.assertEqual(plan('item_black_king_bar',hammer+('item_recipe_black_king_bar',)).costs,(1000,))

    def test_nested_parts_do_not_spend_the_same_item_twice(self):
        plan=self.model.component_plan
        arms=plan('item_dc_vambrace',('item_circlet',))
        self.assertEqual(arms.parts,('item_bracer','item_bracer'))
        self.assertEqual(arms.basics.count('item_circlet'),1)
        self.assertEqual(arms.basics.count('item_gauntlets'),2)
        self.assertEqual((arms.direct_scroll,arms.scroll_gold),(990,1410))
        owned=('item_null_talisman',)
        auto=plan('item_dc_vambrace',owned)
        self.assertEqual((auto.recipe_index,auto.parts),(1,owned))
        self.assertEqual(plan('item_dc_vambrace',owned,2).parts,('item_wraith_band',)*2)
        boots=plan('item_guardian_greaves',('item_arcane_boots','item_chainmail'))
        self.assertEqual(boots.parts,('item_mekansm',))
        self.assertEqual(boots.basics,('item_headdress',))

    def test_component_sources_are_other_direct_recipes_only(self):
        target='item_black_king_bar'
        sources=self.model.shared_parts(target,(target,'item_sange','item_guardian_greaves'))
        self.assertEqual(sources['item_ogre_axe'],'item_sange')
        self.assertNotIn('item_mithril_hammer',sources)
        self.assertNotIn('item_boots',sources)
        self.assertNotIn('item_ogre_axe',self.model.shared_parts(target,(target,)))
        self.assertEqual(self.model.shared_parts('item_dc_paladin_sword',('item_sange',))['item_sange'],'item_sange')

    def test_children_keep_the_stock_allocation_and_independent_recipes(self):
        item='item_treads_of_ermacor'
        owned=('item_circlet','item_boots')
        choices={('item_power_treads',):1,('item_dc_vambrace',):2}
        plan=self.model.component_plan(item,owned,choices=choices)
        self.assertEqual(plan.descendant(('item_power_treads',)).parts,('item_gloves','item_robe'))
        vambrace=plan.descendant(('item_dc_vambrace',))
        self.assertEqual(vambrace.parts,('item_wraith_band',)*2)
        self.assertEqual(sum(child.parts.count('item_circlet') for _,child in vambrace.children),1)
        self.assertEqual(sum(plan.costs),plan.direct_scroll+sum(sum(p.costs) for _,p in plan.children))
        self.assertIsNone(plan.descendant(('item_dc_vambrace','item_bracer')))

    def test_all_shop_recipes_have_a_complete_breakdown(self):
        for key,record in self.model.items.items():
            for index,recipe in enumerate(record.get('recipes',())):
                with self.subTest(key=key,index=index):
                    plan=self.model.component_plan(key,(),index)
                    self.assertEqual(plan.parts,tuple(recipe['parts']))
                    self.assertEqual(sum(plan.costs),plan.scroll_gold+sum(map(self.model.price,plan.basics)))
                    self.assertFalse(self.model.component_plan(key,recipe['parts'],index).parts)

    def test_new_antique_eligibility_and_recipe_offers(self):
        cases=(('item_dc_apex',31,3000),('item_dc_arcanists_armor',15,1500),
               ('item_dc_vermillion_robe',10,1000),('item_dc_vindicators_axe',16,250))
        for item,hero_count,cost in cases:
            with self.subTest(item=item):
                heroes={hero for hero,pool in DATA['heroes'].items() if item in pool['antique']}
                self.assertEqual(len(heroes),hero_count)
                self.assertIn('dawnbreaker',heroes)
                record=DATA['items'][item]
                self.assertTrue(record['antique'] and record['requiresOffer'])
                for recipe in record['recipes']:
                    self.assertEqual(recipe['scroll'],cost)
                    offer=self.model._route(item,recipe['parts'],10000,10000,set(),set(),set(),set(),True)
                    self.assertEqual(offer.remaining,cost)
                    self.assertGreater(offer.weight,0)
        self.assertIn('item_dc_arcanists_armor',DATA['heroes']['bex']['antique'])
        self.assertNotIn('item_dc_vermillion_robe',DATA['heroes']['bex']['antique'])
        self.assertNotIn('item_dc_vindicators_axe',DATA['heroes']['bex']['antique'])
        for pool in DATA['heroes'].values():
            self.assertNotIn('item_dc_vambrace',pool['antique'])
            self.assertIn('item_dc_vambrace',self.model.intermediate(pool))

    def test_limited_probability_is_conditional(self):
        early = self.model.limited(1000,'1-1')
        late = self.model.limited(1000,'2-2')
        self.assertEqual(len(early),27)
        self.assertAlmostEqual(sum(row.probability or 0 for row in late),1)
        self.assertGreater(next(row.probability for row in early if row.item=='item_bracer'),0)
        self.assertEqual(next(row.probability for row in late if row.item=='item_bracer'),0)


class DisplayTests(unittest.TestCase):
    def test_launch_during_game_starts_in_passive_hud(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
            app=Overlay(root,DATA,{'token':'a'*48},start_rect=(0,0,1600,900))
        self.addCleanup(app.work.shutdown)
        self.assertEqual(app.view.mode,'hud')
        self.assertEqual(root.winfo_height(),app.view.hud.px(44))
        self.assertFalse(app.view.panel.winfo_ismapped())
        self.assertTrue(app.view.game_active)

    def test_highlight_uses_deep_missing_parts_even_with_closed_tree(self):
        target='item_treads_of_ermacor'
        app,v=self.tree_view([target],inventory=('item_boots','item_circlet'))
        v.set_all_branches(False)
        app.render()
        self.assertNotIn('item_boots',v.route_targets())
        self.assertIn('item_circlet',v.route_targets())
        self.assertIn('item_gauntlets',v.route_targets())
        self.assertIn('item_bracer',v.route_targets())
        self.assertIn('item_dc_vambrace',v.route_targets())
        v.cycle_watch_recipe(target,('item_dc_vambrace',))
        self.assertIn('item_null_talisman',v.route_targets())
        self.assertNotIn('item_bracer',v.route_targets())
        app.set_inventory(('item_dc_vambrace',),True)
        self.assertNotIn('item_null_talisman',v.route_targets())
        app.set_inventory((target,),True)
        self.assertFalse(v.route_targets())

    def test_physical_marks_follow_confirmed_shelf_inventory_and_focus(self):
        app,v=self.tree_view(['item_black_king_bar','item_yasha','item_ultimate_scepter'],TABS[0])
        v.follow_game((120,80,1080,620))
        box1,box2=(385,93,423,119),(191,147,222,169)
        frame=Recognition(('item_sange','item_yasha'),'ok',False,(
            ShopIcon('item_sange',0,(234,93,272,119)),ShopIcon('item_yasha',1,box1),
            ShopIcon('item_ogre_axe',0,box2,'part')),(960,540))
        def update(info=frame,manual=False):
            app.apply_screen(info,RoundReading('1-1','backstage'),manual)
            app.render()
        update()
        self.assertIsNone(v.highlights.current)
        update()
        self.assertEqual(v.highlights.current[1],((box1,True),(box2,False)))
        self.assertEqual(v.shop_hits['item_ogre_axe'],['item_black_king_bar','item_ultimate_scepter'])
        self.assertIn('item_sange',v.hit_offers)
        self.assertNotIn('item_sange',v.shop_hits)
        v.show('hidden')
        self.assertIsNone(v.highlights.current)
        v.show('hud')
        self.assertIsNotNone(v.highlights.current)
        app.set_inventory(('item_ogre_axe',),True)
        app.render()
        self.assertEqual(v.highlights.current[1],((box1,True),))
        v.highlight_shop.set(False)
        app.render()
        self.assertIsNone(v.highlights.current)
        self.assertFalse(v.shop_hits)
        v.highlight_shop.set(True)
        app.render()
        update(Recognition(('item_pers',),'changing'))
        self.assertIsNone(v.highlights.current)
        update(manual=True)
        v.follow_game((0,0,1600,900))
        self.assertIsNone(v.highlights.current)
        v.follow_game((0,0,960,540))
        self.assertIsNotNone(v.highlights.current)
        v.follow_game(None)
        self.assertIsNone(v.highlights.current)
        v.follow_game((0,0,960,540))
        self.assertIsNone(v.highlights.current)
        update(manual=True)
        app.apply_screen(Recognition(None,''),RoundReading('1-1','combat','1-2'),False)
        app.render()
        self.assertIsNone(v.highlights.current)
        app.record_shelf(('item_yasha',))
        app.render()
        self.assertIn('item_yasha',v.shop_hits)
        self.assertIsNone(v.highlights.current)

    def tree_view(self,items,tab=TABS[1],inventory=(),watch=True):
        root=tk.Tk()
        self.addCleanup(root.destroy)
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
            app=Overlay(root,DATA,{'token':'a'*48})
        self.addCleanup(app.work.shutdown)
        app.auto_scan.set(False)
        app.receiver.get.return_value=(None,0)
        app.hotkeys.take.return_value=set()
        app.hero.set(DATA['heroes']['lina']['name'])
        app.watchlist={'lina':list(items)}
        v=app.view
        v.go('pool',tab)
        if watch:
            v.toggle_watch_filter()
        app.render()
        if inventory is not None:
            app.set_inventory(inventory,True)
        app.render()
        return app,v

    def test_branch_clicks_keep_siblings_and_hud_in_sync(self):
        key='item_treads_of_ermacor'
        treads=(key,'item_power_treads')
        arm=(key,'item_dc_vambrace')
        app,v=self.tree_view([key],inventory=('item_boots','item_circlet'))
        def click(x,y):
            self.assertEqual(v.listing.click(SimpleNamespace(x=v.px(x),y=v.px(y))),'break')
            app.render()
            self.assertIsNone(v.detail)
        self.assertEqual(len(v.watch_rows[key].lines),2)
        click(32,60)
        self.assertTrue(v.branch_open(treads))
        self.assertFalse(v.branch_open(arm))
        self.assertEqual(v.watch_rows[key].counts,{'item_belt_of_strength':1,'item_gloves':1,'item_dc_vambrace':1})
        click(367,60)
        self.assertTrue(v.branch_open(treads))
        self.assertIn('item_robe',v.watch_rows[key].counts)
        click(29,116)
        click(44,144)
        self.assertTrue(v.branch_open(arm+('item_bracer',)))
        self.assertEqual(v.watch_rows[key].counts['item_circlet'],1)
        self.assertEqual(v.watch_rows[key].counts['item_gauntlets'],2)
        app.set_inventory(('item_boots','item_bracer','item_gloves'),True)
        app.render()
        self.assertEqual(v.watch_rows[key].counts,{'item_robe':1,'item_circlet':1,'item_gauntlets':1})
        click(26,60)
        self.assertFalse(v.branch_open(treads))
        self.assertTrue(v.branch_open(arm))
        self.assertIn('item_power_treads',v.watch_rows[key].counts)
        click(20,25)
        self.assertFalse(v.watch_rows[key].lines)
        click(20,25)
        self.assertTrue(v.branch_open(arm))
        self.assertFalse(v.branch_open(treads))
        v.set_split(True)
        app.render()
        self.assertIn('item_robe',v.watch_rows[key].counts)
        v.set_split(False)
        app.render()
        self.assertNotIn('item_robe',v.watch_rows[key].counts)

    def test_catalogue_preview_and_detail_tree_without_backpack(self):
        item='item_guardian_greaves'
        app,v=self.tree_view([],TABS[0],None,False)
        v.query.set(DATA['items'][item]['name'])
        app.render()
        self.assertFalse(v.watch_rows)
        v.listing.click(SimpleNamespace(x=v.px(17),y=v.px(21)))
        app.render()
        self.assertTrue(v.watch_rows[item].preview)
        self.assertFalse(v.watch_rows[item].counts)
        self.assertEqual(len(v.watch_rows[item].lines),2)
        v.listing.click(SimpleNamespace(x=v.px(116),y=v.px(15)))
        app.render()
        self.assertEqual(v.detail[0],item)
        v.body.click(SimpleNamespace(x=v.px(147),y=v.px(280)))
        app.render()
        self.assertIsNone(v.detail)
        self.assertTrue(v.branch_open((item,'item_arcane_boots')))
        self.assertTrue(v.branch_open((item,'item_mekansm')))
        app.set_inventory(('item_arcane_boots',),True)
        app.render()
        self.assertFalse(v.watch_rows[item].preview)
        self.assertNotIn('item_boots',v.watch_rows[item].counts)
        self.assertIn('item_chainmail',v.watch_rows[item].counts)
        v.go('pool',TABS[4])
        v.query.set(DATA['items']['item_force_staff']['name'])
        app.render()
        v.set_all_branches(True)
        app.render()
        self.assertTrue(v.watch_rows['item_force_staff'].lines)

    def test_scroll_reaches_the_end_of_a_single_deep_recipe(self):
        key='item_dc_devils_will'
        app,v=self.tree_view([key])
        v.height=486
        v.body.click(SimpleNamespace(x=v.px(174),y=v.px(220)))
        app.render()
        self.assertEqual(len(v.rows),1)
        self.assertGreater(v.card_heights[0],v.list_height)
        self.assertEqual(max(len(line[0].path) for line in v.watch_rows[key].lines),7)
        v.scroll(100)
        self.assertEqual(v.offset+v.list_height,v.card_heights[0])
        labels=[v.listing.itemcget(k,'text') for k in v.listing.find_all() if v.listing.type(k)=='text']
        self.assertIn(DATA['items']['item_recipe_dagon']['name'],labels)
        v.body.click(SimpleNamespace(x=v.px(174),y=v.px(220)))
        app.render()
        self.assertFalse(v.watch_rows[key].lines)
        self.assertEqual((v.offset,v.max_offset),(0,0))

    def test_live_watch_cards_and_hud_follow_inventory_and_shelf(self):
        root=tk.Tk()
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
            app=Overlay(root,DATA,{'token':'a'*48})
            view=app.view
            def labels(canvas):
                return [canvas.itemcget(k,'text') for k in canvas.find_all() if canvas.type(k)=='text']
            try:
                app.hero.set(DATA['heroes']['lina']['name'])
                app.watchlist={'lina':['item_black_king_bar','item_moon_shard']}
                view.go('pool',TABS[0])
                view.toggle_watch_filter()
                app.render()
                self.assertIn('背包待同步',labels(view.listing))
                app.set_inventory(('item_mithril_hammer',),True)
                app.record_shelf(('item_sange','item_yasha','item_oblivion_staff'))
                app.render()
                self.assertIn('查散华',labels(view.listing))
                self.assertIn('食人魔之斧',labels(view.listing))
                self.assertNotIn(DATA['items']['item_mithril_hammer']['name'],labels(view.listing))
                self.assertIn(DATA['items']['item_hyperstone']['name']+' ×2',labels(view.listing))
                view.show('hud')
                self.assertIn('查散华',labels(view.hud))
                self.assertIn('×2',labels(view.hud))
                view.show('panel')
                reroll=Recognition(('item_yasha',),'')
                app.apply_screen(reroll,RoundReading('1-1','backstage'),False)
                app.render()
                self.assertNotIn('查散华',labels(view.listing))
                self.assertFalse(app.parts_shelf())
                app.apply_screen(reroll,RoundReading('1-1','backstage'),False)
                self.assertEqual(app.parts_shelf(),('item_yasha',))
                app.set_inventory(('item_mithril_hammer','item_ogre_axe','item_hyperstone'),True)
                app.render()
                self.assertIn('配件已齐 · 卷轴 1,450 金',labels(view.listing))
                self.assertNotIn('食人魔之斧',labels(view.listing))
                self.assertIn(DATA['items']['item_hyperstone']['name'],labels(view.listing))
                app.set_inventory(('item_black_king_bar',),True)
                app.render()
                self.assertIn('已持有成品',labels(view.listing))
                view.toggle_watch_filter()
                app.render()
                self.assertFalse(view.watch_rows)
            finally:
                app.work.shutdown()
                root.destroy()

    def test_antique_recipe_switching_and_expanded_list_scroll(self):
        root=tk.Tk()
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
            app=Overlay(root,DATA,{'token':'a'*48})
            v=app.view
            try:
                hero='crystal_maiden'
                item='item_dc_apex'
                app.hero.set(DATA['heroes'][hero]['name'])
                app.watchlist={hero:DATA['heroes'][hero]['antique'][:]}
                v.go('pool',TABS[1])
                v.toggle_watch_filter()
                app.render()
                app.set_inventory(('item_mystic_staff','item_null_talisman'),True)
                app.render()
                self.assertEqual(v.watch_rows[item].counts,{'item_dc_vambrace':1})
                self.assertNotIn(item,v.route_targets().get('item_mystic_staff',()))
                self.assertIn(item,v.route_targets()['item_dc_vambrace'])
                v.cycle_watch_recipe(item)
                app.render()
                self.assertEqual(v.watch_rows[item].counts,{'item_dc_vambrace':1,'item_eagle':1})
                self.assertIn(item,v.route_targets()['item_eagle'])
                v.cycle_watch_recipe(item)
                v.cycle_watch_recipe(item)
                self.assertNotIn((hero,item),v.recipe_choices)
                v.set_split(True)
                app.render()
                self.assertEqual(v.watch_rows[item].counts,{'item_circlet':1,'item_mantle':1})
                self.assertGreater(v.max_offset,0)
                v.scroll(1000)
                self.assertEqual(sum(v.card_heights)-v.offset,v.list_height)
                self.assertIn(v.rows[-1][1],[v.listing.itemcget(k,'text') for k in v.listing.find_all()
                                            if v.listing.type(k)=='text'])
            finally:
                app.work.shutdown()
                root.destroy()

    def test_docked_hud_keeps_the_native_shop_clear(self):
        for w,h in ((960,540),(1280,720),(1600,900),(1920,1080),(2560,1440)):
            for side in ('左侧','右侧'):
                with self.subTest(size=(w,h),side=side):
                    rect=(100,80,100+w,80+h)
                    width,height,x,y=hud_bounds(rect,side,True)
                    if side=='左侧':
                        self.assertLessEqual(x+width,100+w*.125)
                    else:
                        self.assertGreaterEqual(x,100+w*.825)
                    self.assertLessEqual(y+height,80+h*.72)
                    self.assertEqual(hud_bounds(rect,side,False)[1],44)

    def test_shop_auto_display_recovery_and_hero_watchlist(self):
        root=tk.Tk()
        with patch('main.GsiReceiver'),patch('main.OverlayHotkeys',autospec=False) as keys:
            keys.SCAN=OverlayHotkeys.SCAN
            keys.RECOVER=OverlayHotkeys.RECOVER
            keys.HIDE=OverlayHotkeys.HIDE
            app=Overlay(root,DATA,{'token':'a'*48})
            app.receiver.get.return_value=(None,0)
            app.hotkeys.take.return_value=set()
            app.auto_scan.set(False)
            view=app.view
            try:
                app.hero.set(DATA['heroes']['lina']['name'])
                view.go('pool',TABS[0])
                app.render()
                app.set_inventory(('item_boots',),True)
                app.gold.set('4081')
                with patch('main.write_settings'):
                    app.toggle_watch('item_arcane_boots')
                self.assertEqual([r[0] for r in app.rows_for(TABS[0],only_watch=True)],['item_arcane_boots'])
                view.shop_only.set(True)
                view.follow_game((0,0,1600,900))
                self.assertEqual((view.mode,root.state()),('hud','withdrawn'))
                shelf=Recognition(('item_pers','item_arcane_boots','item_dragon_lance'),'')
                for confirmed in (False,True):
                    app.apply_screen(shelf,RoundReading('1-1','backstage'),False)
                    app.render()
                    self.assertEqual(app.shop_visible,confirmed)
                    self.assertEqual(root.state(),'normal' if confirmed else 'withdrawn')
                app.apply_screen(Recognition(None,''),RoundReading('1-1','combat','1-2'),False)
                app.render()
                self.assertEqual(root.state(),'withdrawn')
                app.hotkeys.take.return_value={OverlayHotkeys.RECOVER}
                app.check_hotkeys()
                self.assertEqual((view.mode,root.state()),('panel','normal'))
                view.follow_game((0,0,1600,900))
                self.assertEqual(view.mode,'panel')
                app.hotkeys.take.return_value={OverlayHotkeys.HIDE}
                app.check_hotkeys()
                self.assertEqual(root.state(),'withdrawn')
                app.check_hotkeys()
                self.assertEqual(view.mode,'panel')
                view.select_hero('axe')
                app.render()
                self.assertFalse(app.watched_here())
            finally:
                app.work.shutdown()
                root.destroy()


class AcquisitionTests(unittest.TestCase):
    def test_new_antique_icons_match_in_the_dawnbreaker_shop(self):
        hero=DATA['heroes']['dawnbreaker']
        candidates=hero['normal']+hero['antique']+ShopModel(DATA).intermediate(hero)
        matcher=Matcher(ROOT/'assets',DATA['items'],DATA)
        for shelf in (('item_dc_apex','item_dc_arcanists_armor','item_dc_vermillion_robe'),
                      ('item_dc_vindicators_axe','item_dc_vambrace','item_radiance')):
            for width in (960,3840):
                with self.subTest(shelf=shelf,width=width):
                    height=width*9//16
                    frame=Image.new('RGBA',(width,height),(15,12,20,255))
                    for item,(cx,cy,size) in zip(shelf,DEFAULT_PROFILE):
                        size=round(width*size)
                        h=round(size*.68)
                        with Image.open(ROOT/'assets'/(item+'.png')) as source:
                            icon=source.convert('RGBA').resize((size,h),Image.Resampling.LANCZOS)
                        frame.alpha_composite(icon,(round(cx*width-size/2),round(cy*height-h/2)))
                    seen=matcher.scan(frame.convert('RGB'),None,candidates)
                    self.assertEqual(seen.items,shelf)

    def test_visible_components_keep_physical_column_and_variable_row_heights(self):
        hero=DATA['heroes']['lina']
        candidates=hero['normal']+hero['antique']+ShopModel(DATA).intermediate(hero)
        matcher=Matcher(ROOT/'assets',DATA['items'],DATA)
        expected={
            'item_ogre_axe':(0,206,158),'item_belt_of_strength':(0,206,195),
            'item_blade_of_alacrity':(1,357,158),'item_boots_of_elves':(1,356,195),
            'item_blitz_knuckles':(2,508,158),'item_robe':(2,508,241),'item_sobi_mask':(2,508,323),
            'item_falcon_blade':(3,664,176)}
        with Image.open(ROOT/'tests/fixtures/shop.png') as native:
            for width in (960,1280,1600,1920,2560):
                with self.subTest(width=width):
                    scaled=native.convert('RGB').resize((width,width*9//16),Image.Resampling.BILINEAR)
                    result=matcher.scan(scaled,None,candidates,partial=True,wanted=expected)
                    parts=[icon for icon in result.icons if icon.kind!='offer']
                    self.assertCountEqual([icon.item for icon in parts],expected)
                    for icon in parts:
                        slot,cx,cy=expected[icon.item]
                        self.assertEqual(icon.slot,slot)
                        self.assertAlmostEqual((icon.box[0]+icon.box[2])*480/width,cx,delta=2)
                        self.assertAlmostEqual((icon.box[1]+icon.box[3])*480/width,cy,delta=2)
            blocked=matcher.scan(native,None,candidates,partial=True,blocked=(0,50,282,224),wanted=expected)
            self.assertEqual({icon.slot for icon in blocked.icons},{1,2,3})
            self.assertEqual(blocked.icons[0].item,'item_yasha')
            self.assertEqual(blocked.icons[0].slot,1)
            covered=matcher.scan(native,None,candidates,partial=True,blocked=(180,141,223,177),wanted=expected)
            self.assertNotIn('item_ogre_axe',[icon.item for icon in covered.icons])
            self.assertIn('item_belt_of_strength',[icon.item for icon in covered.icons])
            unrelated=matcher.scan(native,None,candidates,wanted={'item_blink','item_black_king_bar'})
            self.assertTrue(all(icon.kind=='offer' for icon in unrelated.icons))

    def test_real_shop_screenshot_and_blank(self):
        hero=DATA['heroes']['lina']
        candidates=hero['normal']+hero['antique']+ShopModel(DATA).intermediate(hero)
        matcher=Matcher(ROOT/'assets',candidates)
        with Image.open(ROOT/'tests/fixtures/shop.png') as screenshot:
            self.assertEqual(matcher.scan(screenshot,None,candidates).items,('item_sange','item_yasha','item_oblivion_staff'))
        native_shelves=(
            ('native-shop-initial.png',('item_mask_of_madness','item_arcane_boots','item_black_king_bar')),
            ('native-shop-reroll.png',('item_pers','item_arcane_boots','item_specialists_array')),
            ('native-shop-next-backstage.png',('item_mask_of_madness','item_arcane_boots','item_dragon_lance')),
            ('native-shop-act-finale.png',('item_ultimate_scepter','item_arcane_boots','item_moon_shard')),
        )
        for filename,expected in native_shelves:
            with self.subTest(filename=filename), Image.open(ROOT/'tests'/filename) as columns:
                screenshot=Image.new('RGB',(1600,900))
                screenshot.paste(columns,(340,120))
                self.assertEqual(matcher.scan(screenshot,None,candidates).items,expected)
        self.assertIsNone(matcher.scan(Image.new('RGB',(960,540)),None,candidates).items)

    def test_shop_keeps_visible_columns_when_overlay_covers_first(self):
        hero=DATA['heroes']['lina']
        candidates=hero['normal']+hero['antique']+ShopModel(DATA).intermediate(hero)
        matcher=Matcher(ROOT/'assets',candidates)
        with Image.open(ROOT/'tests/fixtures/shop.png') as screenshot:
            partial=matcher.scan(screenshot,None,candidates,partial=True,blocked=(0,50,270,290))
            self.assertTrue(partial.partial)
            self.assertEqual(partial.items,('item_yasha','item_oblivion_staff'))

    def test_backstage_and_combat_resolve_the_same_completed_round(self):
        backstage=parse_round('后 台','接 下 来 : 关 卡 2 – 2')
        active=parse_round('关卡 2–2','')
        self.assertEqual((backstage.stage,backstage.phase),('2-1','backstage'))
        self.assertEqual((active.stage,active.phase,active.active),('2-1','combat','2-2'))
        self.assertEqual(parse_round('后台','接下来：第 1 关：终章').stage,'1-3')
        self.assertIsNone(parse_round('商店','攻击之爪').stage)

    def test_backstage_clears_history_and_reconciles_pins_with_next_shop(self):
        overlay=Overlay.__new__(Overlay)
        overlay.stage=tk.StringVar(master=tk.Tcl(),value='1-1')
        overlay.round_source='读屏'
        overlay.last_combat_round='1-2'
        overlay.pending_round=None
        overlay.schedule=Mock()
        overlay.current=('item_pers','item_arcane_boots','item_specialists_array')
        overlay.history={'item_black_king_bar'}
        overlay.skipped={'item_mask_of_madness'}
        overlay.pinned={'item_arcane_boots'}
        overlay.bought={'item_arcane_boots'}

        overlay.apply_round(RoundReading('1-2','backstage'))
        self.assertEqual(overlay.stage.get(),'1-2')
        self.assertFalse(overlay.current or overlay.history or overlay.skipped or overlay.bought)
        overlay.set_offers(('item_mask_of_madness','item_dragon_lance'),partial=True)
        self.assertEqual(overlay.pinned,{'item_arcane_boots'})
        overlay.set_offers(('item_mask_of_madness','item_arcane_boots','item_dragon_lance'))
        self.assertEqual(overlay.pinned,{'item_arcane_boots'})
        overlay.set_offers(('item_pers','item_dragon_lance','item_specialists_array'))
        self.assertFalse(overlay.pinned)

    def test_windows_ocr_recognizes_native_backstage_header(self):
        ocr=RoundOcr(ROOT/'round-ocr.ps1')
        try:
            with Image.open(ROOT/'tests/fixtures/shop.png') as screenshot:
                self.assertEqual(ocr.read_round(screenshot).phase,'backstage')
            native_headers=(('native-backstage-header.png','1-1'),('native-act-finale-header.png','1-3'))
            for filename,stage in native_headers:
                with self.subTest(filename=filename), Image.open(ROOT/'tests'/filename) as header:
                    screenshot=Image.new('RGB',(1600,900))
                    screenshot.paste(header,(624,0))
                    reading=ocr.read_round(screenshot)
                    self.assertEqual((reading.phase,reading.stage),('backstage',stage))
        finally:
            ocr.close()

    def test_loopback_receiver_auth_and_self_snapshot(self):
        token='a'*48
        receiver=GsiReceiver(token,port=0)
        try:
            port=receiver.server.server_address[1]
            url=f'http://127.0.0.1:{port}{ROUTE}'
            payload={
              'auth':{'token':'wrong'},'map':{'name':'camp','customgamename':'dark_carnival','matchid':'0'},
              'player':{'gold':2801},'hero':{'name':'npc_dota_hero_axe'},
              'items':{'slot0':{'name':'item_reaver'},'slot1':{'name':'empty'}},
            }
            client=build_opener(ProxyHandler({}))
            with self.assertRaises(HTTPError) as wrong:
                client.open(Request(url,data=json.dumps(payload).encode()),timeout=3)
            self.assertEqual(wrong.exception.code,403)
            payload['auth']['token']=token
            with client.open(Request(url,data=json.dumps(payload).encode()),timeout=3) as response:
                self.assertEqual(response.status,200)
            native, messages=receiver.get()
            self.assertEqual(messages,1)
            self.assertTrue(native.is_midway)
            self.assertEqual(native.gold,2801)
            self.assertEqual(native.items,('item_reaver',))
            self.assertEqual(native.hero,'npc_dota_hero_axe')
            self.assertIsNone(decode({'hero':{'team2':{'player0':{'name':'npc_dota_hero_axe'}}}}).hero)
        finally:
            receiver.close()


if __name__=='__main__':
    unittest.main()

