"""The interactive catalogue and the passive, game-side heads-up display."""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
import tkinter as tk
from tkinter import font as tkfont, ttk

from PIL import Image, ImageOps, ImageTk

from display_layout import (PANEL_SIZE, SCALES, anchor_screen, at_point, for_rect,
                            monitors, preference, resolution_scale)
from model import PurchasePlan
from diagnostics import highlights
from shortcuts import DEFAULT, local_action
from screen import set_click_through
from shop_highlight import ShopHighlights,draw_outline
from obs_source import BLANK, SvgCanvas, URL as OBS_URL


ASSETS = Path(__file__).parent / 'assets'
WIDTH = PANEL_SIZE[0]
BG, PANEL, RAISED = '#10121c', '#191d2b', '#222738'
EDGE, HOVER, ACCENT = '#30364b', '#282d42', '#b7a6ff'
TEXT, MUTED, FAINT = '#f1f2fa', '#a8afc4', '#838ba5'
GOLD, MINT, CORAL = '#ffd389', '#73e2c5', '#ff9d96'
FONT, NUM, ICON = 'Microsoft YaHei UI', 'Segoe UI', 'Segoe MDL2 Assets'
TABS = ('常规装备','古董','纪念品','镶嵌强化','限时特惠')
SOUVENIR_TABS = ('纪念品','镶嵌强化')
TIERS = (('普通','#abd5ad'),('罕见','#8dccfa'),('稀有','#d0acff'),('传说',GOLD))
RANKED = ('常规装备','古董','限时特惠')
LOG = '商店记录'


@dataclass(frozen=True)
class PartNode:
    path: tuple[str, ...]
    count: int
    recipe: int | None = None
    scroll: int = 0
    expandable: bool = False
    expanded: bool = False


@dataclass
class WatchParts:
    plan: PurchasePlan | None
    counts: Counter
    sources: dict
    caption: str
    lines: tuple[tuple[PartNode, ...], ...] = ()
    preview: bool = False


def hud_bounds(rect, side, shop):
    """Leave the upper scoreboard, central shop and lower inventory clear."""
    left,top,right,bottom=rect
    width,height=right-left,bottom-top
    gutter=max(4, min(14, round(width*.006)))
    space=int(width*(.17 if side=='右侧' else .12))-2*gutter
    panel_width=min(244 if shop else 206,max(108,space))
    x=right-panel_width-gutter if side=='右侧' else left+gutter
    y=top+round(height*(.15 if side=='右侧' else .28))
    panel_height=44
    if shop:
        panel_height=min(248,max(118,top+int(height*.72)-y))
    return panel_width,panel_height,x,y


def geometry(width,height,x,y):
    # Tk interprets an unprefixed minus as distance from the opposite edge.
    return f'{width}x{height}+{int(x)}+{int(y)}'


class Surface(tk.Canvas):
    """Small canvas controls with a hit area covering both icon and label."""
    def __init__(self,parent,**kwargs):
        super().__init__(parent,bg=BG,bd=0,highlightthickness=0,**kwargs)
        self.zoom=1
        self.actions=[]
        self.hovered=None
        self.bind('<Motion>',self.motion)
        self.bind('<Leave>',lambda _: self.hover(None))
        self.bind('<Button-1>',self.click)

    def px(self,n):
        return round(n*self.zoom)

    def create_rectangle(self,*coords,**options):
        options['width']=max(1,self.px(options.get('width',1)))
        return super().create_rectangle(*map(self.px,coords),**options)

    def create_oval(self,*coords,**options):
        return super().create_oval(*map(self.px,coords),**options)

    def create_line(self,*coords,**options):
        options['width']=max(1,self.px(options.get('width',1)))
        return super().create_line(*map(self.px,coords),**options)

    def clear(self):
        self.delete('all')
        self.hovered=None
        self.actions.clear()

    def hit(self,event):
        mx,my=event.x/self.zoom,event.y/self.zoom
        for action in reversed(self.actions):
            (x,y,end,bottom),_,_,_=action
            if x<=mx<end and y<=my<bottom:
                return action
        return None

    def motion(self,event):
        self.hover(self.hit(event))

    def hover(self,action):
        if self.hovered is action:
            return
        if self.hovered:
            _,shape,base,_=self.hovered
            self.itemconfigure(shape,fill=base)
        self.hovered=action
        self.configure(cursor='hand2' if action else '')
        if action:
            self.itemconfigure(action[1],fill=HOVER)

    def click(self,event):
        action=self.hit(event)
        if action:
            action[3]()
            return 'break'

    def zone(self,x,y,end,bottom,callback,base=BG):
        shape=self.create_rectangle(x,y,end,bottom,fill=base,outline='')
        self.actions.append(((x,y,end,bottom),shape,base,callback))

    def label(self,x,y,value,size=13,color=TEXT,*,bold=False,anchor='w',family=FONT,**options):
        if 'width' in options:
            options['width']=self.px(options['width'])
        return self.create_text(self.px(x),self.px(y),text=value,fill=color,anchor=anchor,
            font=(family,-self.px(size),'bold' if bold else 'normal'),**options)

    def glyph(self,x,y,code,colour=MUTED,size=15):
        self.label(x,y,code,size,colour,family=ICON,anchor='center')

    def rule(self,y,start=0,end=WIDTH,colour=EDGE):
        self.create_line(start,y,end,y,fill=colour)

    def dot(self,x,y,colour,r=3):
        self.create_oval(x-r,y-r,x+r,y+r,fill=colour,outline='')

    def bar(self,x,y,width,ratio,colour):
        self.create_rectangle(x,y,x+width,y+3,outline='',fill='#363a50')
        if ratio is not None and ratio>0:
            self.create_rectangle(x,y,x+max(2,round(width*min(ratio,1))),y+3,
                                  outline='',fill=colour)


class HudVector(SvgCanvas):
    rule=Surface.rule
    bar=Surface.bar
    glyph=Surface.glyph


class OverlayView:
    def __init__(self,app,*,start_rect=None):
        self.app=app
        r=self.root=app.root
        self.height=PANEL_SIZE[1]
        self.screens=monitors(r)
        self.panel_scale=preference(app.settings.get('panel_scale'))
        self.hud_scale=preference(app.settings.get('hud_scale'))
        self.keep_separate=bool(app.settings.get('keep_separate',True))
        self.hud_anchor=app.settings.get('hud_anchor')
        self.placing_hud=False
        self.mode='panel'
        self.before_hide='panel'
        self.page='heroes'
        self.tab=TABS[0]
        self.detail=None
        self.only_watch=False
        self.only_owned=False
        self.split_parts=False
        self.recipe_choices={}
        self.branch_states={}
        self.reveal_path=None
        self.watch_rows={}
        self.offset=0
        self.rows=[]
        self.last_rect=start_rect
        self.game_active=bool(start_rect)
        self.drag=None
        self.panel_position=self.restore_panel(app.settings.get('panel_anchor'))
        self.side=tk.StringVar(value=app.settings.get('hud_side','右侧'))
        self.dock_choice=tk.StringVar(value='自定义' if anchor_screen(self.screens,self.hud_anchor) else self.side.get())
        self.opacity=tk.IntVar(value=app.settings.get('hud_opacity',93))
        self.auto_hud=tk.BooleanVar(value=app.settings.get('auto_hud',True))
        self.auto_backstage=tk.BooleanVar(value=app.settings.get('auto_backstage',True))
        self.panel_phase=None
        self.shop_only=tk.BooleanVar(value=app.settings.get('shop_only',False))
        self.highlight_shop=tk.BooleanVar(value=app.settings.get('highlight_shop',True))
        self.obs_enabled=tk.BooleanVar(value=app.settings.get('obs_enabled',True))
        self.obs_status=tk.StringVar()
        self.obs_enabled.trace_add('write',app.schedule)
        self.highlights=ShopHighlights(r)
        self.shop_hits={}
        self.hit_offers=set()
        self.highlight_shop.trace_add('write',app.schedule)
        self.info=tk.StringVar()
        self.connection=tk.StringVar()
        self.summary=tk.StringVar()
        self.query=tk.StringVar()
        self._images={}
        self._fonts={}
        self._hud_text_zoom=None
        self._layout()
        self.query.trace_add('write',self.search_changed)
        self.show('hud' if start_rect and self.wants_hud(start_rect) else 'panel')

    def px(self, n):
        return round(n*self.zoom)

    @property
    def panel_size(self):
        return self.px(WIDTH), self.px(self.height)

    def place(self, widget, **kwargs):
        widget.place(**{key:self.px(value) for key,value in kwargs.items()})

    def restore_panel(self, anchor):
        target=anchor_screen(self.screens,anchor)
        old=re.search(r'\+(-?\d+)\+(-?\d+)$',str(self.app.settings.get('geometry','')))
        if not anchor and old:
            x,y=map(int,old.groups())
            target=at_point(self.screens,x,y)
        self.panel_screen=target or self.screens[0]
        self.zoom=self.panel_screen.panel_scale(self.panel_scale)
        if target and anchor:
            return target.restore(anchor,self.panel_size)
        if old and not anchor:
            return target.clamp(x,y,*self.panel_size)
        _,top,right,_=self.panel_screen.work
        return self.panel_screen.clamp(right-self.px(WIDTH+28),top+self.px(80),*self.panel_size)

    def scale_panel(self):
        p=self.px
        r=self.root
        style=ttk.Style(r)
        font=(FONT,-p(13))
        r.option_add('*Font',font)
        r.option_add('*TCombobox*Listbox.font',font)
        style.configure('.',font=font)
        style.configure('Muted.TLabel',font=(FONT,-p(12)))
        style.configure('TButton',padding=(p(6),p(3)))
        style.configure('TEntry',padding=(p(5),p(3)))
        style.configure('TCombobox',padding=(p(5),p(3)),arrowsize=p(14))
        style.configure('TCheckbutton',indicatorsize=p(13),indicatormargin=(0,0,p(4),0))
        for surface in (self.header,self.body,self.footer,self.listing):
            surface.zoom=self.zoom
        border=max(1,self.px(1))
        if self.panel.winfo_manager()=='place':
            self.panel.place_configure(x=border,y=border,width=-2*border,height=-2*border)
        self.place(self.header,x=0,y=0,width=WIDTH-2,height=43)
        self.place(self.body,x=0,y=43,width=WIDTH-2,height=self.height-78)
        self.place(self.footer,x=0,y=self.height-35,width=WIDTH-2,height=34)
        self.search.configure(font=font)
        self.placeholder.configure(font=font)
        for form in self.forms.values():
            form.destroy()
        self.build_forms()

    def apply_panel(self, screen, position=None):
        old=self.zoom
        self.panel_screen=screen
        self.zoom=screen.panel_scale(self.panel_scale)
        if self.zoom!=old:
            self.scale_panel()
        if position is None:
            position=screen.center(*self.panel_size)
        self.panel_position=screen.clamp(*position,*self.panel_size)
        if self.mode=='panel':
            self.root.geometry(geometry(*self.panel_size,*self.panel_position))
        self.app.schedule()

    def refresh_displays(self):
        if self.drag:
            return
        screens=monitors(self.root)
        if self.screens==screens:
            return
        anchor=self.panel_screen.anchor(*self.panel_position)
        self.screens=screens
        screen=anchor_screen(screens,anchor)
        if screen:
            zoom=screen.panel_scale(self.panel_scale)
            size=tuple(round(n*zoom) for n in PANEL_SIZE)
            self.apply_panel(screen,screen.restore(anchor,size))
        else:
            self.apply_panel(screens[0])
        self.dock_choice.set('自定义' if anchor_screen(screens,self.hud_anchor) else self.side.get())
        if not self.game_active:
            self.last_rect=None
        if self.placing_hud:
            self.show('panel')

    def next_screen(self, primary=False):
        index=0 if primary else (self.screens.index(self.panel_screen)+1)%len(self.screens)
        self.apply_panel(self.screens[index])
        self.app.save_preferences()

    def wants_hud(self, rect):
        if self.auto_backstage.get() and self.panel_phase=='backstage':
            return False
        return (self.app.can_restore() and self.auto_hud.get() and not (self.keep_separate and
                self.panel_screen!=for_rect(self.screens,rect)))

    def change_auto_backstage(self):
        self.panel_phase=None
        try:
            self.app.save_preferences()
        except OSError:
            self.info.set('切换已生效，保存设置失败')

    def follow_phase(self, phase):
        """Apply only new, confirmed phases. A manual toggle lasts for this phase."""
        a=self.app
        if (not self.auto_backstage.get() or not a.auto_scan.get() or
                phase not in ('backstage','combat') or phase==self.panel_phase or
                not self.game_active or not self.last_rect or not a.current_hero() or
                a.round_source=='演示' or a.guide_open or a.key_editor or a.diagnosis or
                self.drag or self.placing_hud or self.mode=='hidden' or
                (self.mode=='panel' and self.page in ('settings','adjust','display'))):
            return
        self.panel_phase=phase
        if phase=='backstage':
            if self.mode!='panel':
                if self.page!='pool':
                    self.go('pool')
                self.show('panel')
        elif self.mode=='panel' and a.can_restore():
            if self.keep_separate and self.panel_screen!=for_rect(self.screens,self.last_rect):
                return
            self.show('hud')

    def set_scale(self, target, percent):
        if target=='panel':
            self.panel_scale=preference(percent)
            self.apply_panel(self.panel_screen,self.panel_position)
        else:
            self.hud_scale=preference(percent)
            self.app.schedule()
        self.app.save_preferences()

    def set_separate(self):
        self.keep_separate=not self.keep_separate
        self.app.save_preferences()
        self.app.schedule()

    def dock_hud(self, side):
        self.hud_anchor=None
        self.side.set(side)
        self.dock_choice.set(side)
        self.app.save_preferences()
        self.app.schedule()

    def reset_display(self):
        self.hud_scale=self.panel_scale=0
        self.keep_separate=True
        self.apply_panel(self.screens[0])
        self.dock_hud('右侧')

    def _layout(self):
        r=self.root
        r.title('迷乱奇境 · 商店悬浮窗')
        r.overrideredirect(True)
        r.attributes('-topmost',True)
        r.configure(bg=EDGE)
        r.option_add('*TCombobox*Listbox.background',PANEL)
        r.option_add('*TCombobox*Listbox.foreground',TEXT)
        r.option_add('*TCombobox*Listbox.selectBackground','#494063')
        style=ttk.Style(r)
        style.theme_use('clam')
        style.configure('.',background=BG,foreground=TEXT,
                        fieldbackground=PANEL,bordercolor=EDGE,lightcolor=EDGE,darkcolor=EDGE)
        style.configure('TButton',background=RAISED,foreground=TEXT,borderwidth=0)
        style.map('TButton',background=[('active','#393859')])
        style.configure('TEntry',insertcolor=TEXT)
        style.configure('TCombobox',arrowcolor=MUTED)
        style.map('TCombobox',fieldbackground=[('readonly',PANEL)],foreground=[('readonly',TEXT)])
        style.configure('TCheckbutton',background=BG,foreground=TEXT,indicatorbackground=RAISED,
                        indicatorforeground=BG,indicatorsize=13)
        style.map('TCheckbutton',indicatorbackground=[('selected',MINT)],background=[('active',BG)])
        style.configure('Muted.TLabel',foreground=MUTED)
        self.panel=tk.Frame(r,bg=BG)
        self.header=Surface(self.panel)
        self.header.bind('<Button-1>',self.start_drag,add=True)
        self.header.bind('<B1-Motion>',self.move_panel)
        self.header.bind('<ButtonRelease-1>',self.stop_drag)
        self.body=Surface(self.panel)
        self.footer=Surface(self.panel)
        self.listing=Surface(self.body)
        self.listing.bind('<MouseWheel>',self.wheel)
        self.listing.bind('<B1-Motion>',self.scroll_drag)
        self.body.bind('<MouseWheel>',self.wheel)
        self.hud=Surface(r)
        self.hud.bind('<Button-1>',self.start_drag,add=True)
        self.hud.bind('<B1-Motion>',self.move_panel)
        self.hud.bind('<ButtonRelease-1>',self.stop_drag)
        self.search=tk.Entry(self.body,textvariable=self.query,bg=PANEL,fg=TEXT,
            font=(FONT,-13),insertbackground=TEXT,selectbackground='#554c80',bd=0,highlightthickness=0)
        self.search.bind('<FocusIn>',lambda _:self.placeholder.place_forget())
        self.search.bind('<FocusOut>',lambda _:self.search_hint())
        self.placeholder=tk.Label(self.body,bg=PANEL,fg=FAINT,font=(FONT,-13),bd=0,padx=0,pady=0)
        self.placeholder.bind('<Button-1>',lambda e:self.search.focus_set())
        self.forms={}
        self.scale_panel()
        r.bind('<Escape>',self.escape)
        def handle_local(event):
            if (local_action(event,self.app.keymap,('search',)) and self.search.winfo_ismapped()
                    and not self.app.key_editor):
                self.search.focus_set()
                return 'break'
        r.bind('<KeyPress>',handle_local,add=True)
        r.bind('<Prior>',lambda _:self.scroll(-max(1,self.visible-1)) if self.listing.winfo_ismapped() else None)
        r.bind('<Next>',lambda _:self.scroll(max(1,self.visible-1)) if self.listing.winfo_ismapped() else None)

    def preferences(self):
        return dict(geometry=geometry(*self.panel_size,*self.panel_position),
                    panel_anchor=self.panel_screen.anchor(*self.panel_position),
                    hud_anchor=self.hud_anchor,keep_separate=self.keep_separate,
                    panel_scale=self.panel_scale,hud_scale=self.hud_scale,
                    hud_side=self.side.get(),hud_opacity=self.opacity.get(),
                    auto_hud=self.auto_hud.get(),auto_backstage=self.auto_backstage.get(),
                    shop_only=self.shop_only.get(),
                    highlight_shop=self.highlight_shop.get(),obs_enabled=self.obs_enabled.get())

    def start_drag(self,event):
        if self.mode=='panel' and self.header.hit(event):
            return
        if self.mode=='hud' and not self.placing_hud:
            return
        self.drag=(event.x_root-self.root.winfo_x(),event.y_root-self.root.winfo_y())

    def move_panel(self,event):
        if self.drag:
            # Keep the mouse grab across monitor edges. Clamp only on release.
            x,y=event.x_root-self.drag[0],event.y_root-self.drag[1]
            self.root.geometry(f'+{x}+{y}')

    def stop_drag(self,event):
        if not self.drag:
            return
        screen=at_point(self.screens,event.x_root,event.y_root)
        dx,dy=self.drag
        self.drag=None
        if self.placing_hud:
            zoom=self.free_hud_scale(screen)
            ratio=zoom/self.hud.zoom
            x,y=screen.clamp(event.x_root-dx*ratio,event.y_root-dy*ratio,
                             round(244*zoom),round(44*zoom))
            self.hud_anchor=screen.anchor(x,y)
            self.dock_choice.set('自定义')
            self.placing_hud=False
            self.show('hud')
        else:
            ratio=screen.panel_scale(self.panel_scale)/self.zoom
            self.apply_panel(screen,(event.x_root-dx*ratio,event.y_root-dy*ratio))
        self.app.save_preferences()

    def place_hud(self):
        self.placing_hud=True
        self.show('hud')
        self.root.focus_set()

    def hud_suppressed(self):
        if self.placing_hud:
            return False
        outside_game=self.app.live is not None and self.last_rect is not None and not self.game_active
        return outside_game or (self.shop_only.get() and not self.app.shop_visible)

    def show(self,mode):
        if mode!='panel' and not self.app.diagnosis and not self.app.can_restore():
            self.info.set('面板切换键未注册，请先设置快捷键')
            mode='panel'
        self.drag=None
        if mode!='hud':
            self.placing_hud=False
        passive=mode=='hud' and not self.placing_hud
        if self.app.obs:
            self.app.obs.dirty=True
        if mode=='hidden' and self.mode!='hidden':
            self.before_hide=self.mode
        if passive and self.mode=='panel' and self.root.focus_displayof():
            # Let Windows return input to the previous window when a control has focus.
            self.root.withdraw()
        self.mode=mode
        r=self.root
        if mode=='hidden' or (mode=='hud' and self.hud_suppressed()):
            if passive:
                set_click_through(r.winfo_id(),True)
            self.highlights.hide()
            r.withdraw()
            return
        self.sync_highlights()
        if mode=='hud':
            self.panel.place_forget()
            r.attributes('-alpha',max(65,min(99,self.opacity.get()))/100)
            self.draw_hud()
        else:
            self.hud.place_forget()
            r.geometry(geometry(*self.panel_size,*self.panel_position))
            border=max(1,self.px(1))
            self.panel.place(x=border,y=border,relwidth=1,relheight=1,width=-2*border,height=-2*border)
            r.attributes('-alpha',1.0)
            self.app.schedule()
        if r.state()=='withdrawn':
            r.update_idletasks()
            # Map a previously suppressed window without activating it over Dota.
            set_click_through(r.winfo_id(),passive or (self.game_active and self.panel_phase=='backstage'))
            r.deiconify()
        r.update_idletasks()
        set_click_through(r.winfo_id(),passive)

    def follow_game(self,rect):
        changed=bool(rect)!=self.game_active
        moved=rect and rect!=self.last_rect
        if (changed or moved) and self.app.obs:
            self.app.obs.dirty=True
        self.game_active=bool(rect)
        if rect:
            self.last_rect=rect
        elif changed:
            self.app.shop_capture=None
            self.highlights.hide()
        if changed and rect and self.mode=='panel' and not self.drag and self.wants_hud(rect):
            self.show('hud')
        elif (moved or changed) and self.mode=='hud':
            self.render()
        elif moved or changed:
            self.sync_highlights()

    def escape(self,_=None):
        if self.placing_hud:
            self.show('panel')
            return
        if self.mode!='panel':
            return
        if self.detail:
            self.detail=None
        elif self.query.get():
            self.query.set('')
        elif self.page!='pool' and self.app.current_hero():
            self.go('pool')
        elif self.page not in ('pool','heroes'):
            self.go('heroes')
        else:
            self.show('hud')
        self.app.schedule()

    def go(self,page,tab=None):
        self.page=page
        self.reveal_path=None
        if tab:
            if tab not in SOUVENIR_TABS:
                self.only_owned=False
            self.tab=tab
        self.offset=0
        if page=='heroes' or tab in TABS[2:]:
            self.only_watch=False
        self.detail=None
        self.query.set('')
        self.body.focus_set()
        self.app.schedule()

    def search_changed(self,*_):
        self.offset=0
        self.app.schedule()

    def search_hint(self):
        if self.query.get() or self.root.focus_get()==self.search or self.detail:
            self.placeholder.place_forget()
        elif self.page in ('pool','heroes'):
            text='搜索英雄' if self.page=='heroes' else '搜索'+self.tab
            self.placeholder.configure(text=text)
            self.place(self.placeholder,x=46,y=self.search_y+7)
            self.placeholder.lift()

    def fit(self,text,width,size=13,bold=False):
        zoom=self._hud_text_zoom or self.zoom
        key=(round(size*zoom),bold)
        width=round(width*zoom)
        if key not in self._fonts:
            self._fonts[key]=tkfont.Font(root=self.root,family=FONT,size=-key[0],weight='bold' if bold else 'normal')
        font=self._fonts[key]
        if font.measure(text)<=width:
            return text
        while text and font.measure(text+'…')>width:
            text=text[:-1]
        return text+'…'

    def image(self,surface,key,x,y,w,h):
        if isinstance(surface,SvgCanvas):
            surface.icon(ASSETS/(key+'.png'),x,y,w,h)
            return
        dims=(surface.px(w),surface.px(h))
        cache_key=(key,*dims)
        if cache_key not in self._images:
            path=(ASSETS.parent/'branding/midway.png' if key=='__brand' else ASSETS/(key+'.png'))
            if path.is_file():
                with Image.open(path) as original:
                    icon=ImageOps.fit(original.convert('RGBA'),dims,Image.Resampling.LANCZOS)
                self._images[cache_key]=ImageTk.PhotoImage(icon,master=self.root)
            else:
                self._images[cache_key]=None
        photo=self._images[cache_key]
        if photo:
            surface.create_image(surface.px(x),surface.px(y),anchor='nw',image=photo)
        else:
            surface.glyph(x+w/2,y+h/2,'\ue734',ACCENT,15)

    def connection_label(self):
        a=self.app
        if a.live:
            return '已连接',MINT
        if a.round_source=='演示':
            return '演示',GOLD
        if a.receiver_error:
            return '接入异常',CORAL
        if a.current_hero():
            return '离线' if a.packet_count else '手动',MUTED
        return '等待游戏',MUTED

    def draw_header(self):
        c=self.header
        c.clear()
        self.image(c,'__brand',11,7,28,28)
        c.label(45,21,'迷乱奇境',16,bold=True)
        connection,colour=self.connection_label()
        c.dot(130,22,colour)
        c.label(141,21,connection,12,colour)
        c.zone(193,5,223,38,lambda:self.go('display'))
        c.glyph(208,22,'\ue7f4',ACCENT if self.page=='display' else MUTED,15)
        c.zone(224,6,295,37,lambda:self.show('hud'),RAISED)
        c.glyph(240,22,'\ue8a7',ACCENT,14)
        c.label(254,21,'实战',13,ACCENT,bold=True)
        for x,code,callback in (
            (319,'\ue713',lambda:self.go('settings')),
            (358,'\ue921',lambda:self.show('hidden')),
            (396,'\ue8bb',self.app.close)):
            c.zone(x-16,5,x+16,38,callback)
            c.glyph(x,22,code)
        c.rule(42)

    def draw_footer(self):
        f=self.footer
        f.clear()
        f.rule(0)
        a=self.app
        if any(a.keymap[k]!=DEFAULT[k] for k in ('diagnose','scan','recover','hide')):
            for i,(k,name,fn) in enumerate([('diagnose','诊断',a.diagnose),('scan','读屏',a.edit_shortcuts),
                         ('recover','切换',lambda:self.show('hud')),('hide','隐藏',lambda:self.show('hidden'))]):
                x=53+i*105
                f.zone(x-50,1,x+50,33,fn)
                f.label(x,9,name,11,MUTED,anchor='center')
                f.label(x,24,self.fit(a.shortcut(k),99,11),11,ACCENT,anchor='center',bold=True)
            return
        f.label(15,17,'Ctrl + Alt',12,MUTED,family=NUM,bold=True)
        f.label(79,17,'+',13,FAINT)
        for x,key,text,command in (
            (96,'F7','诊断',self.app.diagnose),(171,'F8','读屏',None),
            (244,'F9','切换',lambda:self.show('hud')),(326,'F10','隐藏',lambda:self.show('hidden'))):
            if command:
                f.zone(x-5,3,x+66,31,command)
            f.label(x,17,key,13,ACCENT,bold=True,family=NUM)
            f.label(x+(30 if key=='F10' else 24),17,text,12,MUTED)

    def route_targets(self):
        """Index all missing levels of the selected route regardless of visible folds."""
        a=self.app
        targets={}
        for goal in a.watched_here():
            if goal not in a.model.items or goal in (a.inventory or ()):
                continue
            stack=[(goal,self.selected_plan(goal))]
            while stack:
                item,node=stack.pop()
                goals=targets.setdefault(item,[])
                if goal not in goals:
                    goals.append(goal)
                if node:
                    stack.extend(node.children)
        return targets

    def sync_highlights(self):
        a=self.app
        self.shop_hits={}
        self.hit_offers=set()
        shelf=a.parts_shelf()
        if self.mode=='hidden' or not self.highlight_shop.get() or not shelf or not a.watched_here():
            self.highlights.hide()
            return
        targets=self.route_targets()
        self.shop_hits={key:targets[key] for key in shelf if key in targets}
        capture=a.shop_capture
        marks=[]
        if capture and capture.items==shelf:
            offers={icon.slot:icon.item for icon in capture.icons if icon.kind=='offer'}
            for icon,direct in highlights(capture,targets):
                self.shop_hits[icon.item]=targets[icon.item]
                if icon.kind=='part' and icon.slot in offers:
                    self.hit_offers.add(offers[icon.slot])
                marks.append((icon.box,direct))
        rect=self.last_rect
        if (not self.game_active or not rect or not capture or
                capture.viewport!=(rect[2]-rect[0],rect[3]-rect[1])):
            self.highlights.hide()
        else:
            self.highlights.show(rect,marks)

    def hit_colour(self,key):
        return GOLD if key in self.shop_hits.get(key,()) else MINT

    def draw_hits(self,c,w,height):
        items=self.app.data['items']
        keys=sorted(self.shop_hits,key=lambda k:k not in self.shop_hits[k])
        shown=min(len(keys),2 if height>=220 else 1)
        for i,key in enumerate(keys[:shown]):
            y=59+i*25
            goals=self.shop_hits[key]
            name=items[key]['name']
            label='关注 · '+name if key in goals else name+' → '+items[goals[0]]['name']
            extra=len(keys)-shown if i==shown-1 else 0
            self.part_icon(c,key,10,y-9)
            space=w-49-(25 if extra else 0)
            if self.fit(label,space,12)!=label:
                label=name if key in goals else '→ '+items[goals[0]]['name']
            if key not in goals and self.fit(label,space,12)!=label:
                c.label(36,y,'›',14,MINT)
                self.part_icon(c,goals[0],48,y-9)
            else:
                c.label(40,y,self.fit(label,space,12),12,self.hit_colour(key))
            if extra:
                c.label(w-9,y,f'+{extra}',11,MUTED,anchor='e')
        return 73+25*(shown-1)

    def free_hud_scale(self, screen):
        return screen.fit((244,248),self.hud_scale/100 or screen.auto)

    def hud_layout(self, shop, *, obs=False):
        rect=self.last_rect or self.screens[0].bounds
        screen=anchor_screen(self.screens,self.hud_anchor)
        if screen and not obs:
            zoom=self.free_hud_scale(screen)
            width,height=(244,248) if shop else (206,44)
            pos=screen.restore(self.hud_anchor,(round(width*zoom),round(height*zoom)))
            return width,height,*pos,zoom
        # OBS is always relative to the game, even if the desktop HUD is on a different screen.
        left,top,right,bottom=rect
        w,h=right-left,bottom-top
        screen=for_rect(self.screens,rect)
        scale=self.hud_scale/100 or max(resolution_scale(w,h),screen.dpi/96)
        zoom=min(scale,max(1,min(w/960,h/540)))
        logical=(0,0,round(w/zoom),round(h/zoom))
        width,height,x,y=hud_bounds(logical,self.side.get(),shop)
        return width,height,left+round(x*zoom),top+round(y*zoom),zoom

    def draw_hud(self):
        if self.drag:
            return
        a=self.app
        c=self.hud
        c.clear()
        shop=bool(a.current_hero() and a.shop_visible)
        width,height,x,y,zoom=self.hud_layout(shop or self.show_held_hud())
        c.zoom=zoom
        border=max(1,c.px(1))
        c.place(x=border,y=border,relwidth=1,relheight=1,width=-2*border,height=-2*border)
        c.configure(cursor='fleur' if self.placing_hud else '')
        if self.placing_hud:
            width,height=244,62
            screen=at_point(self.screens,x,y)
            x,y=screen.clamp(x,y,round(width*zoom),round(height*zoom))
            c.glyph(22,29,'\ue7c2',MINT,18)
            c.label(43,19,'拖到目标位置，松开保存',14,TEXT,bold=True)
            c.label(43,42,'Esc 取消  ·  '+self.app.shortcut('recover')+' 返回',12,ACCENT)
        else:
            self.paint_hud(c,width,height,shop)
        self.root.geometry(geometry(round(width*zoom),round(height*zoom),x,y))

    def obs_frame(self):
        # Never export desktop pixels, the interactive panel or the settings UI.
        a=self.app
        rect=self.last_rect
        if (not self.obs_enabled.get() or self.mode=='hidden' or not rect or not self.game_active
                or not a.current_hero() or (self.shop_only.get() and not a.shop_visible)):
            return BLANK
        c=HudVector(rect[2]-rect[0],rect[3]-rect[1])
        if (a.shop_visible and self.highlight_shop.get() and self.highlights.current
                and self.highlights.current[0]==rect and a.shop_capture and a.parts_shelf()):
            for box,direct in self.highlights.current[1]:
                draw_outline(c,box,direct)
        width,height,x,y,zoom=self.hud_layout(a.shop_visible or self.show_held_hud(),obs=True)
        c.begin_hud(x-rect[0],y-rect[1],width,height,max(65,min(99,self.opacity.get()))/100,BG,EDGE,zoom)
        c.zoom=zoom
        self.paint_hud(c,width,height,a.shop_visible)
        return c.finish()

    def paint_hud(self,c,width,height,shop):
        # The desktop and the browser source can be on different monitors.
        self._hud_text_zoom=c.zoom
        try:
            self._paint_hud(c,width,height,shop)
        finally:
            self._hud_text_zoom=None

    def show_held_hud(self):
        return bool(self.page=='pool' and self.tab=='镶嵌强化' and self.only_owned
                    and self.app.current_hero() and self.app.souvenirs.held)

    def draw_held_hud(self,c,w,height):
        book=self.app.souvenirs
        c.rule(43,10,w-9)
        c.label(11,57,'专属强化',12,MINT,bold=True)
        c.label(w-9,57,'传说',11,GOLD,anchor='e')
        lines=[(item,row['id'],stat) for item in book.held
               for row in book.by_item[item] for stat in row['stats']]
        count=max(1,(height-70)//21)
        for i,(item,affix,stat) in enumerate(lines[:count]):
            y=81+i*21
            if i==count-1 and len(lines)>count:
                c.label(11,y,self.fit(f'另有 {len(lines)-i} 项 · 面板查看',w-20,11),11,MUTED)
                break
            show_icon=w>=147
            first=i==0 or lines[i-1][1]!=affix
            if show_icon and first:
                self.image(c,item,10,y-9,18,18)
            left=34 if show_icon else 10
            if not show_icon and first:
                c.rule(y-10,10,w-9)
            amount=f'{stat["values"][3]:g}'+stat.get('unit','')
            c.label(left,y,self.fit(stat['label'],w-left-50,11),11,TEXT if first else MUTED)
            c.label(w-9,y,amount,12,GOLD,anchor='e',family=NUM)

    def _paint_hud(self,c,width,height,shop):
        a=self.app
        w=width-2
        hero=a.current_hero()
        c.create_rectangle(0,0,3,height,fill=MINT if a.live else ACCENT,outline='')
        if hero and w>=146:
            self.image(c,'hero_'+hero,10,8,40,26)
        start=58 if hero and w>=146 else 10
        gold=a.gold.get() or '—'
        stage=a.active_stage or a.stage.get()
        if not hero:
            stage='等待游戏'
        if a.round_source=='演示':
            stage='演示 · '+stage
        elif not a.live and a.packet_count:
            stage='离线'
        available=w-start-(76 if w>=175 and hero else 9)
        c.label(start,13,self.fit(stage,available,12,True),12,TEXT,bold=True)
        c.label(start,30,self.fit(gold+' 金' if hero else a.shortcut('recover'),available,12),12,GOLD)
        if w>=175 and hero:
            c.label(w-9,22,self.fit(a.shortcut('recover'),74,11),11,FAINT,anchor='e',family=NUM)
        if not shop:
            if self.show_held_hud():
                self.draw_held_hud(c,w,height)
            return
        c.rule(43,10,w-9)
        start=73
        if self.shop_hits:
            start=self.draw_hits(c,w,height)
        else:
            c.label(11,59,'关注 · 缺件' if self.only_watch else '下刷估算',12,MUTED)
            if w>140:
                c.label(w-10,59,f'已见 {len(a.current)}/{a.slots.get()}',12,MINT,anchor='e')
        ranked=a.ranked()
        by_item={offer.item:offer for offer,_ in ranked}
        watch=a.watched_here()
        rows=[by_item[key] for key in watch if key in by_item]
        if self.only_watch:
            if not rows:
                c.label(11,81,'暂无关注装备',12,MUTED)
            for i,row in enumerate(rows[:max(1,(height-start)//55)]):
                self.draw_hud_parts(c,row,start+i*55,w)
            return
        rows.extend(offer for offer,_ in ranked if offer.item not in watch and offer.probability)
        if not ranked or ranked[0][0].probability is None:
            missing=a.missing()
            c.label(11,start+8,'待补充'+missing,12,GOLD,anchor='nw',width=w-21)
            return
        slot_h=34
        for i,row in enumerate(rows[:max(1,(height-start)//slot_h)]):
            top=start+i*slot_h
            key=row.item
            watched=key in a.watched_here()
            colour=GOLD if watched or key in a.pinned else MINT
            left=10
            if w>=168:
                self.image(c,key,left,top+3,31,23)
                left=49
            name=a.data['items'][key]['name']
            if key in a.current:
                name='在售 · '+name
            bar_width=w-left-62
            c.label(left,top+11,self.fit(name,bar_width,12),12,GOLD if watched else TEXT)
            c.label(w-9,top+11,a.format_chance(row),13,colour,anchor='e',bold=True,family=NUM)
            c.bar(left,top+24,w-left-10,row.probability,colour)

    def branch_key(self,path):
        return (self.app.current_hero(),'关注' if self.only_watch else self.tab)+path

    def branch_open(self,path):
        return self.branch_states.get(self.branch_key(path),self.only_watch and len(path)==1)

    def toggle_branch(self,path):
        opened=not self.branch_open(path)
        self.branch_states[self.branch_key(path)]=opened
        self.reveal_path=path if opened else None
        self.app.schedule()

    def set_subtree(self,path,opened):
        if path[-1] in path[:-1]:
            return
        recipes=self.app.data['items'][path[-1]].get('recipes',())
        if recipes:
            self.branch_states[self.branch_key(path)]=opened
            if not (self.only_watch and self.split_parts):
                for part in dict.fromkeys(k for r in recipes for k in r['parts']):
                    self.set_subtree(path+(part,),opened)

    def set_all_branches(self,opened):
        for row in self.rows:
            self.set_subtree((row[0],),opened)
        self.offset=0
        self.app.schedule()

    def selected_plan(self,item,*,auto_path=None,index=None):
        a=self.app
        prefix=(a.current_hero(),item)
        choices={k[2:]:v for k,v in self.recipe_choices.items() if k[:2]==prefix}
        if auto_path is not None:
            choices.pop(auto_path,None)
        root=choices.pop((),None)
        return a.model.component_plan(item,a.inventory or (),root if index is None else index,choices=choices)

    def branch_lines(self,item,plan,sources,flat):
        # Keep identical siblings together, but do not merge ingredients across
        # different parents. The passive HUD uses only the visible endpoints.
        lines=[]
        counts=Counter()
        def visit(path,children):
            groups={}
            for key,child in children:
                groups.setdefault(key,[]).append(child)
            leaves=[]
            def flush():
                if leaves:
                    lines.append(tuple(leaves))
                    leaves.clear()
            for key in sorted(groups,key=lambda k:k not in sources):
                plans=groups[key]
                branch=path+(key,)
                subs=[pair for p in plans for pair in p.children]
                opened=bool(subs) and self.branch_open(branch)
                node=PartNode(branch,len(plans),plans[0].recipe_index,
                              sum(p.direct_scroll for p in plans),bool(subs),opened)
                if node.recipe is not None:
                    flush()
                    lines.append((node,))
                    if opened:
                        visit(branch,subs)
                    else:
                        counts[key]+=node.count
                else:
                    counts[key]+=node.count
                    leaves.append(node)
                    if len(leaves)==2:
                        flush()
            flush()
        if flat:
            counts=Counter(plan.basics)
            nodes=[PartNode((item,k),counts[k]) for k in sorted(counts,key=lambda k:k not in sources)]
            lines=[tuple(nodes[i:i+2]) for i in range(0,len(nodes),2)]
        else:
            visit((item,),plan.children)
        return tuple(lines),counts

    def watch_parts(self,item):
        a=self.app
        plan=self.selected_plan(item)
        if plan is None:
            return WatchParts(None,Counter(),{},'配方待确认')
        if item in (a.inventory or ()):
            return WatchParts(plan,Counter(),{},'已持有成品')
        if plan.recipe_index is None:
            return WatchParts(plan,Counter(),{},'整件购买')
        flat=self.only_watch and self.split_parts
        sources=a.model.shared_parts(item,a.parts_shelf())
        for part,goals in self.shop_hits.items():
            if item in goals:
                sources.setdefault(part,part)
        lines,counts=self.branch_lines(item,plan,sources,flat) if self.branch_open((item,)) else ((),Counter())
        if a.inventory is None:
            return WatchParts(plan,Counter(),{},'背包待同步',lines,True)
        scroll=plan.scroll_gold if flat else plan.direct_scroll
        needed=len(plan.basics if flat else plan.children)
        caption=f'缺 {needed} 件' if needed else '配件已齐'
        if scroll:
            caption+=f' · 卷轴 {scroll:,} 金'
        return WatchParts(plan,counts,sources,caption,lines)

    def draw_hud_parts(self,c,row,top,w):
        a=self.app
        item=row.item
        parts=self.watch_parts(item)
        left=10
        if w>=168:
            self.image(c,item,left,top+1,30,22)
            left+=36
        name=('在售 · ' if item in a.current else '')+a.data['items'][item]['name']
        c.label(left,top+11,self.fit(name,w-left-56,12),12,TEXT)
        c.label(w-9,top+11,a.format_chance(row),12,GOLD,anchor='e',family=NUM,bold=True)
        if not parts.counts:
            c.label(10,top+36,self.fit(parts.caption,w-18,11),11,MUTED)
            return
        c.label(10,top+36,'缺',11,MUTED)
        x=29
        keys=sorted(parts.counts,key=lambda k:k not in parts.sources)
        for i,part in enumerate(keys):
            count=parts.counts[part]
            step=42 if count>1 else 29
            if x+step+(19 if i+1<len(keys) else 0)>w-5:
                c.label(x,top+36,f'+{len(keys)-i}',11,MUTED)
                break
            self.part_icon(c,part,x,top+27)
            if count>1:
                c.label(x+25,top+36,f'×{count}',11,TEXT)
            if part in parts.sources:
                c.rule(top+46,x,x+24,MINT)
            x+=step
        sources=dict.fromkeys(parts.sources[k] for k in keys if k in parts.sources and parts.sources[k]!=k)
        if sources and w-x>=54:
            hint='查'+'、'.join(a.data['items'][k]['name'] for k in sources)
            if self.fit(hint,w-x-9,11)!=hint:
                hint=f'可查{len(sources)}处'
            c.label(w-9,top+36,hint,11,MINT,anchor='e')

    def part_icon(self,c,part,x,y):
        if part.startswith('item_recipe_'):
            c.glyph(x+12,y+9,'\ue8a5',GOLD,14)
        else:
            self.image(c,part,x,y,24,18)

    def render(self):
        if self.app.obs:
            self.app.obs.dirty=True
        self.sync_highlights()
        if self.mode=='hidden':
            return
        if self.mode=='hud':
            if self.hud_suppressed():
                self.root.withdraw()
            elif self.root.state()=='withdrawn':
                self.show('hud')
            else:
                self.draw_hud()
            return
        self.draw_header()
        self.draw_footer()
        self.body.clear()
        for name,form in self.forms.items():
            if name!=self.page:
                form.place_forget()
        if self.page=='display':
            self.listing.place_forget()
            self.search.place_forget()
            self.placeholder.place_forget()
            self.draw_display()
            return
        if self.page in self.forms:
            self.listing.place_forget()
            self.search.place_forget()
            self.placeholder.place_forget()
            self.draw_form()
            return
        if self.detail:
            self.listing.place_forget()
            self.search.place_forget()
            self.placeholder.place_forget()
            self.draw_detail()
            return
        if self.page=='heroes':
            self.draw_heroes()
        else:
            self.draw_pool()

    def draw_search(self,y,allow_watch=False,allow_owned=False):
        c=self.body
        self.search_y=y
        end=307 if allow_watch or allow_owned else WIDTH-18
        c.create_rectangle(15,y,end,y+32,outline=EDGE,fill=PANEL)
        c.glyph(31,y+16,'\ue721',FAINT,13)
        self.place(self.search,x=45,y=y+5,width=end-79,height=22)
        self.search_hint()
        if self.query.get():
            c.zone(end-29,y+2,end-2,y+30,lambda:self.query.set(''),PANEL)
            c.glyph(end-15,y+16,'\ue8bb',MUTED,11)
        if allow_watch:
            c.zone(316,y,407,y+33,self.toggle_watch_filter,RAISED)
            c.glyph(333,y+17,'\ue735' if self.only_watch else '\ue734',GOLD)
            c.label(347,y+16,'只看关注',12,GOLD if self.only_watch else TEXT)
        elif allow_owned:
            c.zone(316,y,407,y+33,self.toggle_owned_filter,'#20443f' if self.only_owned else RAISED)
            c.glyph(332,y+16,'\ue73e' if self.only_owned else '\ue71c',MINT,13)
            c.label(346,y+16,'只看持有',12,MINT if self.only_owned else TEXT)

    def toggle_owned_filter(self):
        self.only_owned=not self.only_owned
        self.offset=0
        self.app.schedule()

    def open_souvenirs(self,tab,owned=False,item=None):
        self.go('pool',tab)
        self.only_owned=owned
        if item:
            self.query.set(self.app.data['items'][item]['name'])

    def souvenir_header(self):
        c=self.body
        a=self.app
        state=a.souvenirs
        if state.held or state.manual is not None:
            label=f'持有 {len(state.held)} 件  ·  专属 {state.total()} 条'
            source={'GSI':'GSI 直读','图标':'图标识别','手动':'手动校正'}.get(state.source,state.source)
        else:
            label='等待识别纪念品' if a.auto_scan.get() else '自动读屏已暂停'
            source='GSI 未报明细' if state.gsi==() else '可手动标记'
        c.label(16,220,label,12,MINT if state.held else MUTED,bold=bool(state.held))
        c.label(174,220,source,12,MUTED)
        if state.manual is not None:
            caption,action='恢复自动',a.change_souvenir
        elif self.tab=='纪念品' and state.held:
            caption,action='查看专属  ›',lambda:self.open_souvenirs('镶嵌强化',True)
        elif self.tab=='镶嵌强化':
            caption,action='校正持有  ›',lambda:self.open_souvenirs('纪念品')
        else:
            caption,action='全部 '+str(len(self.rows))+' 件',None
        if action:
            c.zone(308,206,407,234,action,PANEL)
        c.label(357,220,caption,12,ACCENT if action else MUTED,anchor='center')

    def toggle_watch_filter(self):
        self.only_watch=not self.only_watch
        self.offset=0
        self.app.schedule()

    def set_split(self,split):
        self.split_parts=split
        self.offset=0
        self.app.schedule()

    def cycle_watch_recipe(self,item,branch=()):
        key=(self.app.current_hero(),item)+branch
        count=len(self.app.data['items'][key[-1]]['recipes'])
        root=self.selected_plan(item,auto_path=branch)
        plan=root.descendant(branch) if root else None
        if not plan or plan.recipe_index is None:
            return
        index=(self.recipe_choices.get(key,plan.recipe_index)+1)%count
        if index==plan.recipe_index:
            self.recipe_choices.pop(key,None)
        else:
            self.recipe_choices[key]=index
        self.reveal_path=(item,)+branch
        self.app.schedule()

    def draw_heroes(self):
        c=self.body
        a=self.app
        c.label(16,27,'选择英雄',20,bold=True)
        if a.current_hero():
            self.back_button('返回图鉴',lambda:self.go('pool'))
        else:
            c.zone(302,10,407,43,lambda:self.go('settings'),RAISED)
            c.label(355,26,'连接设置  ›',13,ACCENT,anchor='center')
        note='对局开始后自动同步，也可以先选择英雄查看物品池。'
        if a.receiver_error:
            note='GSI 接入异常，点右上角的设置查看详情。'
        c.label(16,57,note,13,MUTED)
        self.draw_search(79)
        lookup=self.query.get().strip().casefold()
        self.rows=[key for key,hero in a.data['heroes'].items()
                   if lookup in (key+' '+hero['name']).casefold()]
        self.place_list(125,71,5)

    def select_hero(self,key):
        a=self.app
        if a.live and key!=a.session_hero:
            return
        if a.round_source=='演示' and key!=a.session_hero:
            a.round_source=''
            a.source='手动选择'
            a.stage.set('未确认')
            a.gold.set('')
        a.hero.set(a.data['heroes'][key]['name'])
        self.go('pool',TABS[0])

    def back_button(self,text,callback):
        c=self.body
        c.zone(310,10,407,43,callback,RAISED)
        c.label(358,26,'‹  '+text,13,ACCENT,anchor='center')

    def draw_pool(self):
        c=self.body
        a=self.app
        key=a.current_hero()
        if a.live:
            c.zone(0,0,WIDTH,73,lambda:self.go('adjust'),PANEL)
        else:
            c.zone(0,0,190,73,lambda:self.go('heroes'),PANEL)
            c.zone(190,0,WIDTH,73,lambda:self.go('adjust'),PANEL)
        self.image(c,'hero_'+key,15,14,75,44)
        c.label(102,24,a.hero.get()+('  ›' if not a.live else ''),16,bold=True)
        stage=a.active_stage or a.stage.get()
        stage_text='战斗 '+stage if a.active_stage else '关卡 '+stage
        c.label(102,48,stage_text,12,MUTED)
        for x,name,val,colour in ((210,'金币',a.gold.get(),GOLD),(281,'运气',a.luck.get(),MINT),
                                   (344,'背包',str(len(a.inventory)) if a.inventory is not None else '',TEXT)):
            c.label(x,23,name,12,MUTED)
            c.label(x,47,val or '—',16,colour,bold=True,family=NUM)
        c.glyph(396,36,'\ue70f',MUTED,15)
        c.zone(0,74,WIDTH,119,lambda:self.go('pool',LOG))
        if a.current:
            c.label(16,96,'当前商品' if a.shop_visible else '上次识别',12,MUTED)
            for i,item in enumerate(a.current[:4]):
                x=86+i*45
                self.image(c,item,x,82,38,28)
                if item in self.shop_hits or item in self.hit_offers:
                    c.create_rectangle(x-2,80,x+40,112,outline=self.hit_colour(item),width=2)
                if item in a.pinned:
                    c.rule(115,x,x+38,GOLD)
                elif item in a.skipped:
                    c.rule(115,x,x+38,CORAL)
            if self.shop_hits:
                c.label(269,96,f'命中 {len(self.shop_hits)}',11,MINT)
        else:
            hint='打开商店后识别商品' if a.auto_scan.get() else '自动读屏已暂停'
            if (a.profile and len(a.profile)!=a.slots.get()) or (not a.profile and a.slots.get()!=3):
                hint='请在设置 → 识别诊断里校准图标'
            c.label(16,96,hint,12,MUTED)
        c.label(406,96,'商店记录  ›',13,ACCENT,anchor='e')
        c.rule(119)
        if self.tab==LOG:
            c.zone(11,124,122,153,lambda:self.go('pool',TABS[0]))
            c.label(17,138,'‹  返回装备',13,ACCENT)
            c.label(161,138,f'已见 {len(set(a.current)|a.history)}  ·  跳过 {len(a.skipped)}',12,MUTED)
            c.zone(309,124,407,153,a.offer_dialog,RAISED)
            c.label(358,138,'录入商品',12,TEXT,anchor='center')
        else:
            for i,tab in enumerate(TABS):
                x=11+i*80
                active=tab==self.tab
                c.zone(x,121,x+80,159,lambda t=tab:self.go('pool',t))
                c.label(x+40,139,tab,14,ACCENT if active else MUTED,bold=active,anchor='center')
                if active:
                    c.create_rectangle(x+11,156,x+69,159,outline='',fill=ACCENT)
        self.draw_search(169,self.tab in TABS[:2],self.tab in SOUVENIR_TABS)
        show_parts=self.only_watch and self.tab in TABS[:2]
        self.rows=a.rows_for(self.tab,self.query.get(),self.only_watch,self.only_owned)
        self.watch_rows={}
        label='商品'
        if self.tab in RANKED:
            label='关注' if show_parts else '名称'
            expandable=[r[0] for r in self.rows if a.data['items'][r[0]].get('recipes')]
            for row in self.rows:
                if show_parts or self.branch_open((row[0],)):
                    self.watch_rows[row[0]]=self.watch_parts(row[0])
            if show_parts:
                for i,caption in enumerate(('分支','散件')):
                    x=62+40*i
                    active=self.split_parts==bool(i)
                    c.zone(x,207,x+39,233,lambda s=bool(i):self.set_split(s),RAISED if active else PANEL)
                    c.label(x+20,220,caption,12,ACCENT if active else MUTED,anchor='center',bold=active)
            if expandable:
                open_more=any(not self.branch_open((k,)) for k in expandable) or any(
                    n.expandable and not n.expanded for p in self.watch_rows.values() for line in p.lines for n in line)
                x=146 if show_parts else 76
                c.zone(x,207,x+58,233,lambda:self.set_all_branches(open_more),PANEL)
                c.label(x+29,220,'全部展开' if open_more else '全部收起',11,ACCENT,anchor='center')
            c.label(270,220,'待购金币',12,MUTED,anchor='e')
            chance='特惠分支估算' if self.tab=='限时特惠' else '下刷估算'
            c.label(375,220,chance,12,MUTED,anchor='e')
        elif self.tab==LOG:
            c.label(405,220,'手动标记',12,MUTED,anchor='e')
        if self.tab in SOUVENIR_TABS:
            self.souvenir_header()
        else:
            c.label(16,220,label,12,MUTED)
            c.label(24+len(label)*12,220,str(len(self.rows)),12,FAINT,family=NUM)
        c.rule(236,15,407)
        self.place_list(238,52 if self.tab in RANKED or self.tab==LOG else 58,1)

    def place_list(self,y,row_h,columns):
        self.row_h=row_h
        self.columns=columns
        height=self.height-78-y
        self.list_height=height
        self.visible=max(1,height//row_h)
        self.max_offset=max(0,(len(self.rows)+columns-1)//columns-self.visible)
        self.cards=self.page=='pool' and (self.tab in RANKED or self.tab=='镶嵌强化')
        if self.cards:
            # Scroll by pixels, since a single fully expanded recipe can exceed the viewport.
            self.card_heights=[]
            top=0
            for row in self.rows:
                parts=self.watch_rows.get(row[0])
                lines=parts.lines if parts else ()
                size=54+28*len(lines) if parts else row_h
                if row[2]=='持有专属':
                    size=39+21*len(self.app.souvenirs.stats[row[0]])
                self.card_heights.append(size)
                if self.reveal_path and self.reveal_path[0]==row[0]:
                    start,end=top,top+size
                    if len(self.reveal_path)>1:
                        match=[i for i,line in enumerate(lines)
                               if line[0].path[:len(self.reveal_path)]==self.reveal_path]
                        if match:
                            start=top+49+28*match[0]
                            end=top+49+28*(match[-1]+1)
                    self.offset=max(0,min(start,max(self.offset,end-height)))
                top+=size
            self.reveal_path=None
            self.max_offset=max(0,top-height)
        self.offset=min(self.offset,self.max_offset)
        self.place(self.listing,x=0,y=y,width=WIDTH-2,height=height)
        self.draw_list()

    def wheel(self,event):
        if self.listing.winfo_ismapped():
            self.scroll(-1 if event.delta>0 else 1)

    def scroll(self,amount):
        self.offset=max(0,min(self.max_offset,self.offset+amount*(56 if self.cards else 1)))
        self.draw_list()

    def scroll_drag(self,event):
        if event.x>self.px(406):
            fraction=event.y/max(1,self.px(self.list_height))
            self.offset=max(0,min(self.max_offset,round(fraction*self.max_offset)))
            self.draw_list()

    def draw_list(self):
        c=self.listing
        c.clear()
        if not self.rows:
            text='没有匹配的结果' if self.query.get() else '点装备右侧的星标，优先在实战小窗查看'
            if self.tab==LOG and not self.query.get():
                text='暂无记录，可以打开商店或手动录入商品'
            if self.tab in SOUVENIR_TABS and self.only_owned and not self.app.souvenirs.held:
                text='尚未识别到纪念品，请露出游戏右下角的纪念品栏'
                c.zone(130,76,292,109,lambda:self.open_souvenirs('纪念品'),RAISED)
                c.label(211,92,'手动标记持有',13,ACCENT,anchor='center')
            c.label(211,48,text,13,MUTED,anchor='center')
            return
        cards=self.cards
        start=0 if cards else self.offset*self.columns
        stop=len(self.rows) if cards else start+self.visible*self.columns
        top=-self.offset if cards else 0
        for i,row in enumerate(self.rows[start:stop]):
            y=top if cards else (i//self.columns)*self.row_h
            if y>=self.list_height:
                break
            if self.page=='heroes':
                x=16+(i%5)*79
                c.zone(x-3,y,x+75,y+67,lambda k=row:self.select_hero(k))
                self.image(c,'hero_'+row,x,y+3,72,40)
                name=self.app.data['heroes'][row]['name']
                c.label(x+36,y+55,name,12,TEXT,anchor='center')
            else:
                size=self.card_heights[start+i] if cards else self.row_h
                if y+size>0:
                    self.draw_row(row,y,size)
                top+=size
        if self.max_offset:
            extent=self.list_height
            total=sum(self.card_heights) if cards else (self.max_offset+self.visible)*self.row_h
            handle=max(18,round(extent*extent/total))
            y=round((extent-handle)*self.offset/self.max_offset)
            c.zone(411,0,421,extent,lambda:None)
            c.create_rectangle(414,y,417,y+handle,fill='#515b78',outline='')

    def draw_souvenir_affix(self,c,item,y,height):
        a=self.app
        book=a.souvenirs
        owner=book.owner[item]
        stats=book.stats[item]
        tiers=[i for i in range(4) if any(stat['values'][i] for stat in stats)]
        c.create_rectangle(8,y+5,11,y+height-6,fill=MINT,outline='')
        self.image(c,owner,19,y+10,35,35)
        seq=next(i for i,row in enumerate(book.by_item[owner],1) if row['id']==item)
        title=a.data['items'][owner]['name']
        if len(book.by_item[owner])>1:
            title+='  '+str(seq)+'/'+str(len(book.by_item[owner]))
        left=404-53*len(tiers)
        c.label(64,y+17,self.fit(title,left-65,14,True),14,MINT,bold=True)
        for index,tier in enumerate(tiers):
            name,colour=TIERS[tier]
            x=400-53*(len(tiers)-1-index)
            c.label(x,y+17,name,12,colour,anchor='e')
            for j,stat in enumerate(stats):
                value=stat['values'][tier]
                text=f'{value:g}'+stat.get('unit','') if value else '—'
                c.label(x,y+39+21*j,text,13,colour,anchor='e',bold=True,family=NUM)
        for j,stat in enumerate(stats):
            c.label(64,y+39+21*j,self.fit(stat['label'],left-64,12),12,TEXT)

    def draw_row(self,row,y,height):
        a=self.app
        c=self.listing
        item,name,kind,description,offer=row
        c.zone(8,y,411,y+(min(height-1,49) if offer else height-1),lambda:self.open_detail(row))
        c.rule(y+height-1,15,406,'#222737')
        if self.tab=='纪念品':
            held=item in a.souvenirs.held
            if held:
                c.create_rectangle(8,y+5,11,y+height-6,fill=MINT,outline='')
            self.image(c,item,18,y+9,39,39)
            c.label(66,y+17,self.fit(name,165,14,True),14,MINT if held else TEXT,bold=True)
            pool=kind.split(' · ')[-1]
            c.label(308,y+17,pool+' · '+str(len(a.souvenirs.by_item[item]))+'条',11,MUTED,anchor='e')
            c.label(66,y+39,self.fit(description,243,12),12,MUTED)
            c.zone(317,y+11,405,y+46,lambda:a.change_souvenir(item),'#20443f' if held else RAISED)
            c.label(361,y+28,'✓ 已持有' if held else '＋ 持有',12,MINT if held else TEXT,anchor='center')
            return
        if self.tab=='镶嵌强化' and kind=='持有专属':
            self.draw_souvenir_affix(c,item,y,height)
            return
        left=16
        if offer and a.data['items'][item].get('recipes'):
            opened=self.branch_open((item,))
            c.zone(8,y+1,74,y+48,lambda:self.toggle_branch((item,)))
            c.glyph(19,y+25,'\ue70d' if opened else '\ue76c',ACCENT,12)
            self.image(c,item,31,y+11,39,29)
            left=79
        elif self.tab!='镶嵌强化':
            self.image(c,item,left,y+10,43,32)
            left=70
        if offer:
            tracked=item in a.watched_here() and self.tab!='限时特惠'
            colour=GOLD if tracked or item in a.pinned else MINT
            current=self.tab!='限时特惠' and item in a.current
            if current:
                c.create_rectangle(8,y+9,11,y+42,fill=GOLD,outline='')
            title_colour=GOLD if current else (FAINT if offer.probability==0 else TEXT)
            if item in self.shop_hits:
                title_colour=self.hit_colour(item)
            c.label(left,y+16,self.fit(name,213-left,14,True),14,title_colour,bold=True)
            tag=description
            if a.missing() and self.tab!='限时特惠':
                tag='待补充'+a.missing()
            elif current and item not in a.pinned:
                tag=('在售' if a.shop_visible else '已见')+' · '+kind
            elif description=='进入估算候选':
                tag=kind
            parts=self.watch_rows.get(item)
            if parts:
                self.draw_missing(item,parts,y,left)
                remaining=f'{sum(parts.plan.costs):,}' if parts.plan and not parts.preview else '—'
                if self.tab=='限时特惠':
                    remaining=f'{offer.remaining:,}'
            else:
                c.label(left,y+36,self.fit(tag,150,11),11,MUTED)
                remaining=f'{offer.remaining:,}'
            c.label(270,y+17 if parts else y+25,remaining,14,GOLD,anchor='e',family=NUM)
            c.label(375,y+18,a.format_chance(offer),15,colour if offer.probability else MUTED,
                    bold=True,anchor='e',family=NUM)
            c.bar(298,y+34,77,offer.probability,colour)
            if self.tab!='限时特惠':
                c.zone(380,y+5,411,y+45,lambda:a.toggle_watch(item))
                c.glyph(396,y+25,'\ue735' if tracked else '\ue734',GOLD if tracked else FAINT,15)
        elif self.tab==LOG:
            if item in self.shop_hits:
                goals=self.shop_hits[item]
                kind+=(' · 关注成品' if item in goals else ' · 用于 '+a.data['items'][goals[0]]['name'])
            c.label(left,y+16,self.fit(name,180,14,True),14,
                    self.hit_colour(item) if item in self.shop_hits else TEXT,bold=True)
            c.label(left,y+36,self.fit(kind,184,11),11,GOLD if item in a.current else MUTED)
            for x,active,caption,callback in (
                (266,item in a.skipped,'跳过',a.toggle_skip),(339,item in a.pinned,'固定',a.toggle_pin)):
                if caption=='固定' and item not in a.current and not active:
                    continue
                c.zone(x,y+10,x+64,y+41,lambda fn=callback:fn(item),RAISED)
                c.label(x+32,y+25,'取消'+caption if active else caption,12,
                        GOLD if active else MUTED,anchor='center')
        else:
            c.label(left,y+17,self.fit(name,317-left,14,True),14,bold=True)
            c.label(404,y+17,kind,12,ACCENT,anchor='e')
            c.label(left,y+39,self.fit(description or '点开查看详情',396-left,12),12,MUTED)

    def draw_missing(self,item,parts,y,left):
        c=self.listing
        a=self.app
        items=a.data['items']
        recipes=items[item].get('recipes',())
        if len(recipes)>1 and parts.plan and parts.plan.recipe_index is not None:
            manual=(a.current_hero(),item) in self.recipe_choices
            label='配方' if manual else '自动'
            c.zone(77,y+26,153,y+48,lambda:self.cycle_watch_recipe(item),PANEL)
            c.label(115,y+37,f'{label} {parts.plan.recipe_index+1}/{len(recipes)}  ›',11,ACCENT,anchor='center')
            left=158
        ready=parts.plan and not parts.plan.costs
        c.label(left,y+37,self.fit(parts.caption,290-left,11),11,MINT if ready else MUTED)
        if parts.preview and parts.lines:
            c.label(left+66,y+37,'配方预览',11,ACCENT)
        for i,line in enumerate(parts.lines):
            top=y+49+i*28
            if top+25<=0 or top>=self.list_height:
                continue
            level=len(line[0].path)-2
            start=16+level*17
            for depth in range(level):
                guide=26+17*depth
                c.create_line(guide,top-4,guide,top+24,fill='#42465f')
            if level:
                c.rule(top+12,start-7,start,'#42465f')
            width=(405-start-5*(len(line)-1))//len(line)
            for col,node in enumerate(line):
                x=start+col*(width+5)
                self.draw_part_node(node,parts.sources,x,top,x+width)

    def draw_part_node(self,node,sources,x,top,right):
        c=self.listing
        items=self.app.data['items']
        path=node.path
        part=path[-1]
        source=sources.get(part)
        fill='#173632' if source else (RAISED if node.expanded else PANEL)
        if node.expandable:
            c.zone(x,top,right,top+24,lambda:self.toggle_branch(path),fill)
            c.glyph(x+11,top+12,'\ue70d' if node.expanded else '\ue76c',ACCENT,11)
            x+=19
        else:
            c.create_rectangle(x,top,right,top+24,outline='',fill=fill)
        self.part_icon(c,part,x+3,top+3)
        suffix=f' ×{node.count}' if node.count>1 else ''
        edge=right-6
        variants=len(items[part].get('recipes',()))
        if node.recipe is not None and variants>1:
            label='配方' if (self.app.current_hero(),)+path in self.recipe_choices else '自动'
            c.zone(right-79,top,right,top+24,lambda:self.cycle_watch_recipe(path[0],path[1:]),'#292944')
            c.label(right-40,top+12,f'{label} {node.recipe+1}/{variants}  ›',11,ACCENT,anchor='center')
            edge=right-87
        if node.scroll:
            text=('卷轴 ' if node.expandable else '仅差卷轴 ')+f'{node.scroll:,} 金'
            label=c.label(edge,top+12,text,11,GOLD,anchor='e')
            edge=c.bbox(label)[0]/c.zoom-10
        hint='在售' if source==part else ('查'+items[source]['name'] if source else '')
        if hint:
            hint=self.fit(hint,max(35,edge-x-115),11)
            label=c.label(edge,top+12,hint,11,MINT,anchor='e')
            edge=c.bbox(label)[0]/c.zoom-6
        name=self.fit(items[part]['name'],edge-x-34-(22 if suffix else 0),12)
        c.label(x+33,top+12,name+suffix,12,MINT if source else TEXT)

    def open_detail(self,row):
        self.detail=row
        plan=self.selected_plan(row[0]) if row[4] else None
        self.recipe_index=(plan.recipe_index or 0) if plan else 0
        self.app.schedule()

    def next_recipe(self):
        self.recipe_index+=1
        item=self.detail[0]
        count=len(self.app.data['items'][item]['recipes'])
        self.recipe_choices[(self.app.current_hero(),item)]=self.recipe_index%count
        self.app.schedule()

    def show_detail_tree(self):
        path=(self.detail[0],)
        self.detail=None
        self.split_parts=False
        self.set_subtree(path,True)
        self.reveal_path=path
        self.app.schedule()

    def draw_recipe(self,recipes):
        c=self.body
        a=self.app
        index=self.recipe_index%len(recipes)
        recipe=recipes[index]
        c.rule(261,16,407)
        c.label(16,282,'合成配件',13,MUTED)
        plan=self.selected_plan(self.detail[0],index=index)
        if plan and plan.children:
            c.zone(102,269,216,297,self.show_detail_tree,RAISED)
            c.label(159,283,'展开配方树  ›',12,ACCENT,anchor='center')
        if len(recipes)>1:
            c.zone(280,269,407,297,self.next_recipe,RAISED)
            c.label(344,283,f'配方 {index+1} / {len(recipes)}   ›',13,ACCENT,anchor='center')
        parts=recipe['parts']
        owned=Counter(a.inventory or ())
        step=392//(len(parts)+int(bool(recipe['scroll'])))
        for i,key in enumerate(parts):
            center=16+step*i+step//2
            have=owned[key]>0
            if have:
                owned[key]-=1
            self.image(c,key,center-24,309,48,35)
            name=a.data['items'][key]['name']
            c.label(center,361,self.fit(name,step-4,12),12,MINT if have else TEXT,anchor='center')
            if have:
                c.dot(center+20,313,'#0f4139',8)
                c.glyph(center+20,313,'\ue73e',MINT,11)
        if recipe['scroll']:
            center=16+len(parts)*step+step//2
            c.glyph(center,327,'\ue8a5',GOLD,24)
            c.label(center,361,f"卷轴 {recipe['scroll']}",12,GOLD,anchor='center')

    def draw_detail(self):
        a=self.app
        c=self.body
        item,name,kind,description,offer=self.detail
        self.back_button('返回列表',self.escape)
        caption=self.tab if kind in self.tab else self.tab+'  /  '+kind
        c.label(16,26,self.fit(caption,280),13,ACCENT)
        if self.tab=='镶嵌强化' and item in a.souvenirs.owner:
            owner=a.souvenirs.owner[item]
            h=39+21*len(a.souvenirs.stats[item])
            self.draw_souvenir_affix(c,item,55,h)
            c.rule(65+h,16,406)
            c.label(16,91+h,'纪念品效果',13,MUTED)
            c.label(16,114+h,a.data['relicDetails'][owner],13,anchor='nw',width=380)
            return
        if self.tab!='镶嵌强化':
            self.image(c,item,16,60,80,58)
        c.label(16 if self.tab=='镶嵌强化' else 110,87,name,18,TEXT,bold=True,width=285)
        c.rule(136,16,406)
        if offer:
            title='普通装备分支内估算' if self.tab=='限时特惠' else '下次刷新至少出现一次'
            c.label(16,163,title,13,MUTED)
            c.label(405,163,a.format_chance(offer),19,MINT,bold=True,anchor='e',family=NUM)
            c.label(16,196,'待购金币',13,MUTED)
            recipes=a.data['items'][item].get('recipes',[])
            remaining=f'{offer.remaining:,}'
            if recipes and self.tab!='限时特惠':
                plan=self.selected_plan(item,index=self.recipe_index%len(recipes))
                remaining=f'{sum(plan.costs):,}' if plan and a.inventory is not None else '—'
            c.label(405,196,remaining,17,GOLD,anchor='e',family=NUM)
            c.label(16,224,description,13,TEXT,anchor='nw',width=380)
            if recipes:
                self.draw_recipe(recipes)
            if self.tab!='限时特惠':
                top=min(411,self.height-112)
                c.zone(16,top,404,top+32,lambda:a.toggle_watch(item),RAISED)
                text='取消关注' if item in a.watched_here() else '加入实战关注'
                c.label(210,top+16,text,14,GOLD,anchor='center')
        else:
            if self.tab=='纪念品':
                held=item in a.souvenirs.held
                c.zone(16,147,180,182,lambda:a.change_souvenir(item),RAISED)
                c.label(98,164,'取消持有' if held else '标记为持有',13,MINT if held else TEXT,anchor='center')
                c.zone(190,147,405,182,lambda:self.open_souvenirs('镶嵌强化',False,item),RAISED)
                c.label(298,164,f'查看 {len(a.souvenirs.by_item[item])} 条专属强化  ›',13,ACCENT,anchor='center')
                c.label(16,201,description,14,anchor='nw',width=380)
            else:
                c.label(16,157,description or kind,14,anchor='nw',width=380)

    def draw_display(self):
        c=self.body
        screen=self.panel_screen
        c.label(16,26,'显示与位置',18,bold=True)
        self.back_button('返回',lambda:self.go('settings'))
        def button(x,y,w,title,fn,selected=False):
            c.zone(x,y,x+w,y+33,fn,'#393353' if selected else RAISED)
            c.label(x+w/2,y+16,title,13,ACCENT if selected else TEXT,
                    anchor='center',bold=selected)
        def scale_row(y,title,target,value,zoom):
            c.label(16,y,title,15,TEXT,bold=True)
            text=f'{round(zoom*100)}%'
            if value and abs(value-round(zoom*100))>1:
                text=f'可用空间限制 · 实际 {text}'
            elif not value:
                text='自动 · '+text
            c.label(406,y,text,13,MINT,anchor='e',bold=True)
            for i,percent in enumerate(SCALES):
                x=16+44*i
                button(x,y+19,39,'自动' if not percent else str(percent),
                       lambda n=percent:self.set_scale(target,n),percent==value)

        scale_row(71,'面板缩放','panel',self.panel_scale,self.zoom)
        scale_row(157,'实战小窗缩放','hud',self.hud_scale,self.hud_layout(False)[-1])
        c.label(16,231,'单位为 %，自动模式按分辨率和 Windows 缩放调整。',12,MUTED)
        c.rule(253,16,406)
        c.label(16,281,'面板位置',15,bold=True)
        w,h=screen.resolution
        name='主屏' if screen.primary else f'副屏 {self.screens.index(screen)}'
        c.label(406,281,f'{name}  ·  {w} × {h}',13,MINT,anchor='e',bold=True)
        c.label(16,307,'按住左上角标题拖动，松开后自动记住位置。',13,MUTED)
        if len(self.screens)>1:
            button(16,329,190,'移到下一屏',self.next_screen)
            button(215,329,191,'回到主屏',lambda:self.next_screen(True))
        else:
            button(16,329,390,'在主屏居中',lambda:self.next_screen(True))
        c.zone(16,372,406,404,self.set_separate,PANEL)
        c.glyph(34,388,'\ue73a' if self.keep_separate else '\ue739',MINT if self.keep_separate else MUTED,16)
        c.label(52,388,'面板和游戏分屏时，保留大面板',13)
        c.rule(421,16,406)
        c.label(16,448,'实战小窗位置',15,bold=True)
        target=anchor_screen(self.screens,self.hud_anchor)
        if target:
            note='自定义 · '+('主屏' if target.primary else f'副屏 {self.screens.index(target)}')
        else:
            note='跟随游戏 · '+self.side.get()
        c.label(406,448,note,13,MINT,anchor='e',bold=True)
        button(16,471,120,'靠左',lambda:self.dock_hud('左侧'),not target and self.side.get()=='左侧')
        button(145,471,120,'靠右',lambda:self.dock_hud('右侧'),not target and self.side.get()=='右侧')
        button(274,471,132,'拖动定位',self.place_hud,bool(target))
        c.label(16,525,'拖动定位时可跨屏，松开后恢复鼠标穿透。',12,MUTED)
        c.zone(16,541,168,573,self.reset_display)
        c.label(16,557,'恢复默认缩放和位置',13,ACCENT)

    def build_forms(self):
        a=self.app
        p=self.px
        for page in ('adjust','settings'):
            self.forms[page]=tk.Frame(self.body,bg=BG)
        edit=self.forms['adjust']
        options=self.forms['settings']

        def label(parent,text,y,x=0,colour=MUTED):
            self.place(tk.Label(parent,text=text,bg=BG,fg=colour,font=(FONT,-p(13)),anchor='w'),x=x,y=y,height=24)

        def button(parent,text,cmd,x,y,w):
            self.place(ttk.Button(parent,text=text,command=cmd),x=x,y=y,width=w,height=31)

        def check(parent,text,var,y,x=0):
            self.place(ttk.Checkbutton(parent,text=text,variable=var),x=x,y=y,height=26)

        for x,w,caption,var,choices in (
            (0,106,'金币',a.gold,None),(119,89,'运气',a.luck,None),
            (219,170,'刚结束的关卡',a.stage,['未确认',*a.data['stages']])):
            label(edit,caption,0,x)
            if choices:
                entry=ttk.Combobox(edit,textvariable=var,values=choices,state='readonly')
                entry.bind('<<ComboboxSelected>>',a.change_stage)
            else:
                entry=ttk.Entry(edit,textvariable=var)
            self.place(entry,x=x,y=28,width=w,height=32)
        label(edit,'常规栏位',75)
        self.place(ttk.Combobox(edit,textvariable=a.slots,values=[3,4],state='readonly'),x=73,y=72,width=66,height=30)
        button(edit,'下一后台',a.next_stage,258,72,131)
        check(edit,'按手动刷新估算',a.manual,116)
        check(edit,'已有「更多折扣」升级',a.extra_discount,116,172)
        self.place(ttk.Label(edit,textvariable=a.luck_status,wraplength=p(382),style='Muted.TLabel'),x=2,y=154)
        label(edit,'背包',208,colour=TEXT)
        self.place(ttk.Label(edit,textvariable=a.inventory_label,style='Muted.TLabel'),x=52,y=213)
        button(edit,'装备 / 修正',a.inventory_dialog,258,205,131)
        check(edit,'手动覆盖背包',a.manual_inventory,248)
        self.place(ttk.Label(edit,textvariable=self.summary,wraplength=p(386),style='Muted.TLabel'),x=2,y=285)

        check(options,'进游戏自动进入实战小窗',self.auto_hud,0)
        dock=ttk.Combobox(options,textvariable=self.dock_choice,values=['右侧','左侧'],state='readonly')
        dock.bind('<<ComboboxSelected>>',lambda _:self.dock_hud(self.dock_choice.get()))
        self.place(dock,x=289,y=0,width=100,height=30)
        label(options,'小窗不透明度',43)
        self.place(tk.Scale(options,variable=self.opacity,from_=65,to=99,orient='horizontal',
                 highlightthickness=0,bd=0,bg=BG,fg=MINT,troughcolor=EDGE,sliderlength=p(16),width=p(15),
                 activebackground=ACCENT,showvalue=False),x=105,y=45,width=222,height=23)
        self.place(ttk.Label(options,textvariable=self.opacity),x=339,y=46)
        label(options,'%',43,363)
        check(options,'自动识别商店',a.auto_scan,82)
        button(options,'识别诊断',a.diagnose,155,80,109)
        button(options,'载入演示',a.demo,277,80,112)
        self.phase_check=ttk.Checkbutton(options,text='后台自动展开完整面板，战斗时切回小窗',
                                         variable=self.auto_backstage,command=self.change_auto_backstage)
        self.place(self.phase_check,x=0,y=116,height=26)
        check(options,'手动确认活动模式',a.assume_event,148)
        check(options,'仅在商店显示小窗',self.shop_only,148,197)
        check(options,'高亮商店中的关注成品和配件',self.highlight_shop,180)
        button(options,'快捷键',a.edit_shortcuts,258,177,131)
        check(options,'OBS 透明叠加',self.obs_enabled,215)
        self.place(ttk.Label(options,textvariable=self.obs_status,style='Muted.TLabel'),x=145,y=219)
        button(options,'复制 OBS 地址',self.copy_obs_url,258,212,131)
        self.place(ttk.Label(options,textvariable=self.connection,style='Muted.TLabel',wraplength=p(382)),x=2,y=252)
        button(options,'安装 GSI 配置',a.install_config,0,316,187)
        button(options,'复制启动参数',a.copy_flag,200,316,189)
        self.place(ttk.Label(options,text='启动参数加入 -gamestateintegration 后重启。\n点「识别诊断」检查全屏模式、读屏和高亮。',
                  wraplength=p(382),style='Muted.TLabel'),x=2,y=355)
        self.place(ttk.Label(options,textvariable=self.info,style='Muted.TLabel',wraplength=p(383)),x=2,y=402)

    def copy_obs_url(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(OBS_URL)
        self.info.set('已复制浏览器源地址，宽高请填写 OBS 画布尺寸。')

    def update_obs_status(self):
        a=self.app
        status=('已关闭' if not self.obs_enabled.get() else '端口不可用' if not a.obs
                else '已连接' if a.obs.active() else '等待浏览器源')
        if self.obs_status.get()!=status:
            self.obs_status.set(status)

    def draw_form(self):
        a=self.app
        c=self.body
        edit=self.page=='adjust'
        title='局内数据' if edit else '界面与接入'
        c.label(16,26,title,18,bold=True)
        if not edit:
            c.zone(188,10,300,43,a.show_guide,PANEL)
            c.label(244,26,'查看引导',13,ACCENT,anchor='center')
        self.back_button('返回',lambda:self.go('pool' if a.current_hero() else 'heroes'))
        for i,(name,page) in enumerate((('局内数据','adjust'),('界面与接入','settings'),('显示与位置','display'))):
            x=16+i*131
            active=self.page==page
            c.zone(x,53,x+128,85,lambda p=page:self.go(p),RAISED if active else PANEL)
            c.label(x+64,69,name,13,ACCENT if active else MUTED,anchor='center')
        frame=self.forms[self.page]
        self.place(frame,x=16,y=102,width=391,height=self.height-180)
        self.summary.set('、'.join(a.data['items'].get(i,{}).get('name',i) for i in a.inventory or ())
                         or ('背包为空' if a.inventory==() else '等待游戏同步背包，或手动录入。'))
        self.update_connection()

    def update_connection(self):
        a=self.app
        self.update_obs_status()
        if a.receiver_error:
            self.connection.set('GSI 启动失败 · '+a.receiver_error)
        else:
            self.connection.set(a.status.get()+'\n'+a.config_status.get())
