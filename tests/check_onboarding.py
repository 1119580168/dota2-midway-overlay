from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock
import tkinter as tk
import unittest
from PIL import Image

import main
import onboarding as intro
from gsi import config_path

class TourTests(unittest.TestCase):
    def setUp(self):
        self.folder=TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base=Path(self.folder.name)
        p=patch('main.SETTINGS',self.base/'user/MidwayOverlay/settings.json')
        p.start()
        self.addCleanup(p.stop)
        self.root=tk.Tk()
        self.root.withdraw()
        intro.window_icon(self.root)
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.root.update_idletasks)

    def test_once_per_profile_including_existing_users(self):
        for outcome in ('start','demo','exit'):
            prefs={'token':'d'*48,'watchlist':{'axe':['item_black_king_bar']},'hud_opacity':86,'luck':'32'}
            before=prefs.copy()
            tour=Mock()
            tour.return_value.run.return_value=outcome
            self.assertEqual(intro.first_launch(self.root,prefs,main.write_settings,Mock(),tour=tour),outcome)
            second=main.read_settings()
            self.assertEqual(second,{**before,intro.FLAG:True})
            self.assertEqual(intro.first_launch(self.root,second,main.write_settings,Mock(),tour=tour),'start')
            self.assertEqual(tour.call_count,1)

    def test_welcome_interactive_example_and_controls(self):
        install=Mock(return_value=True)
        tour=intro.Guide(self.root,install=install,autoplay=False)
        self.assertIn('b站：普普通通的异邦人',[tour.c.itemcget(i,'text') for i in tour.c.find_all() if tour.c.type(i)=='text'])
        for page in range(4):
            self.assertEqual(tour.page,page)
            for item in tour.c.find_all():
                if tour.c.type(item)=='text':
                    x,y,right,bottom=tour.c.bbox(item)
                    self.assertGreaterEqual(min(x,y),0)
                    self.assertLessEqual(right,tour.px(tour.W))
                    self.assertLessEqual(bottom,tour.px(tour.H))
            if page==2:
                tour.buttons['star'].invoke()
                self.assertTrue(tour.watched)
                tour.back()
                tour.next()
                self.assertTrue(tour.watched)
            tour.buttons['next'].invoke()
        install.assert_not_called()
        self.assertEqual(tour.result,'start')
        self.assertFalse(main.SETTINGS.exists())

    def test_author_auto_advance_and_skip(self):
        tour=intro.Guide(self.root,install=Mock())
        self.assertIsNotNone(tour.timer)
        self.assertEqual(tour.page,0)
        tour.next()
        self.assertIsNone(tour.timer)
        self.assertEqual(tour.page,1)
        tour.buttons['skip'].invoke()
        self.assertFalse(tour.win.winfo_exists())

    def test_guide_demo_and_manual_replay(self):
        tour=intro.Guide(self.root,install=Mock(),autoplay=False)
        tour.draw(3)
        tour.buttons['demo'].invoke()
        self.assertEqual(tour.result,'demo')
        replay=intro.Guide(self.root,install=Mock(),replay=True)
        self.assertIsNone(replay.timer)
        replay.draw(3)
        self.assertNotIn('demo',replay.buttons)
        replay.buttons['next'].invoke()

    def test_opt_in_setup_writes_only_chosen_game(self):
        game=self.base/'测试目录'/'game'
        (game/'dota').mkdir(parents=True)
        (game/'dota/steam.inf').write_text('test')
        prefs=main.read_settings()
        with patch('main.find_steam_game',return_value=game),patch('main.messagebox.showinfo'):
            tour=intro.Guide(self.root,install=lambda parent:main.install_from_ui(parent,prefs),autoplay=False)
            tour.next()
            self.assertFalse(config_path(game).exists())
            tour.buttons['install'].invoke()
            self.assertTrue(tour.did_install)
            self.assertIn(prefs['token'],config_path(game).read_text('utf8'))
            self.assertIn('127.0.0.1:27616',config_path(game).read_text('utf8'))
            self.assertEqual(main.read_settings()['game'],str(game))
            tour.finish()

    def test_icon_sizes(self):
        with Image.open(intro.BRAND/'midway.ico') as im:
            self.assertTrue({(16,16),(24,24),(32,32),(48,48),(128,128),(256,256)}<=im.ico.sizes())

if __name__=='__main__':
    unittest.main()

