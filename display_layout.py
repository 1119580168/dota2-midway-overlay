"""Physical Windows monitor coordinates and DPI-independent overlay placement."""
from dataclasses import dataclass
import ctypes
from ctypes import wintypes as wt
import os

PANEL_SIZE = (424, 660)
SCALES = (0, 75, 100, 125, 150, 175, 200, 225, 250)


def preference(value):
    return value if type(value) is int and value in SCALES else 0


def resolution_scale(width, height):
    # 1080p = 1, 1440p = 1.25, 2160p = 2. Keep ultrawide and portrait usable.
    ratio = min(max(width, height) / 1920, min(width, height) / 1080)
    return min(2.5, max(1, round(ratio * 4) / 4))


@dataclass(frozen=True)
class Monitor:
    name: str
    bounds: tuple[int, int, int, int]
    work: tuple[int, int, int, int]
    dpi: int = 96
    primary: bool = False

    @property
    def resolution(self):
        l, t, r, b = self.bounds
        return r-l, b-t

    @property
    def auto(self):
        return min(2.5, max(self.dpi / 96, resolution_scale(*self.resolution)))

    def fit(self, size, zoom, *, margin=0):
        l, t, r, b = self.work
        return min(zoom, (r-l-margin)/size[0], (b-t-margin)/size[1])

    def panel_scale(self, percent):
        return self.fit(PANEL_SIZE, percent / 100 or self.auto, margin=8)

    def clamp(self, x, y, w, h):
        l, t, r, b = self.work
        return max(l, min(round(x), r-w)), max(t, min(round(y), b-h))

    def anchor(self, x, y):
        l, t, r, b = self.work
        return dict(device=self.name, x=(x-l)/(r-l), y=(y-t)/(b-t))

    def restore(self, anchor, size):
        l, t, r, b = self.work
        return self.clamp(l+anchor['x']*(r-l), t+anchor['y']*(b-t), *size)

    def center(self, width, height, *, caption=0):
        l, t, r, b = self.work
        return ((l+r-width)//2, (t+b-height-caption)//2)


def anchor_screen(screens, anchor):
    if isinstance(anchor, dict) and all(type(anchor.get(k)) in (int, float)
            and 0 <= anchor[k] <= 1 for k in ('x', 'y')):
        return next((s for s in screens if s.name == anchor.get('device')), None)
    return None


def at_point(screens, x, y):
    def distance(s):
        l, t, r, b = s.bounds
        return max(l-x, 0, x-r+1)**2 + max(t-y, 0, y-b+1)**2
    return min(screens, key=distance)


def for_rect(screens, rect):
    x, y, right, bottom = rect
    def overlap(s):
        l, t, r, b = s.bounds
        return max(0, min(right, r)-max(x, l))*max(0, min(bottom, b)-max(y, t))
    return max(screens, key=overlap)


def monitors(root):
    """Primary first. Work areas exclude the taskbar, including on secondary displays."""
    results = []
    if os.name == 'nt':
        class MonitorInfo(ctypes.Structure):
            _fields_ = [('size', wt.DWORD), ('bounds', wt.RECT), ('work', wt.RECT),
                        ('flags', wt.DWORD), ('device', wt.WCHAR*32)]

        def rect(r):
            return r.left, r.top, r.right, r.bottom

        user = ctypes.WinDLL('user32')
        info = user.GetMonitorInfoW
        info.argtypes = wt.HANDLE, ctypes.POINTER(MonitorInfo)
        try:
            get_dpi = ctypes.WinDLL('shcore').GetDpiForMonitor
            get_dpi.argtypes = wt.HANDLE, ctypes.c_int, ctypes.POINTER(wt.UINT), ctypes.POINTER(wt.UINT)
        except (OSError, AttributeError):
            get_dpi = None
        callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

        @callback
        def collect(handle, dc, bounds, user_data):
            m = MonitorInfo(ctypes.sizeof(MonitorInfo))
            if info(handle, ctypes.byref(m)):
                x, y = wt.UINT(), wt.UINT()
                dpi = 96
                if get_dpi and get_dpi(handle, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                    dpi = x.value
                if m.work.right > m.work.left and m.work.bottom > m.work.top:
                    results.append(Monitor(m.device, rect(m.bounds), rect(m.work), dpi, bool(m.flags & 1)))
            return True

        enum = user.EnumDisplayMonitors
        enum.argtypes = wt.HDC, ctypes.POINTER(wt.RECT), callback, wt.LPARAM
        if enum(None, None, collect, 0) and results:
            return tuple(sorted(results, key=lambda s: (not s.primary, s.bounds)))
    bounds = (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    return (Monitor('primary', bounds, bounds, round(root.winfo_fpixels('1i')), True),)
