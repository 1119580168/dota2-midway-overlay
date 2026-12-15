"""Edit the global and window-specific shortcuts without capturing keyboard input."""
import tkinter as tk
from tkinter import ttk

from display_layout import at_point
from overlay_ui import BG, PANEL, RAISED, TEXT, MUTED, ACCENT, MINT, GOLD, CORAL, FONT
from shortcuts import ACTIONS, DEFAULT, GLOBAL, KEYS, MODIFIERS, split, unavailable, validate


class KeyEditor:
    def __init__(self,app):
        self.app=app
        parent=app.diagnosis.win if app.diagnosis else app.root
        self.win=w=tk.Toplevel(parent,bg=BG)
        w.withdraw()
        w.title('自定义快捷键  ·  迷乱奇境商店悬浮窗')
        w.attributes('-topmost',True)
        w.resizable(False,False)
        w.transient(parent)
        w.protocol('WM_DELETE_WINDOW',self.close)
        w.bind('<Escape>',lambda e:self.close())
        monitor=at_point(app.view.screens,parent.winfo_rootx()+20,parent.winfo_rooty()+20)
        zoom=monitor.fit((638,702),monitor.auto,margin=62)
        p=lambda n:round(zoom*n)
        x,y=monitor.center(p(638),p(702),caption=p(22))
        w.geometry(f'{p(638)}x{p(702)}+{x}+{y}')
        def place(widget,x,y,width,height=31):
            widget.place(x=p(x),y=p(y),width=p(width),height=p(height))
            return widget
        def label(text,x,y,width,fg=MUTED,size=14,bg=BG,height=31):
            return place(tk.Label(w,text=text,anchor='w',fg=fg,bg=bg,bd=0,
                font=(FONT,-p(size)),wraplength=p(width-4),justify='left'),x,y,width,height)
        def button(text,fn,x,width,main=False):
            place(tk.Button(w,text=text,command=fn,bg=ACCENT if main else RAISED,fg=BG if main else TEXT,
                        bd=0,activebackground=MINT,activeforeground=BG,cursor='hand2',
                        font=(FONT,-p(14))),x,645,width,37)
        label('自定义快捷键',23,13,275,TEXT,23,height=40)
        label('保存后立即生效',482,18,140,ACCENT)
        label('全局快捷键',24,62,175,ACCENT)
        label('修饰键',207,62,126)
        label('主键',398,62,96)
        label('当前状态',523,62,102)
        label('仅在对应窗口内生效',24,377,400,ACCENT)
        self.fields={}
        self.badges={}
        for i,(name,caption) in enumerate(ACTIONS.items()):
            top=98+i*45 if i<6 else 413+(i-6)*45
            label('  '+caption,24,top,172,TEXT,14,PANEL,height=35)
            self.fields[name]=(tk.StringVar(),tk.StringVar())
            for var,items,x,width in [(self.fields[name][0],('无',*list(MODIFIERS)[1:]),207,178),
                                     (self.fields[name][1],('未绑定',*KEYS),398,111)]:
                cb=ttk.Combobox(w,state='readonly',font=('Segoe UI',-p(15)),height=11,
                                values=items,textvariable=var)
                place(cb,x,top,width,35)
                cb.bind('<<ComboboxSelected>>',self.preview)
            self.badges[name]=label('',523,top,102,MUTED,height=35)
        self.hint=label('',24,552,594,MUTED,14,height=76)
        button('恢复默认',self.defaults,24,121)
        button('取消',self.close,342,112)
        button('保存快捷键',self.save,465,149,True)
        self.load(app.keymap)
        w.deiconify()
        w.lift()
        w.focus_set()
        w.grab_set()

    def load(self,bindings):
        for key,(a,b) in self.fields.items():
            mod,base=split(bindings[key])
            a.set(mod or '无')
            b.set(base or '未绑定')
        self.preview()

    def defaults(self):
        self.load(DEFAULT)
        self.hint.configure(text='已填入默认组合。点击「保存快捷键」后生效。',fg=GOLD)

    def values(self):
        return {key:('' if b.get()=='未绑定' else
                     (a.get()+'+' if a.get()!='无' else '')+b.get()) for key,(a,b) in self.fields.items()}

    def preview(self,*_):
        values=self.values()
        busy=unavailable(self.app.keymap,self.app.hotkeys.registered)
        for key,tag in self.badges.items():
            title,color=(('待保存',GOLD) if values[key]!=self.app.keymap[key] else
                         ('未绑定',MUTED) if not values[key] else ('已占用',CORAL) if key in busy else
                         ('已启用',MINT) if key in GLOBAL else ('窗口内',MUTED))
            tag.configure(text=title,fg=color)
        try:
            validate(values)
        except ValueError as exc:
            self.hint.configure(text=str(exc),fg=CORAL)
            return
        self.hint.configure(text='全局组合可能与游戏、OBS 或其他软件冲突。建议保留组合键。Num 表示小键盘。'
          '请给切换和隐藏各保留一个快捷键。Esc 始终可用于取消。',fg=MUTED)

    def save(self):
        try:
            self.app.apply_shortcuts(self.values())
        except ValueError as exc:
            self.hint.configure(text=str(exc),fg=CORAL)
            return
        except OSError:
            self.hint.configure(text='未能写入设置，已恢复原有按键。请检查设置目录权限。',fg=CORAL)
            return
        self.close()
        self.app.view.info.set('快捷键已保存，立即生效')
        if self.app.diagnosis:
            self.app.diagnosis.keys_changed()

    def close(self):
        self.win.grab_release()
        self.win.destroy()
        self.app.key_editor=None
