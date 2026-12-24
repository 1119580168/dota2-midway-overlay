"""Local name reads from the visible shop. All coordinates are client pixels."""
from collections import defaultdict, OrderedDict
from queue import Empty
import re
import unicodedata

import numpy as np
from PIL import Image, ImageOps

MODES = {'自动（推荐）': 'auto', '图文互校': 'hybrid', '名称优先': 'name', '仅图标': 'icon'}


def shop_mode(value):
    return value if value in MODES.values() else 'auto'


def effective_mode(value, height):
    mode=shop_mode(value)
    if mode=='auto':
        return 'name' if height>=1080 else 'hybrid'
    return mode


def normalize(text):
    # Windows often inserts a space between each Han character. Keep digits:
    # an upgrade level or a price must not turn into a base item's name.
    text = unicodedata.normalize('NFKC', text).casefold().replace('’', "'")
    return re.sub(r'\s+', '', text).strip(',.。·:;!')


def overlaps(box, blocked):
    return (blocked and box[0] < blocked[2] and box[2] > blocked[0]
            and box[1] < blocked[3] and box[3] > blocked[1])


def name_boxes(size, profile, region=None):
    """A manual box describes the first plate. Translate it with each icon."""
    w, h = size
    x0, y0, _ = profile[0]
    if region:
        l,t,r,b = region
        offsets = ((l-x0)*w, (t-y0)*h, (r-x0)*w, (b-y0)*h)
    else:
        # Title height and vertical offset follow HUD height, not the width
        # of the rectangle a user dragged around the icon.
        offsets = tuple(n*h/540 for n in (-39,-48,39,-34))
    return [tuple(round(a+b) for a,b in zip((x*w,y*h,x*w,y*h), offsets))
            for x,y,_ in profile]


def valid_name_region(box, profile):
    if not profile or len(profile)<2 or not box:
        return False
    x,y,_ = profile[0]
    l,t,r,b = box
    return (l <= x <= r and 0 < y-b < .16 and b-t <= .08
            and r-l < min(c[0]-a[0] for a,c in zip(profile,profile[1:])))


def resolve(icon, matches, mode):
    """Return the accepted item, its source and any reason for abstaining."""
    if icon and icon in matches:
        return icon, '图文一致' if len(matches)==1 else '图标辨级', ''
    if len(matches)==1:
        item=next(iter(matches))
        if icon and mode!='name':
            return '', '', '图文冲突'
        return item, '名称优先' if icon else '名称补认', ''
    if len(matches)>1:
        return '', '', '同名待定'
    return (icon, '图标', '') if icon else ('', '', '')


class NameReadError(OSError):
    """Signal an engine failure, never carry raw text or paths in reports."""


class ShopNames:
    def __init__(self, items):
        self.index=defaultdict(set)
        for key,row in items.items():
            for label in (row.get('name'),row.get('nameEn')):
                if label:
                    self.index[normalize(label)].add(key)
        self.cache=OrderedDict()

    def read(self, engine, image, box, candidates, blocked=None, *, small=False):
        """Read only a single label. Disallow substring, fuzzy and off-pool hits."""
        x,y,r,b=box
        if (not candidates or overlaps(box,blocked) or x<0 or y<0 or r>image.width
                or b>image.height or r-x<9 or b-y<5):
            return '',set()
        source=image.crop(box).convert('RGB')
        # Bounded worker-local memoization for an unchanged plate. Only a
        # fingerprint and a catalogue name are retained, not screenshots.
        sig=(engine.recognizer,small,source.size,hash(source.tobytes()))
        if sig in self.cache:
            self.cache.move_to_end(sig)
            text=self.cache[sig]
        else:
            text=self._read_pixels(engine,source,small)
            if len(self.cache)>=96:
                self.cache.popitem(last=False)
            self.cache[sig]=text if normalize(text) in self.index else ''
        hits=self.index.get(normalize(text),set()).intersection(candidates)
        return text,hits

    def _read_pixels(self,engine,source,small):
        # Silver text is bright in green and blue even on the gold and violet
        # variants of the plate. Remove the local background before upscaling.
        rgb=np.asarray(source,dtype=np.float32)
        lum=(rgb[:,:,1]+rgb[:,:,2])*.5
        if lum.max()-lum.min()<25:
            return ''
        text=''
        # A last, tightly cropped pass preserves fine strokes such as 洞 / 祠.
        # Limit it to large name plates. Do not turn a typo into a fuzzy hit.
        for variant in range(2 if small or source.height<24 else 3):
            if variant==0:
                values=lum-np.percentile(lum,25,axis=0)
                high=max(18.,float(np.percentile(values,99.7)))
                ink=np.clip((values/high-.04)/.86,0,1)
            elif variant==1:
                ink=np.clip((lum-80)/95,0,1)
            else:
                ink=np.clip((lum-70)/170,0,1)
            ys,xs=np.nonzero(ink>.25)
            if len(xs)<10 or ys.max()-ys.min()<3 or xs.max()-xs.min()<4:
                continue
            if small or variant:
                ink=ink[ys.min():ys.max()+1,xs.min():xs.max()+1]
            h=(44 if small else 67,38,48)[variant]
            w=round(h*ink.shape[1]/ink.shape[0])
            if not 5<=w<=2200:
                continue
            part=Image.fromarray(np.uint8(255*(1-ink))).resize((w,h),Image.Resampling.BICUBIC)
            try:
                raw=engine.recognize(ImageOps.expand(part,30,255))
            except (OSError,Empty,ValueError,IndexError) as err:
                raise NameReadError('Windows OCR 商品名识别中断，已切换图标') from err
            if not isinstance(raw,str):
                return ''
            candidate=' '.join(raw.split())[:72]
            text=candidate or text
            if normalize(text) in self.index:
                break
        return text

    def component_rows(self,engine,image,cx,cy,unit,kind,candidates,blocked,known):
        """Recover missed highlights only on visible, gold-edged purchase rows.

        An affix changes the space between rows. Never infer a part from its
        recipe alone. Require a readable, unique name in the route/limited pool.
        """
        limited=kind=='limited'
        left,right=round(cx-13*unit),round(cx+71*unit)
        top=round(cy+32*unit)
        end=min(image.height,round(cy+(190 if limited else 315)*unit))
        if not candidates or unit<1.2 or left<0 or top<0 or right>image.width or top>=end:
            return
        rgb=np.asarray(image.crop((left,top,right,end)).convert('RGB'),dtype=np.int16)
        red,green,blue=rgb.transpose(2,0,1)
        edge=(red>133)&(green>107)&(red-blue>37)&(green-blue>14)&(green>.65*red)
        lines=np.flatnonzero(edge.mean(axis=1)>.75)
        if not len(lines):
            return
        last=-1000
        count=0
        for offset in lines[np.r_[True,np.diff(lines)>1]]:
            y=top+int(offset)
            if y-last<23*unit:
                continue
            middle=y+15*unit
            x=cx-2.3*unit if limited else cx
            half_w,half_h=(12.5,9) if limited else (15.5,11)
            box=(round(x-half_w*unit),round(middle-half_h*unit),
                 round(x+half_w*unit),round(middle+half_h*unit))
            if box[0]<0 or box[3]>image.height or overlaps(box,blocked):
                continue
            if any(abs(middle-v)<14*unit for v in known):
                last=y
                continue
            dy=15 if limited else 10
            title=(round(cx+(12.5 if limited else 19)*unit),round(y+(dy-4.4)*unit),
                   round(cx+94*unit),round(y+(dy+4.4)*unit))
            text,hits=self.read(engine,image,title,candidates,blocked,small=True)
            count+=1
            if len(hits)==1 and len(normalize(text))>=2:
                last=y
                yield next(iter(hits)),box
            if count>=8:
                break
