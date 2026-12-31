"""按指定教学班串行监控，计时仅在本机，不排队累积网络请求。"""

import tkinter as tk
from datetime import datetime, timedelta
from tkinter import messagebox

from . import desktop_dialogs as dialog
from .board import identity, key_of
from .courses import course_value, seat_opportunity
from .desktop_model import describe_target, task_id
from .desktop_style import AMBER, GREEN, MINT, MUTED, RED, box, button, field, font, label
from .selection import BEIJING, PERIOD
from .enroll import Outcome
from .transport import ClientError
from .watch import GroupWatch, Watch


def configure(parent, desk, row):
    batch = isinstance(row, list)
    targets = row if batch else [row]
    caption = f"批量监控 · {len(targets)} 个教学班" if batch else "监控名额 · 仅此一个教学班"
    win, body = dialog.popup(parent, caption, 650)
    live = desk.mode != "demo"
    label(body, "真实联网" if live else "离线模拟", color=RED if live else GREEN,
          bold=True).pack(fill="x", pady=(0, 4))
    dialog.reading(body, "\n\n".join(describe_target(desk.session, r) for r in targets), 8 if batch else 6)
    label(body, PERIOD + " 时间仅供参考，是否受理由教务判断。\n学校采用名额缓释。"
          "请保持电脑唤醒、窗口运行。会话过期时需要本人重新登录。",
          13, MUTED, wraplength=590).pack(fill="x")
    line = box(body)
    line.pack(fill="x", pady=(8, 6))
    label(line, "每轮间隔（秒）").pack(side="left")
    outline, interval = field(line, width=7)
    outline.pack(side="left", padx=12)
    interval.insert(0, "5")
    label(line, "最少 5 秒，上一轮结束后计时", color=MUTED).pack(side="left")
    auto = tk.BooleanVar(win, True)
    option = tk.Checkbutton(body, variable=auto, font=font(14, True), fg=RED,
                            bg=body["bg"], activebackground=body["bg"], anchor="w",
                            text="立即自动选课，名额已满或非选课时间时继续监控")
    option.pack(fill="x")
    task = tuple(map(task_id, targets)) if batch else task_id(row)
    label(body, "每轮直接为上方教学班逐门提交，不查人数和已选，不再弹窗确认。"
          "成功后继续监控其余目标，遇到验证、警告或不明结果时停止。取消勾选仅查询名额并提醒。",
          13, AMBER, wraplength=590).pack(fill="x", pady=(3, 7))
    result = []
    def accept():
        try:
            seconds = int(interval.get())
            if not 5 <= seconds <= 86400:
                raise ValueError
        except ValueError:
            messagebox.showwarning("间隔无效", "请输入 5 到 86400 之间的整数秒。", parent=win)
            return
        result.append((seconds, task if auto.get() else None))
        win.destroy()
    start = button(body, "开始监控并自动选课", accept)
    start.pack(side="right", pady=(12, 0))
    button(body, "取消", win.destroy, "plain").pack(side="right", padx=8, pady=(12, 0))
    def toggle():
        start.configure(text="开始监控并自动选课" if auto.get() else "开始观察 · 仅提醒")
    option.config(command=toggle)
    toggle()
    dialog.wait(win, interval)
    return result[0] if result else None


class WatchPanel:
    watch = None
    watch_timer = None
    paused_watch = None
    watchbar = None

    def start_watch(self):
        if not self.worker.busy and self.tab == "candidates" and self._row():
            self._configure_watch([self._row().copy()], group=False)

    def start_group(self):
        if not self.worker.busy and self.tab == "candidates":
            board = self.desk.board
            rows = [row.copy() for key, row in board.watched.items() if board.eligible(key)]
            if not rows:
                self.notice("请先勾选要监控的课程，已选和待核对的任务会跳过。", AMBER)
                return
            self._configure_watch(rows, group=True)

    def _configure_watch(self, rows, *, group):
        if self.watch or self.paused_watch:
            self.notice("已有监控任务。可继续原任务，或点“结束监控”后重新启动。", AMBER)
            return
        try:
            for row in rows:
                self.desk.session.check_add(task_id(row))
                if not self.desk.board.eligible(task_id(row)):
                    raise ClientError("有课程已选上或待核对，请更新监控目标。")
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        settings = configure(self.root, self.desk, rows if group else rows[0])
        if not settings:
            return
        seconds, authorized = settings
        if authorized is None and any(seat_opportunity(row) is None for row in rows):
            self.notice("有课程人数不明确，无法开启名额提醒，请刷新列表核实。", AMBER)
            return
        expected = tuple(map(task_id, rows)) if group else task_id(rows[0])
        if authorized is not None and authorized != expected:
            self.notice("所选任务已更改，请重新启动监控。", AMBER)
            return
        if not group and expected not in self.desk.board.watched:
            try:
                self.desk.board.toggle(rows[0])
            except ClientError as exc:
                self.notice(str(exc), AMBER)
                return
            self._sync_rows({expected})
        self._begin_watch(rows, seconds, authorized is not None, group)

    def _begin_watch(self, rows, seconds, auto, group, counts=(0, 0)):
        try:
            if group and len(rows) > 1:
                watch = GroupWatch(self.desk.catalog, rows, seat_opportunity, interval=seconds,
                                   authorized_tasks=tuple(map(task_id, rows)) if auto else None,
                                   direct=auto, clock=self.desk.clock)
            else:
                watch = Watch(self.desk.catalog, rows[0], seat_opportunity, interval=seconds,
                              authorized_task=task_id(rows[0]) if auto else None,
                              direct=auto, clock=self.desk.clock)
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        watch.polls, watch.submissions = counts
        self.watch = watch
        self.paused_watch = None
        self._plan = ({task_id(r): r.copy() for r in rows}, seconds, auto, group)
        self.watch_label = (f"监控组 · {len(rows)} 门" if len(rows) > 1 else
                            course_value(self.desk.session, rows[0], "kcmc") + " · " + task_id(rows[0]))
        self.watch_mode = "持续自动选课" if auto else "仅提醒"
        self._cache_progress()
        self._watch_bar()
        self._watch_tick()

    def _watch_bar(self):
        if self.watchbar is not None:
            self.watchbar.destroy()
        self.watchbar = box(self.body, MINT)
        self.watchbar.pack(before=self.main, fill="x")
        button(self.watchbar, "结束监控", self.stop_watch, "plain", y=5).pack(side="right", padx=(5, 14))
        paused = bool(self.paused_watch)
        button(self.watchbar, "继续监控" if paused else "暂停监控",
               self.resume_watch if paused else self.pause_watch, "soft", y=5).pack(side="right")
        self.monitor = label(self.watchbar, "", 13, GREEN, True)
        self.monitor.pack(fill="x", padx=18, pady=7)
        if paused:
            self.monitor.config(text=f"{self.watch_label}　|　已暂停 · 不会自动恢复")

    def _cancel_timer(self):
        if self.watch_timer is not None:
            self.root.after_cancel(self.watch_timer)
            self.watch_timer = None

    def pause_watch(self):
        if not self.watch:
            return
        self._cancel_timer()
        active, self.watch = self.watch, None
        active.stop()
        self.paused_watch = active
        self._cache_progress()
        self._watch_bar()
        self.notice("本组监控已暂停。已发出的请求会继续核对，点“继续监控”恢复。", AMBER)

    def resume_watch(self):
        if self.worker.busy or not self.paused_watch:
            return
        previous = self.paused_watch
        targets, seconds, auto, group = self._plan
        remaining = getattr(previous, "pending", targets)
        board = self.desk.board
        rows = [r.copy() for k, r in targets.items() if k in remaining and board.eligible(k)]
        if not rows:
            self.stop_watch()
            self.notice("原监控任务已完成或需核对，未恢复。", AMBER)
            return
        if any(key_of(r) not in board.candidates or
               identity(r) != identity(board.candidates[key_of(r)]) for r in rows):
            self.stop_watch()
            self.notice("监控名单已改变，请重新启动。", AMBER)
            return
        self._begin_watch(rows, seconds, auto, group, (previous.polls, previous.submissions))

    def _forget_target(self, key):
        if (self.watch or self.paused_watch) and key in self._plan[0]:
            self._plan[0].pop(key)
            if not self._plan[0]:
                self.stop_watch()
            elif self.watch:
                self.pause_watch()

    def _pause_for(self, action):
        if not self.watch:
            return True
        active = self.watch
        self._cancel_timer()
        accepted = dialog.details(self.root, f"暂停监控后{action}",
                                  "为避免自动选课和手动操作互相影响，请先暂停监控。"
                                  "原名单会保留，操作结束后可点击“继续监控”。",
                                  extra="暂停并继续" + action)
        if accepted:
            self.pause_watch()
        elif self.watch is active:
            self.watch_timer = self.root.after(100, self._watch_tick)
        return accepted

    def _pause_during_drop(self, row):
        # 先撤销本轮未发出的提交。已经发出的 add 必须先收到回执或完成对账。
        current = self.watch
        self.pause_watch()
        proceed = dialog.details(self.root, "当前监控请求仍在处理",
                                 "已暂时暂停监控。等待当前请求结束后再打开退选核对窗口。"
                                 "关闭此提示会保留暂停状态，可以手动继续监控。",
                                 extra="暂停并继续退选")
        if not proceed or current is not self.paused_watch:
            return

        def proceed_if_unchanged():
            if (current is self.paused_watch and self.desk and not self.desk.session.halted
                    and self.tab == "selected" and row == self._row()):
                self.drop_selected()
        if not self.worker.busy:
            proceed_if_unchanged()
            return
        previous = self._callback
        def finish_then_drop(result, report):
            previous(result, report)
            proceed_if_unchanged()
        self._callback = finish_then_drop

    def stop_watch(self):
        self._cancel_timer()
        if not self.watch and not self.paused_watch:
            return
        if self.watch:
            self.watch.stop()
        self.watch = self.paused_watch = self._plan = None
        self.watchbar.destroy()
        self.watchbar = None
        self.watch_label = self.watch_mode = ""
        self._cache_progress()
        self.notice("已结束监控，保留勾选列表。已经发出的请求无法撤回，请核对已选。", AMBER)

    def _watch_tick(self):
        self.watch_timer = None
        watch = self.watch
        if not watch or not self.desk:
            return
        if self.worker.busy:
            self.watch_timer = self.root.after(250, self._watch_tick)
            return
        title = self.watch_label
        auto = self._plan[2]
        action = "正在提交监控选课" if auto else "正在核对人数"
        self.monitor.config(text=f"{title}　|　{self.watch_mode}　|　{action}")
        board = self.desk.board
        group = isinstance(watch, GroupWatch)

        def work(ui):
            before = watch.submissions
            try:
                result = watch.tick(ui)
            finally:
                # 即使后面某一项失败，之前已收到的回执仍须保留。
                if group:
                    if watch.selected is not None:
                        board.sync(watch.selected)
                    for row, outcome, report in watch.updates:
                        if outcome is not None:
                            board.record(row, outcome, report)
            if not group and watch.submissions > before and result.row and result.outcome:
                board.record(result.row, result.outcome, ui.summary())
            return result

        def finish(result, report):
            updates = ([row for row, _, _ in watch.updates] if group else
                       [result.row] if result.row else [])
            changed = {key_of(row): row for row in updates}
            # 自动选课沿用授权时的快照，不能用它覆盖手动刷新的课程人数。
            if not auto:
                for key, row in changed.items():
                    if key in board.candidates:
                        board.candidates[key].update(row)
                    if key in board.watched:
                        board.watched[key].update(row)
                for current in self.page.rows:
                    if key_of(current) in changed:
                        current.update(changed[key_of(current)])
            if changed:
                self._sync_rows(set(changed))
            people = ""
            if group:
                people = f"剩余 {len(watch.pending)} 门"
            elif auto:
                people = result.outcome.value if result.outcome else "等待回执"
            elif result.row:
                row = result.row
                people = (f"已选 {course_value(self.desk.session, row, 'jxbrs')} / "
                          f"限选 {course_value(self.desk.session, row, 'pkrs')}")
            totals = f"累计 {watch.polls} 轮 · 提交 {watch.submissions} 次"
            if self.watch is not watch:
                if result.outcome in (None, Outcome.FULL, Outcome.NOT_OPEN):
                    return
                # 手动暂停恰好发生在写入期间。展示回执后结束原授权。
                self.stop_watch()
            elif watch.active and result.next_seconds is not None:
                seconds = result.next_seconds
                when = datetime.now(BEIJING) + timedelta(seconds=seconds)
                self.monitor.config(text=f"{title}　|　{self.watch_mode}　|　{people}"
                                         f"　|　{totals}　|　下次 {when:%H:%M:%S}")
                self.notice(result.message)
                self.watch_timer = self.root.after(seconds*1000, self._watch_tick)
                return
            self.stop_watch()
            self.notice(f"{totals}　{result.message}",
                        GREEN if result.outcome in (None, Outcome.ACK) else AMBER)
            self.root.bell()
            dialog.details(self.root, "监控结束 · " + title,
                           result.message + "\n" + totals + "\n" + people + "\n\n" + dialog.reply_first(report))
        self._job(action, work, finish, action="watch")
