"""桌面端候选、监控目标和回执。只有课程资料与监控目标写入磁盘。"""

from collections import deque
from datetime import datetime

from .board_cache import BoardCache
from .courses import TERM, course_value, printable, safe_text
from .enroll import Outcome, attempt
from .selection import BEIJING
from .transport import ClientError


def key_of(row):
    return printable(row.get("kcrwdm"))


def identity(row):
    return tuple(printable(row.get(k)) for k in ("kcrwdm", "kcmc", "jxbdm", "jxbmc"))


class CourseBoard:
    def __init__(self, session, candidates):
        self.session = session
        self.candidates = candidates
        self.cache = None
        self.watched = {}
        self.clear()

    def clear(self):
        self.candidates.clear()
        self.watched.clear()
        self.selected_keys = None
        self.outcomes = {}
        self.receipts = deque(maxlen=250)
        self.cache = None
        self.term = ""
        self.source = ""

    def bind(self, term, demo, *, web_demo=False):
        if term == self.term:
            return
        self.clear()
        if len(term) != 6 or not term.isascii() or not term.isdecimal():
            return
        self.term = term
        self.cache = BoardCache(self.session, demo=demo, term=term, web_demo=web_demo)
        for row in self.cache.load_watched():
            key = key_of(row)
            self.candidates[key] = row
            self.watched[key] = row

    def _save_watched(self, new):
        if not self.cache:
            raise ClientError("学期不明确，未更改监控列表。")
        if not self.cache.save_watched(list(new.values())):
            raise ClientError("无法保存监控列表，请检查 data 目录。原列表未变。")
        self.watched = new

    def toggle(self, row):
        key = key_of(row)
        if not key or not printable(row.get("kcmc")):
            raise ClientError("课程信息不完整，无法保存监控目标。")
        new = self.watched.copy()
        adding = key not in new
        if adding:
            new[key] = row.copy()
        else:
            del new[key]
        self._save_watched(new)
        if adding:
            self.candidates[key] = new[key]
        return adding

    def removal_keys(self, scope, ids):
        """先核对整批，任何一项失效都不部分移除，也不撤销其他目标的授权。"""
        if scope not in ("cand", "watch"):
            raise ClientError("只能移除候选或监控名单中的教学班。")
        source = self.watched if scope == "watch" else self.candidates
        if (not isinstance(ids, list) or not ids or len(ids) > len(source)
                or not all(isinstance(k, str) and k in source for k in ids)):
            raise ClientError("名单已变化或所选课程无效，请重新勾选。")
        keys = set(ids)
        if len(keys) != len(ids):
            raise ClientError("所选教学班重复，请重新勾选。")
        return keys

    def remove_many(self, scope, ids):
        """只改本机名单。监控记录一次写盘成功后再同步内存，保留已选、回执和待核对状态。"""
        keys = self.removal_keys(scope, ids)
        unwatched = len(keys.intersection(self.watched))
        if unwatched:
            self._save_watched({k: r for k, r in self.watched.items() if k not in keys})
        if scope == "cand":
            for key in keys:
                del self.candidates[key]
        return unwatched

    def search(self, catalog, name, number, size, refresh):
        name = name.strip()
        if self.cache and not refresh:
            saved = self.cache.load_page(name, number, size)
            if saved:
                page, when = saved
                self.source = "缓存 " + when
                return page
        page = catalog.available(name or None, page=number, rows=size)
        self.source = "刚刚查询"
        if self.cache and not self.cache.save_page(name, number, size, page):
            self.source += " · 缓存未写入"
        return page

    def sync(self, rows):
        keys = [key_of(r) for r in rows]
        if not all(keys) or len(set(keys)) != len(rows):
            raise ClientError("已选清单任务号缺失或重复，未覆盖候选状态。")
        self.selected_keys = set(keys)

    def state(self, key):
        # 完整清单是显示状态的依据。冲突回执、未知写入均不可用一次空清单解除。
        state = self.session.write_state(key)
        if self.selected_keys is not None and key in self.selected_keys:
            return "已选上"
        if state == "unknown":
            return "待核对"
        if state == "selected":
            return "已选上" if self.selected_keys is None else "待核对"
        if self.selected_keys is not None or state == "dropped" or key in self.outcomes:
            return "未选上"
        return "未核对"

    def eligible(self, key):
        return (self.state(key) in ("未选上", "未核对")
                and self.session.write_state(key) not in ("selected", "unknown"))

    def group(self, name):
        if name == "监控":
            return list(self.watched.values())
        return [r for k, r in self.candidates.items() if name == "全部" or self.state(k) == name]

    def record(self, row, outcome, report):
        key = key_of(row)
        if outcome is Outcome.ACK and self.selected_keys is not None:
            self.selected_keys.add(key)
        self.outcomes[key] = outcome
        lines = [s for s in report.splitlines() if s.startswith(
            ("服务器提示", "add 返回 code=", "需要人工验证", "服务器警告", "仍无法确认"))]
        stamp = datetime.now(BEIJING).strftime("%H:%M:%S")
        summary = f"{stamp}  {course_value(self.session, row, 'kcmc')}  ·  {safe_text(self.session, key)}"
        # 界面前缀中的全角空格属于分隔符，转为普通空格后再检查整行。
        details = "  ".join(safe_text(self.session, s.replace("　", " ")) for s in lines)
        message = f"{outcome.value}  {details}".rstrip()
        self.receipts.appendleft(f"{summary}\n{message}")
        return message

    def batch(self, desk, targets, ui, stop, *, on_result=None):
        """调用方在弹窗中一次核对这些具体教学班。整批按原顺序串行执行。"""
        snapshot = desk.snapshot
        if not desk.ready or not snapshot or snapshot.term_id != TERM or snapshot.weighted is not False:
            raise ClientError("一键选课仅支持已核实学期的普通选课，请查看选课状态。")
        keys = [key_of(r) for r in targets]
        if (not targets or len(keys) != len(set(keys)) or not all(keys)
                or any(r != self.candidates.get(key_of(r)) for r in targets)):
            raise ClientError("候选内容已经改变，请重新核对。")
        desk.catalog.details.interrupt_background()
        results = []
        with self.session.write_phase():
            if stop.is_set():
                return "批次已取消，没有提交。"
            selected = desk.selected()
            if any(not printable(row.get("kcmc")) for row in selected):
                raise ClientError("已选课程名称不完整，无法核对同名课程，未提交。")
            for index, row in enumerate(targets, 1):
                if stop.is_set():
                    break
                task = key_of(row)
                title = f"{index}. {course_value(self.session, row, 'kcmc')} · {task}"
                if not self.eligible(task) or any(r.get("kcmc") == row["kcmc"] for r in selected):
                    results.append(title + "　已有记录、同名或待核对，已跳过")
                    if on_result:
                        on_result(row, None, "已有记录、同名或待核对，已跳过")
                    continue
                ui.progress(f"正在选课 {index}/{len(targets)}　{title}")
                consent = _BatchConsent(task, stop)
                try:
                    outcome = attempt(desk.catalog, task, False, consent, before_send=consent.check,
                                      candidate=row.copy(), listed=True, batch_selected=selected)
                except ClientError as exc:
                    results.append(title + "　" + str(exc))
                    if on_result:
                        on_result(row, None, str(exc), unsent=True)
                    break
                report = "\n".join(consent.lines)
                summary = self.record(row, outcome, report)
                if on_result:
                    on_result(row, outcome, report)
                results.append(f"{title}　{self.state(task)}\n{summary}")
                if outcome == Outcome.ACK:
                    selected.append(row)
                elif outcome not in (Outcome.FULL, Outcome.REJECTED):
                    break
        for index in range(len(results), len(targets)):
            row = targets[index]
            results.append(f"{index+1}. {course_value(self.session, row, 'kcmc')} · {key_of(row)}　未提交")
        return "\n\n".join(results)


class _BatchConsent:
    def __init__(self, task, stop):
        self.task = task
        self.stop = stop
        self.lines = []

    def tell(self, text):
        self.lines.append(text)

    def check(self):
        if self.stop.is_set():
            raise ClientError("批次已取消，未提交。")

    def confirm_enrollment(self, task):
        self.check()
        expected, self.task = self.task, None
        if not expected or task != expected:
            raise ClientError("超出已确认的批次，已停止。")
        return True

    def ask(self, prompt):
        raise ClientError("需要单独处理，请手动操作。")
