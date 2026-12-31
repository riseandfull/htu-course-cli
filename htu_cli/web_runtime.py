"""本地页面的会话和任务。浏览器断开不触发退出，不控制监控循环。"""

import threading
from collections import deque
from contextlib import contextmanager, nullcontext
from dataclasses import asdict

from .board import identity, key_of
from .cookie_store import CookieStore
from .courses import Page, printable
from .debug_trace import DebugTrace
from .desktop_model import Desk, Login, Readout
from .enroll import Outcome
from .network_trace import NetworkTrace
from .preferences import load_preferences, save_preferences
from .transport import ClientError, DetailRequest, Timeouts
from .web_demo import CASES, WebSchool
from .web_monitor import Monitor
from .web_views import calendar_view, context, course, index_rows, list_view, millis, reason, reply


_LABELS = {"login": "登录", "query": "查询课程", "mine": "读取已选清单", "refresh": "读取选课状态", "doc": "教学日历",
           "add": "选课", "drop": "退选", "batch": "批量选课", "watch": "监控查询"}
_WRITE = ("add", "drop", "batch")
_PERSONAL = {"未核对": "unchecked", "未选上": "notEnrolled", "已选上": "enrolled", "待核对": "needsReview"}


class Runtime:
    def __init__(self):
        self.serial = threading.Lock()
        self.guard = threading.RLock()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.pending = None
        self.job = None
        self.cancel = DetailRequest()
        self.docs = {}
        self.epoch = self.version = self.serial_number = 0
        self.action_number = 0
        self.desk = self.monitor = None
        self.timeouts = Timeouts()
        self.prefs = load_preferences()
        self.view = {}
        self.saved = CookieStore().exists()
        self.error = ""
        self._reset()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="course-scheduler")
        self.thread.start()

    def _reset(self, *, keep_debug=False):
        # 迟到的日历线程仅能引用已关闭的旧缓冲区。
        if not keep_debug:
            if hasattr(self, "debug"):
                self.debug.close()
            self.debug = DebugTrace()
            if not self.stop.is_set() and self.prefs.get("debugEnabled"):
                self.debug.read({"enabled": True})
        self.rows = {}
        self.mine = {}
        self.mine_at = self.config_at = self.total = 0
        self.listing = dict(ids=[], src="none", page=1, size=150, total=0, at=0, q="")
        self.batch = None
        self.receipts = deque(maxlen=250)
        self.acts = deque(maxlen=100)
        self.view = {}
        self.epoch += 1

    def _loop(self):
        # 没有页面时，这个线程仍按单调时钟调度，网络调用之间没有重入。
        while not self.stop.is_set():
            self.wake.wait(.25)
            self.wake.clear()
            if not self.serial.acquire(blocking=False):
                continue
            try:
                mon = self.monitor
                if self.desk and self.desk.session.halted:
                    self._logout(self.desk.catalog.details.error or "教务会话已停止，请重新登录。")
                elif mon and self.job is None and mon.due():
                    with self.debug.operation("watch"), self._activity("watch") as act:
                        before = self.desk.session.add_count
                        mon.tick()
                        if self.desk.session.add_count != before:
                            act.update(kind="write", text="监控选课")
                        self._remember(mon.updates)
                    if self.desk.session.halted:
                        self._logout(mon.snapshot()["why"] or "教务会话已停止，请重新登录。")
                    else:
                        self._publish()
                self.debug.observe(self.desk, self.monitor)
            except Exception:
                if self.monitor:
                    self.monitor.end("监控执行异常，请核对已选记录。")
                self.error = "监控执行异常，已停止。请先核对已选记录。"
            finally:
                self.serial.release()

    def _logout(self, error=""):
        if self.monitor:
            self.monitor.end()
        self.cancel_docs()
        if self.desk:
            self.desk.close()
        with self.guard:
            self.monitor = self.desk = None
            self.error = error
            self._reset()
            self.version += 1

    def close(self):
        self.stop.set()
        self.wake.set()
        self._cancel()
        if self.monitor:
            self.monitor.end()
        for desk in (self.desk, self.pending):
            if desk:
                desk.close()
        self.thread.join(timeout=.5)
        with self.guard:
            self.desk = self.monitor = None
            self._reset()

    def _remember(self, rows):
        for key, row in index_rows(self.desk.session, rows).items():
            old = self.rows.get(key, {})
            self.rows[key] = {**old, **row} if old.get("kcmc") == row.get("kcmc") else row.copy()

    @contextmanager
    def _activity(self, op, stop=None, *, task=None):
        """按操作分配独立编号，允许日历、监控与前台同时有记录。"""
        with self.guard:
            self.action_number += 1
            started = millis()
            action = dict(key=f"a{self.action_number}", text=_LABELS[op], at=started, t0=started,
                          st="active", kind="write" if op in _WRITE else "read")
            if task:
                action["text"] += " · " + task
            self.acts.appendleft(action)
            self.debug.attach(action["key"])
        try:
            with NetworkTrace.action(action["key"]):
                yield action
        except Exception:
            action.update(st="stopped" if stop is not None and stop.is_set() else "failed", t1=millis())
            raise
        else:
            action.update(st="done", t1=millis())

    def _publish(self):
        d = self.desk
        if not d:
            return
        board = d.board
        keep = set(self.listing["ids"]) | set(d.candidates) | set(self.mine) | {x["id"] for x in self.receipts}
        if self.batch:
            keep.update(r["id"] for r in self.batch["rows"])
        self.rows = {k: r for k, r in self.rows.items() if k in keep}
        items = [course(d.session, r) for r in self.rows.values()]
        state = {k: _PERSONAL[board.state(k)] for k in self.rows}
        for k in self.rows:
            if d.session.write_state(k) == "unknown":
                latest = next((r for r in self.receipts if r["id"] == k), None)
                if not latest or latest["drop"] or state[k] != "enrolled":
                    state[k] = "needsReview"
        data = dict(mode="offline" if d.school else "online", ctx=context(d.snapshot, self.config_at),
                    courses=items, cand=list(d.candidates), watch=list(board.watched),
                    personal=state, mine=dict(items=list(self.mine), at=self.mine_at), list=self.listing,
                    all=self.total, receipts=list(self.receipts), sc=d.school.case if d.school else None)
        with self.guard:
            self.view = data
            self.version += 1
        self.debug.observe(d, self.monitor)

    def state(self, since=None):
        with self.guard:
            d, mon = self.desk, self.monitor
            data = dict(version=self.version, epoch=self.epoch, saved=self.saved, prefs=self.prefs,
                        job=self.job.copy() if self.job else None,
                        timeouts=asdict(self.timeouts), error=self.error, seq=self.serial_number,
                        monitor=mon.snapshot() if mon else None, debug=self.debug.stats())
            if since != self.version:
                data["view"] = self.view
            if d and d.ready:
                pre = d.catalog.details
                data.update(pre=dict(n=pre.done, total=pre.total, hold=pre.paused, failed=pre.failed,
                                     running=pre.running, error=pre.error), acts=[x.copy() for x in list(self.acts)],
                            net=d.session.network.stats())
                if self.batch:
                    data["batch"] = {**self.batch, "rows": [x.copy() for x in self.batch["rows"]]}
            return data

    def _login(self, args, action, reset=False):
        mode = args.get("mode")
        if self.desk:
            raise ClientError("请先退出当前会话。")
        if mode not in ("demo", "cookie", "saved"):
            raise ClientError("网页仅支持离线体验和 Cookie 登录。")
        if mode != "demo" and args.get("live") is not True:
            raise ClientError("未选择联网登录。")
        self.error = ""
        school = WebSchool() if mode == "demo" else None
        d = self.pending = Desk(mode, self.timeouts, demo_school=school)
        d.session.network = NetworkTrace(self.debug.network)
        try:
            self.cancel.check()
            values = Login(secret=args.pop("secret", "") if mode == "cookie" else "")
            if not isinstance(values.secret, str):
                raise ClientError("登录输入格式不正确。")
            d.login(values, Readout(None), remember=args.get("remember") is True)
            self.cancel.check()
            with self.guard:
                self._reset(keep_debug=True)
                # 登录成功后切换 epoch，保留本次登录的关联，舍弃先前失败尝试。
                self.acts.appendleft(action)
            self.config_at = millis()
            b = d.board
            if school:
                d.catalog.details.interval = .02
                if reset or not b.cache.has_watch_file():
                    b.watched = index_rows(d.session, school.initial_watched)
                    if not b.cache.save_watched(list(b.watched.values())):
                        raise ClientError("演示监控名单未能保存。")
                b.candidates.clear()
                b.candidates.update(index_rows(d.session, school.initial_candidates))
                b.candidates.update(b.watched)
                self.mine = index_rows(d.session, d.selected())
                self.mine_at = millis()
            self.desk = d
            self.monitor = Monitor(d, self._record)
            self.monitor.on_error = d.catalog.details.on_error = self.debug.failure
            self.saved = CookieStore().exists()
            self._remember(list(b.candidates.values()))
            self._remember(list(self.mine.values()))
            self._publish()
        except Exception:
            d.close()
            self.desk = self.monitor = None
            raise
        finally:
            self.pending = None
        self.job.update(text="正在读取课程列表")
        try:
            self._search(dict(refresh=reset))
        except ClientError as exc:
            if d.session.halted:
                raise
            self.debug.failure("query", exc)
            self.error = str(exc)
        return d.cookie_warning

    def _search(self, args):
        d = self.desk
        q, number, size = args.get("q", ""), args.get("page", 1), args.get("size", 150)
        if not isinstance(q, str) or len(q) > 150 or type(number) is not int or type(size) is not int:
            raise ClientError("查询条件无效。")
        q = q.strip()
        if d.school:
            d.school.stop_event = self.cancel.stopped
        with d.session.cancellable_read(self.cancel):
            if d.school and d.school.case != "ok":
                page = d.catalog.available(q or None, number, size)
                d.board.source = "刚刚查询"
            else:
                page = d.search(q, number, size, refresh=args.get("refresh") is True)
        self.cancel.check()
        self.listing = list_view(d, page, q, number, size)
        self._remember(page.rows)
        fresh = self.listing["src"] == "live"
        if fresh:
            # 同一教学班的实时人数和排课也用于候选详情，身份变化不能替换原监控目标。
            for row in page.rows:
                key = key_of(row)
                for group in (d.candidates, d.board.watched):
                    if key in group and identity(group[key]) == identity(row):
                        group[key].update(row)
        if not q:
            self.total = page.total
        if d.snapshot and d.snapshot.term_id == d.catalog.details.cache.term:
            d.catalog.details.start(page, full=not q and number == 1 and size == 150, fresh=fresh)
        self.error = ""

    def _selected(self):
        d = self.desk
        if d.school:
            d.school.stop_event = self.cancel.stopped
        with d.session.cancellable_read(self.cancel):
            rows = d.catalog.selected()
        self.cancel.check()
        self._set_mine(rows)

    def _set_mine(self, rows):
        d = self.desk
        mine = index_rows(d.session, rows)
        d.board.sync(rows)
        self.mine, self.mine_at = mine, millis()
        self._remember(rows)

    def _target(self, key, source):
        row = source.get(key) if isinstance(key, str) else None
        if not row:
            raise ClientError("教学班不存在或列表已经变化，请重新核对。")
        return row

    def _confirmed(self, args, source):
        ids, checks = args.get("ids"), args.get("confirm")
        if (not isinstance(ids, list) or not ids or not all(isinstance(k, str) for k in ids)
                or len(set(ids)) != len(ids)):
            raise ClientError("请明确选择不重复的教学班。")
        rows = [self._target(k, source) for k in ids]
        expected = [[k, r.get("kcmc"), printable(r.get("jxbdm")) or "未知",
                     printable(r.get("jxbmc")) or "未知"] for k, r in zip(ids, rows)]
        if checks != expected:
            raise ClientError("教学班与核对窗口不一致，请重新核对。")
        return rows

    def _receipt(self, row, result, drop=False):
        self.debug.outcome(drop, result["o"])
        self.receipts.appendleft(dict(key=NetworkTrace.receipt(key_of(row)), id=key_of(row),
                                      title=course(self.desk.session, row)["title"],
                                      at=millis(), o=result["o"], m=("退选 · " if drop else "") + result["m"],
                                      drop=drop))

    def _record(self, row, outcome, report):
        self._receipt(row, reply(outcome, report))

    def _write(self, op, args):
        d = self.desk
        rows = self._confirmed(args, {"batch": d.candidates, "drop": self.mine}.get(op, self.rows))
        if op == "batch":
            return self._batch(rows)
        if len(rows) != 1:
            raise ClientError("本次只能操作一个教学班。")
        row = rows[0]
        key = key_of(row)
        def confirm(kind, prompt):
            if kind == "weight":
                return args.get("weight", "")
            return kind == ("confirm" if op == "add" else "drop")
        ui = Readout(confirm, lambda text: self.job.update(text=text))
        if op == "add":
            if args.get("weighted") is not bool(d.snapshot and d.snapshot.weighted):
                raise ClientError("选课模式发生变化，请重新核对。")
            if key not in set(self.listing["ids"]) | set(d.candidates):
                raise ClientError("请在当前检索页或候选中选定教学班。")
            if key in d.candidates and identity(row) != identity(d.candidates[key]):
                raise ClientError("教学班信息已变，请先移除旧候选。")
            ret = d.submit(key, None, ui, page=Page([row], 1))
            result = reply(ret, ui.summary())
            self._receipt(row, result)
        else:
            with d.session.network.target(key):
                ret = d.drop(row, ui)
            if ret.rows is not None:
                self._set_mine(ret.rows)
            kind = ("withdrawn" if ret.verified else "uncertain" if ret.unknown else
                    "actionRequired" if "需要" in ret.title else "declined")
            result = dict(o=kind, m="退选结果未知，请核对已选。不会自动重发。" if ret.unknown
                          else reason(ui.summary(), ret.title))
            if ret.verified and args.get("removeOnDrop", self.prefs.get("removeOnDrop")) is True:
                saved = d.candidates.get(key) or d.board.watched.get(key)
                if saved:
                    try:
                        if (saved.get("jxbdm") and row.get("jxbdm")
                                and printable(saved["jxbdm"]) != printable(row["jxbdm"])):
                            raise ClientError("教学班已变。")
                        self.monitor.remove(key)
                        d.remove(key)
                        result["cleanup"] = "已从本地名单移除此教学班。"
                    except ClientError as exc:
                        self.debug.failure("drop", exc)
                        result["cleanup"] = "本地清理未完成，请检查候选和监控名单。"
                    result["m"] += " " + result["cleanup"]
            self._receipt(row, result, True)
        return result

    def _batch(self, rows):
        d = self.desk
        results = {key_of(r): dict(id=key_of(r), st="ready", m="") for r in rows}
        batch = self.batch = dict(st="run", at=millis(), rows=list(results.values()), stop=False, why="")
        def update(row, outcome, report, unsent=False):
            r = results[key_of(row)]
            if outcome is None:
                r.update(st="unsent" if unsent else "skip", m=report)
                return
            self._record(row, outcome, report)
            result = reply(outcome, report)
            st = {"uncertain": "review", "actionRequired": "todo"}.get(result["o"], result["o"])
            r.update(st=st, m=result["m"])
            if st in ("review", "todo"):
                batch["why"] = result["m"]
        def progress(text):
            self.job.update(text=text)
            for key, r in results.items():
                if text.endswith("· " + key):
                    r["st"] = "sent"
        try:
            with d.school.batch() if d.school else nullcontext():
                d.board.batch(d, rows, Readout(None, progress), self.cancel.stopped, on_result=update)
        finally:
            for r in results.values():
                if r["st"] in ("ready", "sent"):
                    r.update(st="unsent", m="未提交")
            batch["st"] = "done"
        return batch

    def _command(self, op, a):
        d = self.desk
        if op == "login":
            if not d:
                self.debug.begin_login("demo" if a.get("mode") == "demo" else "online")
            with self.debug.operation("login"), self._activity("login", self.cancel.stopped) as action:
                return self._login(a, action)
        if op == "forget":
            CookieStore().delete()
            self.saved = False
            return
        if op == "timeouts" and not d:
            self.timeouts = Timeouts(**a["values"])
            return
        if not d or not d.ready:
            raise ClientError("请先登录。")
        b, mon = d.board, self.monitor
        if op in _WRITE:
            return self._write(op, a)
        if op == "logout":
            self._logout()
        elif op == "query":
            self._search(a)
        elif op == "mine":
            self._selected()
        elif op == "refresh":
            with d.session.cancellable_read(self.cancel):
                d.refresh()
            self.config_at = millis()
            if mon.running and d.snapshot.weighted is not False:
                mon.end("选课模式发生变化，已停止监控。")
        elif op == "remember":
            d.save_cookie()
            self.saved = True
        elif op == "preload":
            d.catalog.details.paused = a.get("paused") is True
        elif op == "remove":
            unwatched = b.remove_many(a["scope"], a["ids"])
            return dict(removed=len(a["ids"]), unwatched=unwatched)
        elif op in ("candidate", "toggle"):
            key = a.get("id")
            row = self._target(key, self.rows)
            if op == "toggle":
                if not b.toggle(row):
                    mon.remove(key)
            elif key in d.candidates:
                d.remove(key)
                mon.remove(key)
            else:
                d.keep(row)
        elif op == "start":
            rows = self._confirmed(a, d.candidates)
            if len(rows) == 1 and key_of(rows[0]) not in b.watched:
                b.toggle(rows[0])
            mon.start(rows, a.get("mode"), a.get("interval"))
            self.wake.set()
        elif op == "resume":
            mon.resume()
            self.wake.set()
        elif op == "demo" and d.school:
            if a.get("reset") is True:
                self._logout()
                self.debug.begin_login("demo")
                with self.debug.operation("login"), self._activity("login", self.cancel.stopped) as action:
                    return self._login(dict(mode="demo"), action, reset=True)
            if a.get("case") in CASES:
                d.school.case = a["case"]
            if a.get("release") is True:
                d.school.release()
            if "wd" in a or "weighted" in a:
                if "wd" in a:
                    d.school.can_drop = a["wd"]
                if "weighted" in a:
                    d.school.weighted = a["weighted"] is True
                d.refresh()
                self.config_at = millis()
                if d.school.weighted:
                    mon.end("已切换权重模式")
        else:
            raise ClientError("操作无效。")

    def _cancel(self):
        self.cancel.cancel()
        if self.pending:
            self.pending.session.clear()
        if self.batch and self.batch["st"] == "run":
            self.batch.update(stop=True, why="已停止后续提交")

    def cancel_docs(self):
        with self.guard:
            for loader, stop in self.docs.values():
                loader.cancel(stop)

    def _document(self, a):
        d = self.desk
        if not d or not d.ready:
            raise ClientError("会话已结束。")
        row = self._target(a.get("id"), self.rows)
        loader, stop = d.catalog.details, threading.Event()
        if a.get("kind") != "cal":
            raise ClientError("未知资料类型。")
        pair = ("cal", key_of(row))
        with self.guard:
            if pair in self.docs or len(self.docs) >= 2:
                raise ClientError("资料读取中，请稍后重试。")
            self.docs[pair] = (loader, stop)
        try:
            with self._activity("doc", stop, task=pair[1]), loader.cancellable(stop):
                return calendar_view(d.session, d.catalog.calendar(pair[1]))
        finally:
            with self.guard:
                self.docs.pop(pair, None)

    def _save_prefs(self, update):
        save_preferences({**self.prefs, **update})
        self.prefs = load_preferences()

    def dispatch(self, a):
        op = a.get("op")
        if op == "state":
            return self.state(a.get("since"))
        with self.guard:
            if self.stop.is_set() or a.get("epoch") != self.epoch:
                raise ClientError("页面会话已变化，请刷新。")
            debug = self.debug
            if op in ("debug", "openLogs"):
                if op == "openLogs":
                    return debug.open_folder()
                return debug.read(a, save_enabled=lambda value: self._save_prefs({"debugEnabled": value}))
        with debug.operation(op) if op != "login" else nullcontext():
            return self._dispatch(op, a)

    def _dispatch(self, op, a):
        if self.stop.is_set() or a.get("epoch") != self.epoch:
            raise ClientError("页面会话已变化，请刷新。")
        if op == "network":
            with self.guard:
                if not self.desk or not self.desk.ready or a.get("epoch") != self.epoch:
                    raise ClientError("当前网络记录已清空。")
                return self.desk.session.network.read(a)
        if op == "doc":
            return self._document(a)
        if op == "cached":
            d = self.desk
            if not d or not d.ready:
                return {}
            calendars = {}
            for key in a.get("ids", [])[:300]:
                self._target(key, self.rows)
                item = d.catalog.details.cache.get("jxrl", key)
                if item is not None:
                    calendars[key] = calendar_view(d.session, item)
            return calendars
        with self.guard:
            if op == "prefs":
                patch = a.get("prefs")
                if not isinstance(patch, dict) or patch.keys() not in ({"theme", "cols"}, {"removeOnDrop"}):
                    raise ClientError("偏好设置无效。")
                self._save_prefs(patch)
                return
            if op == "stop":
                if a.get("scope") == "doc":
                    pair = a.get("kind"), a.get("id")
                    if pair in self.docs:
                        loader, stop = self.docs[pair]
                        loader.cancel(stop)
                    return
                if a.get("scope") == "batch":
                    if self.job and self.job["op"] == "batch" and a.get("seq") == self.serial_number:
                        self._cancel()
                    return
                if self.job and self.job["op"] not in ("add", "drop"):
                    self._cancel()
                self.cancel_docs()
                return
            if op in ("pause", "end") and self.monitor:
                self.monitor.pause() if op == "pause" else self.monitor.end()
                self.debug.observe(self.desk, self.monitor)
                return
            if self.job or a.get("seq") != self.serial_number:
                raise ClientError("另一个操作正在处理或已处理，请核对最新状态。")
            if op == "remove":
                if a.get("epoch") != self.epoch or not self.desk or not self.desk.ready:
                    raise ClientError("请先登录后核对名单。")
                # 监控可能占用串行通道查重。先中断这批目标的后续提交，等本轮返回再保存名单。
                keys = self.desk.board.removal_keys(a.get("scope"), a.get("ids"))
                self.monitor.remove_many(keys)
            self.serial_number += 1
            self.cancel = DetailRequest()
            self.job = dict(op=op, at=millis(), text=_LABELS.get(op, "正在处理"))
            if self.monitor and op in (*_WRITE, "logout"):
                self.monitor.pause()
            if (self.monitor and op in ("toggle", "candidate")
                    and isinstance(a.get("id"), str) and a["id"] in self.desk.board.watched):
                # 在等待串行通道前先撤销该目标尚未发出的提交。
                self.monitor.remove(a["id"])
            if op in (*_WRITE, "logout", "start"):
                self.cancel_docs()
        try:
            with self.serial:
                if a.get("epoch") != self.epoch or self.stop.is_set():
                    raise ClientError("会话已变化，请重新核对。")
                if self.desk:
                    self.desk.catalog.details.foreground = True
                track = op in (*_WRITE, "query", "mine", "refresh")
                with self._activity(op, self.cancel.stopped) if track else nullcontext():
                    return self._command(op, a)
        except ClientError as exc:
            if self.desk and self.desk.session.halted:
                self.error = str(exc)
            raise
        finally:
            with self.serial:
                try:
                    if self.desk:
                        self.desk.catalog.details.foreground = False
                        if self.desk.session.halted:
                            self._logout(self.error or "会话已停止，请核对已选记录后再操作。")
                        else:
                            self._publish()
                finally:
                    with self.guard:
                        self.job = None
                    self.wake.set()
