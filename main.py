"""迷乱奇境桌面悬浮窗。游戏状态仅来自 GSI 或玩家能看见的画面。"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_hex
import argparse
import json
import os
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import time

from shortcuts import ACTIONS, IDS, from_settings, label, unavailable, validate
from shortcut_ui import KeyEditor
from diagnosis_ui import DiagnosisWindow, capture
from diagnostics import clean_regions, scan_shop, ocr_failure, OCR_ERRORS

from gsi import GsiReceiver, FRESH_FOR, PORT, find_steam_game, install
from souvenirs import RelicMatcher, Souvenirs
from model import ShopModel
from obs_source import BrowserOutput
from overlay_ui import OverlayView, RANKED, TABS, BG, PANEL, EDGE, TEXT, GOLD
from onboarding import Guide, STEAM_OPTION, first_launch, window_icon
from roundocr import RoundOcr, RoundReading, STAGES, hud_phase
from shopocr import NameReadError, shop_mode
from screen import Matcher, OverlayHotkeys, Recognition, valid_profile, dpi_aware, foreground_dota_rect, grab_player_view

ROOT = Path(__file__).resolve().parent
SETTINGS = Path(os.environ.get('LOCALAPPDATA',str(ROOT))) / 'MidwayOverlay/settings.json'


def read_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding='utf-8'))
        if not isinstance(data,dict):
            data = {}
    except (OSError,ValueError):
        data = {}
    if not isinstance(data.get('token'),str) or not data['token'].isascii() or len(data['token'])!=48:
        data['token'] = token_hex(24)
    return data


def write_settings(data):
    SETTINGS.parent.mkdir(parents=True,exist_ok=True)
    temp = SETTINGS.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    temp.replace(SETTINGS)


def install_from_ui(parent, settings):
    """Only called on an explicit click, from either the tour or the settings page."""
    game=Path(settings['game']) if settings.get('game') else find_steam_game()
    if not game or not (game/'dota/steam.inf').is_file():
        selected=filedialog.askdirectory(title='选择 Dota 2 安装目录内的 game 文件夹',parent=parent)
        if not selected:
            return False
        game=Path(selected)
    try:
        path,_=install(game,settings['token'])
        settings['game']=str(game)
        write_settings(settings)
    except (OSError,ValueError) as exc:
        messagebox.showerror('GSI 配置',str(exc),parent=parent)
        return False
    messagebox.showinfo('GSI 配置',f'配置已就绪。\n{path}\n\n请在 Steam 启动选项追加 {STEAM_OPTION} 后重启 Dota 2。',parent=parent)
    return True


def nonnegative(raw):
    return int(raw) if raw.isdecimal() and len(raw) <= 8 else None


def probability(value, eligible=False):
    if value is None:
        return '—'
    if value < .001 and (value > 0 or eligible):
        return '<0.1%'
    return f'{value:.1%}'


class Overlay:
    def __init__(self, root, data, settings, *, start_rect=None):
        self.root, self.data, self.settings = root, data, settings
        self.model = ShopModel(data)
        self.game = Path(settings['game']) if settings.get('game') else find_steam_game()
        self.heroes = {hero['name']:key for key,hero in data['heroes'].items()}
        self.souvenirs = Souvenirs(data)
        self.relics = frozenset(self.souvenirs.by_item)
        self.relic_matcher = None
        self.live = None
        self.packet_count = 0
        self.live_inventory = False
        self.inventory = None
        self.history = set()
        self.skipped = set()
        self.pinned = set()
        self.bought = set()
        self.current = ()
        self.match = None
        self.session_hero = None
        self.source = '待连接'
        self.screen_status = '读屏待机'
        slots=settings.get('slots',3)
        slots=slots if type(slots) is int and slots in (3,4) else 3
        profile=settings.get('profile')
        self.profile=profile if valid_profile(profile,3) or valid_profile(profile,4) else None
        self.ocr_regions=clean_regions(settings.get('ocr_regions'))
        self.ocr_enabled=bool(settings.get('ocr_enabled',True))
        self.shop_ocr_mode=shop_mode(settings.get('shop_ocr_mode'))
        language=settings.get('ocr_language','auto')
        self.ocr_language=language if language in ('auto','zh','en') else 'auto'
        self.ocr_note=''
        self.diagnosis=None
        self.work = ThreadPoolExecutor(max_workers=1,thread_name_prefix='shop-scan')
        self.future = None
        self.matcher = None
        self.ocr = None
        self.ocr_unavailable = False
        self.round_source = ''
        self.last_combat_round = None
        self.pending_round = None
        self.previous_scan = ()
        self.scan_due = 0
        self.draw_due = None
        self.keymap=from_settings(settings.get('shortcuts'))
        self.hotkeys=OverlayHotkeys(self.keymap)
        self.key_editor=None
        if not self.can_restore():
            start_rect=None
        self.shop_visible = False
        self.shop_capture = None
        self.last_shop_time = 0
        self.active_stage = None
        self.next_focus_check = 0
        self.next_display_check = 0
        self.ranking_key = None
        self.watchlist = settings.get('watchlist',{})
        self.obs=None
        self.guide_open=False
        self.receiver_error = ''
        try:
            self.receiver = GsiReceiver(settings['token'])
        except OSError as exc:
            self.receiver = None
            self.receiver_error = str(exc)

        self.hero = tk.StringVar()
        self.gold = tk.StringVar()
        self.luck = tk.StringVar(value=str(settings.get('luck','')))
        self.stage = tk.StringVar(value='未确认')
        self.slots = tk.IntVar(value=slots)
        self.manual = tk.BooleanVar(value=settings.get('manual',True))
        self.extra_discount = tk.BooleanVar(value=settings.get('extra_discount',False))
        self.auto_scan = tk.BooleanVar(value=settings.get('auto_scan',True))
        self.assume_event = tk.BooleanVar(value=False)
        self.manual_inventory=tk.BooleanVar(value=False)
        self.status = tk.StringVar()
        self.config_status = tk.StringVar()
        self.luck_status = tk.StringVar()
        self.inventory_label = tk.StringVar(value='装备未确认')
        self.view=OverlayView(self,start_rect=start_rect)
        for var in (self.hero,self.gold,self.luck,self.stage,self.slots,self.manual,self.extra_discount,self.auto_scan):
            var.trace_add('write',self.schedule)
        self.root.protocol('WM_DELETE_WINDOW',self.close)
        self.update_status()
        self.schedule()
        self.root.after(170,self.poll)
        self.root.after(55,self.hotkey_tick)

    def current_hero(self):
        return self.heroes.get(self.hero.get())

    def schedule(self,*_):
        if self.draw_due is None:
            self.draw_due=self.root.after(55,self.render)

    def update_status(self):
        round_note = ' · 关卡'+self.round_source if self.round_source else ''
        self.status.set(self.source+' · '+self.screen_status+round_note)
        self.config_status.set(f'本机 GSI {PORT}  ·  数据 {self.data["client"]}  ·  词条 {self.data["affixClient"]}')
        self.inventory_label.set('装备未确认' if self.inventory is None else
                                 f'已知 {len(self.inventory)} 件' + (' · GSI' if self.live_inventory else ' · 手动'))
        if self.view.page=='settings':
            self.view.update_connection()

    def watched_here(self):
        return self.watchlist.get(self.current_hero(),())

    def toggle_watch(self,item):
        items=self.watchlist.setdefault(self.current_hero(),[])
        if item in items:
            items.remove(item)
        else:
            items.insert(0,item)
        self.settings['watchlist']=self.watchlist
        write_settings(self.settings)
        self.schedule()

    def missing(self):
        fields=((self.inventory is None,'背包'),(nonnegative(self.gold.get()) is None,'金币'),
                (self.stage.get() not in STAGES,'关卡'))
        return '、'.join(label for missing,label in fields if missing)

    @staticmethod
    def format_chance(offer):
        return probability(offer.probability,offer.weight>0)

    def ranked(self):
        # Reuse a draw across tabs, UI changes and identical GSI heartbeats.
        args=(self.current_hero(),self.inventory,nonnegative(self.gold.get()),self.stage.get(),
              frozenset(self.history-self.bought),frozenset(self.skipped),frozenset(set(self.current)-self.bought),
              frozenset(self.pinned),self.slots.get(),self.manual.get())
        if self.ranking_key!=args:
            rows=self.model.regular(*args)
            rows.sort(key=lambda row:(-(row[0].probability or 0),-row[0].weight,self.data['items'][row[0].item]['name']))
            self.ranking_key=args
            self.ranking=rows
        return self.ranking

    def reset_player_view(self):
        self.souvenirs.reset()
        self.view.panel_phase=None
        self.view.only_owned=False
        # A pending scan from an old session can have the same hero and matchid 0.
        if self.future:
            self.future[3].cancel()
            self.future=None
        self.schedule()

    def change_souvenir(self,item=None):
        if item is None:
            self.souvenirs.manual=None
        else:
            self.souvenirs.toggle(item)
        self.view.offset=0
        self.schedule()

    def rows_for(self,tab,query='',only_watch=False,only_owned=False):
        key=self.current_hero()
        if not key:
            return []
        hero=self.data['heroes'][key]
        items=self.data['items']
        watch=self.watched_here()
        rows=[]
        if tab in RANKED:
            if tab=='限时特惠':
                offers=[(offer,'共用') for offer in self.model.limited(nonnegative(self.gold.get()),self.stage.get())]
                offers.sort(key=lambda row:(-(row[0].probability or 0),items[row[0].item]['name']))
            else:
                offers=[(offer,kind) for offer,kind in self.ranked()
                        if (kind=='古董')==(tab=='古董') and (not only_watch or offer.item in watch)]
            for offer,kind in offers:
                rows.append((offer.item,items[offer.item]['name'],kind,offer.detail,offer))
        elif tab=='纪念品':
            held=self.souvenirs.held
            for item in dict.fromkeys((*held,*hero['relic'],*hero['flex'])):
                if only_owned and item not in held:
                    continue
                pool='主池' if item in hero['relic'] else '补充池' if item in hero['flex'] else '池外'
                kind=('已持有 · ' if item in held else '')+pool
                rows.append((item,items[item]['name'],kind,self.data['relicDetails'].get(item,''),None))
        elif tab=='镶嵌强化':
            held=self.souvenirs.held
            known={*hero['relic'],*hero['flex']}
            categories={'hero':'英雄技能','item':'通用物品','eldritch':'邪异','souvenir':'纪念品','event':'奇遇','tarot':'塔罗'}
            affixes=[row for item in held for row in self.souvenirs.by_item[item]]
            if not only_owned:
                for row in self.data['affixes']:
                    if row['category']=='hero' and row['hero']!=key:
                        continue
                    if row['category']=='souvenir':
                        owner=self.souvenirs.owner.get(row['id'])
                        if owner in held or owner not in known:
                            continue
                    affixes.append(row)
            for row in affixes:
                cat=row['category']
                kind='持有专属' if self.souvenirs.owner.get(row['id']) in held else categories[cat]
                text=' · '.join(x for x in (row['target'],row['description']) if x)
                rows.append((row['id'],row['name'],kind,text,None))
        else:
            all_seen=list(self.current)+sorted((self.history|self.pinned)-set(self.current),key=lambda item:items[item]['name'])
            for item in all_seen:
                labels=[part for match,part in ((item in self.current,'当前'),(item in self.pinned,'固定'),
                        (item in self.skipped,'跳过'),(item in self.bought,'有购买线索')) if match]
                rows.append((item,items[item]['name'],' / '.join(labels) or '已见','',None))
        query=query.strip().casefold()
        if query:
            rows=[row for row in rows if query in ' '.join(row[:4]).casefold()]
        return rows

    def render(self):
        self.draw_due=None
        key=self.current_hero()
        if self.session_hero!=key:
            self.session_hero=key
            self.reset_player_view()
            self.reset_shop()
            if self.live is None:
                self.inventory=None
            self.update_status()
        if not key and self.view.page=='pool':
            self.view.go('heroes')
        luck=nonnegative(self.luck.get())
        if luck is None:
            self.luck_status.set('填写总运气后可查看强化阶级和额外折扣参数')
        else:
            rules=self.data['rules']
            factor=1+luck/100
            extra=f' · 额外折扣 {min(100,50*factor):.1f}%' if self.extra_discount.get() else ''
            self.luck_status.set(f'常规强化  二阶 {rules["uncommon"]*factor:.1%}  /  三阶 {rules["rare"]*factor:.2%}'+extra)
        if self.view.detail:
            item=self.view.detail[0]
            self.view.detail=next((row for row in self.rows_for(self.view.tab) if row[0]==item),None)
        self.view.render()

    def reset_shop(self, *, keep_pins=False):
        self.shop_visible=False
        self.shop_capture=None
        self.last_shop_time=0
        self.current=()
        self.history.clear()
        self.skipped.clear()
        if not keep_pins:
            self.pinned.clear()
        self.bought.clear()
        self.previous_scan=()

    def change_stage(self,*_):
        self.round_source = '手动' if self.stage.get() in STAGES else ''
        self.reset_shop()
        self.schedule()

    def next_stage(self):
        stages=list(self.data['stages'])
        current=self.stage.get()
        keep_pins=self.round_source!='演示'
        if current in stages[:-1]:
            self.stage.set(stages[stages.index(current)+1])
            self.round_source='手动'
        self.reset_shop(keep_pins=keep_pins)
        self.schedule()

    def set_inventory(self, parts, live):
        if self.inventory is not None:
            new = Counter(parts)-Counter(self.inventory)
            if new:
                for item in self.current:
                    if new.keys() & self.model.branches(item):
                        self.bought.add(item)
                        self.skipped.discard(item)
        self.inventory=tuple(parts)
        self.live_inventory=live
        self.update_status()
        self.schedule()

    def set_offers(self, items, partial=False):
        if not partial:
            previous_pin_count=len(self.pinned)
            self.pinned.intersection_update(items)
            if len(self.pinned)!=previous_pin_count:
                self.schedule()
        if items!=self.current:
            self.history.update(self.current)
            self.current=items
            self.schedule()

    def toggle_skip(self,item):
        if item in self.skipped:
            self.skipped.remove(item)
        else:
            self.skipped.add(item)
            self.pinned.discard(item)
        self.schedule()

    def toggle_pin(self,item):
        if item in self.pinned:
            self.pinned.remove(item)
        elif item in self.current:
            self.pinned.add(item)
            self.skipped.discard(item)
        self.schedule()

    def inventory_dialog(self):
        def apply(items):
            self.manual_inventory.set(True)
            self.set_inventory(items,False)
        self.item_dialog('装备记录', list(self.inventory or ()), apply)

    def offer_dialog(self):
        self.item_dialog('当前商店栏位', list(self.current), self.record_shelf)

    def record_shelf(self,items):
        self.shop_capture=None
        self.set_offers(tuple(dict.fromkeys(items)))
        self.previous_scan=self.current
        self.shop_visible=bool(self.current)
        self.last_shop_time=time.monotonic()
        self.schedule()

    def parts_shelf(self):
        # The window stays open during a reroll. Do not point to the previous
        # batch while the new icons are still awaiting confirmation.
        if self.shop_visible and self.current==self.previous_scan:
            return self.current
        return ()

    def item_dialog(self,title,original,apply):
        win=tk.Toplevel(self.root)
        win.title(title)
        screen=self.view.panel_screen
        zoom=screen.fit((560,420),self.view.zoom,margin=56)
        w,h=round(560*zoom),round(420*zoom)
        x,y=screen.center(w,h,caption=40)
        win.geometry(f'{w}x{h}+{x}+{y}')
        win.configure(bg=BG)
        win.attributes('-topmost',True)
        layout=ttk.Frame(win,padding=12)
        layout.pack(fill='both',expand=True)
        query=tk.StringVar()
        ttk.Entry(layout,textvariable=query).pack(fill='x')
        center=ttk.Frame(layout)
        center.pack(fill='both',expand=True,pady=8)
        list_style={'background':PANEL,'foreground':TEXT,'selectbackground':'#405578','highlightbackground':EDGE,
                    'selectborderwidth':0,'borderwidth':0,'exportselection':False}
        available=tk.Listbox(center,**list_style)
        picked=tk.Listbox(center,**list_style)
        available.pack(side='left',fill='both',expand=True,padx=(0,5))
        picked.pack(side='left',fill='both',expand=True)
        results=[]
        chosen=list(original)
        names=self.data['items']
        all_items=sorted(names.keys(),key=lambda key:names[key]['name'])
        def item_name(item):
            return names.get(item,{}).get('name',item)
        def update(*_):
            available.delete(0,'end')
            needle=query.get().casefold()
            results[:]=[item for item in all_items if item not in self.relics and needle in (item+' '+item_name(item)).casefold()]
            for item in results:
                available.insert('end',item_name(item))
        def draw_picked():
            picked.delete(0,'end')
            for item in chosen:
                picked.insert('end',item_name(item))
        def add(*_):
            row=available.curselection()
            if row:
                chosen.append(results[row[0]])
                draw_picked()
        def remove(*_):
            row=picked.curselection()
            if row:
                chosen.pop(row[0])
                draw_picked()
        def save():
            apply(chosen)
            win.destroy()
        bottom=ttk.Frame(layout)
        bottom.pack(fill='x')
        ttk.Button(bottom,text='添加 →',command=add).pack(side='left')
        ttk.Button(bottom,text='移除选中',command=remove).pack(side='left',padx=5)
        ttk.Button(bottom,text='确认（可留空）',command=save).pack(side='right')
        available.bind('<Double-1>',add)
        picked.bind('<Double-1>',remove)
        query.trace_add('write',update)
        update()
        draw_picked()

    def install_config(self, parent=None):
        ok=install_from_ui(parent or self.root,self.settings)
        if ok:
            self.game=Path(self.settings['game'])
            self.update_status()
        return ok

    def show_guide(self):
        if self.guide_open:
            return
        self.guide_open=True
        try:
            Guide(self.root,install=self.install_config,replay=True,bindings=self.keymap).run()
        finally:
            self.guide_open=False

    def copy_flag(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(STEAM_OPTION)
        self.view.info.set('启动参数已复制')

    def demo(self):
        if self.live:
            self.view.info.set('当前对局正在同步，结束后可载入演示。')
            return
        self.hero.set(self.data['heroes']['axe']['name'])
        self.stage.set('2-2')
        self.round_source='演示'
        self.gold.set('4600')
        self.luck.set('36')
        self.session_hero=self.current_hero()
        self.reset_player_view()
        self.souvenirs.demo=tuple(self.data['heroes']['axe']['relic'][2:4])
        self.reset_shop()
        self.inventory=('item_reaver','item_boots')
        self.live_inventory=False
        self.current=('item_overwhelming_blink','item_black_king_bar','item_assault')
        self.previous_scan=self.current
        self.shop_visible=True
        self.skipped.add('item_black_king_bar')
        self.source='演示数据 · 真实 GSI 到达后自动接管'
        self.update_status()
        self.view.go('pool',TABS[0])
        self.schedule()

    def shortcut(self,name):
        return label(self.keymap,name)

    def can_restore(self):
        keys=self.hotkeys.registered
        return not isinstance(keys,frozenset) or IDS['recover'] in keys

    def edit_shortcuts(self):
        if self.key_editor:
            self.key_editor.win.lift()
        else:
            self.key_editor=KeyEditor(self)

    def apply_shortcuts(self,requested):
        validate(requested)
        mapping=from_settings(requested)
        old=self.hotkeys
        original=set(unavailable(self.keymap,old.registered))
        old.close()
        trial=None
        try:
            trial=OverlayHotkeys(mapping)
            failures=[k for k in unavailable(mapping,trial.registered)
                      if k not in original or mapping[k]!=self.keymap[k] or k in ('recover','hide')]
            if failures:
                k=failures[0]
                raise ValueError(f'「{ACTIONS[k]}」的 {mapping[k]} 被占用或系统不允许注册。已保留原设置，请换一个组合。')
            write_settings(dict(self.settings,shortcuts=mapping))
        except Exception:
            if trial:
                trial.close()
            self.hotkeys=OverlayHotkeys(self.keymap)
            raise
        self.settings['shortcuts']=self.keymap=mapping
        self.hotkeys=trial
        self.schedule()

    def diagnose(self, live=False):
        if self.diagnosis:
            if live:
                self.diagnosis.countdown(200)
            else:
                self.diagnosis.win.lift()
            return
        frame=None
        problem=''
        if live:
            try:
                frame=capture()
            except (ValueError,OSError):
                problem='未抓到前台游戏，请在游戏中使用诊断快捷键，或用延时截取。'
        self.diagnosis=DiagnosisWindow(self,frame,problem)
        # Never publish diagnostic pixels, replay results or sample marks to OBS.
        self.view.show('hidden')
        if self.future:
            self.future[3].cancel()
            self.future=None

    def reset_ocr(self):
        if self.ocr is not None:
            self.ocr.close()
            self.ocr=None
        self.ocr_unavailable=False
        self.ocr_note=''

    def configure_scanner(self,st,auto,highlight):
        new=dict(self.settings,profile=st['profile'],slots=st['slots'],ocr_regions=st['regions'],
                 ocr_enabled=st['enabled'],ocr_language=st['language'],
                 shop_ocr_mode=shop_mode(st.get('shop_mode')),
                 auto_scan=auto,highlight_shop=highlight)
        write_settings(new)
        self.settings.update(new)
        self.profile=st['profile']
        self.slots.set(st['slots'])
        self.ocr_regions=st['regions']
        self.ocr_enabled=st['enabled']
        self.shop_ocr_mode=new['shop_ocr_mode']
        self.ocr_language=st['language']
        self.auto_scan.set(auto)
        self.view.highlight_shop.set(highlight)
        self.work.submit(self.reset_ocr)
        self.pending_round=self.last_combat_round=self.active_stage=None
        self.shop_capture=None
        self.previous_scan=()
        self.scan_due=0
        self.screen_status='读屏设置已保存'
        self.update_status()

    def scan_visible(self, manual=False):
        key=self.current_hero()
        if self.diagnosis:
            return
        if not key:
            if manual:
                self.screen_status='请先选英雄，或打开识别诊断'
                self.update_status()
            return
        if self.future is not None:
            if manual:
                self.future=(*self.future[:2],True,self.future[3])
            return
        rect=foreground_dota_rect()
        if rect is None:
            if manual:
                self.screen_status='请把 Dota 切到前台；打开商店后可读取商品'
                self.update_status()
            return
        profile=self.profile
        slots=self.slots.get()
        enabled,language,regions=self.ocr_enabled,self.ocr_language,self.ocr_regions
        mode=self.shop_ocr_mode
        blocked=None
        if self.root.state()=='normal':
            rx=self.root.winfo_rootx()-rect[0]
            ry=self.root.winfo_rooty()-rect[1]
            blocked=(rx,ry,rx+self.root.winfo_width(),ry+self.root.winfo_height())
        hero=self.data['heroes'][key]
        # Only a tie-breaker for visually identical IDs, never a visibility filter.
        forecast=hero['normal']+hero['antique']+self.model.intermediate(hero)
        pool=frozenset(hero['relic']+hero['flex'])
        phase_icons=self.view.auto_backstage.get() and self.auto_scan.get()
        wanted=frozenset(self.view.route_targets()) if self.view.highlight_shop.get() else ()
        def work():
            if foreground_dota_rect()!=rect:
                return Recognition(None,'Dota 窗口已切换'), RoundReading(None,'unknown'), None, 'unknown'
            picture=grab_player_view(rect)
            if foreground_dota_rect()!=rect:
                return Recognition(None,'Dota 窗口已切换'), RoundReading(None,'unknown'), None, 'unknown'
            # Reuse the single foreground capture. This panel does not depend
            # on the shop being open or Windows OCR being installed.
            if self.relic_matcher is None:
                self.relic_matcher=RelicMatcher(ROOT/'assets',self.relics)
            relics=self.relic_matcher.scan(picture,pool,blocked)
            reading=RoundReading(None,'unknown')
            if enabled or mode!='icon':
                try:
                    if self.ocr is None and not self.ocr_unavailable:
                        self.ocr=RoundOcr(ROOT/'round-ocr.ps1',language)
                    if enabled and self.ocr:
                        reading=self.ocr.read_round(picture,regions)
                except OCR_ERRORS as exc:
                    self.reset_ocr()
                    self.ocr_unavailable=True
                    self.ocr_note=ocr_failure(exc)
            if self.matcher is None:
                self.matcher=Matcher(ROOT/'assets',self.data['items'],self.data)
            # An icon can select the layout and suppress stale shop highlights,
            # but only an actual OCR reading should update the completed round.
            phase=hud_phase(picture) if phase_icons and reading.phase=='unknown' else reading.phase
            display=reading if phase==reading.phase else RoundReading(None,phase)
            args=(self.matcher,picture,profile,slots,forecast,blocked,wanted,display,manual)
            try:
                detected=scan_shop(*args,engine=self.ocr,shop_mode=mode,regions=regions)
            except NameReadError as exc:
                self.reset_ocr()
                self.ocr_unavailable=True
                self.ocr_note=ocr_failure(exc)
                detected=scan_shop(*args)
            if foreground_dota_rect()!=rect:
                return Recognition(None,'Dota 窗口已切换'), RoundReading(None,'unknown'), None, 'unknown'
            return detected, reading, relics, phase
        self.future=(key,self.match,manual,self.work.submit(work))

    def apply_screen(self,result,reading,manual,phase=None):
        previous=(self.active_stage,self.shop_visible,self.parts_shelf(),self.shop_capture)
        self.apply_round(reading)
        self.shop_capture=None
        phase=phase or reading.phase
        if phase=='combat':
            self.active_stage=reading.active or self.active_stage
            self.shop_visible=False
        elif phase=='backstage':
            self.active_stage=None
        if phase!='combat' and result.items and (manual or result.items==self.previous_scan):
            self.set_offers(result.items,result.partial)
            self.shop_capture=result if result.icons else None
            self.last_shop_time=time.monotonic()
            self.shop_visible=True
            self.active_stage=None
        elif not result.items and time.monotonic()-self.last_shop_time>2.2:
            self.shop_visible=False
        self.previous_scan=() if phase=='combat' else (result.items or ())
        if phase=='unknown' and self.shop_visible and result.items:
            phase='backstage'
        self.view.follow_phase(phase)
        self.screen_status=result.message + (" · OCR 异常，请打开识别诊断" if self.ocr_unavailable else "")
        if previous!=(self.active_stage,self.shop_visible,self.parts_shelf(),self.shop_capture):
            self.schedule()

    def apply_round(self,reading):
        stage=reading.stage
        previous_combat=self.last_combat_round
        if reading.phase=='combat' and reading.active:
            self.last_combat_round=reading.active
        elif reading.phase=='backstage':
            self.last_combat_round=None
            if not stage and previous_combat in STAGES:
                stage=previous_combat
        if stage not in STAGES:
            return
        current=self.stage.get()
        if current in STAGES and self.round_source!='演示':
            current_index=STAGES.index(current)
            observed_index=STAGES.index(stage)
            if observed_index<=current_index:
                return
            if observed_index>current_index+1 and self.pending_round!=stage:
                self.pending_round=stage
                return
        self.pending_round=None
        keep_pins=self.round_source!='演示'
        self.stage.set(stage)
        self.round_source='读屏'
        self.reset_shop(keep_pins=keep_pins)
        self.schedule()

    def poll(self):
        snapshot,count=self.receiver.get() if self.receiver else (None,0)
        fresh=snapshot and time.monotonic()-snapshot.timestamp < FRESH_FOR
        key=snapshot.hero.removeprefix('npc_dota_hero_') if fresh and snapshot.hero else None
        if (key in self.data['heroes'] and snapshot.in_play and
                (snapshot.is_midway or self.assume_event.get())):
            # Releasing the previous match clears runtime state, even if the
            # next match uses the same hero.
            new_game=(snapshot.match and self.match != snapshot.match) or self.round_source=='演示'
            if new_game or self.live is None or key!=self.session_hero:
                self.reset_player_view()
            if new_game:
                self.match=snapshot.match
                self.reset_shop()
                self.view.recipe_choices.clear()
                self.stage.set('未确认')
                self.round_source=''
                self.last_combat_round=None
                self.pending_round=None
                self.active_stage=None
                self.manual_inventory.set(False)
                self.inventory=None
                self.gold.set('')
            changed = self.live is None or self.packet_count!=count
            self.live=snapshot
            self.packet_count=count
            self.session_hero=key
            name=self.data['heroes'][key]['name']
            observed=self.hero.get()!=name
            if observed:
                self.reset_shop()
                self.inventory=None
                self.hero.set(name)
            if self.view.page=='heroes' or (observed and self.view.page=='pool'):
                self.view.go('pool',TABS[0])
            if changed:
                before=self.souvenirs.status
                self.souvenirs.receive(snapshot.relics)
                if before!=self.souvenirs.status:
                    self.schedule()
                if snapshot.gold is not None and self.gold.get()!=str(snapshot.gold):
                    self.gold.set(str(snapshot.gold))
                if not self.manual_inventory.get() and snapshot.items is not None and (snapshot.items!=self.inventory or not self.live_inventory):
                    self.set_inventory(snapshot.items,True)
                self.source='收到 GSI · ' + ('金币 GSI' if snapshot.gold is not None else '金币需手动')
                self.update_status()
        elif self.live is not None:
            self.live=None
            self.reset_player_view()
            self.active_stage=None
            self.shop_visible=False
            self.shop_capture=None
            self.view.game_active=False
            self.live_inventory=False
            self.source='GSI 已离开对局或超时，当前数值保留供手算'
            self.update_status()
            self.schedule()
        elif fresh and not snapshot.is_midway and self.source=='待连接':
            self.source='收到 GSI，尚未确认是迷乱奇境'
            self.update_status()

        if self.future and self.future[3].done():
            key, match, manual, future=self.future
            self.future=None
            try:
                result,reading,relics,phase=future.result()
            except (OSError,ValueError) as exc:
                self.screen_status='读取画面失败：'+str(exc)
                self.shop_capture=None
                self.schedule()
            else:
                if key==self.current_hero() and match==self.match:
                    before=self.souvenirs.status
                    if self.live or not self.packet_count or self.assume_event.get() or manual:
                        self.souvenirs.observe(relics,manual)
                    if before!=self.souvenirs.status:
                        self.schedule()
                    self.apply_screen(result,reading,manual,phase)
            self.update_status()

        now=time.monotonic()
        if now>=self.next_display_check and not self.guide_open:
            self.next_display_check=now+2
            self.view.refresh_displays()
        if self.shop_capture and now-self.last_shop_time>2.5:
            self.shop_capture=None
            self.schedule()
        follow_phase=self.view.auto_backstage.get() and self.auto_scan.get() and self.current_hero() and self.round_source!='演示'
        if not self.key_editor and not self.diagnosis and not self.guide_open and (self.live or self.assume_event.get() or self.shop_capture or self.view.game_active or follow_phase) and now>=self.next_focus_check:
            self.next_focus_check=now+(.14 if self.shop_capture else .38)
            self.view.follow_game(foreground_dota_rect())
        if not self.key_editor and not self.diagnosis and self.auto_scan.get() and self.current_hero() and self.round_source!='演示' and now>=self.scan_due:
            fast=(self.shop_visible or self.previous_scan) and self.watched_here() and self.view.highlight_shop.get()
            self.scan_due=now+(1.5 if self.active_stage else .36 if fast else .95)
            self.scan_visible()
        if self.obs:
            self.obs.tick(self.view.obs_frame)
            if self.view.page=='settings':
                self.view.update_obs_status()
        self.root.after(170,self.poll)

    def hotkey_tick(self):
        self.check_hotkeys()
        self.root.after(55,self.hotkey_tick)

    def check_hotkeys(self):
        pressed=self.hotkeys.take()
        if self.guide_open or self.key_editor:
            return
        if OverlayHotkeys.DEBUG in pressed:
            self.diagnose(True)
            return
        if self.diagnosis:
            return
        if IDS['auto'] in pressed or IDS['highlight'] in pressed:
            if IDS['auto'] in pressed:
                self.auto_scan.set(not self.auto_scan.get())
                self.scan_due=0
            if IDS['highlight'] in pressed:
                highlight=self.view.highlight_shop
                highlight.set(not highlight.get())
                if not highlight.get():
                    self.view.highlights.hide()
            self.screen_status=('自动识别' + ('开' if self.auto_scan.get() else '关') + ' · 商店高亮' +
                                ('开' if self.view.highlight_shop.get() else '关'))
            self.update_status()
            try:
                self.save_preferences()
            except OSError:
                self.view.info.set('未能保存，请检查设置目录权限')
        if OverlayHotkeys.SCAN in pressed:
            self.scan_visible(True)
        if OverlayHotkeys.RECOVER in pressed:
            self.view.show('hud' if self.view.mode=='panel' else 'panel')
        if OverlayHotkeys.HIDE in pressed:
            if self.view.mode=='hidden':
                self.view.show(self.view.before_hide)
            else:
                self.view.show('hidden')

    def save_preferences(self):
        self.settings.update(self.view.preferences(),luck=self.luck.get(),slots=self.slots.get(),
                             manual=self.manual.get(),extra_discount=self.extra_discount.get(),
                             auto_scan=self.auto_scan.get())
        write_settings(self.settings)

    def close(self):
        if self.key_editor:
            self.key_editor.close()
        if self.diagnosis:
            self.diagnosis.close(restore=False)
        self.save_preferences()
        self.hotkeys.close()
        if self.obs:
            self.obs.close()
        if self.receiver:
            self.receiver.close()
        if self.future:
            self.future[3].cancel()
        self.work.submit(self.reset_ocr)
        self.work.shutdown(wait=False)
        self.root.destroy()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--setup',action='store_true',help='Install the integration config in the detected Steam library.')
    parser.add_argument('--start-dota',action='store_true',help='Start a closed Steam game with GSI for this launch.')
    parser.add_argument('--demo',action='store_true',help='Open with a labeled demonstration.')
    args=parser.parse_args()
    settings=read_settings()
    write_settings(settings)
    if args.setup or args.start_dota:
        game=Path(settings['game']) if settings.get('game') else find_steam_game()
        if not game:
            raise SystemExit('Cannot find Dota 2. Use the setup button after opening the overlay.')
        cfg, updated=install(game,settings['token'])
        print(cfg)
        if args.start_dota:
            active=subprocess.check_output(['tasklist','/FO','CSV','/NH','/FI','IMAGENAME eq dota2.exe']).lower()
            if b'dota2.exe' in active:
                raise SystemExit('Close the running Dota 2 window before starting it with GSI.')
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Valve\Steam') as registry:
                steam=Path(winreg.QueryValueEx(registry,'SteamPath')[0])/'steam.exe'
            subprocess.Popen([str(steam),'-applaunch','570','-gamestateintegration'],cwd=steam.parent)
        return
    dpi_aware()
    if os.name=='nt':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('MidwayOverlay.Shop')
    data=json.loads((ROOT/'data.json').read_text(encoding='utf-8'))
    root=tk.Tk()
    root.withdraw()
    window_icon(root)
    choice=first_launch(root,settings,write_settings,lambda parent:install_from_ui(parent,settings))
    if choice=='exit':
        root.destroy()
        return
    demo=args.demo or choice=='demo'
    start_rect=foreground_dota_rect() if settings.get('auto_hud',True) and not demo else None
    app=Overlay(root,data,settings,start_rect=start_rect)
    if app.receiver:
        try:
            app.obs=BrowserOutput()
        except OSError as exc:
            app.view.info.set(f'OBS 浏览器源启动失败 · {exc}')
    if demo:
        app.demo()
    root.mainloop()


if __name__=='__main__':
    main()

