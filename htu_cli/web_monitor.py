"""终端进程持有的监控计划。页面只读取快照或提交控制指令，不负责计时。"""

import time
from collections import deque
from threading import RLock

from .board import identity, key_of
from .courses import TERM, seat_opportunity
from .desktop_model import Readout
from .enroll import Outcome
from .transport import ClientError
from .watch import GroupWatch, Watch, WatchResult


def _stamp():
    return int(time.time() * 1000)


class Monitor:
    """调用方串行调度 tick 和业务操作。暂停、结束和读取快照不等待网络锁。"""

    def __init__(self, desk, record, *, monotonic=time.monotonic):
        self.desk = desk
        self._record = record
        self.on_error = None
        self._now = monotonic
        self._lock = RLock()
        self._driver = None
        self._state = "idle"
        self._mode, self._interval = "auto", 5
        self._plan, self._targets = {}, {}
        self._log = deque(maxlen=40)
        self._busy = self._rebuild = False
        self._due = self._next = 0
        self._why, self._chance = "", None
        self.updates = []

    @property
    def running(self):
        with self._lock:
            return self._state == "running"

    def due(self):
        with self._lock:
            return self.running and not self._busy and self._now() >= self._due

    def snapshot(self):
        with self._lock:
            w = self._driver
            count = w.submissions if w else 0
            sending = None
            if self._busy:
                # 只在 Session 已开始写入后才显示“提交中”。
                session = self.desk.session
                count = self._base_count + session.add_count - self._before
                if session.add_count > self._before:
                    sending = next((k for k in self._plan if session.write_state(k) == "unknown"), None)
            return {
                "st": self._state, "mode": self._mode, "iv": self._interval,
                "tg": [t.copy() for t in self._targets.values()],
                "q": w.polls if w else 0, "sub": count,
                "next": self._next if self.running and not self._busy else 0,
                "fly": ("submit" if sending else "query") if self._busy else None,
                "flyId": sending, "why": self._why, "chance": self._chance,
                "log": [item.copy() for item in self._log],
            }

    def _note(self, text, style=""):
        self._log.appendleft({"at": _stamp(), "t": text, "k": style})

    def _driver_for(self, rows, mode, interval):
        desk, board = self.desk, self.desk.board
        if not desk.ready or desk.session.halted:
            raise ClientError("请先登录。")
        if not desk.snapshot or desk.snapshot.term_id != TERM or board.term != TERM:
            raise ClientError("当前学期与监控名单不符，请重新核对。")
        if mode not in ("auto", "notify"):
            raise ClientError("请选择自动选课或仅提醒。")
        if mode == "auto" and desk.snapshot.weighted is not False:
            raise ClientError("自动选课只支持普通模式，可选择仅提醒。")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
            raise ClientError("请先勾选要监控的课程。")
        for row in rows:
            key = key_of(row)
            if (not key or key not in board.watched or key not in board.candidates
                    or identity(row) != identity(board.watched[key])
                    or identity(row) != identity(board.candidates[key])):
                raise ClientError("监控名单或教学班已变化，请重新核对。")
            desk.session.check_add(key)
            if not board.eligible(key):
                raise ClientError("有课程已选上或待核对，请更新监控目标。")
            if mode == "notify" and seat_opportunity(row) is None:
                raise ClientError("有课程人数未知，请先刷新核对。")
        keys = tuple(map(key_of, rows)) if mode == "auto" else None
        if len(rows) == 1:
            return Watch(desk.catalog, rows[0], seat_opportunity, interval=interval,
                         authorized_task=keys[0] if keys else None, monotonic=self._now, direct=mode == "auto")
        return GroupWatch(desk.catalog, rows, seat_opportunity, interval=interval,
                          authorized_tasks=keys, monotonic=self._now, direct=mode == "auto")

    def start(self, rows, mode, interval):
        with self._lock:
            if self._busy or self._state not in ("idle", "ended"):
                raise ClientError("已有监控计划，请先结束或继续原计划。")
            self._driver = self._driver_for(rows, mode, interval)
            self._mode, self._interval = mode, interval
            self._plan = {key_of(r): r.copy() for r in rows}
            note = "等待首次提交" if mode == "auto" else "等待首次查询"
            self._targets = {k: {"id": k, "st": "active", "note": note} for k in self._plan}
            self._state, self._why, self._chance = "running", "", None
            self._due, self._next = self._now(), _stamp()
            self._rebuild = False
            self.updates = []
            self._log.clear()
            self._note(f"开始监控 {len(rows)} 门，" + ("自动选课" if mode == "auto" else "仅提醒"))

    def pause(self):
        with self._lock:
            if self.running:
                self._driver.stop()
                self._state = "pausing" if self._busy else "paused"
                self._note("暂停中，等待本轮结束" if self._busy else "已暂停")

    def _restore(self):
        # 只从原授权快照收缩计划，运行中新增的勾选不能进入本次授权。
        rows = []
        board = self.desk.board
        for key, t in self._targets.items():
            if t["st"] != "active":
                continue
            if not board.eligible(key):
                if board.state(key) == "已选上":
                    t.update(st="done", note="清单内已有该课")
                else:
                    t.update(st="held", note="本次结果待核对")
                continue
            rows.append(self._plan[key])
        if not rows:
            self._finish("没有仍可操作的目标")
            return
        old = self._driver
        self._driver = self._driver_for(rows, self._mode, self._interval)
        self._driver.polls, self._driver.submissions = old.polls, old.submissions
        self._rebuild = False
        self._state = "running"

    def resume(self):
        with self._lock:
            if self._state != "paused" or self._busy:
                raise ClientError("请等监控暂停后再继续。")
            self._restore()
            if self.running:
                self._note("继续监控")

    def _finish(self, why):
        self._driver.stop()
        self._state, self._why = "ended", why
        self._note("已结束 · " + why)

    def end(self, why="手动结束"):
        with self._lock:
            if self._state in ("idle", "ended", "ending"):
                return
            if self._busy:
                self._driver.stop()
                self._state, self._why = "ending", why
            else:
                self._finish(why)

    def remove(self, key):
        self.remove_many({key})

    def remove_many(self, keys):
        """一次撤销同一批目标的后续授权，保留在途回执，剩余目标只重建一次。"""
        with self._lock:
            if self._chance in keys:
                self._chance = None
            if self._state in ("idle", "ended", "ending"):
                return
            removed = [key for key, t in self._targets.items() if key in keys and t["st"] == "active"]
            if not removed:
                return
            self._driver.stop()
            for key in removed:
                self._targets[key].update(st="held", note="已移出本次监控")
            label = removed[0] if len(removed) == 1 else f"{len(removed)} 门课程"
            self._note(f"{label} 已移出本次监控")
            if not any(t["st"] == "active" for t in self._targets.values()):
                self.end("名单内没有剩余目标")
            elif self.running:
                self._rebuild = True
                if not self._busy:
                    try:
                        self._restore()
                    except ClientError as exc:
                        # 取消勾选已经生效，剩余任务如无法核实，切勿让页面继续显示运行中。
                        self._finish(str(exc))

    def _sync(self, w, result, ui):
        """即使本轮被打断，已发送的目标也要保留实际回执。"""
        board = self.desk.board
        if isinstance(w, GroupWatch):
            if w.selected is not None:
                board.sync(w.selected)
            changes = w.updates
        elif w.submissions > self._base_count:
            row = result.row or self._plan[w.task]
            changes = [(row, result.outcome or Outcome.UNKNOWN, ui.summary())]
        elif result.row:
            changes = [(result.row, None, result.message)]
        else:
            changes = []
        for row, outcome, report in changes:
            key = key_of(row)
            # 自动提交使用授权时的快照，不能用它覆盖用户后来刷新的课程数据。
            if self._mode == "notify":
                for source in (board.candidates, board.watched):
                    if key in source and identity(source[key]) == identity(row):
                        source[key].update(row)
                self.updates.append(row.copy())
            if outcome is not None:
                board.record(row, outcome, report)
                self._record(row, outcome, report)
        return changes

    def _complete(self, result, changes, error):
        # 同组后面的教学班选上时，前面满额的同名班也会退出队列。保留原始回执，
        # 同时更新界面目标，避免暂停再继续时把它重新加入。
        pending = self._driver.pending if isinstance(self._driver, GroupWatch) else None
        for row, outcome, report in changes:
            key = key_of(row)
            t = self._targets[key]
            if outcome is not None:
                msg = next((s.removeprefix("服务器提示　") for s in report.splitlines()
                            if s.startswith("服务器提示　")), outcome.value)
                self._note(f"{key} · {msg}", "ok" if outcome == Outcome.ACK else "warn")
            if outcome == Outcome.ACK:
                t.update(st="done", note="已选上")
            elif outcome not in (None, Outcome.FULL, Outcome.NOT_OPEN):
                t.update(st="held", note=msg)
                error = f"{key} · {msg}"
            elif t["st"] != "active":
                continue
            elif pending is not None and key not in pending:
                t.update(st="done", note="已有记录或同名课程，已跳过")
            elif outcome == Outcome.FULL:
                t["note"] = "提交时已满，等下一轮"
            elif outcome == Outcome.NOT_OPEN:
                t["note"] = "非选课时间，等下一轮"
            else:
                t["note"] = report

        if error:
            self._finish(error)
        elif self._state == "ending":
            self._finish(self._why)
        elif self._mode == "notify" and result.row and result.next_seconds is None:
            self._chance = key_of(result.row)
            self._finish(f"{self._chance} 出现可选机会，仅提醒，未提交。")
        elif not any(t["st"] == "active" for t in self._targets.values()):
            self._finish("目标都已完成")
        elif self._state == "pausing" or self._rebuild or result.next_seconds is not None:
            delay = result.next_seconds or self._interval
            self._due, self._next = self._now() + delay, _stamp() + delay * 1000
            if self._state == "pausing":
                self._state = "paused"
                self._note("已暂停")
            elif self._rebuild:
                self._restore()
            else:
                self._note(result.message)
        else:
            self._finish(result.message)

    def tick(self):
        with self._lock:
            if not self.due():
                return
            # 用户可能在两轮之间手动刷新了已选。这里只读本地状态，不请求教务。
            if self._mode == "auto" and any(t["st"] == "active" and not self.desk.board.eligible(k)
                                            for k, t in self._targets.items()):
                self._driver.stop()
                try:
                    self._restore()
                except ClientError as exc:
                    self._finish(str(exc))
                if not self.running:
                    return
            self._busy = True
            self.updates = []
            w = self._driver
            self._before = self.desk.session.add_count
            self._base_count = w.submissions
        ui = Readout(None)
        error = ""
        try:
            try:
                result = w.tick(ui)
            except ClientError as exc:
                if self.on_error:
                    self.on_error("watch", exc)
                error = str(exc)
                result = WatchResult(error, outcome=Outcome.UNKNOWN)
            changes = self._sync(w, result, ui)
            with self._lock:
                self._complete(result, changes, error)
        except ClientError as exc:
            if self.on_error:
                self.on_error("watch", exc)
            with self._lock:
                self._finish(str(exc))
        except Exception:
            with self._lock:
                self._finish("监控处理异常，请核对已选记录。")
            raise
        finally:
            with self._lock:
                self._busy = False
