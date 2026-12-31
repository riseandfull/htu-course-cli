"""登录后的公共任选菜单。只在本次会话中保存搜索结果与候选。"""

import time
from datetime import datetime

from .cookie_store import CookieStore
from .courses import (
    CATEGORY_ID, NOTICE, TERM, Catalog, Page, course_value, describe, online, printable, safe_text,
    seat_opportunity, show_comparison, show_config, show_selected,
)
from .enroll import Outcome, attempt
from .selection import BEIJING, PERIOD
from .transport import ClientError
from .watch import Watch
from .withdraw import withdraw

PAGE_SIZE = 150
SCREEN = 10


class CourseMenu:
    def __init__(self, catalog: Catalog, ui, *, mock: bool, clock=None, configured=False):
        self.catalog = catalog
        self.session = catalog.session
        self.ui = ui
        self.mock = mock
        self.clock = clock
        self.configured = configured
        self.candidates: dict[str, dict] = {}
        self.page = Page([], 0)
        self.search_name = None
        self.page_number = 1
        self.offset = 0
        self.outcome = None

    def run(self):
        actions = {
            "1": self._status, "2": self._search,
            "4": self._calendar, "5": self._keep, "6": self._manage,
            "7": self._compare, "8": lambda: show_selected(self.catalog, self.ui.tell),
            "9": self._enroll, "r": self._results, "w": self._watch, "d": self._drop,
            "n": lambda: self._move(1), "p": lambda: self._move(-1),
        }
        if not self.mock:
            actions["s"] = self._save_cookie
        try:
            self.ui.tell(f"\n河南师范大学教务  /  公共任选 {CATEGORY_ID}")
            self.ui.tell("观察学期 2026-2027-2，当前学期和开放情况请自行核对。")
            self.ui.tell(NOTICE)
            if self.mock:
                self.ui.tell("离线体验可先选 2 搜索“大学”，再选 5 输入 #1 #2。")
            while not self.session.halted:
                self._menu()
                choice = self.ui.ask("选择 > ").strip().lower()
                if self.session.halted:
                    break
                if choice in ("0", "q", "exit", "quit"):
                    break
                if choice not in actions:
                    self.ui.tell("请输入菜单中的数字或快捷键。")
                    continue
                try:
                    actions[choice]()
                except ClientError as exc:
                    if self.session.halted and self.outcome in (Outcome.UNKNOWN, Outcome.PRESENT):
                        self.ui.tell(str(exc))
                        return self.outcome
                    if self.session.halted:
                        raise
                    self.ui.tell(f"提示　{exc}")
            if self.session.halted and self.catalog.details.error:
                self.ui.tell(self.catalog.details.error)
                return self.outcome if self.outcome in (Outcome.UNKNOWN, Outcome.PRESENT) else False
            return self.outcome if self.outcome is not None else True
        except (EOFError, KeyboardInterrupt):
            if self.outcome in (Outcome.UNKNOWN, Outcome.PRESENT):
                return self.outcome
            raise
        finally:
            self.candidates.clear()
            self.page = Page([], 0)
            self.search_name = None
            self.configured = False

    def _record(self, result):
        # 其他任务的成功回执不能覆盖先前不明的结果，仍以退出码 3 提示对账。
        if self.outcome not in (Outcome.UNKNOWN, Outcome.PRESENT):
            self.outcome = result

    def _menu(self):
        mode = "离线模拟" if self.mock else "真实联网"
        write = "选课和退选均按 Y 确认"
        if self.outcome in (Outcome.UNKNOWN, Outcome.PRESENT):
            write += "  ·  存在待核对任务，请用 8 查看已选。其他课程仍可操作。"
        self.ui.tell(f"\n【{mode}】候选 {len(self.candidates)} 门 · {write}")
        loader = self.catalog.details
        if loader.running or loader.done:
            self.ui.tell(f"  资料缓存 {loader.done - loader.failed} 项  ·  "
                         f"已处理 {loader.done}/{loader.total}  ·  未缓存 {loader.failed} 项")
        elif loader.error:
            self.ui.tell("  后台预读已停止，" + loader.error)
        self.ui.tell("  1 状态        2 搜索课程    4 教学日历")
        self.ui.tell("  5 加入候选    6 管理候选    7 比较冲突    8 已选课程")
        self.ui.tell("  9 确认单次选课              w 监控名额")
        self.ui.tell("  d 核对并退选已选课程")
        if not self.mock:
            self.ui.tell("  s 保存本次 Cookie（明文写入工具缓存目录，覆盖上次保存）")
        self.ui.tell("  0 退出")
        if self.page.rows:
            self.ui.tell("  r 重看结果    n 下一页      p 上一页")

    def _save_cookie(self):
        CookieStore().save(self.session)
        self.ui.tell("已明文保存本次 Cookie。下次启动选 4 登录，选 5 删除本地文件。")

    def _status(self, *, with_time=True):
        self.configured = False
        show_config(self.catalog, self.ui.tell, with_time=with_time)
        self.configured = True

    def _search(self):
        name = self.ui.ask("课程名称（回车浏览全部）> ").strip()
        self.page = Page([], 0)
        if not self.configured:
            self._status(with_time=False)
        self._load(name or None, 1, 0)

    def _load(self, name, number, offset):
        page = self.catalog.available(name, page=number, rows=PAGE_SIZE)
        self.page, self.search_name, self.page_number = page, name, number
        self.offset = min(offset, max(0, (len(page.rows) - 1) // SCREEN * SCREEN))
        self._results()

    def _move(self, step):
        if not self.page.rows:
            raise ClientError("请先搜索课程。")
        next_offset = self.offset + step * SCREEN
        if 0 <= next_offset < len(self.page.rows):
            self.offset = next_offset
            self._results()
        elif step > 0 and self.page_number * PAGE_SIZE < self.page.total:
            self._load(self.search_name, self.page_number + 1, 0)
        elif step < 0 and self.page_number > 1:
            self._load(self.search_name, self.page_number - 1, PAGE_SIZE - SCREEN)
        else:
            self.ui.tell("已到最后一页。" if step > 0 else "已到第一页。")

    def _line(self, ref, row):
        def text(key):
            return course_value(self.session, row, key)

        label = "  [线上优先]" if online(row) else ""
        state = self.session.write_state(printable(row.get("kcrwdm")))
        label += {"selected": "  [本人已选]", "unknown": "  [结果待核对]",
                  "dropped": "  [已退选]"}.get(state, "")
        if printable(row.get("kcrwdm")) in self.candidates and ref.startswith("#"):
            label += "  [已加入]"
        self.ui.tell(f"  {ref:<5} {text('kcmc')}  ·  {text('jxbmc')}  ·  {text('kcrwdm')}{label}")
        self.ui.tell(f"        已选 {text('jxbrs')} / 限选 {text('pkrs')}  ·  {text('teaxm')}  ·  "
                     f"{text('xf')} 学分  {text('zxs')} 学时  ·  {text('kcflmc')} / {text('kcdlmc')}")
        self.ui.tell(f"        后续上课时间　{text('sksj')}")

    def _results(self):
        if not self.page.rows:
            self.ui.tell("没有可显示的课程，请用 2 搜索。")
            return
        base = (self.page_number - 1) * PAGE_SIZE + self.offset
        rows = self.page.rows[self.offset:self.offset + SCREEN]
        self.ui.tell(f"共 {self.page.total} 门  ·  当前 {base + 1}–{base + len(rows)}  ·  课程 / 教学班 / 任务号")
        for index, row in enumerate(rows, base + 1):
            self._line(f"#{index}", row)
        self.ui.tell("可用 #序号 查看日历或加入候选。新搜索会重排 # 序号。")

    def _candidate_list(self):
        if not self.candidates:
            raise ClientError("候选为空。请先搜索并用 5 加入指定课程。")
        self.ui.tell("本次候选（与已选清单分开）")
        for index, row in enumerate(self.candidates.values(), 1):
            self._line(f"@{index}", row)

    def _resolve(self, ref: str, *, candidates_only=False):
        """序号只能指向当前显示的结果或明确保存的候选。任务号始终精确匹配。"""
        if ref.startswith(("#", "@")):
            digits = ref[1:]
            if not digits.isascii() or not digits.isdigit() or len(digits) > 9:
                raise ClientError("序号无效。")
            index = int(digits) - 1
            if ref[0] == "@":
                if not 0 <= index < len(self.candidates):
                    raise ClientError("没有这个候选序号。")
                task = list(self.candidates)[index]
                return task, self.candidates[task]
            else:
                index -= (self.page_number - 1) * PAGE_SIZE
                if candidates_only or not self.offset <= index < min(self.offset + SCREEN, len(self.page.rows)):
                    raise ClientError("请使用当前显示的搜索结果序号。选课须指定候选。")
                ref = printable(self.page.rows[index].get("kcrwdm"))
        if not ref or safe_text(self.session, ref) != ref:
            raise ClientError("任务号为空或无法安全显示。")
        if ref in self.candidates and (candidates_only or not any(
            printable(row.get("kcrwdm")) == ref for row in self.page.rows
        )):
            return ref, self.candidates[ref]
        if candidates_only:
            raise ClientError("只能选择已明确加入候选的任务号。")
        return ref, self.page.target(ref)

    def _pick(self):
        ref = self.ui.ask("输入 #搜索序号、@候选序号或任务号（回车返回）> ").strip()
        return self._resolve(ref) if ref else None

    def _calendar(self):
        picked = self._pick()
        if picked:
            task, row = picked
            show_comparison(self.catalog, Page([row], 1), [task], self.ui.tell)

    def _keep(self):
        refs = self.ui.ask("输入要加入的 #序号 或任务号，多个用空格分隔（回车返回）> ").split()
        if not refs:
            return
        chosen = [self._resolve(ref) for ref in refs]
        tasks = {task for task, _ in chosen}
        if len(tasks) != len(chosen) or tasks.intersection(self.candidates):
            raise ClientError("存在重复候选，本次未修改。")
        for task, row in chosen:
            self.candidates[task] = row.copy()
        self._candidate_list()

    def _manage(self):
        self._candidate_list()
        ref = self.ui.ask("输入 @序号 或任务号移出候选（回车保留全部）> ").strip()
        if ref:
            task, _ = self._resolve(ref, candidates_only=True)
            del self.candidates[task]
            self.ui.tell(f"已从本地候选移除 {task}。不会发起退课。")

    def _compare(self):
        self._candidate_list()
        if len(self.candidates) < 2:
            raise ClientError("至少需要两门候选课。单门日历请用 4 查看。")
        rows = list(self.candidates.values())
        show_comparison(self.catalog, Page(rows, len(rows)), list(self.candidates),
                        self.ui.tell, spacing=0 if self.mock else 0.5)

    def _drop(self):
        rows = self.catalog.selected()
        if not rows:
            self.ui.tell("已选清单为空。")
            return
        for row in rows:
            self.ui.tell(describe(self.session, row))
        task = self.ui.ask("请输入要退选的完整任务号（回车取消）> ").strip()
        if not task:
            return
        row = Page(rows, len(rows)).target(task)

        def confirm(text):
            self.ui.tell(text)
            return self.ui.confirm_withdrawal(task)

        count = self.session.drop_count
        result = withdraw(self.catalog, row, confirm=confirm,
                          tell=self.ui.tell, progress=self.ui.tell, mock=self.mock)
        self.ui.tell(result.title)
        if result.unknown:
            self._record(Outcome.UNKNOWN)
        elif self.session.drop_count != count:
            self._record(Outcome.ACK if result.verified else Outcome.STOPPED)

    def _watch(self):
        self._candidate_list()
        ref = self.ui.ask("指定一个候选 @序号 或任务号监控（回车取消）> ").strip()
        if not ref:
            return
        task, row = self._resolve(ref, candidates_only=True)
        self.session.check_add(task)
        self.ui.tell(describe(self.session, row))
        self.ui.tell(PERIOD)
        self.ui.tell("离线模拟，不会访问学校。" if self.mock else "真实联网，仅监控以上教学班。")
        raw = self.ui.ask("每轮间隔 5 至 86400 秒（默认 5）> ").strip()
        if raw and (not raw.isascii() or not raw.isdecimal() or len(raw) > 5
                    or not 5 <= int(raw) <= 86400):
            raise ClientError("请填写 5 至 86400 之间的整数秒。")
        interval = int(raw or 5)
        mode = self.ui.ask("回车或 2 持续监控并自动选这门课，1 仅提醒，其他取消 > ").strip()
        if mode not in ("", "1", "2"):
            return
        authorized_task = None
        if mode == "1":
            if seat_opportunity(row) is None:
                raise ClientError("人数无法核对，不能开始名额提醒。")
        else:
            self.ui.tell("普通模式 qz=-1，授权后立即提交，每轮不查人数和已选，不再询问。")
            self.ui.tell(f"教务明确提示非选课时间或名额已满时，等待 {interval} 秒后继续提交。"
                         "成功、验证、警告、结果未知、其他异常或手动停止时结束。")
            if self.ui.confirm_enrollment(task, monitor=True) is not True:
                self.ui.tell("已取消，未开始监控。")
                return
            authorized_task = task
        watch = Watch(self.catalog, row, seat_opportunity, interval=interval,
                      authorized_task=authorized_task, direct=authorized_task is not None, clock=self.clock)
        self.ui.tell("监控中，按 Ctrl+C 停止。请保持窗口运行和电脑唤醒。")
        try:
            while watch.active:
                result = watch.tick(self.ui)
                if result.row and authorized_task is None:
                    self.candidates[task] = result.row.copy()
                    self._line(task, result.row)
                self.ui.tell(f"{datetime.now(BEIJING):%H:%M:%S}　第 {watch.polls} 轮 · "
                             f"提交 {watch.submissions} 次　{result.message}")
                if result.outcome is not None:
                    self._record(result.outcome)
                if result.next_seconds is None:
                    break
                self.ui.tell(f"{result.next_seconds} 秒后进入下一轮。")
                time.sleep(result.next_seconds)
        except KeyboardInterrupt:
            self.ui.tell("已停止监控，返回菜单。")
        finally:
            watch.stop()

    def _enroll(self):
        self._candidate_list()
        ref = self.ui.ask("指定唯一候选 @序号 或任务号（回车取消）> ").strip()
        if not ref:
            return
        task, row = self._resolve(ref, candidates_only=True)
        self.session.check_add(task)
        # 本地已有同一任务的新搜索行时，先核对教学班，无需第二次整表请求。
        if any(printable(item.get("kcrwdm")) == task for item in self.page.rows):
            recent = self.page.target(task)
            if any(printable(recent.get(k)) != printable(row.get(k)) for k in ("kcmc", "jxbdm", "jxbmc")):
                raise ClientError("当前搜索结果与候选不一致，未提交。请移除旧候选后重新核对。")
        if self.catalog.snapshot is None or not self.configured:
            self._status(with_time=False)
        snapshot = self.catalog.snapshot
        if snapshot is None or snapshot.term_id != TERM:
            raise ClientError("最近配置中的学期不明或已改变，未提交。请用 1 刷新状态。")
        if type(snapshot.weighted) is not bool:
            raise ClientError("选课模式无法确认，未提交。请用 1 刷新状态。")
        self.ui.tell(snapshot.summary + ("  ·  权重选课" if snapshot.weighted else "  ·  普通选课"))
        mode = self.ui.ask("按页面核对模式，1 普通 / 2 权重 / 回车取消 > ").strip()
        if mode not in ("1", "2"):
            self.ui.tell("已取消，未提交。")
            return
        if snapshot.weighted != (mode == "2"):
            raise ClientError("选课模式与最近配置不一致，未提交。请用 1 刷新状态后核对。")
        self.ui.tell("【模拟选课】不会实际提交。" if self.mock else "【真实选课】最终确认后将发送一次 add。")
        count = self.session.add_count
        result = attempt(self.catalog, task, snapshot.weighted, self.ui, candidate=row, listed=True)
        if self.session.add_count != count:
            self._record(result)
            if not self.session.halted:
                self.ui.tell("本次只提交了一次。可用 8 查看已选课程，或选择其他课程。")
