"""模拟已选课程、人工确认和退选后的只读对账。全程阻断网络。"""

from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from htu_cli.course_demo import _json
from htu_cli.demo import response
from htu_cli.desktop_model import Desk, Login, Readout
from htu_cli.enroll import Outcome
from htu_cli.selection import END_EXCLUSIVE, START
from htu_cli.transport import ADD, DROP, PUBLIC, ClientError, Timeouts
from tests import OfflineCase
from tests.test_window import WindowCase


class WithdrawalTests(OfflineCase):
    def open_desk(self, case="ok"):
        self.desk = Desk("demo", Timeouts(), demo_case=case)
        self.addCleanup(self.desk.close)
        self.ui = Readout(lambda kind, text: self.answer)
        self.desk.login(Login(), self.ui)
        self.row = self.desk.selected()[0]
        self.answer = True
        self.site = self.desk.school
        self.paths = []
        self.forms = []
        self.override = None

        def send(request):
            self.paths.append(request.selector)
            if request.selector == DROP:
                self.forms.append(parse_qs(request.data.decode("ascii")))
                if self.override:
                    return self.override(request)
            return self.site(request)

        self.desk.session._exchange = send

    def test_round_trip_and_exact_form(self):
        self.open_desk()
        course = self.desk.search("大学", 1).target("M002")
        self.desk.keep(course)
        self.assertEqual(self.desk.submit("M002", False, self.ui), Outcome.ACK)
        actual = next(row for row in self.desk.selected() if row["kcrwdm"] == "M002")
        result = self.desk.drop(actual, self.ui)
        self.assertTrue(result.verified)
        self.assertEqual(self.desk.session.write_state("M002"), "dropped")
        self.assertEqual(result.rows, [self.row])
        self.assertEqual(self.forms, [{"jxbdm": ["B002"], "kcrwdm": ["M002"], "kcmc": ["大学艺术欣赏"]}])
        self.assertEqual(self.paths.count(ADD), 1)
        self.assertEqual(self.paths[-4:], [PUBLIC + "config", PUBLIC + "yxkc", DROP, PUBLIC + "yxkc"])
        with self.assertRaises(ClientError):
            self.desk.drop(actual, self.ui)
        self.assertEqual(self.paths.count(DROP), 1)

    def test_requires_explicit_boolean_confirmation_and_current_identity(self):
        self.open_desk()
        for wrong in (False, None, 1, "", "y", "确认退选 M006"):
            self.answer = wrong
            self.assertFalse(self.desk.drop(self.row, self.ui).verified)
        self.assertFalse(self.paths)
        self.answer = True
        for key in ("jxbdm", "kcmc", "teaxm", "jxbmc", "kcrwdm"):
            with self.subTest(key=key), self.assertRaises(ClientError):
                self.desk.drop({**self.row, key: "已变更"}, self.ui)
        self.site.chosen.append(self.row)
        with self.assertRaises(ClientError):
            self.desk.drop(self.row, self.ui)
        self.assertFalse(self.forms)

    def test_unknown_or_changed_term_stops_before_cancel(self):
        self.open_desk()
        for change in ({"term_id": ""}, {"term_id": "202701"}):
            with patch.object(self.desk, "refresh", return_value=replace(self.desk.snapshot, **change)):
                with self.assertRaisesRegex(ClientError, "学期"):
                    self.desk.drop(self.row, self.ui)
        self.assertFalse(self.forms)

    def test_current_server_switch_disallows_drop_before_sending(self):
        self.open_desk()
        self.site.status_case = "first"
        with self.assertRaisesRegex(ClientError, "iscancel=false"):
            self.desk.drop(self.row, self.ui)
        self.assertEqual(self.paths, [PUBLIC + "config"])
        self.assertFalse(self.forms)
        self.assertEqual(self.site.chosen, [self.row])
        snapshot = replace(self.desk.snapshot, message="模拟提示：当前暂不受理退选。")
        with patch.object(self.desk, "refresh", return_value=snapshot):
            with self.assertRaisesRegex(ClientError, "服务器提示　模拟提示：当前暂不受理退选。"):
                self.desk.drop(self.row, self.ui)
        self.assertFalse(self.desk.session.drop_attempted)

    def test_unknown_permission_is_not_used_to_infer_time(self):
        for flags in ({}, {"iscancel": "0"}, {"iscancel": 1}):
            with self.subTest(flags=flags):
                self.open_desk()
                send = self.desk.session._exchange
                def exchange(request):
                    if request.selector == PUBLIC + "config":
                        return _json({"code": 0, "data": {"xkkz": {"xnxqdm": "202602", **flags}}})
                    return send(request)
                self.desk.session._exchange = exchange
                self.assertTrue(self.desk.drop(self.row, self.ui).verified)
                self.assertIn("未明确退选权限", self.ui.summary())
                self.assertEqual(self.paths, [PUBLIC + "yxkc", DROP, PUBLIC + "yxkc"])

    def test_server_decides_outside_displayed_hours_without_calling_local_clock(self):
        for moment in (START - timedelta(minutes=15), END_EXCLUSIVE):
            for case in ("ok", "closed"):
                with self.subTest(moment=moment, case=case):
                    self.open_desk(case)
                    clock = self.desk.clock = Mock(return_value=moment)
                    outcome = self.desk.drop(self.row, self.ui)
                    clock.assert_not_called()
                    self.assertEqual(self.desk.session.drop_count, 1)
                    self.assertEqual(self.paths[:3], [PUBLIC + "config", PUBLIC + "yxkc", DROP])
                    self.assertFalse(outcome.unknown)
                    if case == "ok":
                        self.assertTrue(outcome.verified)
                        self.assertEqual(self.paths[3:], [PUBLIC + "yxkc"])
                        self.assertEqual(self.site.chosen, [])
                    else:
                        self.assertFalse(outcome.verified)
                        self.assertEqual(self.paths[3:], [])
                        self.assertIn("服务器提示　当前不在退选时间内。", self.ui.summary())
                        self.assertEqual(self.site.chosen, [self.row])
                        self.assertEqual(self.desk.session.write_state("M006"), "")

    def test_server_refusal_displays_safe_text_only(self):
        self.open_desk()
        self.override = lambda req: _json({"code": -1, "message": "暂不受理退选。\r\n请稍后查询。"})
        self.assertFalse(self.desk.drop(self.row, self.ui).verified)
        self.assertIn("服务器提示　暂不受理退选。 请稍后查询。", self.ui.summary())
        self.override = lambda req: _json({"code": -1, "message": "拒绝 " + self.site.sid})
        self.assertFalse(self.desk.drop(self.row, self.ui).verified)
        self.assertFalse(self.site.sid in self.ui.summary())
        self.assertIn("已隐藏", self.ui.summary())
        self.assertEqual(self.paths.count(DROP), 2)

    def test_timeout_before_or_after_effect_and_disconnect(self):
        for effect, issue in ((False, TimeoutError), (True, TimeoutError), (False, ConnectionResetError)):
            self.open_desk()
            def simulate(request):
                if effect:
                    self.site(request)
                raise issue()
            self.override = simulate
            result = self.desk.drop(self.row, self.ui)
            self.assertFalse(result.verified)
            self.assertIn("结果未知", result.title)
            self.assertEqual(result.rows, [] if effect else [self.row])
            self.assertEqual(self.paths[-2:], [DROP, PUBLIC + "yxkc"])
            self.assertEqual(self.paths.count(DROP), 1)
            self.assertTrue(self.desk.session.drop_attempted)
            self.assertEqual(self.desk.session.write_state("M006"), "unknown")
            with self.assertRaisesRegex(ClientError, "禁止重发"):
                self.desk.session.check_add("M006")
            with self.assertRaisesRegex(ClientError, "禁止重发"):
                self.desk.session.check_drop("M006")
            self.desk.session.check_add("M002")
            self.desk.session.check_drop("M002")

    def test_unconfirmed_response_or_stale_list(self):
        for reply in (response(502), _json({"code": 0}), _json({"code": False}), _json({"code": 1})):
            self.open_desk()
            self.override = lambda request: reply
            result = self.desk.drop(self.row, self.ui)
            self.assertFalse(result.verified)
            self.assertEqual(result.rows, [self.row])
            self.assertIn("结果未知", result.title)
            self.assertEqual(self.paths[-2:], [DROP, PUBLIC + "yxkc"])
            self.assertEqual(self.desk.session.write_state("M006"), "unknown")

    def test_negative_verification_or_redirect_stops(self):
        for reply, halted in ((response(302), True), (_json({"code": -401}), True),
                              (_json({"code": -412}), False), (_json({"code": -1, "data": True}), False)):
            self.open_desk()
            self.override = lambda request: reply
            result = self.desk.drop(self.row, self.ui)
            self.assertFalse(result.verified)
            self.assertEqual(self.paths[-1], DROP)
            self.assertEqual(self.paths.count(DROP), 1)
            self.assertEqual(self.desk.session.halted, halted)
            if not halted:
                self.assertEqual(self.desk.session.write_state("M006"), "")
                self.desk.session.check_drop("M006")

    def test_warning_preserves_selection_until_user_confirms_another_drop(self):
        self.open_desk()
        course = self.desk.search("大学", 1).target("M002")
        self.desk.keep(course)
        self.assertEqual(self.desk.submit("M002", False, self.ui), Outcome.ACK)
        self.override = lambda request: _json({"code": -1, "data": True})
        self.assertFalse(self.desk.drop(course, self.ui).verified)
        self.assertEqual(self.desk.session.write_state("M002"), "selected")
        self.assertEqual(self.paths.count(DROP), 1)
        self.override = None
        self.assertTrue(self.desk.drop(course, self.ui).verified)
        self.assertEqual(self.desk.session.write_state("M002"), "dropped")
        self.assertEqual(self.paths.count(DROP), 2)

    def test_readback_failure_keeps_unknown(self):
        self.open_desk()
        with patch.object(self.desk.catalog, "selected", side_effect=[[self.row], ClientError("模拟断线")]):
            result = self.desk.drop(self.row, self.ui)
        self.assertFalse(result.verified)
        self.assertIsNone(result.rows)
        self.assertIn("结果未知", result.title)
        self.assertEqual(self.paths.count(DROP), 1)


class WithdrawalWindowTests(WindowCase):
    def test_remote_time_refusal_keeps_selected_row_and_shows_reply(self):
        app = self.app
        app.connect("demo")
        self.settle()
        app.switch("selected")
        self.settle()
        app.tree.selection_set("0")
        self.root.update()
        app.desk.school.case = "closed"
        app.desk.clock = Mock(return_value=END_EXCLUSIVE)
        with patch("htu_cli.desktop.dialog.ask", return_value=True) as prompt:
            app.drop_selected()
            self.settle()
            prompt.assert_called_once()
        self.assertEqual(app.desk.session.drop_count, 1)
        self.assertEqual(app.tree.get_children(), ("0",))
        self.assertEqual(app.tree.set("0", "kcrwdm"), "M006")
        self.assertIn("当前不在退选时间内。", self.popup.call_args.args[2])

    def test_withdrawal_dialog_has_cancel_focus_and_no_input(self):
        import tkinter as tk
        from htu_cli import desktop_dialogs

        def choose(win, focus):
            options = {w["text"]: w for w in focus.master.winfo_children() if isinstance(w, tk.Button)}
            self.assertEqual(set(options), {"取消", label})
            self.assertIs(focus, options["取消"])
            self.assertTrue(win.bind("<Escape>"))
            if choice is None:
                win.destroy()
            else:
                options[choice].invoke()

        for live, label in ((True, "确认退选"), (False, "确认模拟退选")):
            for choice in (None, "取消", label):
                with self.subTest(live=live, choice=choice), patch.object(
                    desktop_dialogs, "wait", side_effect=choose
                ), patch.object(desktop_dialogs, "field", side_effect=AssertionError("退选不应有输入框")):
                    decision = desktop_dialogs.ask(self.root, "drop", "模拟课程\n任务号 M006", live=live)
                    self.assertIs(decision, choice == label)

    def test_selected_table_and_double_click_guard(self):
        a = self.app
        a.connect("demo")
        self.settle()
        a.switch("selected")
        self.settle()
        a.tree.selection_set("0")
        self.root.update()
        self.assertEqual(a.tree.set("0", "drop"), "退选")
        with patch("htu_cli.desktop.dialog.ask", side_effect=[False, True]) as prompt:
            a.drop_selected()
            self.settle()
            self.assertEqual(a.desk.school.drops, 0)
            self.assertEqual(prompt.call_args.args[1], "drop")
            self.assertIn("模拟班6", prompt.call_args.args[2])
            self.assertIn("任务号 M006", prompt.call_args.args[2])
            self.assertNotIn("请输入", prompt.call_args.args[2])
            a.drop_selected()
            a.drop_selected()
            self.settle()
        self.assertEqual(a.desk.school.drops, 1)
        self.assertEqual(len(a.tree.get_children()), 0)
        self.assertIn("已核对", self.popup.call_args.args[1])
