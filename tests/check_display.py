"""Per-monitor placement, scaled canvas input and independent game-pixel overlays."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import patch

import main
from display_layout import (Monitor, PANEL_SIZE, SCALES, anchor_screen, at_point, for_rect,
                            preference, resolution_scale)

DATA=json.loads((Path(__file__).resolve().parents[1]/'data.json').read_text(encoding='utf8'))
UHD=Monitor('4k',(0,0,3840,2160),(0,0,3840,2088),144,True)
LEFT=Monitor('left',(-1920,-200,0,880),(-1920,-200,0,840))
HD=Monitor('primary',(0,0,1920,1080),(0,0,1920,1040),96,True)


class LayoutTests(unittest.TestCase):
    def test_resolution_and_windows_scale_do_not_multiply(self):
        self.assertEqual((HD.auto,UHD.auto),(1,2))
        self.assertEqual(resolution_scale(2560,1440),1.25)
        self.assertEqual(resolution_scale(2160,3840),2)
        self.assertEqual(resolution_scale(5120,1440),1.25)
        self.assertEqual(Monitor('hidpi',HD.bounds,HD.work,144).auto,1.5)
        self.assertEqual([preference(v) for v in (None,[],0,'125',140,250)], [0,0,0,0,0,250])

    def test_work_area_and_mixed_dpi_origins(self):
        screens=UHD,LEFT
        self.assertIs(at_point(screens,-1,100),LEFT)
        self.assertIs(at_point(screens,0,100),UHD)
        self.assertIs(for_rect(screens,(-1200,0,20,800)),LEFT)
        self.assertIs(for_rect(screens,(-10,0,1800,800)),UHD)
        for screen in (*screens,Monitor('small',(0,0,1280,720),(0,36,1280,720))):
            l,t,r,b=screen.work
            for setting in SCALES:
                size=tuple(round(n*screen.panel_scale(setting)) for n in PANEL_SIZE)
                x,y=screen.clamp(9999,9999,*size)
                self.assertGreaterEqual(min(x-l,y-t),0)
                self.assertEqual((x+size[0],y+size[1]),(r,b))
                anchor=screen.anchor(x,y)
                self.assertEqual(screen.restore(anchor,size),(x,y))
        anchor=LEFT.anchor(-1630,42)
        self.assertIsNone(anchor_screen((UHD,),anchor))
        self.assertIsNone(anchor_screen(screens,dict(device='left',x=None,y=0)))
        changed=Monitor('left',(0,-1080,1920,0),(0,-1080,1920,-40))
        self.assertEqual(changed.restore(anchor,PANEL_SIZE),(290,-838))


class OverlayDisplayTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch('main.SETTINGS',Path(tmp.name)/'settings.json'))
        self.enterContext(patch('main.OverlayHotkeys'))
        self.enterContext(patch('main.GsiReceiver'))
        self.click_through=self.enterContext(patch('overlay_ui.set_click_through'))
        self.displays=self.enterContext(patch('overlay_ui.monitors',return_value=(UHD,LEFT)))

    def start(self,settings=None,rect=None):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.addCleanup(root.update_idletasks)
        app=main.Overlay(root,DATA,settings or {'token':'z'*48},start_rect=rect)
        self.addCleanup(app.work.shutdown)
        app.auto_scan.set(False)
        app.render()
        root.update_idletasks()
        return app.view

    def click(self,canvas,x,y):
        event=SimpleNamespace(x=canvas.px(x),y=canvas.px(y))
        self.assertEqual(canvas.click(event),'break')

    def drag(self,v,canvas,x,y):
        dx,dy=canvas.px(48),canvas.px(18)
        v.start_drag(SimpleNamespace(x=dx,y=dy,x_root=v.root.winfo_x()+dx,y_root=v.root.winfo_y()+dy))
        event=SimpleNamespace(x_root=x,y_root=y)
        v.move_panel(event)
        v.stop_drag(event)
        v.app.render()
        v.root.update_idletasks()

    def test_4k_interaction_manual_zoom_and_legacy_settings(self):
        v=self.start({'token':'y'*48,'geometry':'424x660+3800+2070','watchlist':{'axe':['item_boots']}})
        self.assertEqual(v.panel_size,(848,1320))
        self.assertEqual(v.panel_position,(2992,768))
        self.assertEqual(v.root.winfo_width(),848)
        self.assertEqual(v.search.winfo_width(),(424-18-79)*2)
        self.click(v.header,208,21)
        v.app.render()
        self.assertEqual(v.page,'display')
        self.click(v.body,16+3*44+10,104)
        v.app.render()
        v.root.update_idletasks()
        self.assertEqual(v.zoom,1.25)
        self.assertEqual(v.root.winfo_width(),530)
        self.click(v.body,16+8*44+12,188)
        v.app.render()
        self.assertEqual(v.hud_layout(True)[-1],2.5)
        self.assertEqual(v.zoom,1.25)
        prefs=main.read_settings()
        self.assertEqual(prefs['watchlist'],{'axe':['item_boots']})
        self.assertEqual((prefs['panel_scale'],prefs['hud_scale']),(125,250))
        v.reset_display()
        self.assertEqual((v.zoom,v.hud_scale),(2,0))

    def test_drag_to_left_restart_game_focus_and_disconnect(self):
        v=self.start()
        self.drag(v,v.header,-1500,42)
        self.assertEqual(v.panel_position,(-1548,24))
        self.assertEqual(v.panel_screen,LEFT)
        self.assertEqual(v.panel_size,(424,660))
        v.follow_game(UHD.bounds)
        self.assertEqual(v.mode,'panel')
        prefs=main.read_settings()
        self.assertEqual(prefs['geometry'],'424x660+-1548+24')
        v.root.withdraw()
        again=self.start(prefs,UHD.bounds)
        self.assertEqual(again.mode,'panel')
        self.assertEqual(again.panel_position,(-1548,24))
        self.displays.return_value=(UHD,)
        again.refresh_displays()
        self.assertEqual(again.panel_screen,UHD)
        self.assertEqual(again.panel_size,(848,1320))
        self.assertEqual(again.panel_position,UHD.center(848,1320))
        again.follow_game(None)
        again.follow_game(UHD.bounds)
        self.assertEqual(again.mode,'hud')
        self.assertEqual(again.root.winfo_height(),88)

    def test_move_button_and_opt_out_of_separate_panel(self):
        v=self.start()
        v.next_screen()
        self.assertEqual(v.panel_position,LEFT.center(*PANEL_SIZE))
        v.set_separate()
        v.follow_game(UHD.bounds)
        self.assertEqual(v.mode,'hud')
        v.show('panel')
        v.next_screen(primary=True)
        self.assertEqual(v.panel_screen,UHD)

    def test_hud_drag_cancel_and_restore_input_passthrough(self):
        v=self.start()
        v.shop_only.set(True)
        v.place_hud()
        self.assertFalse(self.click_through.call_args.args[1])
        self.assertEqual(v.root.state(),'normal')
        v.escape()
        self.assertIsNone(v.hud_anchor)
        self.assertEqual(v.mode,'panel')
        v.shop_only.set(False)
        v.place_hud()
        self.drag(v,v.hud,-1000,250)
        self.assertFalse(v.placing_hud)
        self.assertTrue(self.click_through.call_args.args[1])
        self.assertEqual(v.hud_layout(False),(206,44,-1048,232,1))
        self.assertEqual(v.hud_layout(True),(244,248,-1048,232,1))
        prefs=main.read_settings()
        self.assertEqual(prefs['hud_anchor']['device'],LEFT.name)
        v.root.withdraw()
        v=self.start(prefs,UHD.bounds)
        self.assertEqual(v.hud_layout(False),(206,44,-1048,232,1))
        self.assertEqual(v.hud_layout(True,obs=True),(244,248,3328,324,2))
        self.displays.return_value=(UHD,)
        v.refresh_displays()
        self.assertEqual(v.hud_layout(True),(244,248,3328,324,2))
        v.dock_hud('左侧')
        self.assertIsNone(main.read_settings()['hud_anchor'])
        self.assertEqual(v.hud_layout(False)[2],24)

    def test_obs_stays_on_the_game_when_desktop_hud_moves(self):
        v=self.start(rect=UHD.bounds)
        v.app.demo()
        v.app.render()
        v.hud_anchor=LEFT.anchor(-1200,120)
        out=v.obs_frame().decode()
        self.assertIn('viewBox="0 0 3840 2160"',out)
        self.assertIn('translate(3328 324) scale(2',out)
        self.assertNotIn('拖到目标位置',out)
        self.assertNotIn('-1200',out)
        v.set_scale('hud',100)
        self.assertIn('translate(3582 324) scale(1',v.obs_frame().decode())

    def test_changes_in_dpi_keep_controls_inside_work_area(self):
        self.displays.return_value=(HD,)
        v=self.start()
        self.assertEqual(v.zoom,1)
        self.displays.return_value=(Monitor(HD.name,HD.bounds,HD.work,144,True),)
        v.refresh_displays()
        self.assertEqual(v.zoom,1.5)
        self.assertEqual(v.panel_size,(636,990))
        self.assertLessEqual(v.panel_position[1]+990,1040)
        v.set_scale('panel',250)
        self.assertLessEqual(v.panel_size[1],1040)
        self.assertEqual(main.read_settings()['panel_scale'],250)
