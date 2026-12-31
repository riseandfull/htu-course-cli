"""桌面版配色、通用控件和本地绘制的校园插图。"""

import math
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw

INK = "#153638"
MUTED = "#597173"
DARK = "#103e40"
GREEN = "#006f60"
HOVER = "#00564b"
MINT = "#def3eb"
PAPER = "#ffffff"
BG = "#f3f7f6"
LINE = "#d8e4e1"
AMBER = "#975018"
RED = "#ad3928"
FONT = "Microsoft YaHei UI"


def font(size=14, bold=False):
    return (FONT, -size, "bold" if bold else "normal")


def box(parent, bg=None, **opts):
    return tk.Frame(parent, bg=bg or parent.cget("bg"), **opts)


def label(parent, text, size=14, color=INK, bold=False, **opts):
    return tk.Label(parent, text=text, fg=color, bg=opts.pop("bg", parent.cget("bg")),
                    font=font(size, bold), anchor=opts.pop("anchor", "w"),
                    justify="left", padx=opts.pop("padx", 0), pady=opts.pop("pady", 0), **opts)


def button(parent, text, command, style="primary", *, size=14, x=16, y=8):
    normal, fg, active = {
        "primary": (GREEN, PAPER, HOVER),
        "soft": (MINT, GREEN, "#caeade"),
        "plain": (parent.cget("bg"), MUTED, "#eaf2f0"),
        "header": (DARK, "#e4f9f3", "#255653"),
        "warning": ("#ae4027", PAPER, "#8e321e"),
    }[style]
    btn = tk.Button(parent, text=text, command=command, font=font(size, style != "plain"),
                    bg=normal, fg=fg, activebackground=active, activeforeground=fg,
                    disabledforeground="#92a8a4", relief="flat", overrelief="flat",
                    bd=0, padx=x, pady=y, highlightthickness=0, cursor="hand2")
    btn.bind("<Enter>", lambda e: btn.configure(bg=active) if btn["state"] != "disabled" else None)
    btn.bind("<Leave>", lambda e: btn.configure(bg=normal))
    btn.bind("<Return>", lambda e: btn.invoke())
    return btn


def field(parent, *, secret=False, width=18):
    outer = box(parent, PAPER, highlightbackground="#b7cdca", highlightthickness=1)
    entry = tk.Entry(outer, bg=PAPER, fg=INK, font=font(15), borderwidth=0,
                     highlightthickness=0, insertbackground=GREEN, width=width,
                     show="●" if secret else "", exportselection=False,
                     selectbackground=GREEN, selectforeground=PAPER)
    entry.pack(fill="x", expand=True, padx=11, pady=8)
    entry.bind("<FocusIn>", lambda e: outer.configure(highlightbackground=GREEN))
    entry.bind("<FocusOut>", lambda e: outer.configure(highlightbackground="#b7cdca"))
    return outer, entry


def rule(parent, **opts):
    box(parent, LINE, height=1).pack(fill="x", **opts)


def theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Treeview", font=font(), rowheight=38, fieldbackground=PAPER,
                    background=PAPER, foreground=INK, borderwidth=0,
                    relief="flat", lightcolor=PAPER, darkcolor=PAPER)
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.configure("Treeview.Heading", font=font(13, True), foreground=MUTED,
                    background="#ebf2f0", padding=(7, 10), relief="flat", borderwidth=0)
    style.map("Treeview.Heading", background=[("active", "#ebf2f0")])
    style.map("Treeview", background=[("selected", "#d2efe5")],
              foreground=[("selected", HOVER)])
    style.configure("TScrollbar", background="#c3d6d1", troughcolor="#f1f6f4",
                    borderwidth=0, arrowsize=13, gripcount=0, arrowcolor=GREEN)
    style.configure("TProgressbar", background="#46b596", troughcolor="#d7ebe4",
                    borderwidth=0, lightcolor=GREEN, darkcolor=GREEN)


def book_icon():
    img = Image.new("RGBA", (128, 128))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, 127, 127), radius=31, fill="#147967")
    draw.ellipse((53, 17, 75, 39), fill="#ffcf83")
    draw.polygon([(19, 34), (57, 50), (57, 105), (19, 88)], fill="#fff8da")
    draw.polygon([(71, 50), (108, 34), (108, 88), (71, 105)], fill="#afead8")
    return img.resize((40, 40), Image.Resampling.LANCZOS)


def campus():
    """原创几何插画，所有坐标相对登录页左栏。"""
    s = 3
    img = Image.new("RGB", (390*s, 570*s), DARK)
    draw = ImageDraw.Draw(img)
    def coords(values):
        return tuple(round(v*s) for v in values)
    def rect(x, y, w, h, color):
        draw.rectangle(coords((x, y, x+w, y+h)), fill=color)
    def oval(x, y, w, h, color):
        draw.ellipse(coords((x, y, x+w, y+h)), fill=color)
    def poly(points, color):
        draw.polygon(coords(points), fill=color)
    def line(points, color, width=1):
        draw.line(coords(points), fill=color, width=width*s, joint="curve")

    for r in (138, 177, 217):
        draw.arc(coords((286-r, 368-r, 286+r, 368+r)), 186, 302, fill="#2b5756", width=s)
    oval(239, 282, 95, 95, "#f6c276")
    for x, y in ((73, 277), (99, 260), (120, 280)):
        line((x-8,y-3,x,y,x+9,y-6), "#9fc8b7", 1)
    for h, color, phase in ((343,"#246260",0), (368,"#347773",1), (386,"#58988a",2)):
        horizon = []
        for x in range(-1,396,4):
            horizon += [x, h+math.sin(x/45+phase)*14+math.cos(x/23)*6]
        poly(horizon+[395,470,-1,470], color)
    rect(0, 430, 390, 140, "#24665f")
    for x in (16, 235):
        rect(x, 382, 145, 89, "#ddcc9f")
        rect(x-3, 377, 151, 7, "#fff1cf")
        for j in range(4):
            for k in range(10):
                rect(x+5+14*k,390+j*19,9,12,"#316763")
                rect(x+5+14*k,390+j*19,9,2,"#1a4745")
    rect(131, 360, 127, 116, "#f8e8bf")
    rect(139, 367, 111, 106, "#316a63")
    for i in range(6):
        rect(139+20*i, 369, 10, 105, "#f8e8bf")
        rect(147+20*i, 369, 3, 105, "#d0ba8d")
    poly((113,369,194,327,276,369), "#f8e8bf")
    poly((137,362,194,334,252,362), "#b37e4b")
    oval(186,344,16,16,"#ffedc2")
    rect(118,367,153,6,"#fff6d9")
    for n in range(4):
        rect(131-n*5,471+n*5,128+n*10,5,("#eed9ac","#c6b98d")[n%2])
    poly((132,491,251,491,330,570,40,570), "#78a795")
    for x,y,r in ((5,390,31),(38,423,33),(88,431,25),(298,420,32),(351,395,28),(385,399,29)):
        oval(x-r,y-r,r*2,2.6*r, "#104d49")
        oval(x-r+3,y-r,r*1.6,2*r, "#18615a")
        line((x,y-6,x,505), "#8db7a3", 2)
        line((x-11,y+10,x,y+21,x+11,y+5), "#8db7a3", 1)
    for x, y, r in ((0,525,66),(68,522,48),(116,537,24),(288,527,40),(345,510,44),(390,503,34)):
        oval(x-r,y-r,2*r,2*r,"#124f49")
    for x, y, r in ((0,566,67),(62,570,44),(374,568,76),(292,578,36)):
        oval(x-r,y-r,2*r,2*r,DARK)
    return img.resize((390,570), Image.Resampling.LANCZOS)
