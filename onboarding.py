"""First-launch tour. Nothing is installed and no state is sent on opening a page."""
from pathlib import Path
import tkinter as tk

from PIL import Image, ImageTk, ImageOps

from shortcuts import from_settings, label
from display_layout import at_point, monitors
from overlay_ui import BG, PANEL, RAISED, EDGE, TEXT, MUTED, FAINT, ACCENT, MINT, GOLD, FONT, NUM

ROOT = Path(__file__).resolve().parent
BRAND = ROOT / 'branding'
AUTHOR = 'b站：普普通通的异邦人'
FLAG = 'intro_completed'
TITLE = '迷乱奇境 · 商店悬浮窗'
STEAM_OPTION = '-gamestateintegration'


def window_icon(root):
    """Apply all Windows icon sizes, including the default for future dialogs."""
    root.iconbitmap(default=str(BRAND / 'midway.ico'))
    root.iconbitmap(str(BRAND / 'midway.ico'))


def first_launch(root, settings, save, install, *, tour=None):
    if settings.get(FLAG) is True:
        return 'start'
    choice = (tour or Guide)(root, install=install).run()
    settings[FLAG] = True
    save(settings)
    return choice


class Guide:
    """One author screen, three short steps and an optional offline demo."""
    W, H = 666, 501
    def __init__(self, owner, *, install, replay=False, autoplay=True,bindings=None):
        self.bindings=from_settings(bindings)
        self.owner = owner
        self.install = install
        self.replay = replay
        self.result = 'start'
        self.timer = None
        self.watched = False
        self.did_install = self.did_copy = False
        self.photos = {}
        self.buttons = {}
        win = self.win = tk.Toplevel(owner, bg=BG)
        win.withdraw()
        win.title(TITLE + ' · 使用引导')
        win.resizable(False,False)
        window_icon(win)
        if replay:
            win.transient(owner)
            win.attributes('-topmost',True)
        screens=monitors(owner)
        screen=at_point(screens,owner.winfo_x(),owner.winfo_y()) if replay else screens[0]
        self.scale=screen.fit((self.W,self.H),screen.auto,margin=90)
        w,h=self.px(self.W),self.px(self.H)
        x,y=screen.center(w,h,caption=40)
        win.geometry(f'{w}x{h}+{x}+{y}')
        self.c = tk.Canvas(win,bd=0,highlightthickness=0,bg=BG)
        self.c.pack(fill='both',expand=True)
        win.protocol('WM_DELETE_WINDOW',lambda:self.finish('start' if replay else 'exit'))
        win.bind('<Escape>',lambda e:self.finish())
        win.bind('<Right>',lambda e:self.next())
        win.bind('<Left>',lambda e:self.back())
        win.bind('<Return>',self.enter)
        self.draw(0)
        win.deiconify()
        if autoplay and not replay:
            self.timer=win.after(3600,self.next)

    def px(self,n):
        return round(n*self.scale)

    def run(self):
        self.win.wait_visibility()
        self.win.grab_set()
        self.win.focus_set()
        self.win.wait_window()
        return self.result

    def cancel_timer(self):
        if self.timer is not None:
            self.win.after_cancel(self.timer)
            self.timer=None

    def enter(self,event):
        if isinstance(event.widget,tk.Button):
            event.widget.invoke()
        else:
            self.next()
        return 'break'

    def back(self):
        if self.page>0:
            self.draw(self.page-1)

    def next(self):
        if self.page==3:
            self.finish()
        else:
            self.draw(self.page+1)

    def finish(self,result='start'):
        self.result=result
        self.cancel_timer()
        self.win.destroy()

    def label(self,x,y,s,size=15,color=TEXT,*,bold=False,anchor='w',font=FONT):
        return self.c.create_text(self.px(x),self.px(y),text=s,anchor=anchor,fill=color,
                                   font=(font,-self.px(size),'bold' if bold else 'normal'))

    def box(self,x,y,w,h,fill=PANEL,stroke=None,r=10):
        # Smooth corners at non-integer Windows scaling factors.
        pts=[x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,
             x+w-r,y+h,x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y]
        self.c.create_polygon(*[self.px(a) for a in pts],smooth=True,splinesteps=18,
                              fill=fill,outline=stroke or fill,width=max(1,self.px(1)))

    def photo(self,name,x,y,w,h=None):
        path=BRAND/'midway.png' if name=='brand' else ROOT/'assets'/(name+'.png')
        key=(path,w,h)
        if key not in self.photos:
            with Image.open(path) as src:
                im=ImageOps.fit(src.convert('RGBA'),(self.px(w),self.px(h or w)),Image.Resampling.LANCZOS)
                self.photos[key]=ImageTk.PhotoImage(im,master=self.win)
        self.c.create_image(self.px(x),self.px(y),image=self.photos[key])

    def button(self,key,x,y,w,h,text,command,style='normal'):
        fg,bg,hover={
            'primary':('#171331','#c2afff','#d4c5ff'),
            'normal':(TEXT,RAISED,'#343b54'),
            'quiet':(MUTED,BG,PANEL),
            'example':(GOLD,'#302939','#443448'),
            'done':(MINT,'#153434','#1f4241')
        }[style]
        b=tk.Button(self.win, text=text,command=command, fg=fg,bg=bg,
                    activebackground=hover,activeforeground=fg,bd=0,relief='flat',
                    highlightthickness=1,highlightcolor=MINT,highlightbackground=bg,
                    font=(FONT,-self.px(14),'bold' if style in ('primary','example') else 'normal'),
                    padx=0,pady=0,cursor='hand2',takefocus=True)
        b.bind('<Enter>',lambda e:b.configure(bg=hover))
        b.bind('<Leave>',lambda e:b.configure(bg=bg))
        b.bind('<FocusIn>',lambda e:self.cancel_timer())
        b.place(x=self.px(x), y=self.px(y),width=self.px(w),height=self.px(h))
        self.buttons[key]=b

    def welcome(self):
        x=self.W//2
        self.photo('brand',x,116,104)
        self.label(x,214,'迷乱奇境商店悬浮窗',30,bold=True,anchor='center')
        self.label(x,264,'查英雄物品池，追踪合成路线，在商店里找到缺少的配件。',16,MUTED,anchor='center')
        self.box(192,300,282,46,'#201d31','#44385c',22)
        self.label(215,323,'作者',14,ACCENT,bold=True)
        self.label(264,323,AUTHOR,16,TEXT,bold=True)
        self.button('next',227,384,212,44,'开始引导',self.next,'primary')
        self.label(x,456,'引导只自动显示一次，之后可从设置中查看。',13,FAINT,anchor='center')

    def connect(self):
        self.label(35,103,'把游戏数据接进来',26,bold=True)
        self.label(36,145,'Dota 2 通过本机 GSI 同步英雄、金币和背包。也可以先离线逛图鉴。',15,MUTED)
        self.box(35,180,596,91)
        self.label(55,206,'01',16,MINT,bold=True,font=NUM)
        self.label(94,206,'安装本机配置',17,bold=True)
        self.label(95,242,'点击后，才会在 Dota 2 目录写入 GSI 配置。',14,MUTED)
        self.button('install',460,203,151,44,'配置已就绪' if self.did_install else '安装 GSI 配置',
                    self.do_install,'done' if self.did_install else 'normal')
        self.box(35,282,596,103)
        self.label(55,310,'02',16,MINT,bold=True,font=NUM)
        self.label(94,310,'在 Steam 的 Dota 2 属性里追加启动选项',16,bold=True)
        self.label(95,350,STEAM_OPTION,18,GOLD,bold=True,font=NUM)
        self.button('copy',460,325,151,40,'已复制' if self.did_copy else '复制启动参数',
                    self.copy,'done' if self.did_copy else 'normal')
        self.label(36,409,'重启 Dota 2，选择窗口化或无边框模式。已有启动参数请保留。',14,MUTED)

    def do_install(self):
        if self.install(self.win):
            self.did_install=True
            self.draw(1)

    def copy(self):
        self.win.clipboard_clear()
        self.win.clipboard_append(STEAM_OPTION)
        self.did_copy=True
        self.draw(1)

    def toggle_example(self):
        self.watched=not self.watched
        self.draw(2)

    def example(self):
        self.label(35,103,'关注成品，找齐配件',26,bold=True)
        self.label(36,145,'先选英雄，再给常规装备或古董加星。点「只看关注」就能展开每层配方。',15,MUTED)
        self.box(35,171,596,166)
        self.label(55,195,'示例  ·  试着关注黑皇杖',14,ACCENT,bold=True)
        self.label(611,195,'演示不会改动你的星标',13,FAINT,anchor='e')
        active=self.watched
        def offer(x,key,label,edge):
            self.box(x,217,76,59,'#0f121e',edge,7)
            self.photo(key,x+38,246,68,51)
            self.label(x+38,300,label,14,edge if active else MUTED,bold=active,anchor='center')
        offer(57,'item_black_king_bar','黑皇杖',GOLD if active else EDGE)
        self.button('star',152,227,111,39,'★ 已关注' if active else '☆ 关注',
                    self.toggle_example,'example' if not active else 'done')
        self.label(307,246,'→',24,ACCENT,font=NUM,anchor='center')
        offer(355,'item_sange','散华',TEXT if active else EDGE)
        self.label(469,247,'›',28,MUTED,font=NUM,anchor='center')
        offer(508,'item_ogre_axe','食人魔之斧',MINT if active else EDGE)
        self.label(36,363,'金框标出关注的成品，青绿色框标出尚未买齐的配件。',16,TEXT,bold=True)
        self.label(36,397,'例如商店刷出散华，展开它的配件栏，就能找黑皇杖需要的食人魔之斧。',14,MUTED)

    def controls(self):
        self.label(35,103,'看概率，切换实战小窗',26,bold=True)
        self.label(36,145,'插件在本机识别可见的商店图标和关卡。运气、栏位数可在「局内数据」填写。',14,MUTED)
        self.box(35,173,596,79,'#202235','#383956')
        self.label(55,195,'刷新概率是估算值',16,GOLD,bold=True)
        self.label(55,227,'结合金币、背包和本关记录，估算下一次刷新至少出现一次的机会。',14,TEXT)
        for y,key,action in ((272,'diagnose','识别诊断与快速检查'),
                             (304,'scan','游戏在前台时，立即读取商店'),
                             (336,'recover','切换面板与实战小窗'),
                             (368,'hide','隐藏或恢复悬浮窗和高亮')):
            self.box(36,y-13,204,26,RAISED,r=6)
            self.label(138,y,label(self.bindings,key),14,ACCENT,font=NUM,bold=True,anchor='center')
            self.label(257,y,action,15)
        self.label(36,403,'在齿轮 → 快捷键修改按键。录制时可在 OBS 中添加 obs.html 浏览器源。',14,MUTED)

    def draw(self,page):
        self.cancel_timer()
        for b in self.buttons.values():
            b.destroy()
        self.buttons.clear()
        self.page=page
        self.c.delete('all')
        if page:
            self.photo('brand',50,34,30)
            self.label(76,34,'使用引导',15,bold=True)
            for n,name in enumerate(['接入游戏','关注装备','实战小窗'],1):
                left=184+(n-1)*119
                tint=ACCENT if page==n else MINT if page>n else FAINT
                self.label(left,34,f'{n}  {name}',14,tint,bold=(n==page))
                self.box(left,61,102,3,tint if page>=n else EDGE,r=1)
            (self.connect,self.example,self.controls)[page-1]()
            self.box(35,431,596,1,EDGE,r=0)
            self.button('back',35,447,97,38,'上一步',self.back)
            if page==3 and not self.replay:
                self.button('demo',345,447,124,38,'试用离线演示',lambda:self.finish('demo'))
            label=('完成' if self.replay else '开始使用') if page==3 else '下一步'
            self.button('next',485,447,146,38,label,self.next,'primary')
        else:
            self.welcome()
        self.button('skip',542,17,93,34,'关闭引导' if self.replay else '跳过引导',self.finish,'quiet')

