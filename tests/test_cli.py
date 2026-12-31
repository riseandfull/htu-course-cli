import getpass
import io
import secrets
import warnings
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from PIL import Image

from htu_cli.__main__ import main
from htu_cli.auth import run_session
from htu_cli.course_demo import CourseSchool
from htu_cli.demo import DemoUser, MockSchool
from htu_cli.selection import BEIJING, END_EXCLUSIVE, START, SelectionPlan, in_window
from htu_cli.terminal import Terminal, read_secret, render_captcha
from htu_cli.transport import CARDS, PUBLIC, ClientError, Session
from tests import OfflineCase


class CommandTests(OfflineCase):
    def test_windows_confirmation_is_one_key_without_reading_a_line(self):
        import sys
        from unittest.mock import Mock

        console = Mock()
        stream = io.StringIO()
        with (patch.dict(sys.modules, msvcrt=console),
              patch("htu_cli.terminal.sys.platform", "win32"),
              patch("htu_cli.terminal.sys.stdin") as source,
              redirect_stdout(stream), patch.object(stream, "isatty", return_value=True),
              patch("builtins.input", side_effect=AssertionError("不应等待回车"))):
            source.isatty.return_value = True
            for key, ok in (("Y", True), ("y", True), (" ", False), ("\r", False), ("n", False)):
                console.getwch.return_value = key
                self.assertIs(Terminal(False).confirm_enrollment("M002"), ok)
            self.assertEqual(console.getwch.call_count, 5)
        self.assertIn("M002", stream.getvalue())

    def invoke(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            try:
                code = main(list(args))
            except SystemExit as exc:
                code = exc.code
        return code, output.getvalue()

    def test_default_and_all_demo_modes_stay_offline(self):
        with patch("htu_cli.__main__.https_exchange") as live:
            self.assertEqual(self.invoke()[0], 0)
            for scenario in ("success", "cookie", "retry", "mfa", "expired"):
                code, text = self.invoke("demo", scenario)
                self.assertIn("离线模拟", text)
                self.assertEqual(code, int(scenario == "expired"))
            self.assertFalse(live.called)

    def test_explicit_opt_in_and_no_credential_flags(self):
        with patch("htu_cli.__main__.https_exchange") as live:
            for name in ("login", "cookie"):
                self.assertEqual(self.invoke(name)[0], 1)
                self.assertEqual(self.invoke(name, "--li")[0], 2)
            for option in ("--password", "--cookie", "--token"):
                value = secrets.token_hex(20)
                code, text = self.invoke("login", option, value)
                self.assertEqual(code, 2)
                self.assertTrue(value not in text)
            self.assertFalse(live.called)

    def test_error_output_does_not_expose_exceptions(self):
        private = secrets.token_urlsafe(32)
        with patch("htu_cli.auth.run_session", side_effect=RuntimeError(private)):
            code, output = self.invoke("demo")
        self.assertEqual(code, 1)
        self.assertFalse(private in output)
        self.assertNotIn("Traceback", output)

    def test_terminal_commands_use_mock_transport_and_hidden_input(self):
        # 先替换真实传输和终端读入，再验证联网命令的分派。底层网络仍被禁用。
        for command in ("login", "cookie"):
            school = CourseSchool() if command == "cookie" else MockSchool("success")
            initial_sid = school.sid
            secret = school.cookie_header() if command == "cookie" else school.password
            with (
                patch("htu_cli.__main__.https_exchange", school),
                patch("htu_cli.terminal.require_terminal"),
                patch("builtins.input", return_value=school.account) as prompt,
                patch("htu_cli.terminal.Terminal.captcha", lambda _, image: school.code),
                patch("getpass.getpass", return_value=secret) as reader,
            ):
                code, output = self.invoke(command, "--live")
            self.assertEqual(code, 0)
            self.assertEqual(reader.call_count, 1)
            self.assertEqual(prompt.call_count, int(command == "login"))
            if command == "cookie":
                self.assertEqual(school.trace, [("POST", PUBLIC + "config"), ("GET", CARDS)])
            for value in (secret, initial_sid, school.sid, school.account, school.password):
                self.assertFalse(value in output)

    def test_secret_input_rejects_redirection(self):
        with patch("sys.stdin", io.StringIO()), patch("getpass.getpass") as reader:
            with self.assertRaises(ClientError):
                read_secret("")
            self.assertFalse(reader.called)

    def test_secret_prompt_fails_closed_instead_of_echo(self):
        def fallback(prompt):
            warnings.warn("测试回显降级", getpass.GetPassWarning)
            raise AssertionError("不应走到回显输入")
        with patch("htu_cli.terminal.require_terminal"), patch("getpass.getpass", fallback):
            with self.assertRaisesRegex(ClientError, "回显"):
                read_secret("")

    def test_terminal_render_scales_and_resets(self):
        frame = render_captcha(Image.new("RGB", (120, 20), "navy"), 62, 20)
        self.assertEqual(len(frame.splitlines()), 5)
        for row in frame.splitlines():
            self.assertTrue(row.endswith("\x1b[0m"))
            self.assertEqual(row.count("▀"), 60)

    def test_manual_mock_can_refresh_without_real_credentials(self):
        school = MockSchool()
        attempts = []
        def supply(image):
            attempts.append(image.size)
            return school.code if len(attempts) == 2 else ""
        ui = DemoUser(school, emit=lambda text: None, read_captcha=supply)
        self.assertTrue(run_session(Session(school), ui, use_cookie=False))
        self.assertEqual(len(attempts), 2)
        self.assertEqual(school.posts, 1)

    def test_preview_has_only_specified_targets_and_no_submit_command(self):
        with patch("htu_cli.__main__.https_exchange") as live:
            code, text = self.invoke("preview", "--course", "模拟课乙", "--course", "模拟课甲")
            self.assertEqual(code, 0)
            self.assertIn("1. 模拟课乙\n  2. 模拟课甲", text)
            self.assertIn("未提交", text)
            self.assertEqual(self.invoke("preview")[0], 2)
            self.assertEqual(self.invoke("submit")[0], 2)
            self.assertFalse(live.called)


class PlanTests(OfflineCase):
    def test_window_includes_whole_final_second(self):
        self.assertEqual(START, datetime(2026, 12, 30, 5, tzinfo=timezone.utc))
        self.assertEqual(END_EXCLUSIVE, datetime(2027, 1, 1, tzinfo=BEIJING))
        step = timedelta(microseconds=1)
        self.assertFalse(in_window(START - step))
        self.assertTrue(in_window(START))
        self.assertTrue(in_window(END_EXCLUSIVE - step))
        self.assertFalse(in_window(END_EXCLUSIVE))
        with self.assertRaises(ClientError):
            in_window(datetime(2026, 12, 30, 13))

    def test_targets_must_be_explicit_and_unambiguous(self):
        for items in ((), ("",), ("甲", "甲"), ("甲 ",), ("\n",), ("甲\x1b",), ("甲\u202e",)):
            with self.assertRaises(ClientError):
                SelectionPlan(items)
