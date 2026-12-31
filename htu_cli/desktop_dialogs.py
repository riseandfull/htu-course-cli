"""只在 Tk 主线程打开的窗口。"""

import tkinter as tk
from tkinter import messagebox, ttk

from PIL import ImageOps, ImageTk

from .desktop_style import (
    AMBER, GREEN, INK, MUTED, PAPER, RED, box, button, field, font, label, rule,
)
from .transport import Timeouts, ClientError


def center(win, width, height, parent=None):
    win.update_idletasks()
    if parent:
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    else:
        x = (win.winfo_screenwidth() - width) // 2
        y = (win.winfo_screenheight() - height) // 2 - 25
    x = max(0, min(x, win.winfo_screenwidth()-width))
    y = max(5, min(y, win.winfo_screenheight()-height-50))
    win.geometry(f"{width}x{height}+{x}+{y}")


def popup(parent, title, width=590):
    win = tk.Toplevel(parent, bg=PAPER)
    win.withdraw()
    win.title(title)
    win.transient(parent)
    win.bind("<Escape>", lambda e: win.destroy())
    win.resizable(False, False)
    body = box(win)
    body.pack(fill="both", expand=True, padx=26, pady=22)
    label(body, title, 22, bold=True).pack(fill="x", pady=(0, 14))
    win.dialog_width = width
    return win, body


def wait(win, focus=None):
    win.update_idletasks()
    center(win, win.dialog_width, win.winfo_reqheight(), win.master)
    win.deiconify()
    win.grab_set()
    (focus or win).focus_set()
    win.wait_window()


def reading(body, text, height):
    area = box(body, "#f3f7f6")
    area.pack(fill="both", expand=True, pady=(0, 14))
    scroll = ttk.Scrollbar(area)
    scroll.pack(side="right", fill="y")
    view = tk.Text(area, width=1, height=height, font=font(14), wrap="char", relief="flat",
                   bg=area["bg"], fg=INK, padx=12, pady=9, spacing3=5, highlightthickness=0,
                   yscrollcommand=scroll.set)
    view.pack(side="left", fill="both", expand=True)
    scroll.config(command=view.yview)
    view.tag_configure("warning", foreground=RED, font=font(14, True))
    view.tag_configure("highlight", foreground=GREEN, font=font(14, True))
    for line in text.splitlines():
        tag = ()
        if any(x in line for x in ("需人工核对", "排课重叠", "结果未知", "需要人工验证", "真实联网", "服务器警告")):
            tag = ("warning",)
        elif any(x in line for x in ("▎", "kcrwdm=", "未见重叠", "服务器提示", "离线模拟")):
            tag = ("highlight",)
        view.insert("end", line + "\n", tag)
    view.config(state="disabled")
    return view


def reply_first(report):
    """把最后一笔选退课的教务提示放到结果窗首屏，避免被目标预览或整批进度挤到下方。"""
    lines = report.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("服务器提示"):
            hint = lines.pop(i)
            return hint + "\n\n" + "\n".join(lines)
        if lines[i].startswith("正在提交选课请求"):
            break
    return report


def details(parent, title, text, *, extra=None):
    win, body = popup(parent, title, 660)
    reading(body, text, min(15, max(5, len(text.splitlines()) + len(text)//42 + 1)))
    buttons = box(body)
    buttons.pack(fill="x")
    button(buttons, "关闭", win.destroy, "soft").pack(side="right")
    refresh = []
    if extra:
        def invoke():
            refresh.append(True)
            win.destroy()
        button(buttons, extra, invoke).pack(side="right", padx=10)
    wait(win)
    return bool(refresh)


def ask(parent, kind, text, image=None, *, live=False):
    if kind in ("confirm", "drop", "batch"):
        return _confirm_course(parent, text, live, {"drop": "退选", "batch": "批量选课",
                                                     "confirm": "选课"}[kind])
    titles = {"captcha": "人工验证码", "password": "重新输入密码", "weight": "填写本次权重"}
    if kind == "auth":
        return "y" if messagebox.askyesno("登录验证", text, parent=parent, default="no") else ""
    win, body = popup(parent, titles[kind], 470)
    if image is not None:
        preview = ImageTk.PhotoImage(ImageOps.contain(image, (396, 132)), master=win)
        label(body, "", image=preview, anchor="center").pack(fill="x", pady=(0, 12))
    label(body, text, 14, wraplength=400).pack(fill="x", pady=(0, 8))
    outline, entry = field(body, secret=kind == "password")
    outline.pack(fill="x", pady=(0, 16))
    buttons = box(body)
    buttons.pack(fill="x")
    answer = []
    def accept(value=None):
        answer.append(entry.get() if value is None else value)
        entry.delete(0, "end")
        win.destroy()
    button(buttons, "确定", accept).pack(side="right")
    button(buttons, "取消", win.destroy, "plain").pack(side="right", padx=8)
    if kind == "captcha":
        button(buttons, "换一张", lambda: accept(""), "soft").pack(side="left")
    entry.bind("<Return>", lambda e: accept())
    wait(win, entry)
    return answer[0] if answer else None


def _confirm_course(parent, text, live, action):
    """仅明确点选确认按钮才继续。关闭、Esc 或默认焦点上的回车均取消。"""
    mode = "真实" if live else "模拟"
    win, body = popup(parent, f"最后核对 · {mode}{action}", 668)
    info, _, target = text.rpartition("\n")
    reading(body, info, 12)
    label(body, target, 14, RED if live else GREEN, True, wraplength=610).pack(fill="x")
    buttons = box(body)
    buttons.pack(fill="x", pady=(16, 0))
    confirmed = False
    def accept():
        nonlocal confirmed
        confirmed = True
        win.destroy()
    button(buttons, f"确认{action}" if live else f"确认模拟{action}", accept,
           "warning" if live else "primary").pack(side="right")
    cancel = button(buttons, "取消", win.destroy, "plain")
    cancel.pack(side="right", padx=10)
    wait(win, cancel)
    return confirmed


def settings(parent, current):
    win, body = popup(parent, "连接设置", 470)
    label(body, "仅本次运行有效，每项可填 1 至 3600 秒。", color=MUTED).pack(fill="x")
    entries = {}
    for attr, name in (("connect","建立连接"), ("read","普通读取 / 已选对账"),
                       ("config","选课配置"), ("add","单次选课或退选")):
        row = box(body)
        row.pack(fill="x", pady=7)
        label(row, name).pack(side="left")
        label(row, "秒", color=MUTED).pack(side="right", padx=(10, 0))
        outline, entry = field(row, width=8)
        outline.pack(side="right")
        entry.insert(0, str(getattr(current, attr)))
        entries[attr] = entry
    rule(body, pady=12)
    label(body, "HTTPS 证书校验始终开启。写入超时后不会自动重发。",
          13, AMBER, wraplength=405).pack(fill="x")
    result = []
    def save():
        try:
            result.append(Timeouts(**{key: int(e.get()) for key, e in entries.items()}))
        except (ValueError, ClientError):
            messagebox.showwarning("无法保存", "请输入 1 至 3600 的整数秒。", parent=win)
            return
        win.destroy()
    button(body, "保存设置", save).pack(anchor="e", pady=(18, 0))
    wait(win)
    return result[0] if result else current
