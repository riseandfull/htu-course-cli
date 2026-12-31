"""公共任选名额观察。每次 tick 只处理当前一轮，不启动线程、定时器或后台服务。"""

import math
import time
from dataclasses import dataclass, field
from threading import Event, Lock
from typing import Callable

from .courses import TERM, Catalog, printable, safe_text
from .enroll import Outcome, attempt
from .transport import ClientError


@dataclass(frozen=True)
class WatchResult:
    """next_seconds 为 None 时调用方须停止调度。"""

    message: str
    next_seconds: int | None = None
    row: dict | None = field(default=None, repr=False)
    outcome: Outcome | None = None


class _Stopped(Exception):
    """用户撤销了监控授权。"""


class _Consent:
    """每次复查只允许确认已获授权的任务，其他人工步骤一律停止。"""

    def __init__(self, ui, authorized_task, check, session):
        self._ui = ui
        self._authorized_task = authorized_task
        self._check = check
        self._session = session
        self._add_count = session.add_count
        self.responses = []

    def tell(self, text):
        self._ui.tell(text)
        # 输出最终进度时仍可撤销。写入发生后不得打断结果处理和对账。
        if self._session.add_count == self._add_count:
            self._check()
        else:
            self.responses.append(text)

    def confirm_enrollment(self, task: str) -> bool:
        self._check()
        authorized, self._authorized_task = self._authorized_task, None
        if authorized is None or authorized != task:
            raise ClientError("本次授权与选课目标不符，已停止。")
        return True

    def ask(self, prompt):
        raise ClientError("出现未授权的人工步骤，已停止，请自行核对。")


def _identity(row):
    return tuple(printable(row.get(k)) for k in ("kcrwdm", "kcmc", "jxbdm", "jxbmc"))


def _read_timeout(error):
    # transport 把底层错误转换为不含敏感信息的 ClientError，config 另包装一层耗时。
    # 只认保留的 TimeoutError 类型，不凭提示文字重试。
    cause = error.__context__
    if type(cause) is ClientError:
        cause = cause.__context__
    return type(error) is ClientError and isinstance(cause, TimeoutError)


def _validate(catalog, row):
    if not isinstance(row, dict):
        raise ClientError("请先指定课程。")
    task, name, group, group_name = _identity(row)
    if (not task or not isinstance(row.get("kcmc"), str) or not name or not (group or group_name)
            or any(safe_text(catalog.session, v) != v for v in (task, name, group, group_name) if v)):
        raise ClientError("课程任务号、名称或教学班无法核实，不能开始观察。")
    return task


class _Monitor:
    """仅以单调时钟计算间隔与退避，是否受理由教务系统决定。"""

    def __init__(self, catalog, opportunity, interval, authorization, monotonic, direct):
        if type(interval) is not int or not 5 <= interval <= 86400:
            raise ClientError("观察间隔请填写 5 至 86400 之间的整数秒。")
        if not callable(opportunity):
            raise ClientError("请指定可核实的名额条件。")
        if direct and not authorization:
            raise ClientError("直接提交需要授权具体教学班。")
        self._direct = direct
        self._catalog = catalog
        self._opportunity = opportunity
        self._authorization = authorization
        self._interval = interval
        self._monotonic = monotonic
        self._due = None
        self._timeouts = 0
        self.polls = self.submissions = 0
        self._running = Lock()
        self._stopped = Event()
        self._catalog.details.monitoring = True
        self._catalog.details.interrupt_background()

    @property
    def interval(self):
        return self._interval

    @property
    def active(self):
        return not self._stopped.is_set()

    def stop(self):
        """撤销未来的请求。已发出的写请求仍按原规则对账。"""
        self._stopped.set()
        self._authorization = ()
        self._catalog.details.monitoring = False

    def _check(self):
        if not self.active:
            raise _Stopped("已停止观察。")
        if self._catalog.session.halted:
            raise ClientError("会话已停止，不再发送请求。")

    def _eligible(self, row, candidate):
        if _identity(row) != _identity(candidate):
            raise ClientError("课程或教学班与指定目标不一致，已停止观察。")
        value = self._opportunity(row.copy())
        if type(value) is not bool:
            raise ClientError("无法确认本门课程的可选条件，已停止，请人工核实。")
        return value

    def _wait(self, row, message):
        self._check()
        self._due = self._monotonic() + self.interval
        return WatchResult(message, self.interval, row)

    def tick(self, ui) -> WatchResult:
        """不在此处睡眠。禁止重入，处理异常、终态或手动停止后不再请求。"""
        if not self._running.acquire(blocking=False):
            raise ClientError("本轮观察尚未结束，不重复查询。")
        try:
            self._new_round()
            if not self.active:
                return WatchResult("已停止观察。")
            try:
                result = self._poll(ui)
            except _Stopped as exc:
                result = WatchResult(str(exc))
            if result.next_seconds is None:
                self.stop()
            return result
        except BaseException:
            self.stop()
            raise
        finally:
            self._running.release()

    def _new_round(self):
        """子类可以清空上轮显示数据。仅在成功取得独占锁后调用。"""

    def _poll(self, ui):
        self._check()
        if self._due is not None:
            left = math.ceil(self._due - self._monotonic())
            if left > 0:
                return WatchResult("正在等待下一轮观察。", left)
        session = self._catalog.session
        before = session.add_count
        try:
            result = self._observe(ui)
        except ClientError as exc:
            if session.halted or session.add_count != before or not _read_timeout(exc):
                raise
            self._check()
            if self._timeouts >= 2:
                raise ClientError("连续三轮只读查询超时，已停止观察，未提交。") from None
            self._timeouts += 1
            delay = self.interval * self._timeouts
            self._due = self._monotonic() + delay
            return WatchResult(f"只读查询超时，{delay} 秒后重新核对目标（{self._timeouts}/2）。", delay)
        self._timeouts = 0
        return result

    def _check_config(self):
        snapshot = self._catalog.snapshot or self._catalog.config()
        self._check()
        if snapshot.term_id != TERM:
            raise ClientError("学期不明或已经变化，已停止观察，未提交。")
        if snapshot.weighted is not False:
            raise ClientError("启用权重或未能确认普通模式，已停止观察，未提交。")

    def _send(self, row, ui, selected=None):
        self._check()
        task = printable(row["kcrwdm"])
        if not self._authorization or task not in self._authorization:
            raise _Stopped("该任务没有有效授权，已停止观察。")
        consent = _Consent(ui, task, self._check, self._catalog.session)
        before = self._catalog.session.add_count
        try:
            outcome = attempt(self._catalog, task, False, consent, before_send=self._check,
                              candidate=row, listed=True, batch_selected=selected, direct_monitor=self._direct)
        finally:
            self.submissions += self._catalog.session.add_count - before
        return outcome, "\n".join(consent.responses)


class Watch(_Monitor):
    """绑定单个会话和教学班。未授权具体任务号时只提醒。"""

    def __init__(self, catalog: Catalog, row: dict, opportunity: Callable[[dict], bool | None],
                 *, interval=5, authorized_task: str | None = None, clock=None, monotonic=time.monotonic,
                 direct=False):
        task = _validate(catalog, row)
        self._candidate = row.copy()
        if authorized_task is not None and (type(authorized_task) is not str or authorized_task != task):
            raise ClientError("获授权的任务号与指定课程不一致，未开始观察。")
        authorization = None if authorized_task is None else (task,)
        super().__init__(catalog, opportunity, interval, authorization, monotonic, direct)

    @property
    def task(self):
        return printable(self._candidate["kcrwdm"])

    def _check(self):
        super()._check()
        self._catalog.session.check_add(self.task)

    def _observe(self, ui):
        self.polls += 1
        if self._direct:
            self._check_config()
            row = self._candidate.copy()
            outcome, _ = self._send(row, ui)
            if outcome in (Outcome.FULL, Outcome.NOT_OPEN):
                # 暂停或结束可能发生在等待响应时，仍须保留本次回执。
                delay = self.interval if self.active else None
                if delay:
                    self._due = self._monotonic() + delay
                return WatchResult(outcome.value + ("，等待下一轮。" if delay else "，已停止。"),
                                   delay, row, outcome)
            return WatchResult("监控已结束。" + outcome.value + "，请核对已选记录。",
                               row=row, outcome=outcome)
        # 仅提醒和兼容的余量观察模式按名称核实机会。
        page = self._catalog.available(self._candidate["kcmc"])
        self._check()
        if len(page.rows) != page.total:
            raise ClientError("目标搜索结果不完整，无法确认唯一性，已停止观察。")
        row = page.target(self.task)
        if not self._eligible(row, self._candidate):
            return self._wait(row, "尚未发现可选机会，继续观察。")
        self._check()
        if self._authorization is None:
            return WatchResult("已发现可选机会，请核实教务页面。仅提醒，未提交。", row=row)
        self._check_config()
        outcome, _ = self._send(row, ui)
        if outcome is Outcome.FULL:
            # 下一轮由名称检索开始，重新确认任务号和名额，不重放旧请求。
            return self._wait(row, "本次未选上，服务器提示名额已满。继续监控。")
        return WatchResult("观察已结束。" + outcome.value + "，请核对已选记录。",
                           row=row, outcome=outcome)


class GroupWatch(_Monitor):
    """仅本次运行的队列随结果缩减，原课程列表不变。直接监控逐门使用已授权的行。"""

    def __init__(self, catalog: Catalog, rows: list[dict], opportunity: Callable[[dict], bool | None],
                 *, interval=5, authorized_tasks: tuple[str, ...] | None = None, clock=None,
                 monotonic=time.monotonic, direct=False):
        if not isinstance(rows, list) or not rows:
            raise ClientError("请先指定要监控的教学班。")
        self._pending = {_validate(catalog, row): row.copy() for row in rows}
        if len(self._pending) != len(rows):
            raise ClientError("监控目标含重复的任务号。")
        if authorized_tasks is not None and (
                type(authorized_tasks) is not tuple or authorized_tasks != tuple(self._pending)):
            raise ClientError("授权的任务号或顺序与监控组不一致，未开始观察。")
        self._new_round()
        super().__init__(catalog, opportunity, interval, authorized_tasks, monotonic, direct)

    @property
    def pending(self) -> dict[str, dict]:
        """窗口读取副本，编辑列表或修改显示行不会改变本次授权。"""
        return {key: row.copy() for key, row in self._pending.items()}

    def _new_round(self):
        self.updates: list[tuple[dict, Outcome | None, str]] = []
        self.selected: list[dict] | None = None

    def _available(self):
        # 不走检索缓存。若清单跨页，各页总数、条数和任务唯一性须一致。
        page = self._catalog.available()
        total = page.total
        seen, found = set(), {}
        number = 1
        while True:
            self._check()
            if page.total != total or len(page.rows) != min(150, total - len(seen)):
                raise ClientError("监控清单分页数量不一致，已暂停整组。")
            for row in page.rows:
                task = printable(row.get("kcrwdm"))
                if not task or task in seen:
                    raise ClientError("监控清单任务号缺失或重复，已暂停整组。")
                seen.add(task)
                if task in self._pending:
                    _validate(self._catalog, row)
                    found[task] = row
            if len(seen) == total:
                return found
            number += 1
            self._check()
            page = self._catalog.available(page=number)

    def _observe(self, ui):
        for task in self._pending:
            if self._catalog.session.write_state(task) == "unknown":
                raise ClientError("监控组存在上次操作结果未知的课程，请先核对已选。")
        self.polls += 1
        if self._direct:
            self._check_config()
            self.updates = [(row.copy(), None, "等待提交") for row in self._pending.values()]
            # 本轮成功的课程仅用于同名去重，不可以当作完整的已选清单覆盖界面。
            with self._catalog.session.write_phase():
                return self._submit_group(list(self._pending), set(), ui, [])
        found = self._available()
        ready, missing = [], set()
        for task, target in self._pending.items():
            row = found.get(task)
            if row is None:
                missing.add(task)
                message = "可选清单缺少目标，等待核对已选。"
            else:
                available = self._eligible(row, target)
                if available:
                    ready.append(task)
                message = "发现可选机会，尚未提交。" if available else "尚未发现可选机会。"
                self._pending[task] = row.copy()
            self.updates.append(((row or target).copy(), None, message))
        self._check()
        if not ready and not missing:
            return self._wait(None, f"仍在监控 {len(self._pending)} 个教学班，尚未发现可选机会。")
        if self._authorization is None:
            if missing:
                raise ClientError("可选清单缺少监控目标，已暂停整组。")
            for task in ready:
                ui.tell(f"发现可选机会　{found[task]['kcmc']} · {task}")
            return WatchResult(f"发现 {len(ready)} 个可选教学班。仅提醒，未提交。", row=found[ready[0]])

        self._check_config()
        with self._catalog.session.write_phase():
            self._check()
            self.selected = self._catalog.selected()
            self._check()
            return self._submit_group(ready, missing, ui, self.selected)

    def _submit_group(self, ready, missing, ui, selected):
        keys = {printable(row.get("kcrwdm")) for row in selected}
        names = {printable(row.get("kcmc")) for row in selected}
        if "" in keys or "" in names or len(keys) != len(selected):
            self.selected = None
            raise ClientError("已选清单不足以核对监控目标，已暂停整组。")
        indexes = {task: i for i, task in enumerate(self._pending)}

        def skip_selected():
            for task, row in list(self._pending.items()):
                if (task in keys or row["kcmc"] in names
                        or self._catalog.session.write_state(task) == "selected"):
                    i = indexes[task]
                    if self.updates[i][1] is None:
                        self.updates[i] = (row, None, "已选中存在同一任务或同名课程，已跳过。")
                    del self._pending[task]

        # 有些页面选上后即从可选中移除。只允许通过已选记录解释缺项。
        skip_selected()
        if missing.intersection(self._pending):
            raise ClientError("未能在可选或已选清单中核实监控目标，已暂停整组。")
        succeeded = 0
        for task in ready:
            if task not in self._pending:
                continue
            row = self._pending[task]
            outcome, report = self._send(row, ui, selected)
            self.updates[indexes[task]] = (row.copy(), outcome, report)
            if outcome is Outcome.ACK:
                succeeded += 1
                selected.append(self._pending.pop(task))
                names.add(row["kcmc"])
                skip_selected()
            elif outcome not in (Outcome.FULL, Outcome.NOT_OPEN):
                return WatchResult(f"监控组已暂停。任务 {task} {outcome.value}，请核对已选记录。",
                                   row=row, outcome=outcome)
        if not self._pending:
            return WatchResult(f"本组监控已结束，本轮选上 {succeeded} 门，其余已有记录或同名。",
                               outcome=Outcome.ACK if succeeded else None)
        return self._wait(None, f"本轮选上 {succeeded} 门，仍在监控 {len(self._pending)} 个教学班。")
