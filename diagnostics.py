"""Isolated replay of a visible shop. No disk, clipboard, OBS or match writes here."""
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty
from time import monotonic

from PIL import Image, ImageOps

from gsi import config_path, FRESH_FOR, PORT
from model import ShopModel
from roundocr import RoundOcr, RoundReading, valid_region
from shortcuts import GLOBAL
from screen import Matcher, Recognition, valid_profile
from souvenirs import RelicMatcher

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT/'tests/fixtures/shop.png'
SAMPLE_TARGETS = {'item_sange': ('item_sange',),
                  'item_ogre_axe': ('item_black_king_bar',)}
LANGUAGES = {'系统默认': 'auto', '中文': 'zh', '英文': 'en'}
SOURCES = ('示例', '截图', '游戏')
OCR_ERRORS = (OSError, Empty, ValueError, IndexError)


def load_picture(path):
    with Image.open(path) as f:
        if f.format not in ('PNG','JPEG','WEBP','BMP') or f.width*f.height>36000000:
            raise ValueError('请使用不超过 3600 万像素的游戏截图')
        if min(f.size)<220 or f.width<320:
            raise ValueError('截图过小，请导入完整游戏画面')
        return ImageOps.exif_transpose(f).convert('RGB')


def sample_picture():
    """Pair the existing shop fixture with our native-resolution, known 1-2 header."""
    picture=load_picture(SAMPLE).resize((1600,900),Image.Resampling.BICUBIC)
    with Image.open(ROOT/'tests/native-backstage-header.png') as header:
        picture.paste(header,(624,0))
    return picture


def clean_regions(value):
    if not isinstance(value,dict):
        return {}
    return {k:list(v) for k,v in value.items() if k in ('title','next') and valid_region(v)}


def position(box, width, height, *, icon=False):
    """Convert a drag in client pixels to a normalized crop; a click uses HUD height."""
    x,y,r,b=box
    if width<1 or height<1 or min(x,r,y,b)<0 or max(x,r)>width or max(y,b)>height:
        raise ValueError('请在画面内选取')
    if icon:
        w=abs(r-x) if abs(r-x)>5 else 38*height/540
        cx,cy=(x+r)/2,(y+b)/2
        if not .009<=w/width<=.16 or not w/2<=cx<=width-w/2 or not .34*w<=cy<=height-.34*w:
            raise ValueError('请沿单个商品图标的边缘框选')
        return [cx/width,cy/height,w/width]
    region=[min(x,r)/width,min(y,b)/height,max(x,r)/width,max(y,b)/height]
    if not valid_region(region):
        raise ValueError('请拖框选中一行完整的关卡文字')
    return region


def profile_issue(profile, slots):
    if profile is None and slots==3:
        return ''
    if not valid_profile(profile,slots):
        return f'请按从左到右的顺序校准 {slots} 个常规商品'
    return ''


def highlights(result,targets):
    """The live HUD and the offline preview must use the same item/route rule."""
    return [(i,i.item in targets[i.item]) for i in result.icons if targets.get(i.item)]


def scan_shop(matcher, image, profile, slots, candidates, blocked, wanted,
              reading, manual=False, checks=None):
    if reading.phase=='combat' and checks is None:
        return Recognition(None,'战斗中 · 商店识别待机')
    problem=profile_issue(profile,slots)
    if problem:
        return Recognition(None,problem)
    return matcher.scan(image,profile,candidates,
                        partial=manual or reading.phase=='backstage',
                        blocked=blocked,wanted=wanted,checks=checks)


def ocr_failure(exc):
    if isinstance(exc,Empty):
        return 'OCR 超时，请重试或缩小取字区域'
    if isinstance(exc,FileNotFoundError):
        return '未找到 Windows PowerShell，请检查系统组件'
    if isinstance(exc,PermissionError):
        return '系统拒绝启动 OCR，请检查系统或组织策略'
    if isinstance(exc,OSError) and str(exc).startswith(('没有匹配','OCR 助手','Windows OCR')):
        return str(exc)
    return 'OCR 不可用，请检查 Windows 文字识别组件和 PowerShell'


@dataclass
class Replay:
    result: Recognition = field(default_factory=lambda:Recognition(None,'未识别'))
    reading: RoundReading = field(default_factory=lambda:RoundReading(None,'unknown'))
    trace: dict = field(default_factory=lambda:{'title':[],'next':[]})
    checks: list = field(default_factory=list)
    matches: list = field(default_factory=list)
    recognizer: str = ''
    languages: str = ''
    error: str = ''
    warnings: list = field(default_factory=list)
    candidates: int = 0
    dark: bool = False
    relics: tuple[str,...] = ()


def inspect_frame(data, picture, *, hero, slots, profile, regions, language,
                  targets, blocked=None, enabled=True, ocr_factory=RoundOcr):
    """Always test pixels independently, including a combat false positive."""
    rec=Replay()
    brightness=picture.convert('L').resize((64,36))
    low,high=brightness.getextrema()
    rec.dark=high<15 or high-low<6
    if rec.dark:
        rec.warnings.append('画面近黑或纯色。切到无边框模式，确认游戏未被遮挡后重拍。')
    if hero not in data['heroes']:
        rec.result=Recognition(None,'先在诊断窗口中选择截图对应的英雄')
    else:
        pool=data['heroes'][hero]
        rec.relics=RelicMatcher(ROOT/'assets',data['relicDetails']).scan(
            picture,pool['relic']+pool['flex'],blocked) or ()
        candidates=pool['normal']+pool['antique']+ShopModel(data).intermediate(pool)
        matcher=Matcher(ROOT/'assets',data['items'],data)
        rec.candidates=len(set(candidates)&matcher.templates.keys())
        rec.result=scan_shop(matcher,picture,profile,slots,candidates,blocked,targets,
                             rec.reading,True,rec.checks)
        rec.matches=highlights(rec.result,targets)
        if not rec.checks:
            rec.warnings.append(rec.result.message)
        if any(c.status=='被遮挡' for c in rec.checks):
            rec.warnings.append('悬浮窗盖住了商品。移到另一侧或副屏，重新抓取。')
        if any(c.status not in ('通过','被遮挡') for c in rec.checks):
            rec.warnings.append('核对英雄和栏数。移开提示框，框住成品图标，避开价格与边框。')
    if enabled and not rec.dark:
        engine=None
        try:
            engine=ocr_factory(ROOT/'round-ocr.ps1',language)
            rec.recognizer=engine.recognizer
            rec.languages=engine.languages
            rec.reading=engine.read_round(picture,regions,rec.trace)
        except OCR_ERRORS as exc:
            rec.error=ocr_failure(exc)
        finally:
            if engine:
                engine.close()
    if rec.error:
        rec.warnings.append(rec.error+'。可关掉关卡 OCR，手动选择关卡，商品仍可单独识别。')
    elif enabled and not rec.dark:
        if rec.reading.phase=='unknown':
            rec.warnings.append('未读出标题。检查识别语言，或框选顶部「后台」字样。')
        elif rec.reading.phase=='combat':
            rec.warnings.append('读到战斗标题，实战会暂停商店识别。若判错，请重新框选标题或关闭关卡 OCR。')
        elif not rec.reading.stage:
            rec.warnings.append('读到后台，未确定上一关。可框选「接下来」一行，或在局内数据里手填。')
    if rec.result.items and not rec.matches:
        rec.warnings.append('没有待买的星标目标。先给当前英雄的成品加星，再核对背包。'
                            if not targets else '本次未命中。核对所选配方分支、已购数量和商品下方的可购小件。')
    return rec


def connection(app):
    if app.receiver_error or not app.receiver:
        return '接收端口不可用，请检查是否重复启动'
    if app.live:
        return '已接入当前对局'
    if app.game and config_path(app.game).is_file():
        try:
            cfg=config_path(app.game).read_text('utf-8-sig')
            if app.settings['token'] not in cfg or f'127.0.0.1:{PORT}/' not in cfg:
                return '配置不匹配，请重新安装 GSI 配置'
        except (OSError,UnicodeError):
            return '配置读取失败，请检查文件权限'
        snap,count=app.receiver.get()
        if snap and monotonic()-snap.timestamp<FRESH_FOR:
            return '有数据，未确认活动或英雄'
        return '未收到近期数据，请检查启动参数和对局状态'
    return '未找到配置，请到设置安装 GSI 并添加启动参数'


def live_context(app):
    v=app.view
    v.update_obs_status()
    hero=app.current_hero()
    watched=list(app.watched_here())
    available=v.route_targets() if hero else {}
    state='未取得稳定的商品坐标'
    frame=app.shop_capture
    if v.mode=='hidden':
        state='悬浮窗已隐藏，按 '+app.shortcut('hide')+' 恢复'
    elif not v.highlight_shop.get():
        state='未开启商店高亮'
    elif not watched:
        state='当前英雄未关注成品'
    elif not available:
        state='当前关注目标已购齐'
    elif not v.game_active:
        state='切回游戏前台后才会绘制'
    elif frame and v.last_rect:
        x,y,r,b=v.last_rect
        if frame.viewport!=(r-x,b-y):
            state='游戏窗口尺寸变化，需重新扫描'
        elif frame.items!=app.parts_shelf():
            state='等待相同商品连续确认'
        else:
            state=f'已绘制 {len(v.highlights.current[1])} 个框' if v.highlights.current else '没有可绘制的商品命中'
    book=app.souvenirs
    feed='未收到个人物品栏' if book.gsi is None else f'上报 {len(book.gsi)} 件纪念品'
    if not book.gsi and getattr(app.live,'souvenir_activator',False):
        feed='仅有纪念品激活器，未报明细'
    detail=f'GSI {feed} · {book.source} · 持有 {len(book.held)} 件'
    return dict(hero=hero or '',gsi=connection(app),souvenirs=detail,watched=len(watched),needed=len(available),
                auto=app.auto_scan.get(),highlight=v.highlight_shop.get(),state=state,
                manual=app.manual_inventory.get(),mode=v.mode,obs=v.obs_status.get(),
                hud_only=v.shop_only.get(),ocr_failed=app.ocr_unavailable,ocr_note=app.ocr_note or '上次 OCR 异常',
                demo=app.round_source=='演示',hotkeys=len(app.hotkeys.registered),
                key_total=sum(bool(app.keymap[k]) for k in GLOBAL),
                dpi=round(100*v.zoom))


def public_report(data, context, source, size, hero, settings, rec):
    """Deliberately whitelist fields. No OCR transcript, file path or account identifiers."""
    yn=lambda b:'开' if b else '关'
    hero_label=lambda h:data['heroes'].get(h,{}).get('name','未选择')
    lines=[f'迷乱奇境商店悬浮窗 v1.3.1 · 数据 {data["client"]} / {data["build"]}',
           f'来源 {source} · {size[0]}×{size[1]} · 面板 {context["dpi"]}% · 注册热键 {context["hotkeys"]}/{context.get("key_total",4)}',
           f'实战英雄 {hero_label(context["hero"])} · GSI {context["gsi"]} · OBS {context["obs"]}',
           f'纪念品 {context.get("souvenirs","未连接")} · 测试画面 {len(rec.relics)} 件',
           f'自动识别 {yn(context["auto"])} · 高亮 {yn(context["highlight"])} · 手动背包 {yn(context["manual"])} · 仅商店 {yn(context["hud_only"])}',
           f'实战星标 {context["watched"]} · 目标 {context["needed"]} · {context["state"]}',
           f'测试英雄 {hero_label(hero)} · {settings["slots"]} 栏 · 图标校准 {yn(settings["profile"] is not None)} · 文字校准 {len(settings["regions"])} 处',
           f'关卡 OCR {yn(settings["enabled"])} · 语言 {settings["language"]} · 引擎 {rec.recognizer or "—"} · 可用 {rec.languages or "—"}',
           f'判定 {rec.reading.phase} · 已完成 {rec.reading.stage or "未确定"} · 商品 {len(rec.result.items or ())} · 预计高亮 {len(rec.matches)}']
    for ck in rec.checks:
        label=data['items'].get(ck.best,{}).get('name','—')
        lines.append(f'栏 {ck.slot+1}　{label}　{ck.status}　误差 {ck.error:.3f}　差距 {ck.gap:.3f}')
    if context.get('ocr_failed'):
        lines.append('实战 OCR 异常，请重新保存设置后再试')
    return '\n'.join(lines+rec.warnings)
