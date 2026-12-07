"""A passive, colour-keyed layer around identified Dota shop icons."""
import math
import tkinter as tk

from screen import set_click_through


KEY='#010203'
DIRECT='#ffe06a'
COMPONENT='#52ffcd'


def draw_outline(canvas,box,direct):
    """Leave the icon pixels untouched so the next scan can verify the same item."""
    x,y,r,b=box
    scale=max(.9,(r-x)/35)
    pad=max(3,round(3.4*scale))
    line=max(2,round(1.8*scale))
    x,y,r,b=x-pad,y-pad,r+pad,b+pad
    colour=DIRECT if direct else COMPONENT
    canvas.create_rectangle(x,y,r,b,outline='#09111b',width=line+2)
    canvas.create_rectangle(x,y,r,b,outline=colour,width=line)
    tip=round(7*scale)
    for cx,cy,sx,sy in ((x,y,1,1),(r,y,-1,1),(r,b,-1,-1),(x,b,1,-1)):
        canvas.create_line(cx+sx*tip,cy,cx,cy,cx,cy+sy*tip,fill=colour,
                           width=line+1,capstyle='round',joinstyle='round')
    if direct:
        radius=max(6,round(6.5*scale))
        cx,cy=x-radius//2,y-radius//2
        canvas.create_oval(cx-radius,cy-radius,cx+radius,cy+radius,fill='#211b14',outline=colour)
        star=[]
        for n in range(10):
            angle=math.pi*n/5-math.pi/2
            length=radius*(.8 if n%2==0 else .38)
            star.extend((cx+math.cos(angle)*length,cy+math.sin(angle)*length))
        canvas.create_polygon(star,fill=colour,outline='')


class ShopHighlights:
    def __init__(self,root):
        self.root=root
        self.window=None
        self.current=None

    def hide(self):
        if self.current is not None:
            self.window.withdraw()
            self.current=None

    def show(self,rect,marks):
        if not rect or not marks:
            self.hide()
            return
        signature=(rect,tuple(marks))
        if signature==self.current:
            return
        if self.window is None:
            w=self.window=tk.Toplevel(self.root)
            w.withdraw()
            w.overrideredirect(True)
            w.configure(bg=KEY)
            w.attributes('-transparentcolor',KEY,'-topmost',True,'-toolwindow',True)
            self.canvas=tk.Canvas(w,bg=KEY,bd=0,highlightthickness=0,takefocus=0)
            self.canvas.pack(fill='both',expand=True)
        w=self.window
        margin=max(20,round(max(box[2]-box[0] for box,_ in marks)*.52))
        left=max(0,min(box[0] for box,_ in marks)-margin)
        top=max(0,min(box[1] for box,_ in marks)-margin)
        right=min(rect[2]-rect[0],max(box[2] for box,_ in marks)+margin)
        bottom=min(rect[3]-rect[1],max(box[3] for box,_ in marks)+margin)
        w.geometry(f'{right-left}x{bottom-top}+{rect[0]+left}+{rect[1]+top}')
        self.canvas.delete('all')
        for (x,y,r,b),direct in marks:
            draw_outline(self.canvas,(x-left,y-top,r-left,b-top),direct)
        if self.current is None:
            w.update_idletasks()
            set_click_through(w.winfo_id(),True)
            w.deiconify()
            w.update_idletasks()
            set_click_through(w.winfo_id(),True)
        self.current=signature
