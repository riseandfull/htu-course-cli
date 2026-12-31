"""在真实 Tk 控件上操作内存课程，不访问学校。"""
import time
from unittest.mock import patch
from tests.test_window import WindowCase


class WatchWindowTests(WindowCase):

    def test_automatic_monitor_uses_real_timer_and_never_reprompts(self):
        from htu_cli.transport import ADD, CARDS
        from htu_cli.course_demo import _json
        a = self.prepare()
        site = a.desk.school
        sent = []
        exchange = a.desk.session._exchange
        def simulate(req):
            sent.append((req.selector, time.monotonic()))
            if req.selector == ADD and len(sent) == 1:
                return _json({"code": -1, "data": False, "message": "当前非选课时间"})
            return exchange(req)

        with (patch("htu_cli.desktop_watch.configure", return_value=(5, "M002")) as configure,
              patch.object(a.desk.session, "_exchange", side_effect=simulate),
              patch("htu_cli.desktop.dialog.ask", side_effect=AssertionError) as prompt):
            a.start_watch()
            self.settle()
            watch = a.watch
            self.assertTrue(watch.active)
            self.assertEqual(watch.submissions, 1)
            self.assertIn("非选课时间", a.monitor["text"])
            self.assertIn("当前非选课时间", a.desk.board.receipts[0])
            self.popup.assert_not_called()
            until = time.monotonic() + 9
            while a.watch and time.monotonic() < until:
                self.root.update()
                time.sleep(0.02)
            self.settle()
            self.assertIsNone(a.watch)
            self.assertIsNone(a.watch_timer)
            self.assertFalse(a.desk.catalog.details.monitoring)
            self.assertEqual((watch.polls, watch.submissions, site.writes), (2, 2, 1))
            self.assertEqual([path for path, _ in sent[:2]], [ADD, ADD])
            # 结束后预读才恢复，计时器调度不同会影响是否已经有下一次资料请求。
            self.assertTrue(all(path.startswith(CARDS + "jxrl?") for path, _ in sent[2:]))
            self.assertGreaterEqual(sent[1][1] - sent[0][1], 5)
            prompt.assert_not_called()
            configure.assert_called_once()
            self.assertEqual(a.tree.set("0", "add"), "已选")
            self.assertIn("累计 2 轮 · 提交 2 次", self.popup.call_args.args[2])

    def prepare(self):
        a = self.app
        a.connect("demo")
        self.settle()
        a.tree.selection_set(a.tree.get_children()[0])
        self.root.update()
        a.keep()
        a.switch("candidates")
        a.tree.selection_set(a.tree.get_children()[0])
        self.root.update()
        return a

    def test_no_authorization_and_cancel(self):
        a = self.prepare()
        with patch("htu_cli.desktop_watch.configure", return_value=(60, None)):
            a.start_watch()
            self.settle()
        self.assertFalse(a.desk.session.add_attempted)
        self.assertIsNone(a.watch)
        self.assertIn("仅提醒", self.popup.call_args.args[2])

    def test_actual_dialog_uses_checkbox_and_button_only_for_authorization(self):
        import tkinter as tk
        from htu_cli.desktop_watch import configure

        a = self.prepare()

        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)

        def use_dialog(win, focus):
            controls = list(children(win))
            # 弹窗唯一的输入框仍用于调节监控间隔。
            self.assertEqual([w for w in controls if isinstance(w, tk.Entry)], [focus])
            self.assertEqual(focus.get(), "5")
            option, = [w for w in controls if isinstance(w, tk.Checkbutton)]
            buttons = {w["text"]: w for w in controls if isinstance(w, tk.Button)}
            start = buttons["开始监控并自动选课"]
            for _ in range(toggles):
                option.invoke()
            self.assertEqual(start["text"], "开始观察 · 仅提醒" if toggles % 2 else "开始监控并自动选课")
            (buttons["取消"] if cancel else start).invoke()

        for toggles, cancel, expected in (
            (0, False, (5, "M002")), (1, False, (5, None)),
            (2, False, (5, "M002")), (1, True, None),
        ):
            with self.subTest(toggles=toggles, cancel=cancel), patch(
                "htu_cli.desktop_watch.dialog.wait", side_effect=use_dialog
            ):
                self.assertEqual(configure(self.root, a.desk, a._row()), expected)
        self.assertFalse(a.desk.session.add_attempted)

    def test_auto_one_submit_and_no_timer_left(self):
        a = self.prepare()
        a._row()["pkrs"] = None
        with patch("htu_cli.desktop_watch.configure", return_value=(60, "M002")):
            a.start_watch()
            self.settle()
        self.assertEqual(a.desk.school.writes, 1)
        self.assertIsNone(a.watch)
        self.assertIsNone(a.watch_timer)

    def test_full_then_stop_and_logout_cancels_watch(self):
        a = self.prepare()
        row = next(row for row in a.desk.school.rows if row["kcrwdm"]=="M002")
        row["jxbrs"] = str(row["pkrs"])
        with (patch("htu_cli.desktop_watch.configure", return_value=(60, "M002")),
              patch.object(a, "render", side_effect=AssertionError("监控不应重建整张表"))):
            a.start_watch()
            self.settle()
            self.assertTrue(a.watch.active)
            self.assertEqual(a.tree.selection(), ("0",))
            self.assertIn("名额已满", a.monitor["text"])
            self.assertTrue(a.desk.catalog.details.monitoring)
            self.assertIsNotNone(a.watch_timer)
            a.stop_watch()
            self.assertFalse(a.desk.catalog.details.monitoring)
            self.assertIsNone(a.watch_timer)
            self.assertEqual(a.desk.session.add_count, 1)
            a.start_watch()
            self.settle()
            a.logout()
            self.assertIsNone(a.watch_timer)
            self.assertIsNone(a.watch)
