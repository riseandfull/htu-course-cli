"""选课路径的所有操作都发给内存模拟端。"""

import http.client
import io
import ssl
import secrets
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from htu_cli.__main__ import main
from htu_cli.course_demo import CourseSchool, _json
from htu_cli.courses import Catalog
from htu_cli.demo import response
from htu_cli.enroll import Outcome, attempt
from htu_cli.selection import END_EXCLUSIVE, START
from htu_cli.transport import ADD, PUBLIC, ClientError, Session
from tests import OfflineCase


class EnrollmentTests(OfflineCase):
    def exercise(self, case="ok", *, task="M002", answers=(), confirmed=True,
                 weighted=False, intercept=None, now=None):
        self.site = CourseSchool(case)
        self.order = []
        self.forms = []
        self.lines = []
        self.ui = Mock()
        self.ui.tell.side_effect = self.lines.append
        self.ui.ask.side_effect = list(answers)
        self.ui.confirm_enrollment.return_value = confirmed

        def exchange(req):
            self.order.append(req.selector)
            if req.selector == ADD:
                self.assertEqual(req.get_method(), "POST")
                self.assertEqual(req.get_header("Content-type"), "application/x-www-form-urlencoded; charset=UTF-8")
                self.forms.append(parse_qs(req.data.decode("ascii"), keep_blank_values=True))
            if intercept:
                result = intercept(req)
                if result is not None:
                    return result
            return self.site(req)

        self.session = Session(exchange, sleep=self.fail)
        self.session.import_cookie(self.site.cookie_header())
        catalog = Catalog(self.session)
        catalog.config()
        return attempt(catalog, task, weighted, self.ui, clock=now or (lambda: START))

    def test_exact_form_and_single_attempt(self):
        self.assertEqual(self.exercise(), Outcome.ACK)
        self.assertEqual(self.forms, [{
            "kcrwdm": ["M002"], "kcmc": ["大学艺术欣赏"], "qz": ["-1"],
            "hlct": ["0"],
        }])
        self.assertEqual(self.order, [PUBLIC + item for item in ("config", "kxkc", "yxkc", "add")])
        shown = "\n".join(self.lines)
        for text in ("大学艺术欣赏", "模拟班2", "M002", "B002", "qz=-1"):
            self.assertIn(text, shown)
        self.assertEqual(self.session.write_state("M002"), "selected")
        self.assertEqual(self.session.write_state("M003"), "")
        with self.assertRaisesRegex(ClientError, "该课程已选"):
            self.session._add_once("M002", "大学艺术欣赏", "-1")
        self.assertEqual(self.site.writes, 1)

    def test_explicit_weight_only(self):
        self.assertEqual(self.exercise(weighted=True, answers=("7",)), Outcome.ACK)
        self.assertEqual(self.forms[0]["qz"], ["7"])
        self.assertNotIn("captchaToken", self.forms[0])
        for invalid in ("", "-1"):
            with self.assertRaises(ClientError):
                self.exercise(weighted=True, answers=(invalid,))
            self.assertFalse(self.forms)

    def test_no_target_no_confirmation_no_write(self):
        for answer in (False, None, 1, "", "y", "确认选课 M001"):
            self.assertEqual(self.exercise(confirmed=answer), Outcome.STOPPED)
            self.assertFalse(self.forms)
        for task in ("", "M", "invalid"):
            with self.assertRaises(ClientError):
                self.exercise(task=task)
            self.assertFalse(self.forms)

    def test_duplicate_or_unidentifiable_selected_data_blocks(self):
        for row in ({"kcrwdm": "M002"}, {"kcrwdm": "M009", "kcmc": "大学艺术欣赏"}, {}):
            def intercept(req):
                if req.selector == PUBLIC + "yxkc":
                    return _json({"rows": [row]})
            with self.assertRaises(ClientError):
                self.exercise(intercept=intercept)
            self.assertFalse(self.forms)

    def test_time_shown_on_page_does_not_override_server_response(self):
        for moment in (START - timedelta(minutes=15), END_EXCLUSIVE):
            with self.subTest(moment=moment):
                clock = Mock(return_value=moment)
                self.assertEqual(self.exercise(now=clock), Outcome.ACK)
                self.assertEqual(self.order[-2:], [PUBLIC + "yxkc", ADD])
                self.assertEqual(self.site.writes, 1)
                self.assertEqual(self.exercise("closed", now=clock), Outcome.STOPPED)
                self.assertEqual(self.site.writes, 1)
                self.assertEqual(self.order[-1], ADD)
                self.assertIn("服务器提示　当前不在选课时间内。", self.lines)
                self.assertEqual(self.session.write_state("M002"), "")
                clock.assert_not_called()

    def test_local_time_change_during_background_request_does_not_cancel_add(self):
        clock = Mock(return_value=START)

        @contextmanager
        def wait_for_background():
            clock.return_value = END_EXCLUSIVE
            yield

        with patch.object(Session, "write_phase", side_effect=wait_for_background):
            self.assertEqual(self.exercise(now=clock), Outcome.ACK)
        self.assertIn(ADD, self.order)
        self.assertEqual(self.session.add_count, 1)

    def test_closed_demo_shows_remote_message_and_nonzero_exit(self):
        output = io.StringIO()
        with redirect_stdout(output), patch("builtins.input", return_value="Y"):
            status = main(["mock", "add", "M002", "--normal", "--case", "closed"])
        self.assertEqual(status, 1)
        self.assertIn("当前不在选课时间内。", output.getvalue())
        self.assertEqual(output.getvalue().count("add 返回 code=-1"), 1)

    def test_warning_and_captcha_stop_without_followup(self):
        for case, expected in (("warning", "模拟警告，是否继续？"),
                               ("captcha", "模拟提示，请完成验证。"), ("negative", "模拟拒绝。")):
            self.assertEqual(self.exercise(case), Outcome.STOPPED)
            self.assertIn(expected, "\n".join(self.lines))
            self.ui.confirm_enrollment.assert_called_once_with("M002")
            self.ui.ask.assert_not_called()
            self.assertEqual(self.site.writes, 1)
            self.assertEqual(self.order[-1], ADD)
            self.assertNotIn("captchaToken", self.forms[0])
            self.assertEqual(self.forms[0]["hlct"], ["0"])
            self.assertEqual(self.session.write_state("M002"), "")
            # 仅模拟用户完成处理后，另行主动发起并再次确认。
            self.site.case = "ok"
            self.assertEqual(attempt(Catalog(self.session), "M002", False, self.ui,
                                     clock=lambda: START), Outcome.ACK)
            self.assertEqual(self.ui.confirm_enrollment.call_count, 2)
            self.assertEqual(self.session.add_count, 2)
            self.assertEqual(self.forms[0], self.forms[1])
            self.assertEqual(self.session.write_state("M002"), "selected")

    def test_unknown_write_reconciles_once_never_replays(self):
        for case in ("timeout-present", "timeout-unknown", "disconnect", "bad-reply"):
            expected = Outcome.PRESENT if case == "timeout-present" else Outcome.UNKNOWN
            self.assertEqual(self.exercise(case), expected)
            self.assertEqual(self.order[-3:], [PUBLIC + "yxkc", ADD, PUBLIC + "yxkc"])
            self.assertEqual(self.site.writes, 1)
            self.ui.confirm_enrollment.assert_called_once_with("M002")
            self.ui.ask.assert_not_called()
            self.assertIn("结果未知", "\n".join(self.lines))
            self.assertIn("已选课程", "\n".join(self.lines))
            self.assertEqual(self.session.write_state("M002"), "unknown")
            with self.assertRaisesRegex(ClientError, "禁止重发"):
                self.session._add_once("M002", "大学艺术欣赏", "-1")
            self.assertEqual(self.site.writes, 1)

    def test_expired_session_still_stops_other_tasks(self):
        def expired(req):
            if req.selector == ADD:
                return _json({"code": -401})
        self.assertEqual(self.exercise(intercept=expired), Outcome.STOPPED)
        self.assertTrue(self.session.halted)
        with self.assertRaises(ClientError):
            self.session.check_add("M003")
        self.assertEqual(self.order[-1], ADD)

    def test_broken_connection_or_partial_reply_never_replays(self):
        for issue in (http.client.RemoteDisconnected(), http.client.IncompleteRead(b""),
                      BrokenPipeError(), ssl.SSLEOFError(), ssl.SSLZeroReturnError()):
            def broken(req):
                if req.selector == ADD:
                    raise issue
            with self.subTest(kind=type(issue).__name__):
                self.assertEqual(self.exercise(intercept=broken), Outcome.UNKNOWN)
                self.assertEqual(self.order[-2:], [ADD, PUBLIC + "yxkc"])
                self.assertEqual(self.order.count(ADD), 1)
                self.assertEqual(self.order.count(PUBLIC + "yxkc"), 2)

    def test_interrupted_wait_never_claims_server_cancelled(self):
        def interrupted(req):
            if req.selector == ADD:
                raise KeyboardInterrupt
        self.assertEqual(self.exercise(intercept=interrupted), Outcome.UNKNOWN)
        self.assertEqual(self.order[-1], ADD)
        self.assertEqual(self.order.count(ADD), 1)
        self.assertIn("手动查询已选课程", self.lines[-1])

    def test_unknown_add_has_separate_cli_status_even_when_selected(self):
        for case in ("timeout-present", "timeout-unknown", "disconnect", "bad-reply"):
            output = io.StringIO()
            with (
                redirect_stdout(output), redirect_stderr(output),
                patch("builtins.input", return_value="y"),
                patch("htu_cli.course_commands.https_exchange") as network,
            ):
                status = main(["mock", "add", "M002", "--normal", "--case", case])
            self.assertFalse(network.called)
            self.assertEqual(status, 3)
            self.assertIn("本次 add 结果未知", output.getvalue())
            self.assertNotIn("按页面逻辑会显示成功", output.getvalue())
            self.assertEqual("发现同一 kcrwdm" in output.getvalue(), case == "timeout-present")

    def test_verification_url_and_sensitive_fields_are_never_echoed(self):
        private = secrets.token_urlsafe(24)
        def challenge(req):
            if req.selector == ADD:
                return _json({"code": -412, "data": "https://invalid.example/" + private,
                              "message": "Cookie: " + self.site.cookie_header()})
        self.assertEqual(self.exercise(intercept=challenge), Outcome.STOPPED)
        self.assertEqual(self.order[-1], ADD)
        self.assertFalse(any(private in line or self.site.sid in line for line in self.lines))
        self.assertIn("需要人工验证", "".join(self.lines))

    def test_conflicting_or_unreachable_reconciliation_remains_unknown(self):
        for mode in ("mismatch", "duplicate", "timeout", "bad-json", "tls"):
            def intercept(req):
                if self.forms and req.selector == PUBLIC + "yxkc":
                    if mode == "mismatch":
                        return _json({"rows": [{"kcrwdm": "M002", "jxbdm": "different"}]})
                    if mode == "duplicate":
                        return _json({"rows": [{"kcrwdm": "M002"}] * 2})
                    if mode == "timeout":
                        raise TimeoutError
                    if mode == "tls":
                        raise ssl.SSLCertVerificationError()
                    return response(body=b"invalid")
            self.assertEqual(self.exercise("disconnect", intercept=intercept), Outcome.UNKNOWN)
            self.assertEqual(self.order.count(ADD), 1)
            self.assertEqual(self.order.count(PUBLIC + "yxkc"), 2)
            if mode == "tls":
                self.assertIn("证书", "\n".join(self.lines))

    def test_certificate_error_stops_immediately_even_at_add(self):
        for point in ("config", "kxkc", "yxkc", "add"):
            def fail_cert(req):
                if req.selector == PUBLIC + point:
                    raise ssl.SSLCertVerificationError()
            with self.assertRaisesRegex(ClientError, "证书"):
                self.exercise(intercept=fail_cert)
            self.assertEqual(self.order[-1], PUBLIC + point)
            self.assertEqual(self.order.count(PUBLIC + point), 1)
            self.assertEqual(self.site.writes, 0)

    def test_limit_response_stops_without_followup(self):
        def limited(req):
            if req.selector == ADD:
                return response(429)
        with self.assertRaisesRegex(ClientError, "稍后再试"):
            self.exercise(intercept=limited)
        self.assertEqual(self.order[-1], ADD)
        self.assertEqual(self.order.count(ADD), 1)

    def test_full_cli_dispatch_only_against_simulator(self):
        school = CourseSchool()
        output = io.StringIO()
        with (
            redirect_stdout(output), redirect_stderr(output),
            patch("htu_cli.course_commands.https_exchange", school),
            patch("htu_cli.course_commands.require_terminal"),
            patch("htu_cli.terminal.require_terminal"),
            patch("getpass.getpass", return_value=school.cookie_header()),
            patch("builtins.input", return_value="Y"),
        ):
            self.assertEqual(main(["courses", "add", "M002", "--normal"]), 1)
            self.assertFalse(school.trace)
            args = ["courses", "--live", "--auth", "cookie", "add"]
            for tail in ([], ["M002"], ["M001", "M002", "--normal"],
                         ["M002", "--normal", "--case", "ok"], ["M002", "--normal", "--yes"]):
                with self.assertRaises(SystemExit):
                    main(args + tail)
                self.assertFalse(school.trace)
            self.assertEqual(main(args + ["M002", "--normal"]), 0)
        self.assertEqual(school.writes, 1)
        self.assertFalse(school.sid in output.getvalue())
        self.assertEqual(school.trace[-1], ("POST", ADD))
