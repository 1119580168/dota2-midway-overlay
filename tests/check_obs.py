import copy
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request
import xml.etree.ElementTree as ET

from PIL import Image
from main import Overlay
from obs_source import BrowserOutput,BLANK
from overlay_ui import TABS
from roundocr import RoundReading
from screen import Matcher
import obs_install

ROOT=Path(__file__).resolve().parents[1]
DATA=json.loads((ROOT/'data.json').read_text(encoding='utf-8'))


def shop_fixture(root,rect=(300,100,2860,1540)):
    with patch('main.GsiReceiver'),patch('main.OverlayHotkeys'):
        app=Overlay(root,DATA,{'token':'z'*48})
    app.receiver.get.return_value=(None,0)
    app.hotkeys.take.return_value=set()
    app.auto_scan.set(False)
    app.hero.set(DATA['heroes']['lina']['name'])
    app.session_hero='lina'
    app.stage.set('1-1')
    app.gold.set('10751')
    app.inventory=('item_boots',)
    app.watchlist={'lina':['item_black_king_bar','item_yasha']}
    v=app.view
    v.go('pool',TABS[0])
    v.toggle_watch_filter()
    v.follow_game(rect)
    hero=DATA['heroes']['lina']
    candidates=hero['normal']+hero['antique']+app.model.intermediate(hero)
    with Image.open(ROOT/'tests/fixtures/shop.png') as native:
        image=native.convert('RGB').resize((rect[2]-rect[0],rect[3]-rect[1]),Image.Resampling.BILINEAR)
    result=Matcher(ROOT/'assets',DATA['items'],DATA).scan(image,None,candidates,wanted=v.route_targets())
    app.apply_screen(result,RoundReading('1-1','backstage'),True)
    app.render()
    return app


class BrowserTests(unittest.TestCase):
    def test_live_hud_and_marks_have_only_client_relative_coordinates(self):
        root=tk.Tk()
        self.addCleanup(root.destroy)
        app=shop_fixture(root)
        self.addCleanup(app.work.shutdown)
        v=app.view
        frame=v.obs_frame()
        parsed=ET.fromstring(frame)
        self.assertEqual(parsed.attrib['viewBox'],'0 0 2560 1440')
        text=frame.decode('utf-8')
        for expected in ('10751','黑皇杖','夜叉','data:image/png;base64,','#ffe06a','#52ffcd'):
            self.assertIn(expected,text)
        for private in ('z'*48,'127.0.0.1','界面与接入','C:/Users','商店记录'):
            self.assertNotIn(private,text)
        # The native icons must not move when only the HUD is scaled.
        marks=text.split('<g transform=',1)[0]
        self.assertIn('#ffe06a',marks)
        self.assertIn('#52ffcd',marks)
        v.hud_scale=125
        scaled=v.obs_frame().decode()
        self.assertEqual(scaled.split('<g transform=',1)[0],marks)
        self.assertIn('translate(2240 216) scale(1.25)',scaled)
        v.show('panel')
        v.go('settings')
        app.render()
        self.assertNotIn('界面与接入',v.obs_frame().decode())
        v.show('hidden')
        self.assertEqual(v.obs_frame(),BLANK)
        v.show('hud')
        v.highlight_shop.set(False)
        app.render()
        self.assertNotIn('#52ffcd',v.obs_frame().decode())
        v.obs_enabled.set(False)
        self.assertEqual(v.obs_frame(),BLANK)
        v.obs_enabled.set(True)
        app.reset_shop()
        app.render()
        self.assertIn('10751',v.obs_frame().decode())
        self.assertNotIn('黑皇杖',v.obs_frame().decode())
        v.shop_only.set(True)
        self.assertEqual(v.obs_frame(),BLANK)
        v.shop_only.set(False)
        v.follow_game(None)
        self.assertEqual(v.obs_frame(),BLANK)

    def test_http_is_read_only_and_frame_expires(self):
        output=BrowserOutput(port=0)
        self.addCleanup(output.close)
        host,port=output.server.server_address
        self.assertEqual(host,'127.0.0.1')
        base=f'http://{host}:{port}'
        client=build_opener(ProxyHandler({}))
        def get(path,**kwargs):
            return client.open(Request(base+path,**kwargs),timeout=3)
        with get('/obs') as page:
            self.assertIn(b'background:transparent',page.read())
        with get('/frame.svg') as response:
            self.assertEqual(response.read(),BLANK)
        sample=b'<svg xmlns="http://www.w3.org/2000/svg"><text>42</text></svg>'
        output.tick(lambda:sample)
        with get('/frame.svg',headers={'Origin':'null'}) as response:
            self.assertEqual(response.read(),sample)
            version=response.headers['X-Overlay-Version']
            self.assertEqual(response.headers['Access-Control-Allow-Origin'],'null')
        with get('/frame.svg?after='+version) as response:
            self.assertEqual(response.status,204)
        for path,kw,code in [('/settings.json',{},404),('/../main.py',{},404),
                ('/frame.svg',{'headers':{'Host':'other.invalid'}},403),
                ('/frame.svg',{'headers':{'Origin':'https://other.invalid'}},403),
                ('/frame.svg',{'data':b''},501)]:
            with self.assertRaises(HTTPError) as caught:
                get(path,**kw)
            self.assertEqual(caught.exception.code,code)
        output.updated-=3
        with get('/frame.svg?after='+version) as response:
            self.assertEqual(response.read(),BLANK)


class SceneTests(unittest.TestCase):
    def test_install_preserves_game_desktop_and_audio_and_is_repeatable(self):
        sources=[dict(name='DOTA2',id='game_capture',uuid='game',settings=dict(window='Dota 2:class:dota2.exe')),
                 dict(name='显示器采集',id='monitor_capture',uuid='desktop',settings={})]
        items=[dict(name='显示器采集',source_uuid='desktop',id=4,visible=False),
               dict(name='DOTA2',source_uuid='game',id=7,visible=True,pos=dict(x=0,y=0),
                    bounds=dict(x=2560,y=1440),bounds_type=2)]
        sources.append(dict(name='场景',id='scene',uuid='scene',settings=dict(id_counter=10,items=items)))
        data=dict(sources=sources,current_scene='场景',audio={'original':True})
        original=copy.deepcopy(data)
        identity,changed=obs_install.prepare(data,(2560,1440))
        self.assertTrue(changed)
        self.assertEqual(items[:2],original['sources'][2]['settings']['items'])
        self.assertEqual(sources[:2],original['sources'][:2])
        self.assertEqual(items[2]['id'],11)
        self.assertEqual(items[2]['source_uuid'],sources[-1]['uuid'])
        self.assertEqual(sources[-1]['id'],'browser_source')
        self.assertEqual(sources[-1]['settings']['width'],2560)
        self.assertTrue(sources[-1]['settings']['is_local_file'])
        self.assertTrue(items[2]['locked'] and items[2]['visible'])
        self.assertFalse(obs_install.prepare(data,(2560,1440),*identity)[1])
        with tempfile.TemporaryDirectory() as folder,patch('obs_install.STATE',Path(folder)):
            file=Path(folder)/'scene.json'
            file.write_text(json.dumps(original),encoding='utf-8')
            initial=file.read_bytes()
            with patch('obs_install.obs_running',return_value=True),self.assertRaises(RuntimeError):
                obs_install.install(file,(2560,1440),identity)
            self.assertEqual(file.read_bytes(),initial)
            with patch('obs_install.obs_running',return_value=False):
                status=obs_install.install(file,(2560,1440),identity)
                self.assertEqual(Path(status['backup']).read_bytes(),initial)
                self.assertEqual(obs_install.install(file,(2560,1440),identity)['state'],'already_installed')
            self.assertEqual(json.loads(file.read_text(encoding='utf-8'))['audio'],original['audio'])
