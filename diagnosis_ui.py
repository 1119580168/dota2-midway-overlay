"""Local, non-destructive test view for OCR, shop geometry and highlighting."""
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk, filedialog
from PIL import Image, ImageTk

from diagnostics import (LANGUAGES, sample_picture, SAMPLE_TARGETS, Replay, clean_regions, inspect_frame,
                         live_context, load_picture, position, profile_issue, public_report)
from display_layout import at_point
from overlay_ui import (BG, PANEL, RAISED, EDGE, ACCENT, TEXT, MUTED, GOLD, MINT, CORAL, FONT)
from quickcheck import inspect_display, quick_checks
from shortcuts import GLOBAL, local_action
from roundocr import DEFAULT_REGIONS
from screen import DEFAULT_PROFILE, foreground_dota_rect, grab_player_view
from shop_highlight import ShopHighlights


def capture():
    rect=foreground_dota_rect()
    if not rect:
        raise ValueError('没有检测到前台 Dota 2。请切回游戏再使用诊断快捷键。')
    image=grab_player_view(rect)
    if foreground_dota_rect()!=rect or image.size!=(rect[2]-rect[0],rect[3]-rect[1]):
        raise ValueError('抓取时游戏窗口发生变化，请等待窗口稳定后再试。')
    return image,rect


class DiagnosisWindow:
    def __init__(self,app,frame=None,problem=''):
        self.app=app
        self.context=live_context(app)
        self.display=inspect_display(app,frame[1] if frame else None)
        self.quick=False
        self.mode=app.view.mode
        self.blocked=None
        if frame and app.root.state()=='normal':
            x,y,*_=frame[1]
            l,t=app.root.winfo_rootx()-x,app.root.winfo_rooty()-y
            self.blocked=(l,t,l+app.root.winfo_width(),t+app.root.winfo_height())
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='diagnostics')
        self.pending=None
        self.rev=0
        self.out=None
        self.report=''
        self.image=self.photo=None
        self.source=''
        self.tool=None
        self.points=[]
        self.origin=None
        self.job=self.timer=self.mark_timer=None
        self.test_marks=ShopHighlights(app.root)
        self.hero=tk.StringVar(value=app.hero.get())
        self.slots=tk.IntVar(value=app.slots.get())
        self.enabled=tk.BooleanVar(value=app.ocr_enabled)
        self.auto=tk.BooleanVar(value=app.auto_scan.get())
        self.highlight=tk.BooleanVar(value=app.view.highlight_shop.get())
        self.lang=tk.StringVar(value=next(k for k,v in LANGUAGES.items() if v==app.ocr_language))
        self.regions=clean_regions(app.ocr_regions)
        self.profile=app.profile
        self.win=w=tk.Toplevel(app.root)
        w.withdraw()
        w.configure(bg=BG)
        w.title('识别诊断  ·  迷乱奇境商店悬浮窗')
        w.protocol('WM_DELETE_WINDOW',self.close)
        w.attributes('-topmost',True)
        w.resizable(False,False)
        monitor=at_point(app.view.screens,*app.view.panel_position)
        self.zoom=monitor.fit((1120,752),monitor.auto,margin=64)
        p=self.p
        width,height=p(1120),p(752)
        x,y=monitor.center(width,height,caption=p(22))
        w.geometry(f'{width}x{height}+{x}+{y}')
        self.build()
        w.bind('<KeyPress>',self.local_key)
        w.bind('<Escape>',lambda e:self.cancel() if self.tool else self.close())
        w.bind('<Configure>',lambda e:self.hide_marks() if e.widget==w and self.mark_timer
               and (self.canvas.winfo_rootx(),self.canvas.winfo_rooty())!=self.mark_origin else None)
        w.bind('<Unmap>',lambda e:self.hide_marks() if e.widget==w else None)
        w.deiconify()
        w.lift()
        w.focus_set()
        if frame:
            self.load(frame[0],'游戏',self.blocked)
        elif problem:
            self.capture_error(problem)
        else:
            self.status('先用示例验证本机，或点「快速检查」排查全屏、游戏接入和热键。')
        self.paint()

    def p(self,v):
        return round(v*self.zoom)

    def place(self,widget,x,y,w,h):
        widget.place(x=self.p(x),y=self.p(y),width=self.p(w),height=self.p(h))
        return widget

    def label(self,text,x,y,w,h=28,color=MUTED,size=13,bg=BG,bold=False):
        return self.place(tk.Label(self.win,text=text,fg=color,bg=bg,anchor='w',bd=0,
                         font=(FONT,-self.p(size),'bold' if bold else 'normal')),x,y,w,h)

    def button(self,text,cmd,x,y,w,primary=False):
        return self.place(tk.Button(self.win,text=text,command=cmd,bg=ACCENT if primary else RAISED,
            fg=BG if primary else TEXT,activebackground=MINT,activeforeground=BG,borderwidth=0,
            highlightthickness=0,cursor='hand2',font=(FONT,-self.p(14),'bold' if primary else 'normal')),x,y,w,35)

    def build(self):
        p=self.p
        self.label('识别诊断',24,14,133,36,TEXT,23,bold=True)
        self.label('只在本机分析　·　不保存截图，不写入商店记录',159,18,499,29,MUTED,14)
        self.keys_text=self.label('',596,17,238,30,ACCENT,14)
        self.keys_text.configure(text=self.capture_hint())
        self.check_button=self.button('快速检查',self.quick_view,836,15,123)
        self.button('自定义按键',self.app.edit_shortcuts,970,15,124)
        self.button('截取游戏 · 3 秒',self.countdown,24,63,153,True)
        self.button('导入截图',self.open_file,187,63,107)
        self.button('示例自检',self.sample,304,63,108)
        self.button('重新识别',self.run,422,63,107)
        self.button('测试高亮框',self.test_overlay,539,63,133)
        self.button('复制排查报告',self.copy,938,63,156)
        self.source_label=self.label('未选择画面',686,66,243,27,MUTED,13)
        self.canvas=self.place(tk.Canvas(self.win,bg='#090b12',borderwidth=0,highlightthickness=0),24,115,662,372)
        self.canvas.bind('<ButtonPress-1>',self.press)
        self.canvas.bind('<B1-Motion>',self.drag)
        self.canvas.bind('<ButtonRelease-1>',self.release)
        self.button('校准商品',lambda:self.begin('icons'),24,500,113)
        self.button('框选标题',lambda:self.begin('title'),147,500,111)
        self.button('框选下一关',lambda:self.begin('next'),268,500,128)
        self.button('撤销选点',self.undo,406,500,104)
        self.button('恢复默认区域',self.reset,520,500,166)
        self.rows=self.place(tk.Canvas(self.win,bg=PANEL,borderwidth=0,highlightthickness=0),24,549,662,129)
        self.label('测试英雄',707,114,91)
        self.label('常规栏',884,114,74)
        self.label('OCR 语言',978,114,118)
        self.sample_fields=[]
        for var,options,x,w in [(self.hero,sorted(self.app.heroes),707,164),(self.slots,(3,4),884,80),
                                (self.lang,list(LANGUAGES),978,116)]:
            cb=ttk.Combobox(self.win,textvariable=var,values=options,state='readonly',font=(FONT,-p(14)))
            self.place(cb,x,144,w,32)
            cb.bind('<<ComboboxSelected>>',self.changed)
            if var is self.hero or var is self.slots:
                sample=tk.StringVar(value='莉娜' if var is self.hero else '3')
                self.sample_fields.append((cb,var,sample))
        for var,text,x,width in [(self.enabled,'关卡 OCR',707,124),(self.auto,'自动识别',842,122),(self.highlight,'商店高亮',971,125)]:
            c=tk.Checkbutton(self.win,text=text,variable=var,command=self.changed,anchor='w',font=(FONT,-p(14)),
                       bg=BG,fg=TEXT,activeforeground=TEXT,activebackground=BG,selectcolor=RAISED,highlightthickness=0)
            self.place(c,x,186,width,32)
        self.detail=self.place(tk.Text(self.win,bg=PANEL,fg=TEXT,wrap='char',bd=0,highlightthickness=0,
                 padx=p(14),pady=p(10),cursor='arrow',font=(FONT,-p(14)),spacing2=p(2),spacing3=p(3)),707,228,371,450)
        scroll=self.place(ttk.Scrollbar(self.win,command=self.detail.yview),1078,228,16,450)
        self.detail.configure(yscrollcommand=scroll.set)
        for name,fg in [('ok',MINT),('warn',GOLD),('hint',MUTED),('title',ACCENT)]:
            self.detail.tag_configure(name,foreground=fg)
        self.notice=self.label('',24,690,776,54,TEXT,14)
        self.notice.configure(wraplength=p(766),justify='left')
        self.button('关闭',self.close,813,701,102)
        self.button('保存并应用',self.save,926,701,168,True)
        self.detail_view()

    def local_key(self,event):
        if self.app.key_editor or self.tool:
            return
        action=local_action(event,self.app.keymap,('sample','retry'))
        if action:
            (self.sample if action=='sample' else self.run)()
            return 'break'

    def capture_hint(self):
        return '游戏抓取　'+self.app.shortcut('diagnose')

    def keys_changed(self):
        self.keys_text.configure(text=self.capture_hint())
        self.context.update(hotkeys=len(self.app.hotkeys.registered),
                            key_total=sum(bool(self.app.keymap[k]) for k in GLOBAL))
        self.detail_view()
        self.paint()
        self.status('快捷键已保存，立即生效。',MINT)
        if self.out:
            self.report=public_report(self.app.data,self.context,self.source,self.image.size,
                                      self.test_hero,self.test_settings,self.out)

    def quick_view(self):
        self.quick=not self.quick
        self.detail_view()
        self.status('显示模式取自游戏配置和最近一次游戏抓取。修改游戏设置后请重新抓取。'
                    if self.quick else '已返回商品与关卡识别结果。',ACCENT)

    def checks(self):
        return quick_checks(self.app,self.context,self.display,self.settings(),self.out)

    def status(self,text,colour=TEXT):
        self.notice.configure(text=text,fg=colour)

    def settings(self):
        return dict(slots=self.slots.get(),profile=self.profile,language=LANGUAGES[self.lang.get()],
                    enabled=self.enabled.get(),regions=dict(self.regions))

    def detail_view(self):
        t=self.detail
        t.configure(state='normal')
        t.delete('1.0','end')
        def say(text,tag=''):
            t.insert('end',text+'\n',tag)
        c=self.context
        rec=self.out
        self.check_button.configure(text='返回识别' if self.quick else '快速检查')
        if self.quick:
            say('快速检查　·　显示与接入','title')
            for kind,text in self.checks():
                say(('✓　' if kind=='ok' else '！ ' if kind=='warn' else '·　')+text,kind if kind!='hint' else '')
            say('独占模式有时会挡住桌面叠加。请在 Dota 2 设置 → 视频中选择无边框窗口，应用后重新抓取。','hint')
            t.configure(state='disabled')
            t.yview_moveto(0)
            return
        if self.display['mode'][0]=='warn':
            say(self.display['mode'][1],'warn')
        if rec:
            seen=len(rec.result.items or ())
            names='、'.join(self.app.data['items'][i]['name'] for i in rec.relics)
            say('纪念品栏　'+(names or '未认出完整图标，请检查右下角是否被遮挡。'),'ok' if names else 'hint')
            say(f'商品匹配　{seen} / {self.test_settings["slots"]} 栏　·　{rec.candidates} 个候选','ok' if seen else 'warn')
            if rec.matches:
                for i,star in rec.matches:
                    label=self.app.data['items'][i.item]['name']
                    where={'offer':'商品','part':'配件','limited':'特惠'}[i.kind]
                    say(f'{"金框" if star else "绿框"}　{where} · {label}','ok' if not star else 'warn')
            elif seen:
                say('商品已识别，未命中待购的星标路线。','warn')
            if not self.highlight.get():
                say('高亮已关闭。勾选「商店高亮」后保存。','warn')
            if not self.auto.get():
                say('自动识别已关闭。可在游戏中使用读屏快捷键。','warn')
            if self.source=='示例':
                say('示例固定为莉娜，模拟关注散华与黑皇杖。','hint')
            elif self.test_hero!=c['hero']:
                say('仅预览所选英雄。请回主面板确认英雄、星标和配方。','warn')
            stage=rec.reading.stage or '未确认'
            phase={'backstage':'后台','combat':'战斗','unknown':'未识别'}[rec.reading.phase]
            say('关卡 OCR　'+(phase if self.test_settings['enabled'] else '已关闭')+'　'+rec.recognizer,'title')
            if rec.recognizer:
                say('标题　'+self.raw('title')+'　·　已完成 '+stage)
                say('下一关　'+self.raw('next'))
            for note in rec.warnings:
                say(note,'warn')
        else:
            say('先选一张商店画面','title')
            say('示例自检可独立验证 OCR、商品和配件。')
            say('打开后台商店，移开提示框，使用游戏抓取快捷键或导入完整截图。')
            say('点「快速检查」核对显示模式、游戏版本和 GSI。','title')
            if self.display['mode'][0]!='warn':say(self.display['mode'][1],self.display['mode'][0])
            say('文字只用于判断关卡。商品通过图标匹配，只有星标的成品和仍缺的配件会高亮。','hint')
        say('实战状态　·　打开诊断时','title')
        say('GSI　'+c['gsi'])
        say(c['souvenirs'])
        say(f'星标 {c["watched"]}　待购目标 {c["needed"]}　·　'+c['state'])
        if c['manual']:say('背包已手动覆盖，请核对已购配件。','warn')
        if c['demo']:say('当前为演示模式，真实数据接管前不自动读取。','warn')
        if c['ocr_failed']:say(c['ocr_note']+'。保存设置后将重试。','warn')
        say('OBS　'+c['obs']+'　·　面板缩放 '+str(c['dpi'])+'%','hint')
        if c['hotkeys']<c['key_total']:say('热键可能被占用，可用上方截取按钮。','warn')
        t.configure(state='disabled')
        t.yview_moveto(0)

    def raw(self,key):
        return ' / '.join(dict.fromkeys(' '.join(s.split())[:34] for s in self.out.trace[key] if s.strip())) or '—'

    def load(self,image,source,blocked=None):
        self.image=image
        self.source=source
        self.quick=False
        for cb,var,sample in self.sample_fields:
            cb.configure(textvariable=sample if source=='示例' else var,
                         state='disabled' if source=='示例' else 'readonly')
        self.blocked=blocked
        self.source_label.configure(text=f'{source}　{image.width} × {image.height}')
        self.changed()

    def sample(self):
        try:
            self.load(sample_picture(),'示例')
        except (OSError,ValueError):
            self.status('缺少示例，请重新下载完整安装包。',CORAL)

    def open_file(self):
        name=filedialog.askopenfilename(parent=self.win,title='选择完整的游戏画面',
                                   filetypes=[('游戏截图','*.png *.jpg *.jpeg *.webp *.bmp')])
        if not name:
            return
        try:
            self.load(load_picture(name),'截图')
        except (OSError,ValueError,Image.DecompressionBombError):
            self.status('无法读取，请使用完整、清晰的 PNG 或 JPG 游戏截图，最多 3600 万像素。',CORAL)

    def countdown(self,delay=3000):
        if self.timer:
            self.win.after_cancel(self.timer)
        self.cancel()
        self.win.withdraw()
        self.timer=self.win.after(delay,self.take)

    def capture_error(self,problem):
        self.invalidate()
        self.image=self.photo=None
        self.source='未抓取'
        self.display=inspect_display(self.app)
        self.quick=False
        self.source_label.configure(text='未抓取画面')
        for cb,var,_ in self.sample_fields:
            cb.configure(textvariable=var,state='readonly')
        self.cancel()
        self.detail_view()
        self.status(problem,CORAL)

    def take(self):
        if self.timer:
            self.win.after_cancel(self.timer)
            self.timer=None
        try:
            image,rect=capture()
            self.display=inspect_display(self.app,rect)
            self.load(image,'游戏')
        except (ValueError,OSError):
            self.capture_error('未抓到前台 Dota 2。请切回游戏使用诊断快捷键，或导入完整游戏截图。')
        finally:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_set()

    def changed(self,*_):
        self.cancel()
        self.run()

    def invalidate(self):
        self.rev+=1
        self.hide_marks()
        self.out=None
        self.report=''
        if self.pending:
            self.pending.cancel()
        if self.job:
            self.win.after_cancel(self.job)
            self.job=None

    def run(self):
        if self.image is None:
            self.status('请先导入截图、截取游戏或运行示例自检。',GOLD)
            return
        if self.tool:
            self.status('请完成校准，或按 Esc 放弃本次框选。',GOLD)
            return
        self.invalidate()
        self.quick=False
        rev=self.rev
        hero=self.app.heroes.get(self.hero.get())
        settings=self.settings()
        if self.source=='示例':
            hero='lina'
            settings.update(slots=3,profile=None,regions={})
            targets=SAMPLE_TARGETS
        elif hero and hero==self.app.current_hero():
            targets=self.app.view.route_targets()
        else:
            goals=self.app.watchlist.get(hero,())
            targets={g:(g,) for g in goals}
            for goal in goals:
                if goal in self.app.model.items:
                    plan=self.app.model.component_plan(goal,())
                    if plan:
                        targets.update({k:(goal,) for k in (*plan.parts,*plan.basics) if k not in targets})
        self.test_settings=settings
        self.test_hero=hero
        self.pending=self.pool.submit(inspect_frame,self.app.data,self.image,hero=hero,targets=targets,
                                      blocked=self.blocked,**settings)
        self.status('正在本地分析画面。首次启动 Windows OCR 可能需要几秒。',ACCENT)
        self.paint()
        self.detail_view()
        def collect():
            if rev!=self.rev:
                return
            if not self.pending.done():
                self.job=self.win.after(75,collect)
                return
            self.job=None
            try:
                self.out=self.pending.result()
            except (OSError,ValueError,RuntimeError,KeyError):
                self.status('分析失败，请检查安装包是否完整，或换一张游戏原图。',CORAL)
                return
            rec=self.out
            self.report=public_report(self.app.data,self.context,self.source,self.image.size,hero,settings,rec)
            count=len(rec.result.items or ())
            if self.source=='示例':
                good=(rec.result.items==('item_sange','item_yasha','item_oblivion_staff')
                      and {i.item for i,_ in rec.matches}==set(SAMPLE_TARGETS))
                shop='商品与配件通过' if good else '商品或配件异常'
                ocr=('已关闭' if not settings['enabled'] else
                     '通过，已完成 1-1' if rec.reading.phase=='backstage' and rec.reading.stage=='1-1' else '待排查')
                self.status(f'示例自检　{shop}　·　关卡 OCR {ocr}。示例使用默认三栏和示例星标。',MINT if good and ocr!='待排查' else GOLD)
            elif rec.warnings and not count:
                self.status(rec.warnings[0],GOLD)
            else:
                self.status(f'检出 {count} 栏，路线命中 {len(rec.matches)} 处。预览中的框用于核对位置，保存后才应用设置。',MINT if count else GOLD)
            self.paint()
            self.detail_view()
        self.job=self.win.after(60,collect)

    def paint(self):
        p=self.p
        c=self.canvas
        c.delete('all')
        self.rows.delete('all')
        if self.image is None:
            for x,y,text,size,color in [(331,142,'打开后台商店',24,TEXT),(331,192,self.app.shortcut('diagnose') if self.app.keymap['diagnose'] else '使用延时截取',27,ACCENT),
                                        (331,247,'没有开游戏？点「示例自检」'+('　'+self.app.shortcut('sample') if self.app.keymap['sample'] else ''),15,MUTED)]:
                c.create_text(p(x),p(y),text=text,font=(FONT,-p(size)),fill=color)
            self.rows.create_text(p(331),p(61),text='这里会显示每一栏的识别结果和匹配误差。',font=(FONT,-p(15)),fill=MUTED)
            return
        w,h=self.image.size
        ratio=min(p(662)/w,p(372)/h)
        dw,dh=round(w*ratio),round(h*ratio)
        self.viewbox=((p(662)-dw)//2,(p(372)-dh)//2,dw,dh)
        x,y,_,_=self.viewbox
        resized=self.image.resize((dw,dh),Image.Resampling.BILINEAR)
        self.photo=ImageTk.PhotoImage(resized,master=self.win)
        c.create_image(x,y,anchor='nw',image=self.photo)
        def draw(box,colour,kind='',dash=None):
            a,b,r,t=box
            x1,y1=x+a*dw,y+b*dh
            c.create_rectangle(x1,y1,x+r*dw,y+t*dh,outline=colour,width=max(1,p(2)),dash=dash)
            if kind:
                c.create_text(x1-4,y1,anchor='ne',text=kind,fill=colour,font=(FONT,-p(13),'bold'))
        settings=self.settings() if self.tool or (not self.out and not self.pending) else self.test_settings
        for key,box in DEFAULT_REGIONS.items():
            draw(settings['regions'].get(key,box),ACCENT,dash=(3,2))
        profile=self.points if self.tool=='icons' else settings['profile']
        if profile is None and settings['slots']==3 and self.tool!='icons':
            profile=DEFAULT_PROFILE
        if profile:
            for i,(rx,ry,rw) in enumerate(profile):
                dy=rw*w/h*.34
                draw((rx-rw/2,ry-dy,rx+rw/2,ry+dy),TEXT,str(i+1))
        def cell(x,y,t,color=MUTED,size=13):
            self.rows.create_text(p(x),p(y),text=t,fill=color,font=(FONT,-p(size)),anchor='w')
        for column,t in [(12,'栏位'),(77,'最像的商品'),(280,'误差 ≤ 0.120'),(420,'差距 ≥ 0.023'),(571,'结果')]:
            cell(column,16,t)
        if not self.out:
            return
        for ck in self.out.checks:
            yy=42+22*ck.slot
            col=MINT if ck.status=='通过' else CORAL
            label=self.app.data['items'].get(ck.best,{}).get('name','—')
            cell(17,yy,str(ck.slot+1));cell(78,yy,label[:13],TEXT)
            cell(283,yy,f'{ck.error:.3f}' if ck.best else '—')
            cell(423,yy,f'{ck.gap:.3f}' if ck.best else '—')
            cell(572,yy,ck.status,col)
            left,top,right,bottom=ck.box
            if ck.status!='通过':
                draw((left/w,top/h,right/w,bottom/h),CORAL)
        if not self.out.checks:
            cell(14,60,self.out.result.message,GOLD,14)
        for icon,direct in self.out.matches:
            l,t,r,b=icon.box
            draw(((l-3)/w,(t-3)/h,(r+3)/w,(b+3)/h),GOLD if direct else MINT)

    def begin(self,tool):
        if self.image is None or self.source=='示例':
            self.status('请用自己的完整商店截图校准。示例使用固定位置，不会覆盖你的设置。',GOLD)
            return
        self.invalidate()
        self.tool=tool
        self.origin=None
        self.points=[]
        self.canvas.configure(cursor='crosshair')
        self.instruct()
        self.paint()

    def instruct(self):
        if self.tool=='icons':
            self.status(f'从左往右框选第 {len(self.points)+1} / {self.slots.get()} 个商品图标，或点中心使用默认宽度。Esc 取消。',GOLD)
        else:
            self.status('请拖框选中顶部的'+('「后台」标题' if self.tool=='title' else '「接下来」文字行')+'，松开即可试读。Esc 取消。',GOLD)

    def cancel(self):
        self.hide_marks()
        self.tool=None
        self.points=[]
        self.origin=None
        self.canvas.configure(cursor='')
        self.paint()
        self.status('已结束选取，未保存到实战设置。')

    def undo(self):
        if self.tool=='icons' and self.points:
            self.points.pop()
            self.instruct()
            self.paint()
        elif self.tool:
            self.cancel()
        else:
            self.status('校准时可撤回上一个点。放弃所有未保存设置请直接关闭。')

    def press(self,e):
        if self.tool:
            self.origin=e.x,e.y

    def drag(self,e):
        if self.origin:
            self.canvas.delete('drag')
            self.canvas.create_rectangle(*self.origin,e.x,e.y,outline=GOLD,width=2,tags='drag')

    def release(self,e):
        if not self.origin or not self.tool:
            return
        self.canvas.delete('drag')
        x,y,dw,dh=self.viewbox
        a,b=self.origin
        self.origin=None
        w,h=self.image.size
        coords=((a-x)*w/dw,(b-y)*h/dh,(e.x-x)*w/dw,(e.y-y)*h/dh)
        try:
            point=position(coords,w,h,icon=self.tool=='icons')
            if self.tool=='icons':
                if self.points and point[0]<=self.points[-1][0]+self.points[-1][2]/2:
                    raise ValueError('请从左往右校准，重复选点可撤销。')
                self.points.append(point)
                if len(self.points)<self.slots.get():
                    self.instruct()
                    self.paint()
                    return
                self.profile=list(self.points)
            else:
                self.regions[self.tool]=point
        except ValueError as exc:
            self.status(str(exc),GOLD)
            return
        self.changed()

    def reset(self):
        self.regions={}
        self.profile=None
        self.slots.set(3)
        self.changed()
        self.status('已恢复三栏与默认取字区域。点击「保存并应用」后生效。',GOLD)

    def hide_marks(self):
        if self.mark_timer:
            self.win.after_cancel(self.mark_timer)
            self.mark_timer=None
        self.test_marks.hide()

    def test_overlay(self):
        self.hide_marks()
        self.win.update_idletasks()
        c=self.canvas
        left,top=c.winfo_rootx(),c.winfo_rooty()
        w,h=c.winfo_width(),c.winfo_height()
        marks=[((round(w*f),round(h*.72),round(w*(f+.125)),round(h*.87)),f<.5) for f in (.20,.675)]
        self.mark_origin=left,top
        self.test_marks.show((left,top,left+w,top+h),marks)
        self.mark_timer=self.win.after(3500,self.hide_marks)
        self.status('预览底部应出现一金一绿两个独立窗口框，持续 3.5 秒。能看到框但游戏里没有，请检查星标和无边框模式。',GOLD)

    def copy(self):
        if self.image is None:
            rec=Replay(warnings=['未抓到前台游戏'] if self.source=='未抓取' else ['未载入画面'])
            self.report=public_report(self.app.data,self.context,self.source or '未载入',(0,0),
                                      self.app.heroes.get(self.hero.get()),self.settings(),rec)
        if not self.report:
            self.status('请等待识别完成后再复制。',GOLD)
            return
        self.win.clipboard_clear()
        extra=['快速检查']+[line for kind,line in self.checks()]
        self.win.clipboard_append(self.report+'\n'+'\n'.join(extra))
        self.status('排查报告已复制。仅含状态和识别指标，不含原图、OCR 原文、路径或令牌。',MINT)

    def save(self):
        if self.tool:
            self.status('请先完成选取，或按 Esc 取消。',GOLD)
            return
        st=self.settings()
        error=profile_issue(st['profile'],st['slots'])
        if error:
            self.status(error,GOLD)
            return
        try:
            self.app.configure_scanner(st,self.auto.get(),self.highlight.get())
        except OSError:
            self.status('设置写入失败。请确认没有同时运行多个插件。',CORAL)
            return
        self.status('已保存。关闭诊断后切回游戏，'+('按 '+self.app.shortcut('scan')+' 读取商店。' if self.app.keymap['scan'] else '打开后台商店即可测试。'),MINT)

    def close(self,*,restore=True):
        self.invalidate()
        if self.timer:
            self.win.after_cancel(self.timer)
        if self.test_marks.window:
            self.test_marks.window.destroy()
        self.pool.shutdown(wait=False,cancel_futures=True)
        self.image=self.photo=self.out=None
        self.win.destroy()
        self.app.diagnosis=None
        if restore:
            self.app.view.show(self.mode)
            self.app.scan_due=0
            self.app.schedule()
