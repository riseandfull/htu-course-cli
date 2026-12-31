"""调试面板和按日文件共用脱敏后的操作、计数、耗时及程序位置。"""

import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from pathlib import Path

from .daily_log import DailyLog
from .transport import ClientError


_ACTIONS = frozenset("""
login logout query mine refresh doc add drop batch watch forget remember timeouts preload remove
candidate toggle start resume demo prefs answer stop pause end network cached
""".split())
_UI = _ACTIONS | frozenset("""
click change drag drop contextmenu keydown windowError unhandledrejection pane calProgress manage
mark markAll markNone invert markEnrolled removeAsk removeGo go sel closePane close theme sort
cls free fltX all page stopDoc retry mineRef scope res week sw star enroll enrollGo withdraw
withdrawGo recheck recheckX goMine receipts mv batchGo batchStop batchShow watchNow watchOne watchGo
iv div cols cReset cSave vs vsX load calAll rtab ctx ctxRef out outGo saveCookie loginNext loginB
loginGo loginX savedDel authReply settings dmore reset compare release reopen flt size wmode dmode removeOnDrop
chide lm sc cwd cmd netRow netSelect netPage netRetry netPart netSearch netClear netFilter
debugToggle debugClear debugLink
""".split())
_JS = {"ui.js", "bridge.js", "network.js", "columns.js", "debug.js"}
_JS_ERRORS = {"Error", "TypeError", "RangeError", "ReferenceError", "SyntaxError", "URIError",
              "EvalError", "AggregateError", "DOMException"}
_PY_ERRORS = frozenset("""
ClientError UncertainWrite DetailCancelled RuntimeError AssertionError AttributeError ImportError
KeyError IndexError NameError TypeError ValueError ZeroDivisionError RecursionError TimeoutError
ConnectionError OSError FileNotFoundError PermissionError JSONDecodeError UnicodeError UnicodeDecodeError
""".split())
_PROJECT = Path(__file__).parent
_OUTCOMES = {"accepted": "已选上", "full": "已满", "declined": "未通过", "uncertain": "结果未知",
             "actionRequired": "需要人工处理", "withdrawn": "已退选"}
_STATES = {"idle": "未启动", "running": "监控中", "pausing": "暂停中", "paused": "已暂停",
           "ending": "结束中", "ended": "已结束"}


def _known(value, allowed, default=""):
    return value if isinstance(value, str) and value in allowed else default


def _best_effort(func):
    """诊断自身出错时丢弃该条，不能中断业务流程或替换原始异常。"""
    @wraps(func)
    def safe(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception:
            return None
    return safe


def _exception(exc):
    # 不格式化整个 traceback，避免带出异常内容、源码行、本机路径或局部变量。
    name = _known(type(exc).__name__, _PY_ERRORS, "Exception")
    location = ""
    tb = exc.__traceback__
    while tb:
        path = Path(tb.tb_frame.f_code.co_filename)
        if path.parent == _PROJECT and path.suffix == ".py" and path.stem.isidentifier():
            location = f" · {path.name}:{tb.tb_lineno}"
        tb = tb.tb_next
    return name + location


class DebugTrace:
    LIMIT = 500

    def __init__(self, mode="local"):
        self._lock = threading.RLock()
        self._disk = DailyLog(mode)
        self._scope = threading.local()
        self._items = deque(maxlen=self.LIMIT)
        self._enabled = False
        self._version = self._next = 0
        self._previous = {}

    def stats(self):
        with self._lock:
            return dict(enabled=self._enabled, count=len(self._items), version=self._version,
                        file=self._disk.file, writeError=self._disk.error)

    def open_folder(self):
        self._disk.open_folder()

    def network(self, event, fields):
        """同一把锁确保关闭开关后不会继续写入。此处不能回调网络面板。"""
        with self._lock:
            if self._enabled:
                self._disk.write("network", event, fields)

    @_best_effort
    def _append(self, kind, action, info, link=""):
        with self._lock:
            if not self._enabled:
                return
            stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
            self._next += 1
            self._version += 1
            item = dict(id=self._next, at=stamp,
                        kind=kind, action=action, info=info, link=link)
            self._items.appendleft(item)
            self._disk.write("debug", kind, item)
            return item

    def _browser(self, event):
        if not isinstance(event, dict):
            return
        kind = _known(event.get("kind"), {"ui", "error", "rejection"})
        if not kind:
            return
        action = _known(event.get("action"), _UI, "other")
        source = _known(event.get("source"), _JS, "网页")
        if source in _JS:
            for key in ("line", "column"):
                number = event.get(key)
                if type(number) is not int or not 1 <= number <= 100000:
                    break
                source += f":{number}"
        if kind != "ui":
            source = _known(event.get("name"), _JS_ERRORS, "Error") + " · " + source
        self._append(kind, action, source)

    def begin_login(self, mode):
        with self._lock:
            self._disk.begin_run(mode)

    def read(self, args, *, save_enabled=None):
        events = args.get("events", [])
        if (type(args.get("enabled", False)) is not bool or type(args.get("clear", False)) is not bool
                or type(args.get("compact", False)) is not bool or not isinstance(events, list) or len(events) > 40):
            raise ClientError("调试参数无效，每次最多接收 40 条页面事件。")
        with self._lock:
            enabled = args.get("enabled", self._enabled)
            if enabled != self._enabled:
                if save_enabled:
                    save_enabled(enabled)
                if enabled:
                    self._disk.error = ""
                    self._previous.clear()
                    self._enabled = True
                self._append("debug", "debug", "已开启" if enabled else "已关闭")
                self._enabled = enabled
            if args.get("clear"):
                self._items.clear()
                self._version += 1
            if self._enabled:
                for event in events:
                    self._browser(event)
            result = self.stats()
            if not args.get("compact"):
                result["items"] = [item.copy() for item in self._items]
            return result

    @contextmanager
    def operation(self, op):
        """每个调度线程保留自己的网络关联，预检未通过时仍有异常记录。"""
        action = _known(op, _ACTIONS, "other")
        start = time.monotonic()
        # 读取网络详情、命中缓存等轮询只记录异常，避免调试窗口自己制造记录。
        quiet = action in ("cached", "network")
        self._scope.link = ""
        self._scope.begin = None if quiet else self._append("begin", action, "开始")
        try:
            yield
        except Exception as exc:
            self.failure(action, exc, elapsed=round((time.monotonic() - start) * 1000))
            raise
        else:
            if not quiet:
                elapsed = round((time.monotonic() - start) * 1000)
                self._append("end", action, f"操作结束 · {elapsed} ms", getattr(self._scope, "link", ""))
        finally:
            self._scope.__dict__.clear()

    @_best_effort
    def attach(self, key):
        """操作开始后才能取得系统内部生成的网络记录编号。"""
        if not re.fullmatch(r"a[1-9][0-9]{0,15}", key):
            return
        with self._lock:
            self._scope.link = key
            begin = getattr(self._scope, "begin", None)
            if self._enabled and begin:
                begin["link"] = key
                self._version += 1
                # 开始事件已实时落盘，补一条关联记录，不回写或截断原文件。
                self._disk.write("debug", "link", dict(id=begin["id"], link=key))

    @_best_effort
    def outcome(self, drop, result):
        self._append("status", "drop" if drop else "add", _OUTCOMES.get(result, "待核对"),
                     getattr(self._scope, "link", ""))

    @_best_effort
    def failure(self, op, exc, *, elapsed=None):
        if self._enabled:
            detail = _exception(exc)
            if elapsed is not None:
                detail += f" · {elapsed} ms"
            self._append("error", _known(op, _ACTIONS, "other"), detail, getattr(self._scope, "link", ""))

    @_best_effort
    def observe(self, desk, monitor):
        """由常驻调度器采样，与浏览器是否打开无关。相同状态只写一次。"""
        if not self._enabled or not desk or not monitor:
            return
        mon = monitor.snapshot()
        pre = desk.catalog.details
        mode = "自动选课" if mon["mode"] == "auto" else "仅提醒"
        counter = "轮次" if mon["mode"] == "auto" else "查询"
        state = _STATES.get(mon["st"], "未知")
        targets = sum(t["st"] == "active" for t in mon["tg"])
        progress = "中断" if pre.error else "暂停" if pre.paused else "读取中" if pre.running else "空闲"
        samples = (
            ("monitor", "watch", f"{state} · {mode} · 目标 {targets} · {counter} {mon['q']} · 提交 {mon['sub']}"),
            ("calendar", "preload", f"{progress} · {pre.done}/{pre.total} · 失败 {pre.failed}"),
            ("status", "candidate", f"候选 {len(desk.candidates)} · 监控名单 {len(desk.board.watched)}"),
        )
        with self._lock:
            for kind, action, info in samples:
                if self._previous.get(kind) != info:
                    self._previous[kind] = info
                    self._append(kind, action, info)

    def close(self):
        with self._lock:
            if self._enabled:
                self._append("debug", "debug", "会话结束")
            self._enabled = False
            self._items.clear()
            self._previous.clear()
            self._version += 1
