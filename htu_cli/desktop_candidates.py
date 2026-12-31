"""候选分组、批量选课和回执。切换分组只用当前会话的本地数据。"""

from threading import Event

from . import desktop_dialogs as dialog
from .board import identity, key_of
from .courses import TERM
from .desktop_style import AMBER, GREEN, button
from .transport import ClientError


class CandidatePanel:
    def _groups_bar(self):
        for child in self.groups.winfo_children():
            child.destroy()
        for group in ("全部", "监控", "已选上", "未选上", "未核对", "待核对"):
            count = len(self.desk.board.group(group))
            if not count and group not in ("全部", "监控", self.group):
                continue
            button(self.groups, f"{group} {count}", lambda group=group: self._show_group(group),
                   "soft" if self.group == group else "plain", x=7, y=7, size=13).pack(side="left", padx=1)

    def _show_group(self, group, focus=None):
        if self.worker.busy or self.tab != "candidates":
            return
        self.group = group
        self._groups_bar()
        self.render(self.desk.board.group(group), focus)
        if group == "监控":
            self.notice("勾选会保存目标。点“批量监控”开始，暂停后可整组继续。")

    def _sync_rows(self, keys):
        # 仅在筛选结果发生变化时重排。其他时候更新可见格，保留滚动位置。
        if self.tab == "selected":
            return
        if self.tab == "candidates":
            group = self.desk.board.group(self.group)
            if [key_of(r) for r in group] != [key_of(r) for r in self.rows]:
                self._show_group(self.group)
                return
            self.rows = group
            self._groups_bar()
        for index, row in enumerate(self.rows):
            if key_of(row) in keys:
                self._paint_row(index, row)
        if self._row() and key_of(self._row()) in keys:
            self._detail()

    def toggle_watch(self):
        if self.worker.busy or self.tab == "selected" or not self._row():
            return
        row = self._row()
        key = key_of(row)
        try:
            if self.tab == "search":
                self.page.target(key)
            if key in self.desk.board.watched:
                self._forget_target(key)
            added = self.desk.board.toggle(row)
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        self._tabbar()
        self._sync_rows({key})
        self.notice("已勾选并保存。到“我的候选 → 监控”启动监控。" if added else
                    "已取消勾选，仍在普通候选中。", GREEN)

    def receipts(self):
        if self.worker.busy:
            return
        records = self.desk.board.receipts
        dialog.details(self.root, "选课回执 · 本次会话",
                       "\n\n".join(records) or "还没有选课回执。进入“已选课程”可核对实际记录。")

    def batch_submit(self):
        if self.tab != "candidates" or self.worker.busy:
            return
        if not self._pause_for("一键选课"):
            return
        desk = self.desk
        snapshot = desk.snapshot
        if not snapshot or snapshot.term_id != TERM or snapshot.weighted is not False:
            self.notice("一键选课仅支持已核实学期的普通模式，请查看选课状态。", AMBER)
            return
        targets = [row.copy() for row in self.rows if desk.board.eligible(key_of(row))]
        if not targets:
            self.notice("当前分组没有可提交的候选。已选上或结果待核对的课程会跳过。", AMBER)
            return
        page_keys = {key_of(row) for row in self.page.rows}
        try:
            for row in targets:
                key = key_of(row)
                if key in page_keys and identity(row) != identity(self.page.target(key)):
                    raise ClientError("候选与最近检索的教学班不一致，请移除旧候选并重新核对。")
        except ClientError as exc:
            self.notice(str(exc), AMBER)
            return
        text = ["离线模拟 · 不会连接学校" if self.demo else "真实联网 · 将向教务系统提交下列教学班",
                snapshot.summary, "先读取一次已选清单，按顺序提交，跳过已选和同名课程。"
                "已满课程也会尝试。遇到验证、警告或未知结果将停止。"]
        for index, row in enumerate(targets, 1):
            text.extend([f"▎{index}. {self._text(row, 'kcmc')}　{self._text(row, 'jxbmc')}",
                         f"任务号 {key_of(row)}　{self._text(row, 'teaxm')}　{self._text(row, 'sksj')}"])
        text.append(f"仅提交「{self.group}」分组中列出的 {len(targets)} 个教学班，不自动重试。")
        if dialog.ask(self.root, "batch", "\n".join(text), live=not self.demo) is not True:
            self.notice("已取消批量选课，没有发送请求。")
            return

        def finish(results, report):
            self._sync_rows(set(desk.candidates))
            self.notice("批次已结束。可查看“选课回执”，进入“已选课程”核对。")
            dialog.details(self.root, "本次选课结果", results)

        self._batch_stop = stop = Event()
        self.stop_button.config(text="停止后续选课")
        self.stop_button.pack(side="left", before=self.footer, padx=(16, 0), pady=3)
        self._job("正在核对已选记录", lambda ui: desk.board.batch(desk, targets, ui, stop),
                  finish, action="batch")
