"""Resolve the last completed round from the game's visible header."""
import base64
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from queue import Queue
import re
import subprocess
from threading import Thread
import unicodedata

import numpy as np

from PIL import Image, ImageOps

STAGES = ('1-1', '1-2', '1-3', '第一幕终章', '杂耍 1', '2-1', '2-2',
          '2-3', '第二幕终章', '杂耍 2', '3-1', '3-2', '3-3', '盛大终场')
ALIASES = {
    '舞台1终章':'第一幕终章', '第1关终章':'第一幕终章', '第一幕终章':'第一幕终章',
    '第2关终章':'第二幕终章', '第二幕终章':'第二幕终章',
    'stage1finale':'第一幕终章', 'stage2finale':'第二幕终章',
    'side1':'杂耍 1', 'sideshow1':'杂耍 1', '杂耍表演1':'杂耍 1', '杂耍1':'杂耍 1',
    'side2':'杂耍 2', 'sideshow2':'杂耍 2', '杂耍表演2':'杂耍 2', '杂耍2':'杂耍 2',
    '盛大终场':'盛大终场','grandfinale':'盛大终场','安可':'安可','encore':'安可'
}


@dataclass(frozen=True)
class RoundReading:
    stage: str | None
    phase: str
    active: str | None = None


def compact(text):
    normalized = unicodedata.normalize('NFKC',text).lower().translate(str.maketrans({
        '關':'关','後':'后','臺':'台','場':'场','終':'终','雜':'杂','－':'-','—':'-','–':'-','−':'-','·':'-','．':'-',
    }))
    return re.sub(r'[\s:：,，.]','',normalized)


def stage_number(text, allow_bare=False):
    value=compact(text)
    for alias,stage in ALIASES.items():
        if alias in value:
            return stage
    finale=re.search(r'第([12一二])关.{0,3}章',value)
    if finale:
        return '第一幕终章' if finale[1] in '1一' else '第二幕终章'
    pattern = r'(?:关卡|stage)([123])[-一]?([123])(?![0-9])'
    match=re.search(pattern,value)
    if not match and allow_bare:
        match=re.search(r'([123])[-一]([123])$',value)
    return f'{match[1]}-{match[2]}' if match else None


def parse_round(top, upcoming):
    mode=compact(top)
    if '后台' in mode or 'backstage' in mode:
        announced=stage_number(upcoming,allow_bare=True)
        return RoundReading(previous(announced),'backstage')
    active=stage_number(top)
    if active:
        return RoundReading(previous(active),'combat',active)
    return RoundReading(None,'unknown')


def previous(stage):
    if stage=='安可':
        return STAGES[-1]
    if stage in STAGES:
        index=STAGES.index(stage)
        return STAGES[index-1] if index else None
    return None


@lru_cache(maxsize=1)
def _phase_marks():
    """Tiny 720p title and star samples. These convey no round numbers."""
    marks=[]
    for name,x,y,phase in (('backstage',57,12,'backstage'),('countdown',61,1,'backstage'),
                           ('star',96,42,'combat')):
        file=Path(__file__).resolve().parent/'tests'/'fixtures'/('phase-'+name+'.png')
        if not file.exists():
            continue
        with Image.open(file) as im:
            sample=np.asarray(im.convert('L'),dtype=np.float32)
        sample=sample-sample.mean()
        marks.append((x,y,sample/max(1.,float(np.linalg.norm(sample))),phase))
    return marks


def hud_phase(image):
    """Fallback for unreadable timers. A miss leaves the current mode alone."""
    w,h=image.size
    if h<480 or w<h:
        return 'unknown'
    s=h/720
    crop=image.crop((round(w/2-80*s),0,round(w/2+80*s),round(88*s)))
    panel=np.asarray(crop.convert('L').resize((160,88),Image.Resampling.BILINEAR),dtype=np.float32)
    for x,y,mark,phase in _phase_marks():
        rows,cols=mark.shape
        # Different aspect ratios and HUD scales round the alignment by a pixel.
        region=panel[max(0,y-2):y+rows+2,x-2:x+cols+2]
        samples=np.lib.stride_tricks.sliding_window_view(region,mark.shape)
        centered=samples-samples.mean(axis=(-2,-1),keepdims=True)
        norm=np.linalg.norm(centered,axis=(-2,-1))
        scores=np.einsum('ijmn,mn->ij',centered,mark)/np.maximum(1.,norm)
        if scores.max()>=.72:
            return phase
    return 'unknown'


def valid_region(box):
    return (isinstance(box, (list,tuple)) and len(box)==4 and
            all(type(n) in (int,float) and 0<=n<=1 for n in box) and
            .018 <= box[2]-box[0] <= .55 and .006 <= box[3]-box[1] <= .22)


DEFAULT_REGIONS = {'title': (.445,0,.555,.046), 'next': (.429,.059,.571,.080)}


def header_crops(image, regions=None):
    width,height=image.size
    def crop(rect, scale, style='gray'):
        source=image.crop(tuple(round(scale*axis) for scale,axis in zip(
            rect,(width,height,width,height)
        ))).convert('RGB')
        border=14
        if style=='gold':
            red,green,blue=np.asarray(source,dtype=np.int16).transpose(2,0,1)
            ink=np.clip((red-88)*2,0,255)*(red-blue>10)*(green-blue>4)
            part=Image.fromarray((255-ink).astype(np.uint8))
        elif style=='small text':
            red=np.asarray(source.getchannel('R'),dtype=np.int16)
            ink=np.clip((red-95)*5,0,255)
            part=Image.fromarray((255-ink).astype(np.uint8))
            border=20
        else:
            part=ImageOps.invert(ImageOps.autocontrast(source.convert('L')))
        scale=min(scale, (2450-2*border)/max(1,part.width,part.height))
        resized=part.resize((max(1,round(part.width*scale)),max(1,round(part.height*scale))),Image.Resampling.BICUBIC)
        return ImageOps.expand(resized,border=border,fill=255)

    title = crop((.463,.001,.537,.046),3)
    timer_title = crop((.449,0,.551,.018),4)
    title_color = crop((.445,0,.555,.041),3,'gold')
    upcoming = crop((.470,.059,.530,.080),5,'gold')
    upcoming_wide = crop((.429,.066,.571,.080),6)
    upcoming_small = crop((.465,.0656,.535,.0756),5,'small text')
    titles=(title,timer_title,title_color)
    subtitles=(upcoming,upcoming_wide,upcoming_small)
    for key,rect in (regions or {}).items():
        if not valid_region(rect):
            continue
        if key=='title':
            titles=(crop(rect,3),crop(rect,3,'gold'),crop(rect,4,'small text'))
        elif key=='next':
            subtitles=(crop(rect,5,'gold'),crop(rect,6),crop(rect,5,'small text'))
    return titles,subtitles


class RoundOcr:
    """Persistent local Windows OCR helper for cropped HUD titles and shop names."""
    def __init__(self, helper: Path, language='auto'):
        self.language=language if language in ('auto','zh','en') else 'auto'
        self.process = subprocess.Popen(
            ['powershell.exe','-NoProfile','-NonInteractive','-File',str(helper),self.language],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            text=True,encoding='ascii',creationflags=subprocess.CREATE_NO_WINDOW
        )
        self.output=Queue()
        self.reader=Thread(target=self._read,daemon=True)
        self.reader.start()
        try:
            info=self.output.get(timeout=7).split('|')
            if info[0]!='READY':
                if info[0]=='UNAVAILABLE':
                    raise OSError('没有匹配的 OCR 语言，请安装文字识别组件或改用系统语言')
                raise OSError('OCR 助手启动失败，请检查 PowerShell 和系统策略')
            self.recognizer=info[1]
            self.languages=info[2]
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                self.output.put(line.rstrip('\r\n'))
        finally:
            self.output.put('EXIT')

    def recognize(self,image):
        out=BytesIO()
        image.save(out,format='PNG')
        packet=base64.b64encode(out.getvalue()).decode('ascii')
        self.process.stdin.write(packet+'\n')
        self.process.stdin.flush()
        answer=self.output.get(timeout=3)
        if not answer.startswith('OK '):
            raise OSError('Windows OCR 识别失败，请重试或缩小取字区域')
        return base64.b64decode(answer[3:]).decode('utf-8')

    def read_round(self,image,regions=None,trace=None):
        titles, subtitles=header_crops(image,regions)
        def read(part,key):
            result=self.recognize(part)
            if trace is not None:
                trace[key].append(result)
            return result
        # At 720p Windows can merge the timer into the stage number, e.g.
        # "关 卡 1 1 ： 09". Keep looking for a complete title before falling
        # back to the phase alone. Never infer a completed round from a timer.
        combat_title=False
        for title in titles:
            text=read(title,'title')
            combat_title |= bool(re.match(r'^(关卡|stage)[123]',compact(text)))
            result=parse_round(text,'')
            if result.phase=='backstage':
                for subtitle in subtitles:
                    result=parse_round(text,read(subtitle,'next'))
                    if result.stage:
                        return result
                return result
            if result.phase=='combat':
                return result
        if combat_title:
            return RoundReading(None,'combat')
        if trace is not None:
            for subtitle in subtitles:
                read(subtitle,'next')
        return RoundReading(None,'unknown')

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=1)
        self.reader.join(timeout=1)
        self.process.stdin.close()
        self.process.stdout.close()

