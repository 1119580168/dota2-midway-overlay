"""Resolve the last completed round from the game's visible header."""
import base64
from dataclasses import dataclass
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


def header_crops(image):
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
        resized=part.resize((part.width*scale,part.height*scale),Image.Resampling.BICUBIC)
        return ImageOps.expand(resized,border=border,fill=255)

    title = crop((.463,.001,.537,.046),3)
    timer_title = crop((.449,0,.551,.018),4)
    title_color = crop((.445,0,.555,.041),3,'gold')
    upcoming = crop((.470,.059,.530,.080),5,'gold')
    upcoming_wide = crop((.429,.066,.571,.080),6)
    upcoming_small = crop((.465,.0656,.535,.0756),5,'small text')
    return (title,timer_title,title_color),(upcoming,upcoming_wide,upcoming_small)


class RoundOcr:
    """Persistent Windows OCR helper. Inputs contain only two cropped HUD rows."""
    def __init__(self, helper: Path):
        self.process = subprocess.Popen(
            ['powershell.exe','-NoProfile','-NonInteractive','-File',str(helper)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            text=True,encoding='ascii',creationflags=subprocess.CREATE_NO_WINDOW
        )
        self.output=Queue()
        self.reader=Thread(target=self._read,daemon=True)
        self.reader.start()
        try:
            if self.output.get(timeout=6)!='READY':
                raise OSError('Windows OCR unavailable')
        except Exception:
            self.close()
            raise

    def _read(self):
        for line in self.process.stdout:
            self.output.put(line.strip())

    def recognize(self,image):
        out=BytesIO()
        image.save(out,format='PNG')
        packet=base64.b64encode(out.getvalue()).decode('ascii')
        self.process.stdin.write(packet+'\n')
        self.process.stdin.flush()
        answer=self.output.get(timeout=3)
        return base64.b64decode(answer[3:]).decode('utf-8') if answer.startswith('OK ') else ''

    def read_round(self,image):
        titles, subtitles=header_crops(image)
        for title in titles:
            text=self.recognize(title)
            result=parse_round(text,'')
            if result.phase=='backstage':
                for subtitle in subtitles:
                    result=parse_round(text,self.recognize(subtitle))
                    if result.stage:
                        return result
                return result
            if result.phase=='combat':
                return result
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

