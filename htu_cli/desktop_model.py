"""桌面单会话控制器。操作在工作线程执行，Tk 留在主线程。"""

import time
from collections import deque
from dataclasses import dataclass, field
from itertools import combinations
from queue import Queue
from threading import Thread

from .auth import authenticate
from .board import CourseBoard
from .calendar import State, compare
from .cookie_store import CookieStore
from .course_demo import CourseSchool
from .courses import TERM, Catalog, printable, safe_text, course_value
from .demo import DemoUser
from .enroll import attempt
from .selection import START, END_EXCLUSIVE
from .transport import (
    ADD, DROP, CARDS, ENTRY, HOME, LOGIN, PUBLIC, WELCOME, ClientError, Session, https_exchange,
    redirect_hint,
)
from .withdraw import withdraw


_STEPS = {ENTRY: "入口", HOME: "首页", WELCOME: "教务桌面", LOGIN: "登录", "/yzm": "验证码",
          CARDS: "选课卡片", PUBLIC + "config": "config", PUBLIC + "kxkc": "kxkc",
          PUBLIC + "yxkc": "yxkc", CARDS + "jxrl": "jxrl",
          ADD: "add", DROP: "cancel"}


def measured_exchange(exchange, history, clock, *, closed=lambda: False):
    """只保留固定步骤名、状态和耗时。请求、参数、响应和底层异常均不进记录。"""
    def call(request):
        path = request.selector.partition("?")[0]
        step = _STEPS.get(path, "其他")
        start = clock()
        status = "连接未完成"
        try:
            reply = exchange(request)
            status = f"HTTP {reply.status}"
            if 300 <= reply.status < 400:
                status += "  " + redirect_hint(reply, path).split("。")[0]
            return reply
        except TimeoutError:
            status = "超时"
            raise
        finally:
            if not closed():
                history.append(f"{request.get_method()}  {step}    {status}    {clock() - start:.2f} 秒")
    return call


@dataclass(repr=False)
class Login:
    account: str = ""
    secret: str = ""

    def clear(self):
        self.account = self.secret = ""


@dataclass(repr=False)
class Prompt:
    kind: str
    text: str
    image: object = None
    answer: Queue = field(default_factory=Queue)


class Readout:
    """将业务层的人工步骤交给窗口，问题和答案都不记录到磁盘。"""

    def __init__(self, prompt, progress=lambda text: None):
        self.prompt = prompt
        self.progress = progress
        self.lines = []
        self.login = None

    def tell(self, text):
        self.lines.append(text)
        if text.startswith(("正在提交选课请求", "本次 add 结果未知")):
            self.progress(text)

    def summary(self):
        return "\n".join(self.lines)

    def ask(self, prompt, *, kind=None):
        if kind:
            return self.prompt(kind, prompt)
        if self.login is not None:
            if self.login.account:
                account, self.login.account = self.login.account, ""
                return account
            return self.prompt("auth", self.summary() + "\n" + prompt)
        return self.prompt("weight", prompt)

    def confirm_enrollment(self, task):
        accepted = self.prompt("confirm", self.summary() + f"\n仅提交上方教学班，任务号 {task}。") is True
        if accepted:
            self.progress("正在核对已选记录")
        return accepted

    def secret(self, prompt):
        if self.login.secret:
            secret, self.login.secret = self.login.secret, ""
            return secret
        return self.prompt("password", prompt)

    def captcha(self, image):
        return self.prompt("captcha", "输入图片中的验证码", image)


class Worker:
    """通过队列收发纯数据，任务结束前不排队处理第二次点击。"""

    def __init__(self):
        self.events = Queue()
        self.busy = False

    def _prompt(self, kind, text, image=None):
        request = Prompt(kind, text, image)
        self.events.put(("prompt", request))
        reply = request.answer.get()
        if reply is None:
            raise ClientError("已取消，未继续操作。")
        return reply

    def start(self, job):
        if self.busy:
            raise ClientError("正在处理上一次操作。")
        self.busy = True

        def run():
            ui = Readout(self._prompt, lambda text: self.events.put(("progress", text)))
            try:
                result = job(ui)
            except ClientError as exc:
                self.events.put(("error", str(exc)))
            except Exception:
                # 不向界面复述底层异常，其内容可能包含敏感数据。
                self.events.put(("error", "操作未完成，请核对会话和返回格式。"))
            else:
                self.events.put(("done", (result, ui.summary())))

        Thread(target=run, daemon=True, name="htu-request").start()


def task_id(row):
    key = printable(row.get("kcrwdm"))
    if not key:
        raise ClientError("该行缺少可识别的课程任务号，请人工核对。")
    return key


def describe_target(session, row):
    """预览和最终核对使用同样的版式，最终核对传入服务器刚返回的目标。"""
    def value(key):
        return course_value(session, row, key)
    return (f"▎{value('kcmc')}\n"
            f"教学班　{value('jxbmc')}　　班代码　{value('jxbdm')}\n"
            f"任务号　{value('kcrwdm')}\n"
            f"教师　{value('teaxm')}　　学分　{value('xf')}　　学时　{value('zxs')}\n"
            f"已选　{value('jxbrs')}　　限选　{value('pkrs')}\n"
            f"后续上课时间　{value('sksj')}")


class Desk:
    def __init__(self, mode, timeouts, *, demo_case="ok", demo_school=None):
        if mode not in ("demo", "password", "cookie", "saved"):
            raise ClientError("登录方式无效。")
        self.mode = mode
        self.cookie_saved = False
        self.cookie_warning = ""
        self.school = None
        self.clock = None
        self.candidates = {}
        self.history = deque(maxlen=20)
        self.snapshot = None
        self.ready = False
        if mode == "demo":
            self.school = demo_school if demo_school is not None else CourseSchool(demo_case)
            self.school.status_case = "second"
            self.clock = lambda: END_EXCLUSIVE if demo_case == "closed" else START
            exchange, now = self.school, self.school.monotonic
        else:
            exchange, now = https_exchange, time.monotonic
        self.session = Session(measured_exchange(exchange, self.history, now,
                                                 closed=lambda: self.session.halted),
                               timeouts=timeouts, monotonic=now)
        self.catalog = Catalog(self.session, demo=mode == "demo")
        self.web_demo = mode == "demo" and demo_school is not None
        if self.web_demo:
            from .detail_cache import DetailCache
            self.catalog.details.cache = DetailCache(self.session, demo=True, web_demo=True)
        self.board = CourseBoard(self.session, self.candidates)

    def login(self, values, ui, *, remember=False):
        ui.login = values
        try:
            if self.ready or self.session.halted:
                raise ClientError("请先结束上一次会话。")
            if self.mode == "saved":
                values.clear()
                values.secret = CookieStore().load()
            if self.mode == "password" and (not values.account.strip() or not values.secret):
                raise ClientError("请输入账号和密码。")
            if self.mode == "cookie" and not values.secret.strip():
                raise ClientError("请粘贴本人的 Cookie 或会话值。")
            actor = DemoUser(self.school, ui.tell) if self.school else ui
            ok = authenticate(
                self.session, actor, use_cookie=self.mode != "password",
                before_cookie_cards=lambda session, actor: self.refresh(),
            )
            if not ok:
                raise ClientError(ui.summary() or "未能确认登录状态。")
            if self.snapshot is None:
                self.refresh()
            self.board.bind(self.snapshot.term_id, self.mode == "demo", web_demo=self.web_demo)
            self.ready = True
            # 使用保存的会话期间，如果用户已在别处删除本地文件，不应自动恢复。
            if ((self.mode == "saved" and CookieStore().exists())
                    or (remember and self.mode in ("cookie", "password"))):
                try:
                    self.save_cookie()
                except ClientError as exc:
                    # 会话已通过验证，不能因本机文件不可写而让用户重新登录。
                    self.cookie_warning = f"登录成功，但未能保存 Cookie。{exc}"
        except ClientError as exc:
            if self.history:
                steps = "\n".join(list(self.history)[-5:])
                raise ClientError(f"{exc}\n\n最近请求\n{steps}") from None
            raise
        finally:
            values.clear()
            ui.login = None
            if not self.ready:
                self.close()

    def save_cookie(self):
        if not self.ready or self.mode == "demo" or self.session.halted:
            raise ClientError("请先使用本人账号或 Cookie 登录教务系统。")
        CookieStore().save(self.session)
        self.cookie_saved = True

    def close(self):
        self.catalog.details.stop()
        self.session.clear()
        self.history.clear()
        self.board.clear()
        self.snapshot = None
        self.school = None
        self.ready = False
        self.cookie_saved = False
        self.cookie_warning = ""

    def diagnostics(self):
        return ("本次会话最近 20 次请求，退出后清空。HTTP 200 仍须核对业务结果。\n\n"
                + "\n".join(list(self.history)))

    def refresh(self):
        self.snapshot = None
        self.snapshot = self.catalog.config()
        if self.ready and self.board.term != self.snapshot.term_id:
            self.session.clear()
            raise ClientError("学期已更改，请重新登录后读取对应课程。")
        return self.snapshot

    def search(self, name, number, rows=150, *, refresh=False):
        return self.board.search(self.catalog, name, number, rows, refresh)

    def selected(self):
        rows = self.catalog.selected()
        self.board.sync(rows)
        return rows

    def keep(self, row):
        key = task_id(row)
        if key in self.candidates:
            raise ClientError("此任务已在候选中。")
        if not printable(row.get("kcmc")) or safe_text(self.session, key) != key:
            raise ClientError("课程名称或任务号无法核对。")
        self.candidates[key] = row.copy()

    def remove(self, key):
        if key in self.board.watched:
            self.board.toggle(self.board.watched[key])
        self.candidates.pop(key, None)

    def _calendars(self, rows):
        weekdays = "一二三四五六日"
        entries, schedule, summary = [], [], []
        for row in rows:
            task = task_id(row)
            name = safe_text(self.session, printable(row.get("kcmc"))) or "课程名未知"
            if entries and not self.school and self.catalog.details.cache.get("jxrl", task) is None:
                time.sleep(0.5)
            calendar = self.catalog.calendar(task)
            title = name + "  ·  " + safe_text(self.session, task)
            entries.append((title, calendar))
            schedule.append("▎" + title)
            if calendar.state != State.COMPLETE:
                schedule.append(f"{calendar.state.value}，{calendar.reason}，需人工核对。")
            if len(rows) == 1:
                schedule.append(f"可读取 {len(calendar.meetings)} 条排课明细")
            for m in calendar.meetings:
                periods = "、".join(map(str, sorted(m.periods)))
                times = (f"{m.start:%Y-%m-%d  %H:%M}–{m.end:%H:%M}"
                         if m.start else "日期时间待核对")
                place = safe_text(self.session, m.place) or "地点未知"
                slot = f"第{m.week}周  星期{weekdays[m.weekday-1]}  第{periods}节    {times}"
                if len(rows) > 1:
                    schedule.append(slot + "    " + place)
                    continue
                info = {key: course_value(self.session, vars(m), key)
                        for key in ("kxh", "jxhjmc", "xs", "pkrs", "teaxms", "jxbmc", "sknrjj")}
                schedule.extend((
                    "", "▎" + slot,
                    f"课序　{info['kxh']}　　教学环节　{info['jxhjmc']}　　学时　{info['xs']}"
                    f"　　排课人数　{info['pkrs']}",
                    f"授课老师　{info['teaxms']}　　教学场地　{place}",
                    f"教学班　{info['jxbmc']}",
                    f"授课内容　{info['sknrjj']}",
                ))
            schedule.append("")
        for (a, left), (b, right) in combinations(entries, 2):
            result = compare(left, right)
            summary.append(result.verdict.value + "    " + a + "  /  " + b)
            groups = {}
            for week, day, period in result.overlaps:
                groups.setdefault((week, day), []).append(str(period))
            for (week, day), periods in groups.items():
                summary.append(f"第{week}周  星期{weekdays[day-1]}  第{'、'.join(periods)}节")
            if result.incomplete and result.overlaps:
                summary.append("另有未知排课，需人工核对。")
            summary.append("")
        if summary:
            summary.extend(["只比较本次候选，未覆盖完整课表。线上课程也参与比较。", ""])
        return "\n".join(summary + schedule).strip()

    def calendar(self, row):
        return self._calendars([row])

    def compare(self):
        if len(self.candidates) < 2:
            raise ClientError("至少加入两门候选课才能比较。")
        return self._calendars(list(self.candidates.values()))

    def drop(self, row, ui):
        if not self.ready:
            raise ClientError("当前会话尚未登录。")
        self.session.check_drop(task_id(row))
        ui.lines.clear()
        result = withdraw(self.catalog, row.copy(), confirm=lambda text: ui.ask(text, kind="drop"),
                          tell=ui.tell, progress=ui.progress, mock=self.mode == "demo",
                          refresh=self.refresh, describe_target=describe_target)
        if result.rows is not None:
            self.board.sync(result.rows)
        return result

    def submit(self, key, weighted, ui, *, page=None):
        if not self.ready:
            raise ClientError("当前会话尚未登录。")
        self.session.check_add(key)
        if page is None and key not in self.candidates:
            raise ClientError("请从我的候选中选择一门。")
        row = page.target(key) if page is not None else self.candidates[key]
        ui.lines.clear()
        snapshot = self.snapshot
        if not snapshot or snapshot.term_id != TERM:
            raise ClientError("学期不明或已改变，请在“选课状态”刷新配置。")
        if weighted is None:
            weighted = snapshot.weighted
        if type(weighted) is not bool or (not self.school and snapshot.weighted is not weighted):
            raise ClientError("选课模式不一致或无法确认，请在“选课状态”刷新配置。")
        ui.tell("离线模拟 · 不会实际选课" if self.school else "真实联网 · 确认后将向教务系统提交")
        ui.tell(snapshot.summary + ("  ·  权重选课" if weighted else "  ·  普通选课"))
        before = self.session.add_count
        outcome = attempt(self.catalog, key, weighted, ui, listed=True,
                          candidate=row, describe_target=describe_target)
        if self.session.add_count != before:
            self.board.record(row, outcome, ui.summary())
        return outcome
