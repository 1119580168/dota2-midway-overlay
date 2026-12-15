"""Shortcut registration, safe rollback and fast display checks."""
import ctypes
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock,patch
import os
import tempfile

from main import Overlay,read_settings
from quickcheck import saved_mode,mode_check,inspect_display,quick_checks
from shortcuts import DEFAULT,GLOBAL,IDS,OverlayHotkeys,from_settings,local_action,validate

class DisplayCheck(TestCase):
    def test_full_size_does_not_imply_exclusive(self):
        box=(0,0,3840,2160)
        mon=SimpleNamespace(bounds=box)
        borderless={'fullscreen':'0','nowindowborder':'1'}
        self.assertEqual(saved_mode(borderless),'无边框窗口')
        self.assertEqual(mode_check(borderless,box,mon,False)[0],'ok')
        self.assertIn('独占全屏',mode_check(borderless,box,mon,True)[1])
        self.assertIn('无法确认',mode_check({},box,mon,None)[1])
        self.assertEqual(mode_check(dict(fullscreen='1'),box,mon,False)[0],'warn')
        self.assertEqual(mode_check(dict(fullscreen='1'),(31,75,950,812),mon,False)[0],'ok')
        self.assertEqual(saved_mode(dict(fullscreen='1',coop_fullscreen='1')),'无边框全屏')
        self.assertIn('仅供参考',mode_check(dict(borderless,recent=True),None,None,None)[1])

    def test_offline_context_and_client_version(self):
        with tempfile.TemporaryDirectory() as d,patch('quickcheck.video_settings',return_value={}),patch('quickcheck.direct3d_exclusive') as query:
            game=Path(d)
            (game/'dota').mkdir()
            (game/'dota/steam.inf').write_text('ClientVersion=7034\n',encoding='ascii')
            info=inspect_display(SimpleNamespace(game=game))
            query.assert_not_called()
            self.assertEqual(info['client'],'7034')
            self.assertNotIn(d,str(info))

    def test_quick_checks(self):
        app=SimpleNamespace(keymap=DEFAULT,hotkeys=SimpleNamespace(registered={IDS['recover']}),
                            data={'client':7034},live=None)
        display=dict(mode=('warn','检查模式'),window='未确认',size=(3440,1440),client='7031')
        context=dict(gsi='未知',hero='',auto=False,highlight=False,watched=0,needed=0,state='无',
                     manual=True,demo=True,obs='关闭')
        output=quick_checks(app,context,display,dict(profile=None,enabled=False,slots=3))
        warnings=' '.join(text for kind,text in output if kind=='warn')
        for item in ('版本不同','校准','手动','热键未注册','高亮已关闭','没有实战英雄'):
            self.assertIn(item,warnings)


class ShortcutTests(TestCase):
    def test_defaults_validation_and_legacy_preferences(self):
        self.assertEqual(from_settings(None),DEFAULT)
        self.assertEqual(from_settings(dict(recover=None)),DEFAULT)
        self.assertEqual(from_settings(dict(scan='Alt+F6'))['scan'],'Alt+F6')
        for change in (dict(diagnose='Ctrl+Alt+F9'),dict(scan='F12'),dict(sample='Alt+F4'),
                       dict(scan='Q'),dict(auto='Shift+A'),dict(recover=''),dict(hide='')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(dict(DEFAULT,**change))
        validate(dict(DEFAULT,auto='Ctrl+Alt+Num3',highlight='Shift+F5'))

    def test_window_shortcuts_use_exact_modifiers(self):
        event=SimpleNamespace(keycode=ord('R'),state=4)
        self.assertEqual(local_action(event,DEFAULT,('retry','sample')),'retry')
        event.state=5
        self.assertIsNone(local_action(event,DEFAULT,('retry','sample')))
        self.assertEqual(local_action(event,dict(DEFAULT,sample='Ctrl+Shift+R'),('sample',)),'sample')

    @skipUnless(os.name=='nt','Windows Tk modifier masks')
    def test_num_lock_does_not_turn_into_alt(self):
        e=SimpleNamespace(keycode=0x74,state=0x8)
        self.assertEqual(local_action(e,DEFAULT,('sample',)),'sample')
        e.keycode=ord('F')
        e.state=0x8|4|2
        self.assertEqual(local_action(e,DEFAULT,('search',)),'search')
        e.state=0x20000|0x8
        self.assertIsNone(local_action(e,DEFAULT,('search',)))
        self.assertEqual(local_action(e,dict(DEFAULT,search='Alt+F'),('search',)),'search')

    def test_actions_route_and_persist(self):
        app=SimpleNamespace(hotkeys=Mock(),guide_open=False,key_editor=None,diagnosis=None,
                            auto_scan=Mock(),view=Mock(),save_preferences=Mock(),update_status=Mock())
        app.auto_scan.get.return_value=True
        app.view.highlight_shop.get.return_value=True
        app.hotkeys.take.return_value={IDS['auto'],IDS['highlight']}
        Overlay.check_hotkeys(app)
        app.auto_scan.set.assert_called_once_with(False)
        app.view.highlight_shop.set.assert_called_once_with(False)
        app.save_preferences.assert_called_once()

    def test_shortcut_persistence_and_failed_save_rollback(self):
        keys=Mock(registered=frozenset(OverlayHotkeys.KEYS))
        app=SimpleNamespace(settings={'watchlist':{'lina':['item_sange']}},keymap=DEFAULT.copy(),
                            hotkeys=keys,schedule=Mock())
        new=dict(DEFAULT,diagnose='Ctrl+Shift+F6')
        with tempfile.TemporaryDirectory() as d,patch('main.SETTINGS',Path(d)/'keys.json'),patch('main.OverlayHotkeys',return_value=keys):
            Overlay.apply_shortcuts(app,new)
            self.assertEqual(read_settings()['shortcuts'],new)
            self.assertEqual(read_settings()['watchlist'],app.settings['watchlist'])
            with patch('main.write_settings',side_effect=PermissionError()),self.assertRaises(PermissionError):
                Overlay.apply_shortcuts(app,DEFAULT)
            self.assertEqual(app.keymap,new)
            self.assertEqual(read_settings()['shortcuts'],new)

    @skipUnless(os.name=='nt','Windows RegisterHotKey')
    def test_os_conflict_restores_old_keys(self):
        # Hold a hotkey only for this test. No game, input capture or real keypresses.
        win=ctypes.windll.user32
        if not win.RegisterHotKey(None,0x2A51,0x4007,0x75):
            self.skipTest('Test chord already in use')
        old=dict(DEFAULT,diagnose='',scan='',recover='Ctrl+Alt+Shift+F8',hide='Ctrl+Alt+Shift+F9')
        app=SimpleNamespace(settings={},keymap=old,hotkeys=OverlayHotkeys(old))
        try:
            if len(app.hotkeys.registered)!=2:
                self.skipTest('Return chords unavailable')
            with patch('main.write_settings') as write,self.assertRaisesRegex(ValueError,'Ctrl.*F6'):
                Overlay.apply_shortcuts(app,dict(old,diagnose='Ctrl+Alt+Shift+F6'))
            write.assert_not_called()
            self.assertEqual(app.hotkeys.registered,{IDS['recover'],IDS['hide']})
            self.assertEqual(app.keymap,old)
        finally:
            app.hotkeys.close()
            win.UnregisterHotKey(None,0x2A51)
