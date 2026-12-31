"""终端启动菜单的联网选项也只接内存模拟端。"""

import io
import secrets
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from htu_cli.cookie_store import CookieStore
from htu_cli.course_demo import CourseSchool, _json
from htu_cli.demo import response
from htu_cli.launcher import launch
from htu_cli.transport import CARDS, LOGIN, PUBLIC, ClientError
from tests import OfflineCase


class LauncherTests(OfflineCase):
    def test_no_automatic_login_or_reflection_of_invalid_input(self):
        out = io.StringIO()
        with (
            patch("htu_cli.launcher.main") as client,
            patch("builtins.input", side_effect=["", "other-input", "0"]),
            redirect_stdout(out),
        ):
            self.assertEqual(launch(), 0)
        client.assert_not_called()
        self.assertNotIn("other-input", out.getvalue())

    def test_exit_on_interruption_or_closed_console(self):
        for end in (KeyboardInterrupt(), EOFError()):
            with (
                patch("htu_cli.launcher.main") as client,
                patch("builtins.input", side_effect=end),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(launch(), 130)
                client.assert_not_called()

    def test_offline_menu_is_usable_without_credentials(self):
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange") as network,
            patch("getpass.getpass") as get_secret,
            patch("builtins.input", side_effect=["1", "s", "2", "大学", "0"]),
            redirect_stdout(out),
        ):
            self.assertEqual(launch(), 0)
        network.assert_not_called()
        get_secret.assert_not_called()
        self.assertIn("离线模拟", out.getvalue())
        self.assertIn("大学艺术欣赏", out.getvalue())
        self.assertIn("内存会话已清除", out.getvalue())
        self.assertFalse(CookieStore().exists())

    def test_both_login_choices_use_existing_client_with_mocked_https(self):
        for choice in ("2", "3"):
            with self.subTest(choice=choice):
                site = CourseSchool()
                if choice == "2":
                    site.scenario = "success"
                    site.authorized = False
                answers = ["2", site.account, "8", "0"] if choice == "2" else ["3", "8", "0"]
                secret = site.password if choice == "2" else site.cookie_header()
                out = io.StringIO()
                with (
                    patch("htu_cli.course_commands.https_exchange", site),
                    patch("htu_cli.course_commands.require_terminal") as check,
                    patch("htu_cli.terminal.require_terminal"),
                    patch("htu_cli.terminal.Terminal.captcha", lambda _, image: site.code),
                    patch("getpass.getpass", return_value=secret) as reader,
                    patch("builtins.input", side_effect=answers),
                    redirect_stdout(out), redirect_stderr(out),
                ):
                    self.assertEqual(launch(), 0)
                check.assert_called_once()
                self.assertEqual(reader.call_count, 1)
                self.assertEqual(site.trace.count(("POST", LOGIN)), int(choice == "2"))
                self.assertEqual(site.trace[-2:], [("GET", CARDS), ("POST", PUBLIC + "yxkc")])
                self.assertEqual(site.writes, 0)
                self.assertFalse(CookieStore().exists())
                self.assertIn("真实联网", out.getvalue())
                self.assertIn("内存会话已清除", out.getvalue())
                self.assertFalse(any(value in out.getvalue() for value in (secret, site.sid, site.password)))

    def test_explicit_save_after_password_then_saved_login_and_local_removal(self):
        site = CourseSchool()
        site.scenario = "success"
        site.authorized = False
        store = CookieStore()
        self.assertEqual(store.path.parent, self.cache_dir)
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange", site),
            patch("htu_cli.course_commands.require_terminal"),
            patch("htu_cli.terminal.require_terminal"),
            patch("htu_cli.terminal.Terminal.captcha", lambda _, image: site.code),
            patch("getpass.getpass", return_value=site.password) as secret,
            patch("builtins.input", side_effect=["2", site.account, "s", "0", "4", "8", "0", "5", "0"]),
            redirect_stdout(out), redirect_stderr(out),
        ):
            self.assertEqual(launch(), 0)
            self.assertTrue(store.load() == site.cookie_header())
            site.trace.clear()
            self.assertEqual(launch(), 0)
            self.assertEqual(site.trace, [("POST", PUBLIC + "config"), ("GET", CARDS),
                                          ("POST", PUBLIC + "yxkc")])
            site.trace.clear()
            self.assertEqual(launch(), 0)
            self.assertFalse(store.exists())
            self.assertFalse(site.trace)
        secret.assert_called_once()
        self.assertIn("已明文保存", out.getvalue())
        self.assertIn("已删除本地", out.getvalue())
        self.assertFalse(any(v in out.getvalue() for v in (site.password, site.sid, site.account)))

    def test_saved_login_missing_stops_without_fallback(self):
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange") as network,
            patch("htu_cli.course_commands.require_terminal"),
            patch("getpass.getpass") as secret,
            patch("builtins.input", side_effect=["4"]) as prompt,
            redirect_stdout(out), redirect_stderr(out),
        ):
            self.assertEqual(launch(), 1)
        prompt.assert_called_once()
        secret.assert_not_called()
        network.assert_not_called()
        self.assertIn("已保存的 Cookie", out.getvalue())

    def test_removal_errors_do_not_hide_failure_or_trigger_login(self):
        out = io.StringIO()
        with (
            patch("htu_cli.launcher.main") as client,
            patch.object(CookieStore, "delete", side_effect=ClientError("模拟目录不可写")),
            patch("builtins.input", side_effect=["5", "0"]),
            redirect_stdout(out),
        ):
            self.assertEqual(launch(), 0)
        client.assert_not_called()
        self.assertIn("模拟目录不可写", out.getvalue())
        self.assertNotIn("已删除本地", out.getvalue())

    def test_cookie_save_failure_preserves_active_session(self):
        site = CourseSchool()
        with patch.object(CookieStore, "save", side_effect=ClientError("模拟目录不可写")):
            code, output = self.cookie_menu(site, site.cookie_header(), ["s", "8", "0"])
        self.assertEqual(code, 0)
        self.assertIn("模拟目录不可写", output)
        self.assertIn("已选清单返回", output)
        self.assertFalse(CookieStore().exists())

    def cookie_menu(self, exchange, raw, answers=()):
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange", exchange),
            patch("htu_cli.course_commands.require_terminal"),
            patch("htu_cli.terminal.require_terminal"),
            patch("getpass.getpass", return_value=raw) as reader,
            patch("builtins.input", side_effect=["3", *answers]) as prompt,
            redirect_stdout(out), redirect_stderr(out),
        ):
            code = launch()
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(prompt.call_count, 1 + len(answers))
        self.assertFalse(raw in out.getvalue())
        return code, out.getvalue()

    def test_cookie_configuration_then_cards_and_search_in_one_session(self):
        site = CourseSchool("second")
        site.sid = secrets.token_hex(16).upper()
        seen = []

        def exchange(req):
            seen.append(req)
            reply = site(req)
            if req.selector == PUBLIC + "config":
                # 模拟同一站点更新会话，后续请求应使用新值。
                site.sid = secrets.token_hex(16)
                return response(body=reply.body, kind="text/plain", cookie=site.sid)
            return reply

        code, output = self.cookie_menu(exchange, site.sid, ["2", "大学", "0"])
        self.assertEqual(code, 0)
        self.assertEqual(site.trace, [("POST", PUBLIC + "config"), ("GET", CARDS),
                                      ("POST", PUBLIC + "kxkc")])
        self.assertEqual(seen[0].data, b"")
        for req in seen:
            self.assertTrue(req.get_header("User-agent", "").startswith("HTU-Course-CLI/"))
            if req.selector == CARDS:
                self.assertEqual(req.get_header("Referer"), "https://jwc.htu.edu.cn/new/welcome.page")
                self.assertFalse(req.has_header("X-requested-with"))
            else:
                self.assertEqual(req.get_header("Referer"), "https://jwc.htu.edu.cn/xsxk.html?xklxdm=01")
                self.assertEqual(req.get_header("X-requested-with"), "XMLHttpRequest")
                self.assertEqual(req.get_header("Origin"), "https://jwc.htu.edu.cn")
                self.assertIn("application/json", req.get_header("Accept", ""))
        self.assertIn("大学艺术欣赏", output)
        self.assertFalse(site.sid in output)
        self.assertEqual(site.writes, 0)

    def test_cookie_negative_business_code_stops_before_cards(self):
        site = CourseSchool()
        calls = []
        def exchange(req):
            calls.append(req.selector)
            return _json({"code": -401, "message": site.sid, "data": site.sid})

        code, output = self.cookie_menu(exchange, site.cookie_header())
        self.assertEqual(code, 1)
        self.assertEqual(calls, [PUBLIC + "config"])
        self.assertIn("code=-401", output)
        self.assertIn("重新登录", output)
        self.assertFalse(site.sid in output)

    def test_cookie_config_success_does_not_override_cards_redirect(self):
        site = CourseSchool()
        site.authorized = False
        code, output = self.cookie_menu(site, site.cookie_header())
        self.assertEqual(code, 1)
        self.assertEqual(site.trace, [("POST", PUBLIC + "config"), ("GET", CARDS)])
        self.assertIn("HTTP 302", output)
        self.assertIn("首页", output)
        self.assertEqual(site.writes, 0)

    def test_client_error_is_not_replayed(self):
        with (
            patch("htu_cli.launcher.main", return_value=3) as client,
            patch("builtins.input", return_value="3"),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(launch(), 3)
            client.assert_called_once_with(("interactive", "--live", "--auth", "cookie"))
