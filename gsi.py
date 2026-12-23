"""Listen only to Dota's explicitly enabled local Game State Integration."""
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import compare_digest, token_hex
from threading import Lock, Thread
import json
import os
import re
import time

HOST = '127.0.0.1'
PORT = 27616
ROUTE = '/midway/v1'
MAX_PAYLOAD = 256 * 1024
FRESH_FOR = 12
RELIC_PREFIX = 'item_dark_carnival_relic_'

@dataclass(frozen=True)
class LiveState:
    timestamp: float
    map_name: str
    custom: str
    match: str
    state: str
    hero: str | None
    gold: int | None
    items: tuple[str, ...] | None
    # None = no personal items block. An empty block does not prove that
    # the event-specific panel is empty.
    relics: tuple[str, ...] | None = None
    souvenir_activator: bool = False

    @property
    def is_midway(self):
        tag = (self.map_name + ' ' + self.custom).lower().replace(' ', '_')
        return 'dark_carnival' in tag or 'midway_of_madness' in tag or self.map_name == 'camp'

    @property
    def in_play(self):
        return self.state not in ('DOTA_GAMERULES_STATE_POST_GAME','DOTA_GAMERULES_STATE_DISCONNECT')


def as_dict(value):
    return value if isinstance(value,dict) else {}


def decode(data):
    map_data, player, hero = (as_dict(data.get(key)) for key in ('map','player','hero'))
    name = hero.get('name')
    if not isinstance(name,str) or not name.startswith('npc_dota_hero_'):
        name = None
    gold = player.get('gold')
    if not isinstance(gold,int) or isinstance(gold,bool) or gold < 0:
        parts = (player.get('gold_reliable'), player.get('gold_unreliable'))
        gold = sum(parts) if all(type(v) is int and v >= 0 for v in parts) else None
    items = relics = None
    activator = False
    raw_items = data.get('items')
    if isinstance(raw_items,dict) and name:
        # Only direct entries of this player's current inventory. Equipment
        # counts still include duplicate components. Do not recurse through
        # spectator teams, offers, "previously" or unrelated item metadata.
        equipment, souvenirs = [], []
        has_slots = not raw_items
        for key, row in raw_items.items():
            standard = re.fullmatch(r'(slot|stash|backpack)\d+',key)
            if standard:
                has_slots = True
            item = as_dict(row).get('name')
            if not isinstance(item,str) or not item.startswith('item_'):
                continue
            if item == 'item_dark_carnival_souvenir_activator':
                activator = True
            elif item.startswith(RELIC_PREFIX):
                souvenirs.append(item)
            elif standard:
                equipment.append(item)
        if has_slots:
            items = tuple(equipment)
        relics = tuple(dict.fromkeys(souvenirs))
    return LiveState(time.monotonic(),str(map_data.get('name','')),str(map_data.get('customgamename','')),
                     str(map_data.get('matchid','')),str(map_data.get('game_state','')),name,gold,items,relics,activator)


class GsiReceiver:
    def __init__(self, token, port=PORT):
        self.token = token
        self.lock = Lock()
        self.latest = None
        self.messages = 0
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'
            def setup(self):
                self.request.settimeout(3)
                super().setup()

            def log_message(self, *_):
                pass

            def answer(self, code):
                self.send_response(code)
                self.send_header('Content-Length', '0')
                self.end_headers()

            def do_POST(self):
                if self.path != ROUTE:
                    return self.answer(404)
                raw_size = self.headers.get('Content-Length','')
                if not raw_size.isdecimal() or not 0 < (size := int(raw_size)) <= MAX_PAYLOAD:
                    return self.answer(413)
                try:
                    payload = json.loads(self.rfile.read(size))
                except (ValueError,UnicodeDecodeError,RecursionError,TimeoutError):
                    return self.answer(400)
                if not isinstance(payload,dict):
                    return self.answer(400)
                token = as_dict(payload.get('auth')).get('token')
                if not isinstance(token,str) or not token.isascii() or not compare_digest(receiver.token,token):
                    return self.answer(403)
                snapshot = decode(payload)
                with receiver.lock:
                    receiver.latest = snapshot
                    receiver.messages += 1
                self.answer(200)
        self.server = ThreadingHTTPServer((HOST,port), Handler)
        self.worker = Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def get(self):
        with self.lock:
            return self.latest, self.messages

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def config_path(steam_game):
    return steam_game / 'dota/cfg/gamestate_integration/gamestate_integration_midway_overlay.cfg'


def install(steam_game, token, port=PORT):
    if not (steam_game/'dota/steam.inf').is_file():
        raise ValueError('请选择 Dota 2 安装目录内的 game 文件夹')
    path = config_path(steam_game)
    path.parent.mkdir(parents=True,exist_ok=True)
    text = f'''"Midway Overlay"
{{
    "uri" "http://{HOST}:{port}{ROUTE}"
    "timeout" "3.0"
    "buffer" "0.2"
    "throttle" "0.35"
    "heartbeat" "5.0"
    "auth" {{ "token" "{token}" }}
    "data" {{ "provider" "1" "map" "1" "player" "1" "hero" "1" "items" "1" }}
}}
'''
    if path.is_file() and text == path.read_text(encoding='utf-8'):
        return path, False
    temp = path.with_suffix('.tmp')
    temp.write_text(text,encoding='utf-8')
    temp.replace(path)
    return path, True


def find_steam_game():
    guesses = [Path(os.environ.get('ProgramFiles(x86)',r'C:\Program Files (x86)')) / 'Steam']
    if os.name == 'nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Valve\Steam') as key:
                guesses.insert(0,Path(winreg.QueryValueEx(key,'SteamPath')[0]))
        except OSError:
            pass
    for steam in guesses:
        dirs = [steam]
        listing = steam/'steamapps/libraryfolders.vdf'
        if listing.is_file():
            dirs += [Path(match.replace('\\\\','\\')) for match in re.findall(r'"path"\s+"([^"]+)"',listing.read_text('utf-8',errors='replace'))]
        for library in dirs:
            game = library/'steamapps/common/dota 2 beta/game'
            if (game/'dota/steam.inf').is_file():
                return game
    return None

