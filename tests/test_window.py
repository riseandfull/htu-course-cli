"""实际构建 Tk 控件，仅操作模拟会话，网络被 OfflineCase 阻断。"""

import gc
import time
import unittest
from unittest.mock import patch

from tests import OfflineCase


class WindowCase(OfflineCase):
    def setUp(self):
        super().setUp()
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("没有 Tk")
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("没有图形桌面")
        self.root.withdraw()
        self.addCleanup(self._destroy_window)
        from htu_cli.desktop import App
        self.app = App(self.root)
        self.addCleanup(self.app.logout)
        self.error = self.enterContext(patch("htu_cli.desktop.messagebox.showerror"))
        self.popup = self.enterContext(patch("htu_cli.desktop.dialog.details", return_value=False))
        self.errors = []
        errors = self.errors
        self.root.report_callback_exception = lambda kind, *_: errors.append(kind.__name__)

    def _destroy_window(self):
        # 弹窗 mock 的调用参数也引用了 Tk 窗口。只能在主线程释放上一例的解释器。
        self.root.destroy()
        self.popup.reset_mock()
        self.error.reset_mock()
        self.app = self.root = None
        gc.collect()

    def settle(self):
        end = time.monotonic() + 4
        while self.app.worker.busy and time.monotonic() < end:
            self.root.update()
            time.sleep(.01)
        self.root.update()
        self.assertFalse(self.errors)
        self.assertFalse(self.app.worker.busy)
        self.assertFalse(self.error.called)


class WindowTests(WindowCase):
    def test_manual_selection_dialog_before_network_and_no_page_switch(self):
        from htu_cli.transport import ADD, PUBLIC
        app = self.app
        app.connect("demo")
        self.settle()
        site = app.desk.school
        site.trace.clear()
        app.cache_button.invoke()
        def decide(parent, kind, text, image, live):
            self.assertEqual(kind, "confirm")
            self.assertIn("大学艺术欣赏", text)
            self.assertIn("M002", text)
            self.assertEqual(site.trace, [])
            return accepted

        with patch("htu_cli.desktop.dialog.ask", side_effect=decide) as prompt:
            for accepted in (False, True):
                app.check_target()
                self.settle()
                self.assertEqual(app.tab, "search")
                self.assertEqual(app.desk.candidates, {})
                if not accepted:
                    self.assertEqual(site.trace, [])
            self.assertEqual(prompt.call_count, 2)
            self.assertEqual(site.trace, [("POST", PUBLIC + "yxkc"), ("POST", ADD)])
            self.assertEqual(app.tree.set("0", "add"), "已选")

    def test_candidate_and_updated_search_row_disagree_before_confirmation(self):
        app = self.app
        app.connect("demo")
        self.settle()
        app.cache_button.invoke()
        app.keep()
        app.page.target("M002")["jxbdm"] = "OTHER"
        app.switch("candidates")
        app.tree.selection_set("0")
        self.root.update()
        app.desk.school.trace.clear()
        with patch("htu_cli.desktop.dialog.ask", side_effect=AssertionError) as prompt:
            app.submit()
            self.settle()
            self.assertIn("不一致", app.footer["text"])
            self.assertEqual(app.desk.school.trace, [])
            prompt.assert_not_called()

    def test_stop_slow_detail_drops_late_result_and_releases_window(self):
        from threading import Event
        from htu_cli.transport import CARDS
        app = self.app
        app.connect("demo")
        self.settle()
        app.cache_button.invoke()
        session = app.desk.session
        real_mock = session._exchange
        started, release = Event(), Event()
        def slow(request):
            if request.selector.startswith(CARDS + "jxrl?"):
                started.set()
                release.wait(3)
            return real_mock(request)
        with patch.object(session, "_exchange", side_effect=slow):
            old = app.worker
            app.calendar()
            try:
                self.assertTrue(started.wait(2))
                self.root.update()
                self.assertEqual(app.stop_button.winfo_manager(), "pack")
                self.assertEqual(app.stop_button["text"], "停止当前请求")
                app.stop_button.invoke()
                self.assertFalse(app.worker.busy)
                self.assertIsNot(old, app.worker)
                self.assertEqual(app.stop_button.winfo_manager(), "")
                self.assertEqual(app.query.cget("state"), "normal")
                self.assertFalse(session.halted)
            finally:
                release.set()
            self.assertEqual(old.events.get(timeout=3)[0], "error")
            self.assertFalse(list(self.data_dir.rglob("id-*.json")))
            self.popup.assert_not_called()
            self.assertFalse(app.desk.school.writes)
        app.calendar()
        self.settle()
        self.assertEqual(self.popup.call_count, 1)
        self.assertIn("19:30", self.popup.call_args.args[2])

    def test_double_click_reads_calendar_without_detail_columns_on_all_three_tables(self):
        from types import SimpleNamespace
        app = self.app
        app.connect("demo")
        self.settle()
        app.keep()
        for tab in ("search", "candidates", "selected"):
            app.switch(tab)
            self.settle()
            app.tree.selection_set("0")
            self.assertTrue({"intro", "calendar"}.isdisjoint(app.tree["displaycolumns"]))
            with (patch.object(app.tree, "identify_row", return_value="0"),
                  patch.object(app, "_action_column", return_value="kcmc"),
                  patch.object(app, "calendar") as action):
                app._double_cell(SimpleNamespace(y=5))
                action.assert_called_once()

    def test_remember_login_reenter_delete_and_layout(self):
        from htu_cli.course_demo import CourseSchool
        from htu_cli.cookie_store import CookieStore
        from htu_cli.transport import CARDS, PUBLIC

        app = self.app
        store = CookieStore()
        site = CourseSchool()
        self.root.update_idletasks()
        self.assertIsNone(app.saved_login)
        self.assertFalse(app.remember.get())
        with patch("htu_cli.desktop_model.https_exchange", site):
            app.secret.insert(0, site.cookie_header())
            app.remember_box.invoke()
            app.login_button.invoke()
            self.settle()
            self.assertTrue(store.load() == site.cookie_header())
            self.assertFalse(site.sid in app.footer["text"])
            app.logout()
            self.root.update_idletasks()
            self.assertFalse(app.secret.get())
            self.assertFalse(app.remember.get())
            self.assertIsNotNone(app.saved_login)
            self.assertIn("已保存", app.saved_login["text"])
            for method in ("password", "cookie"):
                app.mode(method)
                self.root.update_idletasks()
                self.assertGreater(app.remember_box.winfo_height(), 15)
                self.assertGreater(app.login_button.winfo_height(), 30)
                self.assertLessEqual(app.remember_box.winfo_y() + app.remember_box.winfo_height(),
                                     app.login_button.winfo_y())
            site.trace.clear()
            app.saved_login.invoke()
            self.settle()
            self.assertEqual(app.desk.mode, "saved")
            self.assertEqual(site.trace[:2], [("POST", PUBLIC + "config"), ("GET", CARDS)])
            self.assertNotIn(("POST", PUBLIC + "kxkc"), site.trace)
            self.assertIn("缓存", app.desk.board.source)
            self.assertEqual(site.writes, 0)
            from htu_cli.calendar import Calendar
            self.assertTrue(app.desk.catalog.details.cache.put("jxrl", "M099", Calendar.empty()))
            app.logout()
            app.forget_button.invoke()
            self.assertFalse(store.exists())
            self.assertIsNone(app.saved_login)
            self.assertTrue((self.cache_dir / "live/202602/jxrl/id-M099.json").exists())

    def test_login_without_saving_then_manual_save_from_board(self):
        from htu_cli.course_demo import CourseSchool
        from htu_cli.cookie_store import CookieStore

        site = CourseSchool()
        app = self.app
        with patch("htu_cli.desktop_model.https_exchange", site):
            app.secret.insert(0, site.cookie_header())
            app.login_button.invoke()
            self.settle()
            self.assertFalse(CookieStore().exists())
            app.save_button.invoke()
            self.assertTrue(CookieStore().load() == site.cookie_header())
            self.assertFalse(site.sid in app.footer["text"])

    def test_prefetch_on_entry_can_pause_resume_and_reuse_after_login(self):
        from htu_cli.details import Details
        from htu_cli.transport import CARDS

        app = self.app
        start = Details.start
        def immediate(loader, page=None):
            loader.interval = 0
            loader.paused = True
            start(loader, page)

        with patch.object(Details, "start", immediate):
            app.connect("demo")
            self.settle()
        loader = app.desk.catalog.details
        self.assertIn("继续", app.cache_button["text"])
        self.assertFalse(app.worker.busy)
        app.cache_button.invoke()
        self.assertFalse(loader.paused)
        self.assertIn("暂停", app.cache_button["text"])
        app.cache_button.invoke()
        self.assertTrue(loader.paused)
        app.cache_button.invoke()
        loader._worker.join(5)
        self.assertFalse(loader.running)
        self.assertFalse(loader.error)
        self.assertEqual((loader.done, loader.total, loader.failed), (117, 117, 1))
        app._cache_progress()
        self.assertIn("已缓存 116 项", app.cache_button["text"])
        self.assertEqual(app.desk.school.trace.count(("GET", CARDS + "kcjj")), 0)
        self.assertEqual(app.desk.school.trace.count(("GET", CARDS + "jxrl")), 117)
        self.assertEqual(app.desk.school.writes, 0)
        self.assertEqual(app.desk.school.drops, 0)
        app.logout()
        self.assertTrue(loader.stopped)
        app.connect("demo")
        self.settle()
        app.cache_button.invoke()
        app.calendar()
        self.settle()
        self.assertIn("19:30", self.popup.call_args.args[2])
        self.assertNotIn(("GET", CARDS + "kcjj"), app.desk.school.trace)
        self.assertNotIn(("GET", CARDS + "jxrl"), app.desk.school.trace)

    def test_select_drop_reselect_and_other_rows_remain_available(self):
        app = self.app
        app.connect("demo")
        self.settle()
        site = app.desk.school
        with patch("htu_cli.desktop.dialog.ask", side_effect=[True, False, True, True, True]):
            app.check_target()
            self.settle()
            self.assertEqual(app.tab, "search")
            self.assertEqual(app.desk.candidates, {})
            self.assertEqual(app.tree.set("0", "add"), "已选")
            app.switch("search")
            self.assertEqual(app.tree.set("0", "add"), "已选")
            self.assertEqual(app.tree.set("1", "add"), "选课")
            self.assertEqual(app.tree.set("4", "add"), "已满")
            app.tree.selection_set("1")
            app.check_target()
            self.settle()
            self.assertEqual(site.writes, 1)
            self.assertIn("取消", app.footer["text"])
            app.submit()
            self.settle()
            self.assertEqual(site.writes, 2)
            app.switch("selected")
            self.settle()
            app.tree.selection_set("1")
            self.assertEqual(app._row()["kcrwdm"], "M002")
            app.drop_selected()
            self.settle()
            self.assertEqual(site.drops, 1)
            self.assertEqual(app.tree.set("1", "drop"), "退选")
            app.switch("search")
            self.assertEqual(app.tree.set("0", "add"), "选课")
            self.assertEqual(app.tree.set("1", "add"), "已选")
            app.check_target()
            self.settle()
            self.assertEqual(site.writes, 3)
            self.assertEqual(app.tree.set("0", "add"), "已选")

    def test_uncertain_write_stops_only_target_and_warning_does_not_lock_table(self):
        app = self.app
        app.connect("demo")
        self.settle()
        site = app.desk.school
        with patch("htu_cli.desktop.dialog.ask", return_value=True) as ask:
            site.case = "timeout-unknown"
            app.check_target()
            self.settle()
            self.assertEqual(app.tree.set("0", "add"), "待核对")
            app.submit()
            self.assertEqual(ask.call_count, 1)
            app.switch("search")
            self.assertEqual(app.tree.set("1", "add"), "选课")
            app.tree.selection_set("1")
            site.case = "warning"
            app.check_target()
            self.settle()
            self.assertEqual(app.tree.set("0", "add"), "待核对")
            self.assertEqual(app.tree.set("1", "add"), "选课")
            self.assertIn("模拟警告", self.popup.call_args.args[2])
            self.assertEqual(site.writes, 2)
            self.assertEqual(ask.call_count, 2)

    def test_login_search_compare_and_logout(self):
        app = self.app
        self.assertTrue(app.secret["show"])
        app.mode("password")
        self.assertTrue(app.secret["show"])
        app.connect("demo")
        self.settle()
        self.assertEqual(len(app.tree.get_children()), 117)
        self.assertEqual(app._row()["kcrwdm"], "M002")
        app.query.insert(0, "大学")
        app.search()
        self.settle()
        self.assertEqual(len(app.tree.get_children()), 3)
        for item in app.tree.get_children()[:2]:
            app.tree.selection_set(item)
            self.root.update()
            app.keep()
        app.switch("candidates")
        self.assertEqual(len(app.tree.get_children()), 2)
        self.assertIsNone(app._row())
        app.compare()
        self.settle()
        self.assertIn("排课重叠", self.popup.call_args.args[2])
        app.switch("selected")
        self.settle()
        self.assertEqual(len(app.tree.get_children()), 1)
        self.assertFalse(app.desk.session.add_attempted)
        session = app.desk.session
        app.logout()
        self.assertTrue(session.halted)
        self.assertIsNone(app.desk)
        self.assertEqual(app.secret.get(), "")

    def test_only_explicit_confirm_sends_one_demo_write(self):
        import tkinter as tk

        app = self.app
        app.connect("demo")
        self.settle()
        app.tree.selection_set(app.tree.get_children()[0])
        self.root.update()
        app.keep()
        app.switch("candidates")
        app.tree.selection_set(app.tree.get_children()[0])
        self.root.update()
        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)

        def choose(win, focus):
            widgets = list(children(win))
            self.assertFalse(any(isinstance(w, tk.Entry) for w in widgets))
            view, = [w for w in widgets if isinstance(w, tk.Text)]
            self.assertEqual(str(view["state"]), "disabled")
            self.assertIn("大学艺术欣赏", view.get("1.0", "end"))
            self.assertIn("模拟班2", view.get("1.0", "end"))
            self.assertIn("M002", view.get("1.0", "end"))
            buttons = {w["text"]: w for w in widgets if isinstance(w, tk.Button)}
            self.assertEqual(set(buttons), {"取消", "确认模拟选课"})
            self.assertIs(focus, buttons["取消"])
            self.assertTrue(win.bind("<Escape>"))
            if choice is None:
                win.destroy()
            else:
                buttons[choice].invoke()

        with patch("htu_cli.desktop.dialog.wait", side_effect=choose) as wait:
            for choice in ("取消", None):
                app.submit()
                self.settle()
                self.assertEqual(app.desk.school.writes, 0)
                self.popup.assert_not_called()
            choice = "确认模拟选课"
            app.submit()
            app.submit()
            self.settle()
            self.assertEqual(wait.call_count, 3)
            self.assertEqual(app.desk.school.writes, 1)
            self.assertTrue(app.desk.session.add_attempted)

    def test_live_dialog_only_returns_an_explicit_button_decision(self):
        import tkinter as tk
        from htu_cli import desktop_dialogs

        # 只验证本地控件，不创建任何网络会话。
        def use(win, focus):
            options = {w["text"]: w for w in focus.master.winfo_children() if isinstance(w, tk.Button)}
            self.assertEqual(set(options), {"确认选课", "取消"})
            options[choice].invoke()

        for choice, expected in (("确认选课", True), ("取消", False)):
            with patch.object(desktop_dialogs, "wait", side_effect=use), patch.object(
                desktop_dialogs, "field", side_effect=AssertionError("选课确认不应有输入框")
            ):
                self.assertIs(desktop_dialogs.ask(self.root, "confirm", "模拟课\n任务号 M002", live=True),
                              expected)

    def test_invalid_cookie_then_switch_to_offline(self):
        with patch("htu_cli.desktop_model.https_exchange") as network:
            self.app.secret.insert(0, "invalid")
            self.app.connect("cookie")
            end = time.monotonic() + 3
            while self.app.worker.busy and time.monotonic() < end:
                self.root.update()
                time.sleep(.01)
            self.assertIsNone(self.app.desk)
            self.assertFalse(self.app.secret.get())
            self.error.assert_called_once()
            self.error.reset_mock()
            self.app.connect("demo")
            self.settle()
            network.assert_not_called()
