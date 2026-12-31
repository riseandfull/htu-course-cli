"""新面板的端到端离线演练。使用 Tk 控件和隔离的临时缓存。"""

from datetime import timedelta
from threading import Event
from unittest.mock import patch

from htu_cli.course_demo import _json
from htu_cli.selection import START
from htu_cli.transport import ADD, DROP, PUBLIC
from tests.test_window import WindowCase


class BoardWindowTests(WindowCase):
    def login(self):
        app = self.app
        app.connect("demo")
        self.settle()
        if app.desk.catalog.details.running and not app.desk.catalog.details.paused:
            app.cache_button.invoke()
        self.site = app.desk.school
        return app

    def select(self, task):
        index = next(i for i, row in enumerate(self.app.rows) if row["kcrwdm"] == task)
        self.app.tree.selection_set(str(index))
        self.root.update()
        return str(index)

    def mark(self, *tasks):
        for task in tasks:
            self.select(task)
            self.app.toggle_watch()

    def test_real_tree_mouse_dispatch_after_reordering(self):
        from htu_cli.desktop import AVAILABLE
        app = self.login()
        order = ["watch", "add", "kcmc", "teaxm"] + [
            k for k in AVAILABLE if k not in ("watch", "add", "kcmc", "teaxm")]
        app.columns._save("search", order, {"zxs"})
        app.switch("candidates")
        app.switch("search")
        # 布局完成即可派发鼠标事件，无需在 Windows 上显示透明测试窗口。
        self.root.update()
        self.assertEqual(tuple(app.tree["displaycolumns"])[:4], tuple(order[:4]))
        self.assertNotIn("zxs", app.tree["displaycolumns"])

        def click(key, when):
            x, y, w, h = app.tree.bbox("0", key)
            for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                app.tree.event_generate(event, x=x+w//2, y=y+h//2, time=when)
                self.root.update()
            self.settle()

        with patch("htu_cli.desktop.dialog.ask", return_value=False) as ask:
            click("watch", 1000)
            self.assertEqual(app.tree.set("0", "watch"), "☑")
            click("add", 2000)
            ask.assert_not_called()
            click("add", 2100)
            ask.assert_called_once()
            self.assertEqual(ask.call_args.args[1], "confirm")
            for n, key in enumerate(("kcmc", "teaxm"), 3):
                with patch.object(app, "calendar") as action:
                    click(key, n * 1000)
                    action.assert_not_called()
                    click(key, n * 1000 + 100)
                    action.assert_called_once()
        self.assertFalse(self.site.writes)

    def test_course_cache_watched_restore_and_explicit_refresh(self):
        app = self.login()
        self.mark("M002", "M003")
        app.query.insert(0, "大学")
        app.search()
        self.settle()
        app.logout()
        app = self.login()
        self.assertIsNone(app.watch)
        self.assertIsNone(app.paused_watch)
        self.assertNotIn(("POST", PUBLIC+"kxkc"), self.site.trace)
        self.assertIn("缓存", app.source["text"])
        self.assertEqual(app.tree.set("0", "watch"), "☑")
        app.query.insert(0, "大学")
        app.search()
        self.settle()
        self.assertEqual(len(app.rows), 3)
        self.assertNotIn(("POST", PUBLIC+"kxkc"), self.site.trace)
        app.search(1, refresh=True)
        self.settle()
        self.assertEqual(self.site.trace.count(("POST", PUBLIC+"kxkc")), 1)
        app.switch("candidates")
        app._show_group("监控")
        self.assertEqual([r["kcrwdm"] for r in app.rows], ["M002", "M003"])
        self.assertNotIn(("POST", PUBLIC+"yxkc"), self.site.trace)
        self.assertFalse(self.site.writes)
        self.mark("M002")
        self.assertEqual(len(app.rows), 1)
        app.logout()
        app = self.login()
        self.assertEqual(list(app.desk.board.watched), ["M003"])

    def test_group_pause_drop_resume_and_stop(self):
        app = self.login()
        self.mark("M005", "M015")
        app.switch("candidates")
        app._show_group("监控")
        self.site.trace.clear()
        with patch("htu_cli.desktop_watch.configure", return_value=(5, ("M005", "M015"))):
            app.start_group()
            self.settle()
        self.assertEqual(app.watch.polls, 1)
        self.assertEqual(self.site.trace, [("POST", ADD)] * 2)
        app.switch("selected")
        self.settle()
        self.select("M006")
        with patch("htu_cli.desktop.dialog.ask", return_value=True) as ask:
            app.drop_selected()
            self.assertTrue(app.watch.active)
            ask.assert_not_called()
            self.assertIn("暂停", self.popup.call_args.kwargs["extra"])
            self.popup.side_effect = [True, False]
            app.drop_selected()
            self.settle()
            ask.assert_called_once()
        self.assertIsNone(app.watch)
        self.assertIsNotNone(app.paused_watch)
        self.assertIsNone(app.watch_timer)
        self.assertEqual(self.site.trace.count(("POST", DROP)), 1)
        app.resume_watch()
        self.settle()
        self.assertEqual(app.watch.polls, 2)
        self.assertEqual(len(app.watch.pending), 2)
        app.pause_watch()
        self.assertIsNone(app.watch_timer)
        self.site.rows[4]["jxbrs"] = "59"
        app.resume_watch()
        self.settle()
        self.assertEqual(list(app.watch.pending), ["M015"])
        self.assertEqual(self.site.writes, 6)
        self.assertEqual(app.desk.board.state("M005"), "已选上")
        self.assertEqual(len(app.desk.board.watched), 2)
        self.assertEqual(len(app.desk.board.receipts), 6)
        app.stop_watch()
        self.assertIsNone(app.watch)
        self.assertIsNone(app.paused_watch)

    def test_pause_during_inflight_submission_defers_drop_until_reply(self):
        app = self.login()
        self.mark("M005", "M015")
        app.switch("candidates")
        with patch("htu_cli.desktop_watch.configure", return_value=(5, ("M005", "M015"))):
            app.start_group()
            self.settle()
        app.switch("selected")
        self.settle()
        self.select("M006")
        app.pause_watch()
        started, release = Event(), Event()
        exchange = app.desk.session._exchange
        def blocked(req):
            if req.selector == ADD:
                started.set()
                release.wait(3)
            return exchange(req)
        with (patch.object(app.desk.session, "_exchange", side_effect=blocked),
              patch("htu_cli.desktop.dialog.ask", return_value=True) as ask):
            self.popup.side_effect = [True, False]
            app.resume_watch()
            try:
                self.assertTrue(started.wait(2))
                app.drop_selected()
                self.assertIsNone(app.watch)
                self.assertIsNotNone(app.paused_watch)
                self.assertFalse(self.site.drops)
                ask.assert_not_called()
            finally:
                release.set()
            self.settle()
            self.assertEqual(self.site.drops, 1)
            self.assertEqual(self.site.writes, 3)
            self.assertEqual(ask.call_count, 1)
            self.assertIsNone(app.watch_timer)
            self.assertIsNotNone(app.paused_watch)

    def test_early_rejection_is_visible_on_first_line_without_resubmitting(self):
        app = self.login()
        self.site.case = "closed"
        app.desk.clock = lambda: START - timedelta(seconds=30)
        with patch("htu_cli.desktop.dialog.ask", return_value=True):
            self.select("M002")
            app.check_target()
            self.settle()
        self.assertEqual(self.site.writes, 1)
        title, text = self.popup.call_args.args[1:3]
        self.assertIn("选课未成功", title)
        self.assertTrue(text.startswith("服务器提示　当前不在选课时间内。"))
        self.assertIn("add 返回 code=-1", text)
        self.assertEqual(app.tree.set("0", "add"), "选课")

    def test_before_displayed_start_single_and_batch_follow_server_reply(self):
        app = self.login()
        app.desk.clock = lambda: START - timedelta(minutes=10)
        self.site.status_case = "first"
        app.desk.refresh()
        self.site.trace.clear()
        with patch("htu_cli.desktop.dialog.ask", return_value=True):
            self.select("M002")
            app.check_target()
            self.settle()
            self.assertEqual(self.site.writes, 1)
            self.assertEqual(app.desk.board.state("M002"), "已选上")
            self.mark("M003", "M004")
            app.switch("candidates")
            self.site.case = "closed"
            app.batch_submit()
            self.settle()
            self.assertEqual(self.site.writes, 2)
            self.assertIn("当前不在选课时间内。", self.popup.call_args.args[2])
            self.assertIn("M004　未提交", self.popup.call_args.args[2])
            self.assertEqual(app.desk.board.state("M003"), "未选上")
            # 本次被拒绝不会锁住任务，下一次须由用户主动发起。
            self.site.case = "ok"
            app.batch_submit()
            self.settle()
            self.assertEqual(self.site.writes, 4)
            self.assertEqual(app.desk.board.state("M003"), "已选上")
            self.assertEqual(app.desk.board.state("M004"), "已选上")

    def test_batch_one_confirmation_mixed_outcomes_then_sync(self):
        app = self.login()
        self.mark("M002", "M003", "M004", "M006")
        app.switch("candidates")
        self.site.trace.clear()
        app._show_group("监控")
        self.assertFalse(self.site.trace)
        old = app.desk.session._exchange
        def intercept(req):
            if req.selector == ADD and b"M003" in req.data:
                return _json({"code": -1, "data": False, "message": "模拟拒绝。"})
            return old(req)
        with (patch("htu_cli.desktop.dialog.ask", side_effect=[False, True]) as ask,
              patch.object(app.desk.session, "_exchange", side_effect=intercept)):
            app.batch_submit()
            self.assertFalse(self.site.trace)
            app.batch_submit()
            self.settle()
            self.assertEqual(ask.call_count, 2)
            self.assertEqual(ask.call_args.args[1], "batch")
            self.assertIn("M002", ask.call_args.args[2])
            self.assertIn("M003", ask.call_args.args[2])
        self.assertEqual(self.site.trace.count(("POST", PUBLIC+"yxkc")), 1)
        self.assertEqual(self.site.writes, 2)
        self.assertEqual(len(app.desk.board.receipts), 3)
        self.assertIn("模拟拒绝", self.popup.call_args.args[2])
        self.assertEqual(app.tree.set("1", "status"), "未选上")
        self.assertEqual(app.tree.set("3", "status"), "已选上")
        self.site.chosen.append(self.site.rows[2])
        app.switch("selected")
        self.settle()
        self.site.trace.clear()
        app.switch("candidates")
        app._show_group("已选上")
        self.assertEqual(len(app.rows), 4)
        self.assertFalse(self.site.trace)
        self.assertEqual(app.tree.set("1", "status"), "已选上")
        app.batch_submit()
        self.assertFalse(self.site.trace)

    def test_stop_batch_keeps_inflight_result_and_cancels_following_targets(self):
        app = self.login()
        self.mark("M002", "M003")
        app.switch("candidates")
        started, release = Event(), Event()
        old = app.desk.session._exchange
        def blocked(req):
            if req.selector == ADD:
                started.set()
                release.wait(3)
            return old(req)
        with (patch("htu_cli.desktop.dialog.ask", return_value=True),
              patch.object(app.desk.session, "_exchange", side_effect=blocked)):
            app.batch_submit()
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(app.stop_button["text"], "停止后续选课")
                app.stop_button.invoke()
                self.assertTrue(app.worker.busy)
            finally:
                release.set()
            self.settle()
        self.assertEqual(self.site.writes, 1)
        self.assertEqual(app.tree.set("0", "status"), "已选上")
        self.assertIn("M003　未提交", self.popup.call_args.args[2])
        self.assertEqual(app.stop_button["text"], "停止当前请求")

    def test_batch_verification_and_unknown_do_not_continue(self):
        app = self.login()
        self.mark("M002", "M003")
        app.switch("candidates")
        with patch("htu_cli.desktop.dialog.ask", return_value=True):
            for case in ("captcha", "warning", "timeout-unknown"):
                self.site.case = case
                self.site.trace.clear()
                app.batch_submit()
                self.settle()
                self.assertEqual(self.site.trace.count(("POST", ADD)), 1)
                self.assertIn("M003　未提交", self.popup.call_args.args[2])
            self.assertEqual(self.site.trace.count(("POST", PUBLIC+"yxkc")), 2)
            self.assertEqual(app.tree.set("0", "status"), "待核对")
            self.assertEqual(app.tree.set("1", "status"), "未选上")
