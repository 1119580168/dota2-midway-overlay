"""Read only pixels already displayed by the foreground Dota window."""
from dataclasses import dataclass
from pathlib import Path
import ctypes
from ctypes import wintypes
import os
from queue import Empty, SimpleQueue
from threading import Event, Thread

import numpy as np
from PIL import Image, ImageGrab

# Icon centers measured across 960x540 and 1600x900 client captures.
DEFAULT_PROFILE = [[x/960, 106/540, 38/960] for x in (253, 404, 555)]


@dataclass(frozen=True)
class ShopIcon:
    item: str
    slot: int
    box: tuple[int,int,int,int]  # Client pixels, never compressed after a partial scan.
    kind: str = 'offer'


@dataclass(frozen=True)
class Recognition:
    items: tuple[str, ...] | None
    message: str
    partial: bool = False
    icons: tuple[ShopIcon, ...] = ()
    viewport: tuple[int,int] | None = None


def thumbnail(im):
    return np.asarray(im.resize((24,16),Image.Resampling.BILINEAR).convert('RGB'), dtype=np.float32)/255


class Matcher:
    def __init__(self, icon_dir, item_ids, catalogue=None):
        self.catalogue=catalogue
        self.templates = {}
        for item in item_ids:
            path = Path(icon_dir)/(item+'.png')
            if not path.is_file():
                continue
            with Image.open(path) as source:
                asset = source.convert('RGBA')
                bg = Image.new('RGBA',asset.size,(15,12,20,255))
                bg.alpha_composite(asset)
                self.templates[item] = thumbnail(bg)
        self._candidate_cache = {}

    def _inputs(self, candidates):
        keys = tuple(sorted(set(candidates) & self.templates.keys()))
        if keys not in self._candidate_cache:
            if len(self._candidate_cache) > 8:
                self._candidate_cache.clear()
            self._candidate_cache[keys] = np.stack([self.templates[key] for key in keys]) if keys else None
        return keys, self._candidate_cache[keys]

    def _small_icons(self,image,slot,kind,cx,cy,unit,expected,blocked):
        """Search the icon strip vertically. Affixes change the spacing between purchases."""
        expected=set(expected) & self.templates.keys()
        if not expected or unit<.55:
            return []
        x0,y0=round(cx-18*unit),round(cy+37*unit)
        x1=x0+round(37*unit)
        y1=min(image.height,round(cy+(190 if kind=='limited' else 315)*unit))
        if x0<0 or x1>image.width or y1-y0<23*unit:
            return []
        strip=image.crop((x0,y0,x1,y1)).resize((37,round((y1-y0)/unit)),Image.Resampling.BILINEAR)
        pixels=np.asarray(strip.convert('RGB'),dtype=np.float32)/255
        # Test a sparse 8 x 5 sample first, then verify against the full icon atlas.
        sy=((np.arange(1,16,3)+.5)*22/16).astype(int)
        sx=((np.arange(1,24,3)+.5)*31/24).astype(int)
        ys=np.arange(strip.height-21)[:,None]+sy
        windows=pixels[ys[:,:,None],sx[None,None,:]+np.arange(1,6)[:,None,None,None]]
        keys,atlas=self._inputs(self.templates)
        found=[]
        for key in sorted(expected):
            ref=self.templates[key]
            diff=windows-ref[1::3,1::3]
            errors=np.mean(diff*diff,axis=(2,3,4))
            # Some recipes sell two copies of the same part.
            for _ in range(1 if kind=='limited' else 4):
                dx,y=np.unravel_index(errors.argmin(),errors.shape)
                if errors[dx,y]>.145**2:
                    break
                errors[:,max(0,y-20):y+21]=np.inf
                best=None
                for left in range(dx,dx+3):
                    for top in range(max(0,y-1),min(y+2,strip.height-21)):
                        patch=thumbnail(strip.crop((left,top,left+31,top+22)))
                        error=float(np.mean((ref-patch)**2))
                        if best is None or error<best[0]:
                            best=(error,left,top,patch)
                error,left,top,patch=best
                if error>.113**2:
                    continue
                scores=np.sqrt(np.mean((atlas-patch)**2,axis=(1,2,3)))
                first,second=np.argsort(scores)[:2]
                if keys[first]!=key or scores[second]-scores[first]<.025:
                    continue
                box=(x0+round(left*unit),y0+round(top*unit),
                     x0+round((left+31)*unit),y0+round((top+22)*unit))
                if blocked and box[0]<blocked[2] and box[2]>blocked[0] and box[1]<blocked[3] and box[3]>blocked[1]:
                    continue
                found.append(ShopIcon(key,slot,box,kind))
        return sorted(found,key=lambda hit:hit.box[1])

    def scan(self, image, profile, candidates, max_error=.120, min_gap=.023, *, partial=False,
             blocked=None, wanted=()):
        keys, db = self._inputs(candidates)
        if db is None or len(db) < 2:
            return Recognition(None,'此英雄缺少可用图标')
        width, height = image.size
        if profile is None:
            if abs(width/height-16/9) > .065:
                return Recognition(None,'游戏窗口比例不同，请校准商店')
            profile = DEFAULT_PROFILE
        results = []
        icons=[]
        occluded = 0
        for slot,(rx, ry, rw) in enumerate(profile):
            x, y, w = rx*width, ry*height, rw*width
            if blocked:
                left,top,right,bottom=blocked
                if x+w/2>left and x-w/2<right and y+w*.36>top and y-w*.36<bottom:
                    occluded += 1
                    continue
            # Allow small center and size changes introduced by UI scaling.
            patches = []
            for size in (.94,1,1.06):
                half = w*size/2
                vertical = w*size*.34
                for dx,dy in ((0,0),(-.065,0),(.065,0),(-.13,0),(.13,0),(0,-.09),(0,.09)):
                    px,py = x+dx*w,y+dy*w
                    crop = image.crop((round(px-half),round(py-vertical),round(px+half),round(py+vertical)))
                    patches.append(thumbnail(crop))
            scores = np.full(len(keys), np.inf, dtype=np.float32)
            for patch in patches:
                error = np.sqrt(np.mean((db-patch) ** 2,axis=(1,2,3)))
                scores = np.minimum(scores,error)
            first, second = np.argsort(scores)[:2]
            best, runner = float(scores[first]), float(scores[second])
            if best > max_error or runner-best < min_gap:
                if partial:
                    continue
                return Recognition(None, '商店未打开或图标不清晰，请用截图校准')
            results.append(keys[first])
            box=(round(x-w/2),round(y-w*.34),round(x+w/2),round(y+w*.34))
            icons.append(ShopIcon(keys[first],slot,box))
        total = len(profile)
        if results and (len(results)==total or partial) and wanted and self.catalogue:
            wanted=set(wanted)
            for offer in tuple(icons):
                rx,ry,rw=profile[offer.slot]
                unit=rw*width/38
                recipes=self.catalogue['items'][offer.item].get('recipes',())
                parts={key for recipe in recipes for key in recipe['parts']}
                icons.extend(self._small_icons(image,offer.slot,'part',rx*width-47.5*unit,
                                               ry*height,unit,parts & wanted,blocked))
            rx,ry,rw=profile[-1]
            unit=rw*width/38
            specials=wanted.intersection(self.catalogue['limited'])
            icons.extend(self._small_icons(image,total,'limited',rx*width+108*unit,
                                           ry*height,unit,specials,blocked))
        if len(results)==total:
            return Recognition(tuple(results),f'画面确认 {total} 个装备栏',False,tuple(icons),image.size)
        reason = f' · {occluded} 栏被悬浮窗遮挡' if occluded else ' · 有图标未确认'
        if results and partial:
            return Recognition(tuple(results),f'画面确认 {len(results)}/{total} 栏'+reason,True,tuple(icons),image.size)
        return Recognition(None,'当前商店未完整识别'+reason)


def dpi_aware():
    if os.name == 'nt':
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            ctypes.windll.user32.SetProcessDPIAware()


def foreground_dota_rect():
    if os.name != 'nt':
        return None
    user32, kernel32 = ctypes.WinDLL('user32'), ctypes.WinDLL('kernel32')
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND,ctypes.POINTER(wintypes.DWORD))
    user32.GetClientRect.argtypes = (wintypes.HWND,ctypes.POINTER(wintypes.RECT))
    user32.ClientToScreen.argtypes = (wintypes.HWND,ctypes.POINTER(wintypes.POINT))
    kernel32.OpenProcess.argtypes = (wintypes.DWORD,wintypes.BOOL,wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if not hwnd or not user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid)):
        return None
    process = kernel32.OpenProcess(0x1000,False,pid.value)
    if not process:
        return None
    try:
        size = wintypes.DWORD(1024)
        name = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(process,0,name,ctypes.byref(size)) or Path(name.value).name.lower()!='dota2.exe':
            return None
    finally:
        kernel32.CloseHandle(process)
    client = wintypes.RECT()
    origin = wintypes.POINT()
    if not user32.GetClientRect(hwnd,ctypes.byref(client)) or not user32.ClientToScreen(hwnd,ctypes.byref(origin)):
        return None
    if client.right < 320 or client.bottom < 240:
        return None
    return (origin.x,origin.y,origin.x+client.right,origin.y+client.bottom)


def grab_player_view(box):
    return ImageGrab.grab(bbox=box, all_screens=True)


class OverlayHotkeys:
    SCAN = 0x77  # F8
    RECOVER = 0x78  # F9
    HIDE = 0x79  # F10
    KEYS = (SCAN, RECOVER, HIDE)

    def __init__(self):
        self.events=SimpleQueue()
        self.registered=frozenset(self.KEYS)
        self.fallback_down=set()
        self.stop=Event()
        self.worker=None
        if os.name=='nt':
            self.worker=Thread(target=self._listen,daemon=True,name='overlay-hotkeys')
            self.worker.start()

    def _listen(self):
        user32=ctypes.windll.user32
        modifiers=0x4000 | 0x02 | 0x01  # No repeat, Ctrl, Alt.
        self.registered=frozenset(
            key for key in self.KEYS if user32.RegisterHotKey(None,key,modifiers,key)
        )
        try:
            message=wintypes.MSG()
            while not self.stop.is_set():
                while user32.PeekMessageW(ctypes.byref(message),None,0x0312,0x0312,1):
                    self.events.put(int(message.wParam))
                self.stop.wait(.025)
        finally:
            for key in self.registered:
                user32.UnregisterHotKey(None,key)

    def take(self):
        pressed=set()
        try:
            while True:
                pressed.add(self.events.get_nowait())
        except Empty:
            pass
        unregistered=set(self.KEYS)-self.registered
        if unregistered:
            down=ctypes.windll.user32.GetAsyncKeyState
            ctrl_alt=down(0x11)&0x8000 and down(0x12)&0x8000
            fallback={key for key in unregistered if ctrl_alt and down(key)&0x8000}
            pressed.update(fallback-self.fallback_down)
            self.fallback_down=fallback
        return pressed

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(timeout=1)


def set_click_through(hwnd, enabled):
    if os.name != 'nt':
        return
    user32 = ctypes.WinDLL('user32')
    user32.GetAncestor.argtypes = (wintypes.HWND,wintypes.UINT)
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = (wintypes.HWND,ctypes.c_int)
    user32.SetWindowLongW.argtypes = (wintypes.HWND,ctypes.c_int,ctypes.c_long)
    outer = user32.GetAncestor(hwnd,2) or hwnd
    style = user32.GetWindowLongW(outer,-20)
    # Only the interactive, frameless panel belongs in the app switcher.
    passive=0x20 | 0x08000000 | 0x80  # TRANSPARENT | NOACTIVATE | TOOLWINDOW
    app_window=0x40000  # WS_EX_APPWINDOW
    style=(style|passive)&~app_window if enabled else (style&~passive)|app_window
    user32.SetWindowLongW(outer,-20,style)

