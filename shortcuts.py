"""User-selected application commands. Windows only reserves the enabled global chords."""
import ctypes
from ctypes import wintypes
import os
from queue import Empty, SimpleQueue
from threading import Event, Thread

GLOBAL=('diagnose','scan','recover','hide','auto','highlight')
LOCAL=('search','sample','retry')
ACTIONS=dict(diagnose='识别诊断与截图',scan='实战读取商店',recover='面板与实战切换',hide='隐藏与恢复',
             auto='开关自动识别',highlight='开关商店高亮',search='面板内搜索',sample='诊断内示例自检',retry='诊断内重新识别')
DEFAULT=dict(diagnose='Ctrl+Alt+F7',scan='Ctrl+Alt+F8',recover='Ctrl+Alt+F9',hide='Ctrl+Alt+F10',
             auto='',highlight='',search='Ctrl+F',sample='F5',retry='Ctrl+R')
MODIFIERS={'':0,'Ctrl':2,'Alt':1,'Shift':4,'Ctrl+Alt':3,'Ctrl+Shift':6,'Alt+Shift':5,'Ctrl+Alt+Shift':7}
KEYS={**{f'F{i}':111+i for i in range(1,12)},
      **{k:ord(k) for k in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'},
      **{f'Num{i}':96+i for i in range(10)},
      'Home':36,'End':35,'Insert':45,'PageUp':33,'PageDown':34}
IDS=dict(zip(GLOBAL,range(0x76,0x76+len(GLOBAL))))


def split(chord):
    mod,_,key=chord.rpartition('+')
    return mod,key


def validate(mapping):
    seen={}
    for name,label in ACTIONS.items():
        chord=mapping.get(name)
        if chord=='':
            if name in ('recover','hide'):
                raise ValueError(f'请给「{label}」保留快捷键，便于找回窗口。')
            continue
        if not isinstance(chord,str):
            raise ValueError('快捷键格式无效')
        mod,key=split(chord)
        if mod not in MODIFIERS or key not in KEYS or chord.startswith('+'):
            raise ValueError('请选择可用的按键组合')
        if not mod and not (key.startswith('F') and key[1:].isdigit()):
            raise ValueError(f'「{label}」请加修饰键，或使用 F1 至 F11。')
        if mod=='Shift' and key.isalnum() and len(key)==1:
            raise ValueError('字母或数字只配 Shift 会影响打字，请加入 Ctrl 或 Alt。')
        if chord in ('Alt+F4','Ctrl+F4','Ctrl+Alt+End','Ctrl+Insert','Shift+Insert'):
            raise ValueError(f'{chord} 是常用系统快捷键，请换一个。')
        if chord in seen:
            raise ValueError(f'「{seen[chord]}」和「{label}」都用了 {chord}，请修改其中一个。')
        seen[chord]=label


def from_settings(stored):
    if not isinstance(stored,dict):
        return DEFAULT.copy()
    mapping={k:stored.get(k,v) for k,v in DEFAULT.items()}
    try:
        validate(mapping)
    except ValueError:
        return DEFAULT.copy()
    return mapping


def label(mapping,name):
    return mapping.get(name,DEFAULT[name]) or '未绑定'


def local_action(event,mapping,allowed):
    # Tk for Windows reports Num Lock as Mod1 (0x8), and Alt separately.
    alt=0x20000 if os.name=='nt' else 8
    mods=(2 if event.state&4 else 0)|(1 if event.state&alt else 0)|(4 if event.state&1 else 0)
    for action in allowed:
        mod,key=split(mapping[action])
        if key and MODIFIERS[mod]==mods and KEYS[key]==event.keycode:
            return action
    return None


class OverlayHotkeys:
    DEBUG,SCAN,RECOVER,HIDE,AUTO,HIGHLIGHT=IDS.values()
    KEYS=tuple(IDS[k] for k in GLOBAL if DEFAULT[k])

    def __init__(self,mapping=None):
        self.mapping=from_settings(mapping)
        self.bindings={IDS[k]:(MODIFIERS[m],KEYS[v]) for k in GLOBAL if self.mapping[k]
                       for m,v in [split(self.mapping[k])]}
        self.events=SimpleQueue()
        self.stop=Event()
        self.ready=Event()
        self.registered=frozenset()
        self.worker=None
        if os.name=='nt' and self.bindings:
            self.worker=Thread(target=self._listen,daemon=True,name='overlay-hotkeys')
            self.worker.start()
            self.ready.wait(timeout=1)
        elif os.name!='nt':
            self.registered=frozenset(self.bindings)

    def _listen(self):
        user32=ctypes.windll.user32
        try:
            self.registered=frozenset(k for k,(mod,vk) in self.bindings.items()
                                      if user32.RegisterHotKey(None,k,0x4000|mod,vk))
            self.ready.set()
            msg=wintypes.MSG()
            while not self.stop.is_set():
                while user32.PeekMessageW(ctypes.byref(msg),None,0x0312,0x0312,1):
                    if msg.wParam in self.registered:
                        self.events.put(int(msg.wParam))
                self.stop.wait(.025)
        finally:
            self.ready.set()
            for key in self.registered:
                user32.UnregisterHotKey(None,key)

    def take(self):
        pressed=set()
        try:
            while True:
                pressed.add(self.events.get_nowait())
        except Empty:
            return pressed

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(timeout=1)


def unavailable(mapping,registered):
    return [key for key in GLOBAL if mapping[key] and IDS[key] not in registered]
