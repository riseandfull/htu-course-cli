"""桌面客户端在阻断网络的环境下验证会话、候选与单次写入。"""

import secrets
from unittest.mock import patch

from htu_cli.course_demo import CourseSchool
from htu_cli.cookie_store import CookieStore
from htu_cli.demo import response
from htu_cli.desktop_model import Desk, Login, Readout, Worker
from htu_cli.enroll import Outcome
from htu_cli.transport import CARDS, PUBLIC, ClientError, Timeouts
from tests import OfflineCase


class DesktopTests(OfflineCase):
    def test_saved_login_updates_rotated_session_and_respects_file_deletion(self):
        store = CookieStore()
        site = CourseSchool()
        def exchange(request):
            reply = site(request)
            if request.selector == PUBLIC + "config":
                site.sid = secrets.token_hex(16)
                return response(body=reply.body, kind="application/json", cookie=site.sid)
            if request.selector == CARDS and discard:
                store.delete()
            return reply

        with patch("htu_cli.desktop_model.https_exchange", exchange):
            discard = False
            desk = Desk("cookie", Timeouts())
            desk.login(Login(secret=site.cookie_header()), Readout(self.fail), remember=True)
            desk.close()
            self.assertTrue(store.load() == site.cookie_header())
            for discard in (False, True):
                desk = Desk("saved", Timeouts())
                desk.login(Login(), Readout(self.fail))
                self.assertTrue(desk.ready)
                desk.close()
                if discard:
                    self.assertFalse(store.exists())
                else:
                    self.assertTrue(store.load() == site.cookie_header())

    def test_password_login_stores_latest_cookie_only_and_reuses_it_without_password(self):
        site = CourseSchool()
        site.scenario, site.authorized = "success", False
        store = CookieStore()
        with patch("htu_cli.desktop_model.https_exchange", site):
            desk = Desk("password", Timeouts())
            values = Login(site.account, site.password)
            desk.login(values, Readout(lambda *args: site.code), remember=True)
            self.assertFalse(values.account or values.secret)
            self.assertTrue(desk.cookie_saved)
            self.assertTrue(store.load() == site.cookie_header())
            self.assertFalse(site.sid in desk.diagnostics())
            desk.close()
            self.assertFalse(desk.session.contains_cookie_value(site.sid))
            restored = Desk("saved", Timeouts())
            restored.login(Login(), Readout(self.fail))
            self.assertTrue(restored.ready)
            self.assertEqual(site.posts, 1)
            self.assertEqual(site.trace[-2:], [("POST", PUBLIC + "config"), ("GET", CARDS)])
            restored.close()
        self.assertTrue(store.exists())

    def test_cookie_is_only_persisted_after_success_and_opt_in(self):
        store = CookieStore()
        site = CourseSchool()
        with patch("htu_cli.desktop_model.https_exchange", site):
            desk = Desk("cookie", Timeouts())
            desk.login(Login(secret=site.cookie_header()), Readout(self.fail))
            self.assertFalse(store.exists())
            desk.save_cookie()
            desk.close()
        self.assertTrue(store.load() == site.cookie_header())
        marker = secrets.token_hex(16)
        with patch("htu_cli.desktop_model.https_exchange", return_value=response(302, cookie=marker)):
            for mode in ("saved", "cookie"):
                attempt = Desk(mode, Timeouts())
                with self.assertRaises(ClientError) as result:
                    attempt.login(Login(secret=marker), Readout(self.fail), remember=True)
                self.assertFalse(marker in str(result.exception) or site.sid in str(result.exception))
                self.assertTrue(store.load() == site.cookie_header())
                self.assertFalse(attempt.ready)
        demo = Desk("demo", Timeouts())
        demo.login(Login(), Readout(self.fail), remember=True)
        with self.assertRaises(ClientError):
            demo.save_cookie()
        self.assertTrue(store.load() == site.cookie_header())
        demo.close()

    def test_saving_failure_does_not_invalidate_login(self):
        site = CourseSchool()
        with (patch("htu_cli.desktop_model.https_exchange", site),
              patch.object(CookieStore, "save", side_effect=ClientError("写入失败"))):
            desk = Desk("cookie", Timeouts())
            desk.login(Login(secret=site.cookie_header()), Readout(self.fail), remember=True)
            self.assertTrue(desk.ready)
            self.assertFalse(desk.cookie_saved)
            self.assertIn("未能保存", desk.cookie_warning)
            self.assertFalse(site.sid in desk.cookie_warning)
            desk.close()

    def test_diagnostics_is_bounded_and_never_copies_parameters_or_secrets(self):
        self.setup_desk()
        marker = secrets.token_hex(15)
        for _ in range(22):
            self.desk.search(marker, 1, refresh=True)
        self.assertEqual(len(self.desk.history), 20)
        summary = self.desk.diagnostics()
        self.assertIn("kxkc", summary)
        self.assertIn("HTTP 200", summary)
        self.assertNotIn(marker, summary)
        self.assertNotIn(self.desk.school.sid, summary)
        self.desk.close()
        self.assertFalse(self.desk.history)

    def test_login_failure_reports_stage_but_not_redirect_secrets(self):
        site = CourseSchool()
        def redirect_card(request):
            if request.selector == CARDS:
                return response(302, location="/?ticket=" + site.sid)
            return site(request)
        with patch("htu_cli.desktop_model.https_exchange", redirect_card):
            desk = Desk("cookie", Timeouts())
            with self.assertRaises(ClientError) as error:
                desk.login(Login(secret=site.cookie_header()), Readout(self.fail))
            text = str(error.exception)
            for label in ("config", "HTTP 200", "GET", "选课卡片", "HTTP 302", "首页", "已携带"):
                self.assertIn(label, text)
            self.assertNotIn(site.sid, text)
            self.assertNotIn("ticket", text)
            self.assertFalse(desk.history)
            self.assertTrue(desk.session.halted)

    def setup_desk(self, case="ok"):
        self.questions = []
        self.answers = []
        def prompt(kind, text, image=None):
            self.questions.append((kind, text))
            return self.answers.pop(0)

        self.ui = Readout(prompt)
        self.desk = Desk("demo", Timeouts(), demo_case=case)
        self.addCleanup(self.desk.close)
        self.desk.login(Login(), self.ui)
        return self.desk.search("大学", 1)

    def test_candidates_and_calendar_are_bound_to_tasks(self):
        page = self.setup_desk()
        self.assertEqual(page.total, 3)
        self.assertEqual(page.rows[0]["kcrwdm"], "M002")
        self.desk.keep(page.rows[0])
        self.desk.keep(page.rows[1])
        self.desk.search("写作", 1)
        self.assertEqual(list(self.desk.candidates), ["M002", "M001"])
        self.assertIn("19:30", self.desk.calendar(page.rows[0]))
        report = self.desk.compare()
        self.assertLess(report.index("排课重叠"), report.index("19:30"))
        self.assertIn("大学艺术欣赏", report)
        self.assertIn("星期二", report)
        self.assertNotIn("pkrs=", report)
        self.assertIn("需人工核对", self.desk.calendar(self.desk.search("", 1).target("M004")))
        self.desk.remove("M002")
        self.assertEqual(list(self.desk.candidates), ["M001"])
        self.assertFalse(self.desk.session.add_attempted)
        self.desk.close()
        self.assertFalse(self.desk.candidates)
        self.assertIsNone(self.desk.snapshot)
        self.assertTrue(self.desk.session.halted)

    def test_confirmation_cancel_and_real_task_guard(self):
        page = self.setup_desk()
        self.desk.keep(page.rows[0])
        with self.assertRaises(ClientError):
            self.desk.submit("M001", False, self.ui)
        self.answers = [False]
        self.assertEqual(self.desk.submit("M002", False, self.ui), Outcome.STOPPED)
        self.assertIn("大学艺术欣赏", self.questions[-1][1])
        self.assertIn("模拟班2", self.questions[-1][1])
        self.assertIn("任务号 M002", self.questions[-1][1])
        self.assertNotIn("输入", self.questions[-1][1])
        self.assertIn("教学班　模拟班2", self.questions[-1][1])
        self.assertNotIn("pkrs=", self.questions[-1][1])
        self.assertFalse(self.desk.session.add_attempted)
        self.answers = [True]
        self.assertEqual(self.desk.submit("M002", False, self.ui), Outcome.ACK)
        self.assertTrue(self.desk.session.add_attempted)
        self.assertTrue(any(row["kcrwdm"] == "M002" for row in self.desk.selected()))
        with self.assertRaises(ClientError):
            self.desk.submit("M002", False, self.ui)

    def test_warnings_captcha_and_uncertain_writes_stop(self):
        for case, expected, phrase in (
            ("warning", Outcome.STOPPED, "模拟警告"),
            ("captcha", Outcome.STOPPED, "人工验证"),
            ("timeout-unknown", Outcome.UNKNOWN, "仍无法确认"),
            ("disconnect", Outcome.UNKNOWN, "结果未知"),
            ("timeout-present", Outcome.PRESENT, "同一 kcrwdm"),
        ):
            page = self.setup_desk(case)
            self.desk.keep(page.rows[0])
            self.answers = ["5", True]
            self.assertEqual(self.desk.submit("M002", True, self.ui), expected)
            self.assertIn(phrase, self.ui.summary())
            self.assertEqual([k for k, _ in self.questions], ["weight", "confirm"])
            self.assertTrue(self.desk.session.add_attempted)

    def test_manual_confirmation_uses_displayed_mode_without_config_or_list_requests(self):
        from dataclasses import replace
        self.setup_desk()
        self.desk.keep(self.desk.search("大学", 1).target("M002"))
        snapshot = self.desk.snapshot
        self.desk.school.trace.clear()
        with patch.object(self.desk, "snapshot", replace(snapshot, weighted=None)):
            with self.assertRaisesRegex(ClientError, "模式"):
                self.desk.submit("M002", None, self.ui)
        self.assertFalse(self.questions)
        self.assertEqual(self.desk.school.writes, 0)
        with patch.object(self.desk, "snapshot", replace(snapshot, weighted=True)):
            self.answers = ["7", True]
            self.assertEqual(self.desk.submit("M002", None, self.ui), Outcome.ACK)
        self.assertEqual([kind for kind, _ in self.questions], ["weight", "confirm"])
        self.assertIn("qz=7", self.questions[-1][1])
        self.assertEqual(self.desk.school.trace, [("POST", PUBLIC + "yxkc"), ("POST", PUBLIC + "add")])

    def test_cookie_flow_does_not_expose_or_retain_the_input(self):
        site = CourseSchool()
        site.sid = secrets.token_hex(16).upper()
        with patch("htu_cli.desktop_model.https_exchange", site):
            desk = Desk("cookie", Timeouts())
            login = Login(secret=site.sid)
            ui = Readout(self.fail)
            desk.login(login, ui)
            self.assertFalse(login.secret)
            self.assertIsNotNone(desk.snapshot)
            self.assertFalse(site.sid in (ui.summary() + repr(login)))
            desk.search("", 1)
            self.assertEqual(site.trace, [("POST", PUBLIC + "config"), ("GET", CARDS),
                                          ("POST", PUBLIC + "kxkc")])
            desk.close()
            self.assertFalse(desk.session.contains_cookie_value(site.sid))
            self.assertEqual(site.writes, 0)

    def test_password_mode_manual_captcha_and_clear_on_failure(self):
        site = CourseSchool()
        site.scenario, site.authorized = "success", False
        def prompt(kind, text, image=None):
            self.assertEqual(kind, "captcha")
            self.assertIsNotNone(image)
            return site.code
        with patch("htu_cli.desktop_model.https_exchange", site):
            desk = Desk("password", Timeouts())
            login = Login(site.account, site.password)
            desk.login(login, Readout(prompt))
            self.assertFalse(login.secret or login.account)
            self.assertEqual(site.posts, 1)
            desk.close()
        with patch("htu_cli.desktop_model.https_exchange", return_value=response(403)):
            desk = Desk("cookie", Timeouts())
            login = Login(secret=site.sid)
            with self.assertRaises(ClientError):
                desk.login(login, Readout(self.fail))
            self.assertTrue(desk.session.halted)
            self.assertFalse(desk.session.contains_cookie_value(site.sid) or login.secret)

    def test_busy_worker_rejects_a_second_job_and_filters_unexpected_errors(self):
        worker = Worker()
        private = secrets.token_hex(16)
        def job(ui):
            ui.ask("确认", kind="confirm")
            raise RuntimeError(private)
        worker.start(job)
        kind, request = worker.events.get(timeout=2)
        self.assertEqual(kind, "prompt")
        with self.assertRaises(ClientError):
            worker.start(self.fail)
        request.answer.put("")
        event, msg = worker.events.get(timeout=2)
        self.assertEqual(event, "error")
        self.assertFalse(private in msg)
