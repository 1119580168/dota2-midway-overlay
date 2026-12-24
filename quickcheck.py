"""Local display and setup checks. Do not infer exclusive mode from screen size."""
import ctypes
import os
from pathlib import Path
import re
from shutil import which

from display_layout import for_rect
from shortcuts import ACTIONS, GLOBAL, unavailable


def read_small(path):
    try:
        with path.open('r',encoding='utf-8-sig',errors='replace') as fp:
            return fp.read(131072)
    except OSError:
        return ''


def video_settings(game):
    if not game:
        return {}
    # Prefer the active Steam profile. Never expose or cache the profile identifier.
    path=game/'dota/cfg/video.txt'
    recent=False
    if os.name=='nt':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Valve\Steam') as key:
                steam=Path(winreg.QueryValueEx(key,'SteamPath')[0])
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Valve\Steam\ActiveProcess') as key:
                    active=winreg.QueryValueEx(key,'ActiveUser')[0]
            except OSError:
                active=0
            user=steam/'userdata'/str(int(active))/'570/local/cfg/video.txt'
            if active and user.is_file():
                path=user
            elif not active:
                candidates=(steam/'userdata').glob('*/570/local/cfg/video.txt')
                latest=max(candidates,key=lambda p:p.stat().st_mtime,default=None)
                if latest:
                    path=latest
                    recent=True
        except (OSError,ValueError,TypeError):
            pass
    result=dict(re.findall(r'"setting\.(fullscreen|coop_fullscreen|nowindowborder|defaultres|defaultresheight)"\s+"(\d+)"',read_small(path)))
    if recent:
        result['recent']=True
    return result


def saved_mode(cfg):
    if cfg.get('coop_fullscreen')=='1':
        return '无边框全屏'
    if cfg.get('fullscreen')=='1':
        return '全屏'
    if cfg.get('fullscreen')=='0':
        return '无边框窗口' if cfg.get('nowindowborder')=='1' else '窗口化'
    return '未知'


def direct3d_exclusive():
    if os.name=='nt':
        try:
            code=ctypes.c_int()
            if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(code))==0:
                return code.value==3
        except (AttributeError,OSError):
            pass
    return None


def mode_check(cfg,rect,monitor,exclusive):
    mode=saved_mode(cfg)
    if rect and exclusive:
        return ('warn','系统报告前台存在独占全屏。请在 Dota 2 视频设置中改用无边框窗口或窗口化，再重新抓取。')
    if rect and monitor and any(abs(x-y)>3 for x,y in zip(rect,monitor.bounds)):
        return ('ok','游戏窗口未铺满显示器。请让商店完整可见。')
    if cfg.get('recent'):
        return ('warn' if mode=='全屏' else 'hint',f'最近保存的配置为{mode}。未确认当前 Steam 用户，'
                '仅供参考，请在游戏内核对显示模式。')
    if mode=='全屏':
        return ('warn','已保存的游戏设置为全屏，可能是独占模式。请在视频设置中核对，建议改成无边框窗口。')
    if mode=='未知':
        return ('warn','无法确认显示模式。请在游戏视频设置里核对是否为无边框窗口或窗口化。')
    return ('ok',f'视频配置为{mode}。'+('游戏铺满屏幕，若框不可见，请再核对实际模式。' if rect else '实战模式请在游戏内复核。'))


def inspect_display(app,rect=None):
    """Called before the diagnostic window can take focus, or on an explicit refresh."""
    cfg=video_settings(app.game)
    mon=for_rect(app.view.screens,rect) if rect else None
    check=mode_check(cfg,rect,mon,direct3d_exclusive() if rect else None)
    if rect:
        w,h=rect[2]-rect[0],rect[3]-rect[1]
        info=f'游戏前台 {w}×{h}，显示器 {mon.resolution[0]}×{mon.resolution[1]}，系统缩放 {mon.dpi/96:.0%}'
    else:
        w=h=0
        info='未抓取前台游戏。可用延时截取，或在游戏中按诊断快捷键。'
    if cfg.get('defaultres') and cfg.get('defaultresheight'):
        info+=f' · 配置 {cfg["defaultres"]}×{cfg["defaultresheight"]}'
    client=''
    if app.game:
        m=re.search(r'\bClientVersion=(\d+)',read_small(app.game/'dota/steam.inf'))
        client=m[1] if m else ''
    return dict(mode=check,window=info,size=(w,h),client=client)


def quick_checks(app,context,display,settings,rec=None):
    rows=[display['mode'],('hint',display['window'])]
    add=rows.append
    client=display['client']
    if client:
        ok=client==str(app.data['client'])
        add(('ok' if ok else 'warn',f'游戏 {client} · 插件数据 {app.data["client"]}'+
             ('，版本一致。' if ok else '，版本不同，请核对插件与游戏更新。')))
    else:
        add(('hint','未找到游戏版本，检查 GSI 安装位置。'))
    w,h=display['size']
    if rec and rec.dark:
        add(('warn','画面近黑或纯色。切换到无边框，关闭遮挡，再次截取。'))
    if settings['profile'] is None and h and abs(w/h-16/9)>.065:
        add(('warn','非 16:9 画面需要校准所有常规商品。'))
    elif settings['profile'] and len(settings['profile'])!=settings['slots']:
        add(('warn','商品位置数量与栏数不符，请重新校准。'))
    else:
        add(('hint',f'当前 {settings["slots"]} 栏 · '+('已校准。' if settings['profile'] else '默认位置，适配 16:9。')))
    add(('ok' if app.live else 'hint','GSI　'+context['gsi']))
    if not context['hero']:
        add(('warn','还没有实战英雄。进入活动或在主面板选英雄。'))
    names=settings.get('shop_mode','icon')!='icon'
    if not settings['enabled']:
        add(('hint','关卡 OCR 已关闭，可手选关卡。'))
    if not names:
        add(('hint','商品仅匹配图标。想读品名，请切换为自动或名称优先。'))
    if names or settings['enabled']:
        if not which('powershell.exe'):
            add(('warn','未找到 Windows PowerShell，商品将仅匹配图标。'))
        elif rec and rec.error:
            add(('warn',rec.error))
        elif rec and rec.recognizer:
            add(('ok','OCR 引擎 '+rec.recognizer+' · 可用 '+rec.languages))
            if names and rec.checks:
                read=sum(ck.method not in ('','图标') for ck in rec.checks)
                add(('hint',f'名称参与 {read}/{len(rec.checks)} 栏。品名读不清时可单独校准。'))
        else:
            add(('hint','用「示例自检」检查关卡和商品。文字不清时仍会匹配图标。'))
    if not context['auto']:
        add(('warn','自动读屏已关闭。打开自动识别，或使用实战读屏快捷键。'))
    if not context['highlight']:
        add(('warn','商店高亮已关闭，请勾选并保存。'))
    add(('hint',f'实战星标 {context["watched"]} · 待买 {context["needed"]} · '+context['state']))
    if context['manual']:
        add(('warn','背包使用手动数据，请核对已购数量。'))
    if context['demo']:
        add(('warn','处于离线演示，真实对局接入前不会自动读屏。'))
    busy=unavailable(app.keymap,app.hotkeys.registered)
    count=sum(bool(app.keymap[k]) for k in GLOBAL)
    add(('warn','热键未注册　'+'、'.join(ACTIONS[k] for k in busy)+'。请更换组合。')
        if busy else ('ok',f'已注册 {count} 组全局快捷键。'))
    add(('hint','OBS　'+context['obs']+' · 请用游戏采集加插件浏览器源。'))
    return rows
