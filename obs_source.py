"""Read-only browser source. Only generated HUD artwork crosses the HTTP boundary."""
from base64 import b64encode
from functools import lru_cache
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from secrets import token_hex
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, urlsplit

from PIL import Image, ImageOps


HOST='127.0.0.1'
PORT=27617
URL=f'http://{HOST}:{PORT}/obs'
PAGE=Path(__file__).with_name('obs.html')
BLANK=b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>'


@lru_cache(maxsize=220)
def icon_data(path,w,h):
    if not path.is_file():
        return None
    with Image.open(path) as original:
        icon=ImageOps.fit(original.convert('RGBA'),(w*2,h*2),Image.Resampling.LANCZOS)
    data=BytesIO()
    icon.save(data,format='PNG')
    return b64encode(data.getvalue()).decode('ascii')


class SvgCanvas:
    """Same drawing primitives as the desktop HUD, in game-client coordinates."""
    def __init__(self,width,height):
        self.svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
                  f'viewBox="0 0 {width} {height}" preserveAspectRatio="none">']

    def begin_hud(self,x,y,width,height,alpha,bg,edge,zoom=1):
        self.svg.append(f'<g transform="translate({x} {y}) scale({zoom})" opacity="{alpha}">')
        self.create_rectangle(0,0,width,height,fill=edge)
        self.create_rectangle(1,1,width-1,height-1,fill=bg)
        self.svg.append(f'<svg x="1" y="1" width="{width-2}" height="{height-2}" overflow="hidden">')

    def finish(self):
        return (''.join(self.svg)+'</svg></g></svg>').encode('utf-8')

    def create_rectangle(self,x,y,r,b,*,fill='',outline='',width=1):
        self.svg.append(f'<rect x="{x}" y="{y}" width="{r-x}" height="{b-y}" fill="{fill or "none"}" '
                        f'stroke="{outline or "none"}" stroke-width="{width}"/>')

    def create_line(self,*coords,fill,width=1,capstyle='butt',joinstyle='miter'):
        points=' '.join(map(str,coords))
        self.svg.append(f'<polyline points="{points}" fill="none" stroke="{fill}" stroke-width="{width}" '
                        f'stroke-linecap="{capstyle}" stroke-linejoin="{joinstyle}"/>')

    def create_oval(self,x,y,r,b,*,fill,outline=''):
        self.svg.append(f'<ellipse cx="{(x+r)/2}" cy="{(y+b)/2}" rx="{(r-x)/2}" ry="{(b-y)/2}" '
                        f'fill="{fill}" stroke="{outline or "none"}"/>')

    def create_polygon(self,coords,*,fill,outline=''):
        self.svg.append(f'<polygon points="{" ".join(map(str,coords))}" fill="{fill}"/>')

    def label(self,x,y,value,size=13,color='#f1f2fa',*,bold=False,anchor='w',
              family='Microsoft YaHei UI',**options):
        align={'center':'middle','e':'end'}.get(anchor,'start')
        if anchor=='nw':
            y+=size/2
        self.svg.append(f'<text x="{x}" y="{y}" text-anchor="{align}" dominant-baseline="central" '
                        f'font-family="{family},Microsoft YaHei UI,sans-serif" font-size="{size}" '
                        f'font-weight="{700 if bold else 400}" fill="{color}">{escape(str(value))}</text>')

    def icon(self,path,x,y,w,h):
        data=icon_data(path,w,h)
        if data:
            self.svg.append(f'<image x="{x}" y="{y}" width="{w}" height="{h}" '
                            f'href="data:image/png;base64,{data}"/>')
        else:
            self.label(x+w/2,y+h/2,'◇',13,anchor='center')


class BrowserOutput:
    """Publish immutable frames from Tk's thread. HTTP workers never access Tk or GSI."""
    def __init__(self,port=PORT):
        self.lock=Lock()
        self.frame=BLANK
        self.revision=token_hex(8)
        self.updated=self.requested=0
        self.dirty=True
        self.page=PAGE.read_text(encoding='utf-8').encode('utf-8')
        output=self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def do_GET(self):
                host=f'{HOST}:{self.server.server_port}'
                origin=self.headers.get('Origin','')
                allowed=('', 'null', 'file://', 'http://absolute', 'http://obs-local',f'http://{host}')
                if self.headers.get('Host')!=host or origin not in allowed:
                    self.send_error(403)
                    return
                request=urlsplit(self.path)
                version=''
                status=200
                if request.path in ('/','/obs','/obs.html'):
                    content_type='text/html; charset=utf-8'
                    data=output.page
                elif request.path=='/frame.svg':
                    content_type='image/svg+xml; charset=utf-8'
                    after=parse_qs(request.query).get('after',[''])[0]
                    with output.lock:
                        output.requested=time.monotonic()
                        if output.requested-output.updated>1.6 and output.frame!=BLANK:
                            output.frame=BLANK
                            output.revision=token_hex(8)
                            output.dirty=True
                        data,version=output.frame,output.revision
                    if after==version:
                        status,data=204,b''
                else:
                    self.send_error(404)
                    return
                self.send_response(status)
                if origin:
                    self.send_header('Access-Control-Allow-Origin',origin)
                    self.send_header('Access-Control-Expose-Headers','X-Overlay-Version')
                    self.send_header('Vary','Origin')
                self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff')
                self.send_header('Content-Type',content_type)
                self.send_header('Content-Length',str(len(data)))
                if version:
                    self.send_header('X-Overlay-Version',version)
                self.end_headers()
                if data:
                    self.wfile.write(data)

        self.server=ThreadingHTTPServer((HOST,port),Handler)
        self.worker=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.1},
                           name='obs-overlay',daemon=True)
        self.worker.start()

    def active(self):
        return time.monotonic()-self.requested<2

    def tick(self,render):
        now=time.monotonic()
        with self.lock:
            if now-self.requested>=2:
                self.dirty=True
                return
            self.updated=now
            if not self.dirty:
                return
            self.dirty=False
        frame=render()
        with self.lock:
            if frame!=self.frame:
                self.frame=frame
                self.revision=token_hex(8)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
