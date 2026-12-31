"""在真实的会话、表单编码和 AES 实现上运行模拟流程。"""

import json
import secrets
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from htu_cli.auth import encrypt_password, run_session
from htu_cli.demo import DemoUser, MockSchool, response
from htu_cli.transport import CARDS, ENTRY, HOME, LOGIN, ORIGIN, ClientError, Session
from tests import OfflineCase


class LoginTests(OfflineCase):
    def flow(self, scenario="success", *, replace=None, answer=None):
        school = MockSchool(scenario)
        messages = []
        ui = DemoUser(school, messages.append)
        if answer is not None:
            ui.ask = lambda prompt: answer if school.posts else school.account

        def exchange(req):
            reply = school(req)
            if replace:
                return replace(req, reply, school)
            return reply

        session = Session(exchange)
        try:
            outcome = run_session(session, ui, use_cookie=scenario in ("cookie", "expired"))
        finally:
            self.assertFalse(session.contains_cookie_value(school.sid))
            for value in (school.password, school.account, school.sid, school.code):
                if value:
                    self.assertFalse(any(value in line for line in messages))
        return outcome, school.trace, messages

    def test_full_flow_tracks_rotated_session_and_timestamp(self):
        paths = []
        def record(req, reply, school):
            paths.append(req.selector)
            return reply

        with patch("htu_cli.auth.time.time_ns", return_value=1800000000123456789):
            outcome, trace, _ = self.flow(replace=record)
        self.assertTrue(outcome)
        self.assertEqual(paths[2], "/yzm?d=1800000000123")
        self.assertEqual(trace, [
            ("GET", ENTRY), ("GET", HOME), ("GET", "/yzm"),
            ("POST", LOGIN), ("GET", ENTRY), ("GET", CARDS),
        ])

    def test_retry_requires_consent_and_new_image(self):
        _, trace, messages = self.flow("retry")
        self.assertTrue(any("失效" in line for line in messages))
        self.assertEqual(trace[2:6], [("GET", "/yzm"), ("POST", LOGIN)] * 2)
        outcome, trace, _ = self.flow("retry", answer="n")
        self.assertFalse(outcome)
        self.assertEqual(trace.count(("POST", LOGIN)), 1)
        self.assertEqual(trace[-1], ("POST", LOGIN))

    def test_repeated_errors_are_bounded(self):
        def reject(req, reply, school):
            if req.selector == LOGIN:
                reply.body = b'{"code":-1}'
            return reply

        outcome, trace, _ = self.flow(replace=reject, answer="y")
        self.assertFalse(outcome)
        self.assertEqual(trace.count(("POST", LOGIN)), 3)

    def test_second_factor_waits_for_user(self):
        outcome, trace, _ = self.flow("mfa", answer="")
        self.assertFalse(outcome)
        self.assertEqual(trace[-1], ("POST", LOGIN))
        outcome, trace, _ = self.flow("mfa")
        self.assertTrue(outcome)
        self.assertEqual(trace[3:], [("POST", LOGIN), ("GET", CARDS)])

    def test_cookie_only_fetches_cards(self):
        outcome, trace, _ = self.flow("cookie")
        self.assertTrue(outcome)
        self.assertEqual(trace, [("GET", CARDS)])
        with self.assertRaisesRegex(ClientError, "重新登录"):
            self.flow("expired")

    def test_cards_redirect_home_reports_status_without_following_or_dumping(self):
        school = MockSchool("expired")
        calls = []
        def redirect(req):
            calls.append(req.selector)
            return response(302, location=ORIGIN + HOME, cookie=secrets.token_hex(16))

        with self.assertRaises(ClientError) as caught:
            run_session(Session(redirect), DemoUser(school, self.fail), use_cookie=True)
        message = str(caught.exception)
        self.assertIn("HTTP 302", message)
        self.assertIn("选课卡片页", message)
        self.assertIn("耗时", message)
        self.assertIn("已携带", message)
        self.assertIn("首页", message)
        self.assertIn("重新登录", message)
        self.assertFalse(school.sid in message)
        self.assertEqual(calls, [CARDS])

    def test_unknown_redirect_never_exposes_location_or_continues(self):
        school = MockSchool("cookie")
        calls = []
        def redirect(req):
            calls.append(req.selector)
            return response(307, location="https://invalid.example/?q=" + school.sid)

        with self.assertRaises(ClientError) as caught:
            run_session(Session(redirect), DemoUser(school, self.fail), use_cookie=True,
                        on_ready=self.fail)
        message = str(caught.exception)
        self.assertIn("HTTP 307", message)
        self.assertNotIn("首页", message)
        self.assertNotIn("invalid.example", message)
        self.assertFalse(school.sid in message)
        self.assertEqual(calls, [CARDS])

    def test_missing_hint_is_inconclusive(self):
        def no_hint(req, reply, school):
            reply.body = b"<html><body></body></html>"
            return reply
        self.assertFalse(self.flow("cookie", replace=no_hint)[0])

    def test_200_can_still_be_login_form(self):
        def login_form(req, reply, school):
            reply.body += b'<input name="pwd"><input name="account"><input name="verifycode">'
            return reply
        with self.assertRaisesRegex(ClientError, "登录表单"):
            self.flow("cookie", replace=login_form)

    def test_direct_card_target_not_requested_twice(self):
        def redirect(req, reply, school):
            if req.selector == LOGIN:
                reply.body = json.dumps({"code": 1, "data": {"url": CARDS}}).encode()
            return reply
        outcome, trace, _ = self.flow(replace=redirect)
        self.assertTrue(outcome)
        self.assertEqual(trace[4:], [("GET", CARDS)])

    def test_block_unknown_redirects_before_or_after_login(self):
        for target in ("//invalid.example/", "http://jwc.htu.edu.cn/", ORIGIN + ".invalid/",
                       ORIGIN + "/new/?q=1", "/xsxk.html?xklxdm=01", "/new/../",
                       "/new/welcome.page?extra", ORIGIN + ".invalid/new/welcome.page", None):
            def replace(req, reply, school):
                if req.selector == LOGIN:
                    reply.body = json.dumps({"code": 0, "data": {"url": target}}).encode()
                return reply
            with self.assertRaisesRegex(ClientError, "跳转目标"):
                self.flow(replace=replace)

        def bad_entry(req, reply, school):
            return response(302, location="//invalid.example/")
        with self.assertRaisesRegex(ClientError, "跳转目标"):
            self.flow(replace=bad_entry)

    def test_known_desktop_after_successful_password_result_checks_cards_once(self):
        for prefix in ("", ORIGIN):
            school = MockSchool()
            paths = []
            def exchange(req):
                paths.append(req.selector)
                if req.selector == "/new/welcome.page":
                    self.assertTrue(req.get_header("Cookie") == school.cookie_header())
                    return response(body=b"<html></html>")
                result = school(req)
                if req.selector == LOGIN:
                    result.body = json.dumps({
                        "code": 0, "data": {"url": prefix + "/new/welcome.page"}
                    }).encode()
                return result

            self.assertTrue(run_session(Session(exchange), DemoUser(school, lambda text: None),
                                        use_cookie=False))
            self.assertEqual(paths[-3:], [LOGIN, "/new/welcome.page", CARDS])
            self.assertEqual(paths.count(CARDS), 1)

    def test_malformed_json_or_code_stops(self):
        for body in (b"<html>", b"null", b"{}", b'{"code":"0"}', b'{"code":true}', b"\xff"):
            def malformed(req, reply, school):
                if req.selector == LOGIN:
                    reply.body = body
                return reply
            with self.assertRaisesRegex(ClientError, "登录响应"):
                self.flow(replace=malformed)

    def test_no_password_on_invalid_image(self):
        school = MockSchool()
        def broken_image(req):
            reply = school(req)
            if req.selector.startswith("/yzm"):
                reply.body = b"<html>"
            return reply
        ui = DemoUser(school)
        with patch.object(ui, "secret", side_effect=AssertionError("不应读取密码")):
            with self.assertRaisesRegex(ClientError, "图片"):
                run_session(Session(broken_image), ui, use_cookie=False)
        self.assertEqual(school.posts, 0)

    def test_malicious_message_never_echoed(self):
        def bad_message(req, reply, school):
            if req.selector == LOGIN:
                raw = school.sid + "\x1b[31m" + school.password + req.data.decode("ascii")
                reply.body = json.dumps({"code": -2, "message": raw}).encode()
            return reply
        _, _, messages = self.flow(replace=bad_message, answer="n")
        self.assertTrue(any("安全显示" in msg for msg in messages))
        self.assertFalse(any("\x1b" in msg or "pwd=" in msg for msg in messages))


class CryptoTests(OfflineCase):
    def test_utf8_hex_ecb_and_padding_including_full_block(self):
        for size in (4, 6, 8):
            code = secrets.token_hex(size // 2)
            for password in (secrets.token_hex(8), "字 " + secrets.token_hex(13) + " "):
                encrypted = encrypt_password(password, code)
                self.assertTrue(encrypted == encrypted.lower())
                dec = Cipher(algorithms.AES(code.encode() * 4), modes.ECB()).decryptor()
                plain = dec.update(bytes.fromhex(encrypted)) + dec.finalize()
                raw = password.encode("utf-8")
                count = 16 - len(raw) % 16
                self.assertTrue(plain == raw + bytes([count]) * count)

    def test_bad_key_size_rejected(self):
        with self.assertRaises(ClientError):
            encrypt_password(secrets.token_hex(10), secrets.token_hex(5))
