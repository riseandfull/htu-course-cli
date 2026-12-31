"""河南师范大学公共任选桌面前端。运行 python -m htu_cli.desktop。"""

import time
import tkinter as tk
from datetime import datetime
from queue import Empty
from threading import Event
from tkinter import messagebox, ttk

from PIL import ImageTk

from . import desktop_dialogs as dialog
from .board import key_of
from .desktop_candidates import CandidatePanel
from .desktop_columns import ColumnSettings
from .cookie_store import CookieStore
from .desktop_watch import WatchPanel
from .courses import (
    CATEGORY_ID, COURSE_FIELDS, NOTICE, Page, course_value, online, printable, seat_opportunity,
)
from .desktop_model import Desk, Login, Worker, task_id
from .desktop_style import (
    AMBER, BG, DARK, GREEN, INK, LINE, MUTED, PAPER, RED,
    book_icon, box, button, campus, field, font, label, rule, theme,
)
from .enroll import Outcome
from .selection import BEIJING, PERIOD
from .transport import ClientError, Timeouts


# 已选和限选紧邻名称，缩小窗口仍能看到关键人数。其余列可横向滚动、拖动分隔线。
WIDTHS = {"kcmc": 180, "jxbrs": 54, "pkrs": 54, "jxbmc": 144, "xf": 48, "zxs": 48,
          "teaxm": 81, "kcflmc": 162, "kcdlmc": 90, "sksj": 201, "kcrwdm": 94,
          "add": 60, "drop": 66, "watch": 56, "status": 76}
AVAILABLE = ("watch", "kcmc", "jxbrs", "pkrs", "jxbmc", "xf", "zxs", "teaxm", "kcflmc", "kcdlmc",
             "sksj", "add", "kcrwdm")
CANDIDATES = ("watch", "kcmc", "status", *AVAILABLE[2:])
CHOSEN = ("kcmc", "kcflmc", "jxbmc", "xf", "teaxm", "drop", "kcrwdm")
LAYOUTS = {"search": AVAILABLE, "candidates": CANDIDATES, "selected": CHOSEN}
HEADERS = {**COURSE_FIELDS, "add": "选课",
           "drop": "退选", "watch": "监控", "status": "选课结果"}
SEARCH_BY = {"课程名称": "kcmc", "教师 · 本页": "teaxm", "课程分类 · 本页": "kcflmc",
             "教学班 · 本页": "jxbmc"}


def filter_page(rows, key, query):
    """未证实的搜索条件只在当前返回页过滤，不添加新的请求字段。"""
    if not key or not query:
        return rows
    return [row for row in rows if query.casefold() in str(row.get(key, "")).casefold()]


def clear(frame):
    for widget in frame.winfo_children():
        widget.destroy()


class App(WatchPanel, CandidatePanel):
    def __init__(self, root):
        self.root = root
        root.title("选课助手  ·  河南师范大学  |  分组监控版 · 选退课回执")
        self.columns = ColumnSettings()
        root.configure(bg=PAPER)
        theme(root)
        self.logo = ImageTk.PhotoImage(book_icon(), master=root)
        self.art = ImageTk.PhotoImage(campus(), master=root)
        root.iconphoto(True, self.logo)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.worker = Worker()
        self._cache_timer = None
        self._detail_stop = None
        self._batch_stop = None
        root.bind("<Escape>", lambda event: self.stop_detail())
        self.desk = None
        self.tabs_ready = False
        self.timeouts = Timeouts()
        self.body = box(root, PAPER)
        self.body.pack(fill="both", expand=True)
        self.bar = ttk.Progressbar(root, mode="indeterminate")
        self._login_page()

    def _login_page(self):
        clear(self.body)
        self.root.minsize(850, 550)
        self.root.resizable(False, False)
        dialog.center(self.root, 900, 570)
        side = tk.Canvas(self.body, width=390, height=570, bd=0, highlightthickness=0, bg=DARK)
        side.pack(side="left", fill="y")
        side.create_image(0, 0, image=self.art, anchor="nw")
        side.create_image(36, 37, image=self.logo, anchor="nw")
        side.create_text(88, 57, text="河南师范大学", font=font(18, True), fill=PAPER, anchor="w")
        side.create_text(36, 130, text="选课助手", font=font(42, True), fill=PAPER, anchor="nw")
        side.create_text(38, 204, text="公共任选    /    课程检索与排课比较",
                         font=font(16), fill="#bde0d5", anchor="nw")
        boxright = box(self.body)
        boxright.pack(side="left", fill="both", expand=True, padx=46, pady=(28, 19))
        top = box(boxright)
        top.pack(fill="x")
        label(top, "登录教务", 26, bold=True).pack(side="left")
        button(top, "连接设置", self.settings, "plain", size=13, x=6, y=6).pack(side="right")
        label(boxright, "连接 jwc.htu.edu.cn  ·  不保存账号密码", 13, MUTED).pack(
            fill="x", pady=(5, 15))
        self.switcher = box(boxright, BG, padx=4, pady=4)
        self.switcher.pack(fill="x")
        self.inputs = box(boxright)
        self.inputs.pack(fill="x", pady=(12, 0))
        self.remember = tk.BooleanVar(self.root, value=False)
        self.remember_box = tk.Checkbutton(
            boxright, text="记住 Cookie（明文保存到本机）", variable=self.remember,
            font=font(13), fg=INK, bg=PAPER, activebackground=PAPER, anchor="w",
            highlightthickness=0, bd=0, cursor="hand2")
        self.remember_box.pack(fill="x", pady=(10, 5))
        self.login_status = label(boxright, "", 13, MUTED, wraplength=414, anchor="center")
        self.login_status.pack(side="bottom", fill="x", pady=(13, 0))
        button(boxright, "体验离线模拟", lambda: self.connect("demo"), "soft").pack(
            side="bottom", fill="x", ipady=3, pady=(10, 0))
        self.login_button = button(boxright, "登录并查看课程", lambda: self.connect(self.method))
        self.login_button.pack(side="bottom", fill="x", ipady=3)
        self.mode("cookie")

    def settings(self):
        if not self.worker.busy:
            self.timeouts = dialog.settings(self.root, self.timeouts)

    def mode(self, method):
        if self.worker.busy:
            return
        self.method = method
        self.remember_box.config(state="normal")
        self.remember.set(False)
        clear(self.switcher)
        clear(self.inputs)
        for key, text in (("cookie", "Cookie 登录"), ("password", "账号密码")):
            chosen = method == key
            btn = button(self.switcher, text, lambda k=key: self.mode(k), "plain", y=7)
            btn.configure(font=font(14, chosen), fg=GREEN if chosen else MUTED)
            if chosen:
                btn.unbind("<Leave>")
                btn.unbind("<Enter>")
                btn.configure(bg=PAPER)
            btn.pack(side="left", fill="x", expand=True)
        self.account = None
        self.saved_login = self.forget_button = None
        if method == "password":
            label(self.inputs, "教务账号", bold=True).pack(fill="x")
            outline, self.account = field(self.inputs)
            outline.pack(fill="x", pady=(5, 10))
        elif CookieStore().exists():
            saved = box(self.inputs, BG)
            saved.pack(fill="x", pady=(0, 12))
            self.saved_login = button(saved, "用已保存的 Cookie 登录",
                                      lambda: self.connect("saved"), "soft", y=9)
            self.saved_login.pack(side="left", fill="x", expand=True)
            self.forget_button = button(saved, "删除", self._forget_cookie, "plain", y=9)
            self.forget_button.config(fg=RED)
            self.forget_button.pack(side="right")
        label(self.inputs, "教务密码" if self.account else "Cookie 或 32 位 JSESSIONID 值",
              bold=True).pack(fill="x")
        outline, self.secret = field(self.inputs, secret=True)
        outline.pack(fill="x", pady=(6, 9))
        if self.account:
            self.account.bind("<Return>", lambda e: self.secret.focus_set())
            helper = "下一步将显示图片验证码，请手动填写。"
        else:
            helper = ("在已登录的公共任选页面，从成功加载课程的请求头复制 Cookie，"
                      "也可只填会话值。请勿粘贴整份抓包。")
        label(self.inputs, helper, 13, MUTED, wraplength=410).pack(fill="x")
        self.secret.bind("<Return>", lambda e: self.connect(method))
        (self.saved_login or self.account or self.secret).focus_set()
        self.notice("分组监控版  ·  离线体验无需账号，不会连接学校。")

    def _forget_cookie(self):
        if self.worker.busy:
            return
        try:
            CookieStore().delete()
        except ClientError as exc:
            self.notice(str(exc), RED)
            return
        self.mode("cookie")
        self.notice("已删除本机保存的 Cookie，课程资料仍保留。", GREEN)

    def _save_cookie(self):
        if self.worker.busy:
            return
        try:
            self.desk.save_cookie()
        except ClientError as exc:
            self.notice(str(exc), RED)
            return
        self.save_button.configure(text="更新本机 Cookie")
        self.notice("Cookie 已明文保存到 cache/login-cookie.txt，退出登录后仍保留。", GREEN)

    def notice(self, text, color=MUTED):
        target = self.login_status if not self.desk or not self.desk.ready or not self.tabs_ready else self.footer
        target.config(text=text, fg=color)

    def connect(self, method):
        if self.worker.busy:
            return
        self.tabs_ready = False
        values = Login(self.account.get().strip() if self.account else "", self.secret.get())
        self.secret.delete(0, "end")
        if self.account:
            self.account.delete(0, "end")
        remember = self.remember.get() and method in ("cookie", "password")
        if method in ("demo", "saved"):
            values.clear()
        elif not values.secret or (method == "password" and not values.account):
            self.notice("请输入有效的登录信息。", RED)
            values.clear()
            return
        self.desk = desk = Desk(method, self.timeouts)
        self.remember_box.config(state="disabled")
        self.secret.config(state="disabled")
        if self.account:
            self.account.config(state="disabled")
        self._job("正在进入离线模拟" if method == "demo" else "正在验证会话和选课配置",
                  lambda ui: desk.login(values, ui, remember=remember), self._board, action="login")

    def _job(self, title, work, done, *, action="read"):
        if self.worker.busy:
            return
        self._action = action
        self._adds_before = self.desk.session.add_count
        self._drops_before = self.desk.session.drop_count
        self.desk.catalog.details.foreground = True
        self._callback = done
        self._busy_title = title
        self._started = time.monotonic()
        if self.tabs_ready and self.tab == "search":
            self.query.config(state="disabled")
        self.notice(title + "…", GREEN)
        self.bar.place(x=0, y=0, relwidth=1, height=4)
        self.bar.start(16)
        self.root.configure(cursor="wait")
        self.worker.start(work)
        self._receive_timer = self.root.after(20, self._receive)

    def _finish_job(self):
        self.worker.busy = False
        self.desk.catalog.details.foreground = False
        if self._detail_stop is not None:
            self._detail_stop = None
            self.stop_button.pack_forget()
        if self._batch_stop is not None:
            self._batch_stop = None
            self.stop_button.pack_forget()
            self.stop_button.config(text="停止当前请求", state="normal")
        if self.tabs_ready and self.tab == "search":
            self.query.config(state="normal")
        self.bar.stop()
        self.bar.place_forget()
        self.root.configure(cursor="")

    def stop_detail(self):
        if self._batch_stop is not None:
            self._batch_stop.set()
            self.stop_button.config(text="已停止后续选课", state="disabled")
            self._busy_title = "已停止后续提交，正在等待当前请求"
            return
        if self._detail_stop is None:
            return
        self.desk.catalog.details.cancel(self._detail_stop)
        self.root.after_cancel(self._receive_timer)
        # 迟到的结果只会写入原队列，不会覆盖下一次操作或再打开详情窗。
        self.worker = Worker()
        self._callback = None
        self._finish_job()
        self.notice("已停止当前资料请求。", AMBER)

    def _receive(self):
        try:
            event, data = self.worker.events.get_nowait()
        except Empty:
            seconds = int(time.monotonic() - self._started)
            self.notice(f"{self._busy_title}…  {seconds} 秒", GREEN)
            self._receive_timer = self.root.after(50, self._receive)
            return
        if event == "prompt":
            self.root.configure(cursor="")
            answer = None
            try:
                answer = dialog.ask(self.root, data.kind, data.text, data.image, live=not self.demo)
            finally:
                data.answer.put(answer)
                self.root.configure(cursor="wait")
                self._receive_timer = self.root.after(25, self._receive)
            return
        if event == "progress":
            self._busy_title = data
            self._receive_timer = self.root.after(20, self._receive)
            return
        self._finish_job()
        callback, self._callback = self._callback, None
        if self.tabs_ready:
            config = self.desk.snapshot
            self.term_status.configure(text=config.summary if config else "配置待核对")
        if event == "error":
            self._failure(data)
            return
        result, report = data
        if self._action != "login":
            self.notice("已完成", GREEN)
        callback(result, report)
        if self.desk and self.desk.session.halted and not self.worker.busy:
            self.logout()

    def _failure(self, text):
        if self._action == "watch":
            self.stop_watch()
        if self._action == "login":
            if self.desk.mode == "saved":
                text += "\n已保存的 Cookie 未能完成登录。若已过期，请用新会话登录并勾选“记住 Cookie”。"
            self.desk.close()
            self.desk = None
            self.mode(self.method)
        elif self._action in ("submit", "watch", "batch") and self.desk.session.add_count > self._adds_before:
            text += "\n此次提交结果可能未知。请先查已选，切勿重复发送。"
            self.render(self.rows)
        elif self._action == "drop" and self.desk.session.drop_count > self._drops_before:
            text += "\n退选结果可能未知，请先核对已选，切勿重复发送。"
            self.render([])
        ended = self.desk and self.desk.session.halted
        if ended and self.desk.history:
            text += "\n\n最近请求\n" + "\n".join(list(self.desk.history)[-5:])
        cancelled = text.startswith("已取消")
        self.notice("操作已取消" if cancelled else "操作未完成，请核对提示。", AMBER)
        if not cancelled:
            messagebox.showerror("会话已停止" if ended else "操作未完成", text, parent=self.root)
        if ended:
            self.logout()

    @property
    def demo(self):
        return self.desk.mode == "demo"

    def _board(self, result, report):
        clear(self.body)
        self.root.resizable(True, True)
        self.root.minsize(950, 640)
        board_width = min(1760, max(950, self.root.winfo_screenwidth()-60))
        dialog.center(self.root, board_width,
                      min(875, max(640, self.root.winfo_screenheight()-95)))
        self.body.config(bg=BG)
        top = box(self.body, DARK)
        top.pack(fill="x")
        head = box(top)
        head.pack(fill="x", padx=22, pady=9)
        label(head, "", image=self.logo).pack(side="left")
        label(head, "选课助手", 21, PAPER, True).pack(side="left", padx=(12, 18))
        category = self.desk.snapshot.category or "公共任选"
        label(head, f"河南师范大学    /    {category} {CATEGORY_ID}", 14, "#c0e1d7").pack(side="left")
        button(head, "退出登录", self.logout, "header", x=10).pack(side="right")
        if not self.demo:
            caption = "更新本机 Cookie" if self.desk.cookie_saved else "明文保存 Cookie"
            self.save_button = button(head, caption, self._save_cookie, "header", x=10, size=13)
            self.save_button.pack(side="right", padx=4)
        label(head, "  离线模拟  " if self.demo else "  真实联网  ", 13,
              "#794213" if self.demo else "#85311c", True,
              bg="#ffe6ae" if self.demo else "#ffdfd3", pady=4).pack(side="right", padx=15)
        sub = box(self.body, PAPER)
        sub.pack(fill="x")
        self.tabs = box(sub)
        self.tabs.pack(side="left", padx=20)
        button(sub, "选课状态", self.status, "soft", size=13, y=6).pack(side="right", padx=(12, 26))
        button(sub, "列设置", self.edit_columns, "soft", size=13, y=6).pack(side="right", padx=(12, 0))
        self.term_status = label(sub, self.desk.snapshot.summary, 13, GREEN, True)
        self.term_status.pack(side="right")
        rule(self.body)
        label(self.body, NOTICE, 13, AMBER, bg="#fff4df", padx=18, pady=6).pack(fill="x")
        bottom = box(self.body, PAPER)
        bottom.pack(side="bottom", fill="x")
        rule(bottom)
        self.footer = label(bottom, "", 13, MUTED)
        button(bottom, "选课说明", self.help, "plain", size=13, y=6).pack(
            side="right", padx=(4, 20), pady=2)
        button(bottom, "请求记录", self.diagnostics, "plain", size=13, y=6).pack(side="right")
        self.cache_button = button(bottom, "等待课程列表", self._pause_cache, "soft", size=13, x=10, y=6)
        self.cache_button.config(state="disabled")
        self.cache_button.pack(side="right", padx=6)
        self.stop_button = button(bottom, "停止当前请求", self.stop_detail, "warning", size=13, x=12, y=6)
        self.footer.pack(side="left", fill="x", expand=True, padx=18, pady=10)
        self.main = box(self.body)
        self.main.pack(fill="both", expand=True, padx=16, pady=12)
        self.tools = box(self.main)
        self.tools.pack(fill="x", pady=(0, 10))
        content = box(self.main)
        content.pack(fill="both", expand=True)
        self.side = box(content, PAPER, width=292, highlightthickness=1, highlightbackground=LINE)
        self.side.pack(side="right", fill="y", padx=(12, 0))
        self.side.pack_propagate(False)
        table = box(content, PAPER, highlightthickness=1, highlightbackground=LINE)
        table.pack(side="left", fill="both", expand=True)
        self.pager = box(table)
        self.pager.pack(side="bottom", fill="x")
        rule(table, side="bottom")
        horizontal = ttk.Scrollbar(table, orient="horizontal")
        horizontal.pack(side="bottom", fill="x")
        scroll = ttk.Scrollbar(table)
        scroll.pack(side="right", fill="y")
        self.tree = ttk.Treeview(table, show="headings", selectmode="browse",
                                 columns=tuple(WIDTHS), displaycolumns=AVAILABLE,
                                 yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        scroll.config(command=self.tree.yview)
        horizontal.config(command=self.tree.xview)
        # 预留侧栏和滚动条空间，优先让行末的两个操作在打开时可见。
        widths = WIDTHS.copy()
        minima = {"kcmc": 140, "jxbmc": 94, "teaxm": 64, "kcflmc": 106,
                  "kcdlmc": 76, "sksj": 148}
        overflow = sum(widths[key] for key in CANDIDATES) - (board_width - 366)
        if overflow > 0:
            capacity = sum(widths[k] - minimum for k, minimum in minima.items())
            ratio = min(1, overflow / capacity)
            for key, minimum in minima.items():
                widths[key] = int(widths[key] - ratio * (widths[key] - minimum))
        for key, width in widths.items():
            text = HEADERS[key]
            align = "w" if key in ("kcmc", "jxbmc", "sksj", "kcflmc") else "center"
            self.tree.heading(key, text=text, anchor=align)
            self.tree.column(key, width=width, minwidth=44, anchor=align, stretch=False)
        self.tree.tag_configure("even", background="#f7faf9")
        self.tree.tag_configure("pending", background="#fff3db")
        self.tree.tag_configure("online", foreground=GREEN)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._detail() if self._can_select() else None)
        for event in ("<Button-1>", "<B1-Motion>", "<Key>"):
            self.tree.bind(event, lambda e: None if self._can_select() else "break")
        self.tree.bind("<ButtonRelease-1>", self._single_cell)
        self.tree.bind("<Double-1>", self._double_cell)
        self.tree.bind("<Return>", lambda e: self.calendar())
        self.tab = ""
        self.group = "全部"
        self._ignore_watch_release = False
        self.paused_watch = None
        self.page = Page([], 0)
        self.page_no = 1
        self.page_size = 150
        self.local_query = ("", "")
        self.keyword = ""
        self.rows = []
        self.tabs_ready = True
        if self.desk.cookie_warning:
            messagebox.showwarning("未保存 Cookie", self.desk.cookie_warning, parent=self.root)
        self.switch("search")
        self.search()

    def _pause_cache(self):
        loader = self.desk.catalog.details
        if loader.running:
            loader.paused = not loader.paused
            self._cache_progress()

    def _cache_progress(self):
        if self._cache_timer is not None:
            self.root.after_cancel(self._cache_timer)
            self._cache_timer = None
        loader = self.desk.catalog.details
        if loader.running:
            if loader.monitoring:
                self.cache_button.config(text="监控中 · 预读已暂停", state="disabled")
                self._cache_timer = self.root.after(500, self._cache_progress)
                return
            action = "继续" if loader.paused else "暂停"
            self.cache_button.config(text=f"资料缓存  {loader.done}/{loader.total}  ·  {action}",
                                     state="normal")
            self._cache_timer = self.root.after(500, self._cache_progress)
            return
        text = f"已缓存 {loader.done - loader.failed} 项"
        if loader.failed:
            text += f"  ·  未缓存 {loader.failed} 项"
        if loader.error:
            text = "资料预读已停止"
            if self.worker.busy or self.root.grab_current() is not None:
                self._cache_timer = self.root.after(500, self._cache_progress)
                return
            if self.desk.session.halted:
                messagebox.showerror("会话已停止", loader.error, parent=self.root)
                self.logout()
                return
            self.notice(loader.error, AMBER)
        self.cache_button.config(text=text, state="disabled")

    def _tabbar(self):
        clear(self.tabs)
        items = (("search", "课程检索"), ("candidates", f"我的候选  {len(self.desk.candidates)}"),
                 ("selected", "已选课程"))
        for key, name in items:
            frame = box(self.tabs)
            frame.pack(side="left", padx=(1, 12))
            current = key == self.tab
            item = button(frame, name, lambda k=key: self.switch(k), "plain", size=15, x=12, y=13)
            item.configure(fg=GREEN if current else MUTED, font=font(15, current))
            item.pack()
            box(frame, GREEN if current else PAPER, height=3).pack(fill="x")

    def edit_columns(self):
        if self.worker.busy or not self.tab:
            return
        defaults = LAYOUTS[self.tab]
        if self.columns.edit(self.root, self.tab, defaults, HEADERS):
            self.tree.config(displaycolumns=self.columns.columns(self.tab, defaults))
            self.tree.xview_moveto(0)
            self.notice("列顺序与显隐已保存，下次打开自动应用。", GREEN)

    def switch(self, tab):
        if self.worker.busy or self.tab == tab:
            return
        self.tab = tab
        self._tabbar()
        self.tree.config(displaycolumns=self.columns.columns(tab, LAYOUTS[tab]))
        self.tree.xview_moveto(0)
        clear(self.tools)
        if tab == "search":
            self.filter_by = ttk.Combobox(self.tools, values=tuple(SEARCH_BY), state="readonly",
                                          width=14, font=font())
            self.filter_by.pack(side="left", ipady=6, padx=(0, 6))
            self.filter_by.current(0)
            outline, self.query = field(self.tools, width=22)
            outline.pack(side="left")
            self.query.insert(0, self.keyword)
            self.query.bind("<Return>", lambda e: self.search())
            self.filter_by.bind("<<ComboboxSelected>>", self._filter_changed)
            button(self.tools, "搜索", self.search, x=20).pack(side="left", padx=(10, 6))
            button(self.tools, "查看全部", self.show_all, "plain").pack(side="left")
            button(self.tools, "刷新列表", lambda: self.search(self.page_no, refresh=True), "soft").pack(side="right")
            self.source = label(self.tools, self.desk.board.source, 13, MUTED)
            self.source.pack(side="right", padx=12)
            self.local_query = ("", "")
            self.render(self.page.rows, 0)
            self.query.focus_set()
        elif tab == "candidates":
            self.groups = box(self.tools)
            self.groups.pack(side="left")
            for caption, fn, style in (("一键选课", self.batch_submit, "primary"),
                                       ("选课回执", self.receipts, "plain"),
                                       ("比较冲突", self.compare, "plain"),
                                       ("批量监控", self.start_group, "soft")):
                button(self.tools, caption, fn, style, x=10, size=13).pack(side="right", padx=3)
            self._show_group(self.group)
            self.notice("勾选的监控列表已保存在本机。进入“已选课程”可同步状态。")
        else:
            label(self.tools, "请按课程名、教学班和任务号核对选课结果。", color=MUTED).pack(side="left")
            button(self.tools, "刷新已选", self.reload_selected).pack(side="right")
            self.render([])
            self.reload_selected()

    def _filter_changed(self, event):
        self.query.delete(0, "end")
        if self.filter_by.current() == 0:
            self.query.insert(0, self.keyword)
        self.query.focus_set()

    def search(self, number=None, *, refresh=False):
        if self.worker.busy:
            return
        name = self.keyword
        if number is None:
            text = self.query.get().strip()
            key = SEARCH_BY[self.filter_by.get()]
            if key != "kcmc":
                self.local_query = (key, text)
                self.render(self.page.rows, 0)
                self.notice("仅筛选当前已加载的一页。查看全部可重置条件。")
                return
            name, number = text, 1
            self.local_query = ("", "")
        size = self.page_size
        desk = self.desk
        def finish(page, report):
            self.page, self.page_no, self.keyword = page, number, name
            self.source.config(text=desk.board.source)
            self.render(page.rows, 0)
            if not name and number == 1 and size == 150:
                if desk.snapshot and desk.snapshot.term_id == desk.catalog.details.cache.term:
                    desk.catalog.details.start(page)
                    self._cache_progress()
                else:
                    self.cache_button.config(text="学期待核对", state="disabled")
            tip = "单击勾选监控，双击选课按钮或双击其他列查看日历。"
            if desk.board.source.startswith("缓存"):
                tip += "人数为历史快照，点“刷新列表”获取最新数据。"
            elif self.demo:
                tip += "搜索“缓释”演练持续自动选课。"
            self.notice(tip)
        self._job("正在读取课程", lambda ui: desk.search(name, number, size, refresh=refresh), finish)

    def show_all(self):
        if not self.worker.busy:
            self.filter_by.current(0)
            self.query.delete(0, "end")
            self.search()

    def reload_selected(self):
        if self.worker.busy:
            return
        self.render([])
        desk = self.desk
        def finish(rows, report):
            self.render(rows)
            self.notice("已读取本次已选清单。若写入结果未知，暂未查到也不代表提交失败。")
        self._job("正在读取已选课程", lambda ui: desk.selected(), finish)

    def _text(self, row, field):
        return course_value(self.desk.session, row, field)

    def _can_select(self):
        # 监控期间已选表本身不重排，可先选中退选目标。
        return not self.worker.busy or (self._action == "watch" and self.tab == "selected"
                                        and self.watch is not None)

    def _action_column(self, event):
        if self.tree.identify_region(event.x, event.y) == "cell":
            return self.tree.column(self.tree.identify_column(event.x), "id")
        return ""

    def _single_cell(self, event):
        ignore, self._ignore_watch_release = self._ignore_watch_release, False
        if self.worker.busy or ignore or self._action_column(event) != "watch":
            return
        item = self.tree.identify_row(event.y)
        if item and item in self.tree.selection():
            self.toggle_watch()

    def _double_cell(self, event):
        if not self._can_select():
            return "break"
        cell = self._action_column(event)
        if not cell:
            return
        if cell == "watch":
            self._ignore_watch_release = True
        elif cell in ("add", "drop"):
            self._table_action(event)
        elif self.tree.identify_row(event.y) in self.tree.selection():
            self.calendar()
        return "break"

    def _table_action(self, event):
        if not self._can_select() or not self._row():
            return
        cell = self._action_column(event)
        item = self.tree.identify_row(event.y)
        if item not in self.tree.selection() or cell not in ("add", "drop"):
            return
        if cell == "add" and self.tab != "selected":
            status = self.tree.set(item, "add")
            if status != "选课":
                hints = {
                    "已选": "该教学班已选上，请到“已选课程”核对。",
                    "待核对": "该教学班上次操作结果不明，请先刷新已选课程。其他课程仍可选。",
                    "已满": "列表显示已满，可加入候选监控名额。退选后名额可能延迟释放。",
                }
                self.notice(hints.get(status, "该行人数不明，请刷新列表或在教务页面核对。"), AMBER)
                return
            if self.tab == "search":
                self.check_target()
            else:
                self.submit()
        elif cell == "drop" and self.tab == "selected":
            self.drop_selected()

    def check_target(self):
        """选课入口只会打开复核页，最终确认仍由同一个单次提交流程处理。"""
        if self.worker.busy or self.tab != "search" or not self._row():
            return
        row = self._row()
        if seat_opportunity(row) is not True:
            self.notice("当前人数已满或无法核实，可先加入候选。", AMBER)
            return
        self.submit()

    def _paint_row(self, index, row):
        values = {k: self._text(row, k) for k in WIDTHS if k in COURSE_FIELDS}
        kept = printable(row.get("kcrwdm")) in self.desk.candidates
        tags = []
        if online(row):
            tags.append("online")
            values["kcmc"] = "[线上] " + values["kcmc"]
        if kept and self.tab == "search":
            tags.append("pending")
            values["kcmc"] = "[候选] " + values["kcmc"]
        elif index % 2:
            tags.append("even")
        for key in ("kcmc", "jxbmc", "kcflmc", "sksj"):
            values[key] = "  " + values[key]
        key = key_of(row)
        values["watch"] = "☑" if key in self.desk.board.watched else "☐"
        values["status"] = self.desk.board.state(key)
        state = self.desk.session.write_state(printable(row.get("kcrwdm")))
        values["drop"] = {"unknown": "待核对", "dropped": "已退选"}.get(state, "退选")
        values["add"] = {"unknown": "待核对", "selected": "已选"}.get(
            state, {True: "选课", False: "已满", None: "待核实"}[seat_opportunity(row)])
        if values["status"] == "已选上":
            values["add"] = "已选"
        elif values["status"] == "待核对":
            values["add"] = "待核对"
        item = str(index)
        cells = tuple(values[k] for k in WIDTHS)
        if self.tree.exists(item):
            self.tree.item(item, tags=tags, values=cells)
        else:
            self.tree.insert("", "end", iid=item, tags=tags, values=cells)

    def render(self, rows, focus=None):
        if self.tab == "search":
            rows = filter_page(rows, *self.local_query)
        self.rows = rows
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(rows):
            self._paint_row(index, row)
        self.tree.yview_moveto(0)
        if focus is not None and rows:
            index = str(min(focus, len(rows)-1))
            self.tree.selection_set(index)
            self.tree.see(index)
        clear(self.pager)
        total = self.page.total if self.tab == "search" else len(rows)
        caption = f"共 {total} 门"
        if self.tab == "search":
            size = self.page_size
            pages = max(1, (total + size - 1) // size)
            caption += f"    第 {self.page_no} / {pages} 页"
            if self.local_query[1]:
                caption += f"    本页匹配 {len(rows)} 门"
            if self.page_no < pages:
                button(self.pager, "下一页", lambda: self.search(self.page_no+1), "plain",
                       x=9, y=5).pack(side="right", padx=6)
            if self.page_no > 1:
                button(self.pager, "上一页", lambda: self.search(self.page_no-1), "plain",
                       x=9, y=5).pack(side="right")
            size_box = ttk.Combobox(self.pager, values=(50, 150), font=font(13), width=5,
                                    state="readonly")
            size_box.set(size)
            size_box.pack(side="right", padx=10)
            label(self.pager, "每页", 13, MUTED).pack(side="right")
            size_box.bind("<<ComboboxSelected>>", self._resize_page)
        label(self.pager, caption, 13, MUTED).pack(side="left", padx=14, pady=10)
        self._detail()

    def _resize_page(self, event):
        size = int(event.widget.get())
        if self.worker.busy or size == self.page_size:
            event.widget.set(self.page_size)
            return
        self.page_size = size
        self.search(1)

    def _row(self):
        selection = self.tree.selection()
        return self.rows[int(selection[0])] if selection else None

    def _detail(self):
        clear(self.side)
        panel = box(self.side)
        panel.pack(fill="both", expand=True, padx=14, pady=12)
        row = self._row()
        if row is None:
            label(panel, "课程详情", 16, bold=True).pack(fill="x")
            rule(panel, pady=(12, 8))
            if self.rows:
                title, desc = "选择一门课程", "单击左侧课程查看详情，双击可查看教学日历。"
            elif self.tab == "candidates":
                title, desc = "还没有候选", "到课程检索选择一门课，再点击“加入候选”。"
            elif self.tab == "selected":
                title, desc = "暂无已选数据", "请以本次查询提示为准。请求失败时不能判定没有已选课。"
            else:
                title, desc = "暂无课程", "试试更短的课程名称，或选择“查看全部”。"
            label(panel, title, 18, GREEN, True).pack(fill="x", pady=(16, 8))
            label(panel, desc, 14, MUTED, wraplength=250).pack(fill="x")
            return
        actions = box(panel)
        actions.pack(side="bottom", fill="x")
        def action(text, cb, style):
            button(actions, text, cb, style, y=5).pack(side="bottom", fill="x", pady=(6, 0))
        def pairs(left, right):
            pair = box(actions)
            pair.pack(side="bottom", fill="x", pady=(5, 0))
            for n, (title, command, style) in enumerate((left, right)):
                button(pair, title, command, style, x=6, y=6).pack(side="left", expand=True, fill="x",
                                                                   padx=(n * 7, 0))
        state = self.desk.session.write_state(printable(row.get("kcrwdm")))
        if self.tab != "selected" and self.desk.board.state(key_of(row)) == "已选上":
            state = "selected"
        if self.tab == "candidates":
            if state in ("selected", "unknown"):
                caption = "待核对 · 查看已选" if state == "unknown" else "已选 · 查看已选"
                action(caption, lambda: self.switch("selected"), "soft")
                action("移出候选", self.remove, "plain")
            else:
                action("核对并模拟选课" if self.demo else "核对并选课", self.submit, "primary")
                pairs(("移出候选", self.remove, "plain"), ("监控名额", self.start_watch, "soft"))
        elif self.tab == "search":
            kept = printable(row.get("kcrwdm")) in self.desk.candidates
            keep = ("查看候选", lambda: self.switch("candidates"), "soft") if kept else (
                "加入候选", self.keep, "soft")
            if state in ("selected", "unknown"):
                pairs(keep, ("查看已选", lambda: self.switch("selected"), "soft"))
            elif seat_opportunity(row) is True:
                pairs(keep, ("核对选课", self.check_target, "primary"))
            else:
                action(*keep)
        elif state not in ("unknown", "dropped"):
            action("核对退选", self.drop_selected, "warning")
        action("教学日历", self.calendar, "soft")
        name = self._text(row, "kcmc")
        label(panel, name[:24] + ("…" if len(name) > 24 else ""), 18, bold=True,
              wraplength=255).pack(fill="x", pady=(0, 8))
        if self.tab != "selected":
            used, cap = (self._text(row, key) for key in ("jxbrs", "pkrs"))
            signal = seat_opportunity(row)
            shade = "#fff3db" if signal is False else "#e7f5ee"
            label(panel, f"已选 {used} 人    /    限选 {cap} 人", 15, GREEN if signal else AMBER,
                  True, bg=shade, padx=10, pady=7).pack(fill="x", pady=(0, 9))
        info = box(panel)
        info.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(info)
        scroll.pack(side="right", fill="y")
        view = tk.Text(info, font=font(13), wrap="char", fg=INK, bg=PAPER, width=1, height=1,
                       tabs=(86,), spacing3=6, bd=0, highlightthickness=0, yscrollcommand=scroll.set)
        scroll.configure(command=view.yview)
        view.tag_configure("name", foreground=MUTED)
        view.tag_configure("green", foreground=GREEN)
        for key in ("jxbmc", "teaxm", "kcrwdm", "xf", "zxs", "sksj", "kcflmc", "kcdlmc",
                    "jxbdm", "kcptdm"):
            if key not in row and key not in ("kcrwdm", "jxbmc"):
                continue
            view.insert("end", COURSE_FIELDS[key] + "\t", "name")
            view.insert("end", self._text(row, key) + "\n", "green" if key == "sksj" else ())
        view.config(state="disabled")
        view.pack(side="left", fill="both", expand=True, pady=(0, 6))
        button(actions, "查看完整字段", self.full, "plain", size=13, y=3).pack(
            side="top", anchor="w", pady=(0, 4))

    def full(self):
        row = self._row()
        if not self.worker.busy and row:
            text = "\n".join(f"{name}   {key}　{self._text(row, key)}"
                             for key, name in COURSE_FIELDS.items())
            dialog.details(self.root, "课程完整信息", text)

    def keep(self):
        if self.worker.busy or not self._row():
            return
        try:
            row = self._row()
            self.page.target(task_id(row))
            self.desk.keep(row)
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        self._tabbar()
        self.render(self.page.rows, int(self.tree.selection()[0]))
        self.notice("已加入本地候选。可到“我的候选”比较冲突或核对选课。", GREEN)

    def remove(self):
        if self.worker.busy or not self._row():
            return
        self._forget_target(task_id(self._row()))
        try:
            self.desk.remove(task_id(self._row()))
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        self._tabbar()
        self._show_group(self.group)
        self.notice("已移出本地候选，不会退课。")

    def _view(self, title, work):
        loader = self.desk.catalog.details
        self._detail_stop = stop = Event()
        self.stop_button.pack(side="left", before=self.footer, padx=(16, 0), pady=3)
        def read(ui):
            with loader.cancellable(stop):
                return work(ui)
        self._job("正在读取" + title, read, lambda text, report: dialog.details(self.root, title, text),
                  action="detail")

    def calendar(self):
        row = self._row()
        if not self.worker.busy and row:
            desk = self.desk
            self._view("教学日历", lambda ui: desk.calendar(row))

    def compare(self):
        if self.worker.busy:
            return
        desk = self.desk
        if len(desk.candidates) < 2:
            self.notice("请至少加入两门候选后再比较。", AMBER)
            return
        self._view("候选课冲突比较", lambda ui: desk.compare())

    def status(self):
        if self.worker.busy:
            return
        snapshot = self.desk.snapshot
        text = ("离线模拟数据" if self.demo else "教务系统返回的最近一次配置") + "\n\n"
        if snapshot:
            text += snapshot.summary + "\n"
            text += "选课模式　" + {True: "权重", False: "普通", None: "待核对"}[snapshot.weighted] + "\n"
            text += f"code={snapshot.code}   ·   查询耗时 {snapshot.elapsed:.2f} 秒\n"
            text += "\n".join(snapshot.fields)
        else:
            text += "当前配置未知，请手动刷新。"
        text += f"\n\n检索使用类别 {CATEGORY_ID}。若类别代码改变，需先核对新入口和接口。"
        text += "\n阶段名称按本次 xkjdmc 数组顺序推断，实际开放情况请核对教务页面。\n" + PERIOD
        text += f"\n本机北京时间  {datetime.now(BEIJING):%Y-%m-%d %H:%M:%S}"
        if dialog.details(self.root, "选课状态", text, extra="刷新一次"):
            desk = self.desk
            def finish(result, log):
                self.term_status.configure(text=result.summary)
                self.status()
            self._job("正在刷新选课配置", lambda ui: desk.refresh(), finish)

    def diagnostics(self):
        if not self.worker.busy:
            dialog.details(self.root, "请求记录 · 只保存在内存", self.desk.diagnostics())

    def help(self):
        if not self.worker.busy:
            dialog.details(self.root, "选课说明",
                "课程检索\n按名称搜索，留空可浏览全部课程。标注线上的课程排在当前页前面。"
                "单击选行，双击选课、退选或查看日历。单击监控框即可勾选。"
                "使用“列设置”调整顺序和显隐。\n\n"
                "资料缓存\n先读取本地课程列表，点击“刷新列表”查询最新人数。"
                "日历最多两路预读。读取资料时可点“停止当前请求”或按 Esc。\n\n"
                "我的候选\n切换分组不查询已选。“一键选课”会列出当前分组的提交目标，"
                "核对后逐门提交。“选课回执”可查看本次会话的结果。冲突检查不涵盖本人完整课表。\n\n"
                "监控名额\n勾选会保存到本机，重新登录后需手动启动。“批量监控”只针对监控组。"
                "自动选课直接逐门提交，明确满额或非选课时间时默认等 5 秒再试。仅提醒会查询名额。"
                "可整组暂停，退选后手动继续。\n\n"
                "已选课程\n可核对并退选指定教学班。“待核对”仅指这门课上次操作结果不明，"
                "请查已选，切勿直接重发。其他课程仍可操作。\n\n"
                + PERIOD + "\n" + NOTICE + "\n\n浏览器已实测选退，客户端密码登录和写入尚未实测。")

    def drop_selected(self):
        if not self._can_select() or self.tab != "selected" or not self._row():
            return
        desk, row = self.desk, self._row().copy()
        if self.worker.busy:
            self._pause_during_drop(row)
            return
        if not self._pause_for("退选"):
            return
        try:
            desk.session.check_drop(task_id(row))
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return

        def finish(result, report):
            if result.rows is not None:
                self.render(result.rows)
            elif result.unknown and desk.session.drop_count > self._drops_before:
                # 清除可能过时的已选记录，不把对账失败显示为已退选。
                self.render([])
            self.notice(result.title, GREEN if result.verified else AMBER)
            dialog.details(self.root, ("模拟 · " if self.demo else "") + result.title, dialog.reply_first(report))
        self._job("正在核对退选目标和权限", lambda ui: desk.drop(row, ui), finish, action="drop")

    def submit(self):
        if self.worker.busy or self.tab not in ("search", "candidates") or not self._row():
            return
        if not self._pause_for("手动选课"):
            return
        desk, row = self.desk, self._row()
        page = self.page if self.tab == "search" else None
        try:
            key = task_id(row)
            desk.session.check_add(key)
            if page is not None and page.target(key) != row:
                raise ClientError("当前课程数据已改变，请刷新列表。")
            if page is None and any(printable(r.get("kcrwdm")) == key for r in self.page.rows):
                recent = self.page.target(key)
                if any(printable(recent.get(k)) != printable(row.get(k)) for k in ("kcmc", "jxbdm", "jxbmc")):
                    raise ClientError("当前搜索结果与候选不一致，未提交。请移除旧候选后重新核对。")
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        def finish(outcome, report):
            if desk.session.add_count == self._adds_before:
                self.notice("已取消，未发送选课请求。", AMBER)
                return
            self._sync_rows({key})
            title = {Outcome.ACK:"请核对已选记录", Outcome.STOPPED:"选课未成功 · 请查看教务提示",
                     Outcome.FULL:"名额已满",
                     Outcome.PRESENT:"对账发现相同任务", Outcome.UNKNOWN:"选课结果未知"}[outcome]
            hint = "请重新登录后核对。" if desk.session.halted else "其他课程仍可单独核对和选择。"
            self.notice(title + "。" + hint, GREEN if outcome == Outcome.ACK else AMBER)
            dialog.details(self.root, ("模拟 · " if self.demo else "") + title, dialog.reply_first(report))
        self._job("正在打开选课确认", lambda ui: desk.submit(key, None, ui, page=page),
                  finish, action="submit")

    def _end_session(self):
        if self._cache_timer is not None:
            self.root.after_cancel(self._cache_timer)
            self._cache_timer = None
        if self.desk:
            self.desk.close()
        self.desk = None
        self.rows, self.page, self.keyword = [], None, ""
        self.tabs_ready = False

    def logout(self):
        self.stop_watch()
        self.stop_detail()
        if self.worker.busy or self.desk is None:
            return
        self._end_session()
        self.body.config(bg=PAPER)
        self._login_page()

    def close(self):
        self.stop_watch()
        self.stop_detail()
        if self.worker.busy:
            messagebox.showinfo("正在处理", "请等待当前请求结束再退出。关闭窗口不能撤回已发出的请求。",
                                parent=self.root)
            return
        self._end_session()
        self.root.destroy()


def main():
    root = tk.Tk()
    root.withdraw()
    # 不打印包含用户输入、请求内容或返回值的 Tk 异常栈。
    root.report_callback_exception = lambda *args: messagebox.showerror(
        "操作未完成", "窗口处理异常。若已尝试提交，请先核对已选记录。", parent=root)
    App(root)
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
