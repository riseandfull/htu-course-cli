import http.client
import secrets
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl

from htu_cli.demo import response
from htu_cli.transport import (
    ADD, BACKOFF, CARDS, DROP, ENTRY, HOST, MAX_BODY, ORIGIN,
    ClientError, DetailCancelled, DetailRequest, Session, Timeouts, UncertainWrite, https_exchange,
)
from tests import OfflineCase


class TransportTests(OfflineCase):
    def test_concurrent_cookies_merge_without_rolling_back_session(self):
        entered, release = Event(), Event()
        old, rotated, extra = (secrets.token_hex(16) for _ in range(3))
        def exchange(request):
            self.assertTrue(old in request.get_header("Cookie"))
            if request.selector.startswith(CARDS + "jxrl?kcrwdm=M001"):
                entered.set()
                self.assertTrue(release.wait(4))
                result = response(cookie=old)
                result.headers["Set-Cookie"] = f"extra={extra}; Path=/; Secure"
                return result
            return response(cookie=rotated)

        session = Session(exchange)
        session.import_cookie(old)
        self.addCleanup(session.clear)
        with ThreadPoolExecutor() as pool:
            first = pool.submit(session.read_public, "jxrl", {"kcrwdm": "M001"}, detail=DetailRequest())
            try:
                self.assertTrue(entered.wait(2))
                second = pool.submit(session.read_public, "jxrl", {}, detail=DetailRequest())
                self.assertEqual(second.result(timeout=2).status, 200)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=2).status, 200)
        header = session.config_cookie()
        self.assertTrue(rotated in header and extra in header and old not in header)
        self.assertTrue(all(session.contains_cookie_value(v) for v in (old, rotated, extra)))

    def test_two_detail_slots_give_way_to_nested_write_phase(self):
        requests = [DetailRequest() for _ in range(3)]
        active = [Event() for _ in requests]
        release, queued = Event(), Event()
        log = []
        def exchange(request):
            if request.detail:
                index = requests.index(request.detail)
                log.append(index)
                active[index].set()
                if index < 2:
                    self.assertTrue(release.wait(4))
            else:
                log.append(request.selector.rsplit("/", 1)[-1])
            return response()

        session = Session(exchange)
        self.addCleanup(session.clear)
        original_wait = session._channels.wait_for
        def when_queued(predicate):
            queued.set()
            return original_wait(predicate)
        def submit():
            with session.write_phase():
                with session.write_phase():
                    session.read_public("yxkc", {})
                    session._add_once("M001", "模拟课", "-1")
                session.read_public("yxkc", {})

        with ThreadPoolExecutor(max_workers=4) as pool, patch.object(
                session._channels, "wait_for", side_effect=when_queued):
            def read(index):
                return pool.submit(session.read_public, "jxrl", {}, detail=requests[index])
            try:
                first = read(0)
                self.assertTrue(active[0].wait(2))
                second = read(1)
                self.assertTrue(active[1].wait(2))
                third = read(2)
                self.assertFalse(active[2].wait(0.1))
                write = pool.submit(submit)
                self.assertTrue(queued.wait(2))
                self.assertFalse(write.done())
                self.assertEqual(log, [0, 1])
            finally:
                release.set()
            for task in (first, second, write, third):
                task.result(timeout=2)
        self.assertEqual(log, [0, 1, "yxkc", "add", "yxkc", 2])
        self.assertEqual(session.add_count, 1)

    def test_cancel_detail_wakes_https_read_after_connection_header_detaches_socket(self):
        started, wake = Event(), Event()
        with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            sock = conn.sock
            sock.shutdown.side_effect = lambda how: wake.set()
            remote = conn.getresponse.return_value.__enter__.return_value

            def reading(size):
                conn.sock = None
                started.set()
                self.assertTrue(wake.wait(3))
                raise ssl.SSLError

            remote.read.side_effect = reading
            session = Session(https_exchange, sleep=self.fail)
            detail = DetailRequest()
            with ThreadPoolExecutor() as pool:
                task = pool.submit(session.read_public, "jxrl", {}, detail=detail)
                try:
                    self.assertTrue(started.wait(2))
                    detail.cancel()
                    with self.assertRaises(DetailCancelled):
                        task.result(timeout=1)
                finally:
                    wake.set()
            detail.cancel()
            sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
            conn.close.assert_called_once()
            conn.request.assert_called_once()
            self.assertFalse(session.halted)

    def test_cancel_while_connecting_skips_get_and_leaves_session_active(self):
        with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            detail = DetailRequest()
            conn.connect.side_effect = detail.cancel
            session = Session(https_exchange, sleep=self.fail)
            with self.assertRaises(DetailCancelled):
                session.read_public("jxrl", {}, detail=detail)
            conn.request.assert_not_called()
            conn.close.assert_called_once()
            self.assertFalse(session.halted)

    def test_cancel_waiting_detail_does_not_interrupt_write_or_json_reads(self):
        entered, release = Event(), Event()
        calls = []

        def exchange(request):
            self.assertIsNone(request.detail)
            calls.append(request.selector)
            if request.selector == ADD:
                entered.set()
                self.assertTrue(release.wait(3))
            return response()

        session = Session(exchange, sleep=self.fail)
        detail = DetailRequest()
        with ThreadPoolExecutor() as pool:
            write = pool.submit(session._add_once, "M1", "模拟", "-1")
            try:
                self.assertTrue(entered.wait(2))
                task = pool.submit(session.read_public, "jxrl", {}, detail=detail)
                detail.cancel()
                with self.assertRaises(DetailCancelled):
                    task.result(timeout=1)
                self.assertFalse(write.done())
            finally:
                release.set()
            self.assertEqual(write.result(timeout=2).status, 200)
        for kind in ("config", "kxkc", "yxkc"):
            self.assertEqual(session.read_public(kind, {}, detail=detail).status, 200)
        self.assertEqual(len(calls), 4)
        self.assertEqual(session.add_count, 1)
        self.assertFalse(session.halted)

    def test_http_adapter_uses_verified_https_and_timeout(self):
        with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            remote = conn.getresponse.return_value.__enter__.return_value
            remote.status = 200
            remote.length = 0
            remote.headers = response().headers
            remote.read.return_value = b"<html>"
            result = Session(https_exchange).get(ENTRY)
            self.assertEqual(result.body, b"<html>")
            args, options = factory.call_args
            self.assertEqual(args, (HOST,))
            self.assertEqual(options["timeout"], 8)
            self.assertEqual(options["context"].verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(options["context"].check_hostname)
            self.assertIsNone(options["context"].keylog_filename)
            self.assertEqual(conn.request.call_args.args, ("GET", ENTRY))
            conn.sock.settimeout.assert_called_once_with(60)
            remote.read.assert_called_once_with(MAX_BODY + 1)
            conn.close.assert_called_once()

    def test_add_read_timeout_after_one_form_post(self):
        with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            def delayed_response():
                conn.request.assert_called_once()
                conn.sock.settimeout.assert_called_once_with(300)
                raise TimeoutError
            conn.getresponse.side_effect = delayed_response
            session = Session(https_exchange, sleep=self.fail)
            with self.assertRaises(UncertainWrite):
                session._add_once("M002", "大学艺术欣赏", "-1")
            self.assertEqual(factory.call_args.kwargs["timeout"], 8)
            self.assertEqual(conn.request.call_args.args, ("POST", ADD))
            body = conn.request.call_args.kwargs["body"]
            self.assertNotIn(b"captchaToken", body)
            self.assertEqual(body.count(b"&"), 3)
            conn.getresponse.assert_called_once()
            conn.close.assert_called_once()
            factory.assert_called_once()

    def test_override_is_per_session_and_reaches_socket(self):
        settings = Timeouts(connect=4, read=35, config=90, add=420)
        with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
            conn = factory.return_value
            remote = conn.getresponse.return_value.__enter__.return_value
            remote.status, remote.length = 200, 0
            remote.headers, remote.read.return_value = response().headers, b"{}"
            session = Session(https_exchange, timeouts=settings)
            session.read_public("config", {})
            session.read_public("yxkc", {"order": "asc"})
            session._add_once("M002", "大学艺术欣赏", "-1")
            session.read_public("yxkc", {"order": "asc"})
            Session(https_exchange).read_public("config", {})
            self.assertEqual([c.kwargs["timeout"] for c in factory.call_args_list], [4, 4, 4, 4, 8])
            self.assertEqual([c.args[0] for c in conn.sock.settimeout.call_args_list],
                             [90, 35, 420, 35, 60])
            self.assertTrue(all(c.kwargs["context"].check_hostname for c in factory.call_args_list))
            self.assertTrue(all(c.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
                                for c in factory.call_args_list))

    def test_calendar_uses_ordinary_read_timeout_including_explicit_override(self):
        timeouts = []
        def exchange(req):
            timeouts.append(req.read_timeout)
            return response()
        for settings in (Timeouts(), Timeouts(read=10, config=25, add=360)):
            Session(exchange, timeouts=settings).read_public("jxrl", {"kcrwdm": "M002"})
        self.assertEqual(timeouts, [60, 10])

    def test_limited_get_backoff(self):
        exchange = Mock(side_effect=[TimeoutError(), response(503), response()])
        sleep = Mock()
        self.assertEqual(Session(exchange, sleep).get(ENTRY).status, 200)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], list(BACKOFF))
        self.assertEqual(exchange.call_count, 3)
        exchange = Mock(side_effect=ConnectionResetError())
        with self.assertRaisesRegex(ClientError, "重试上限"):
            Session(exchange, sleep).get(ENTRY)
        self.assertEqual(exchange.call_count, 3)

    def test_no_retry_on_post(self):
        for event in (TimeoutError(), ConnectionResetError(), response(503)):
            exchange = Mock(side_effect=[event])
            sleep = Mock()
            try:
                result = Session(exchange, sleep).post_login(*(secrets.token_hex(8) for _ in range(3)))
            except ClientError:
                self.assertIsInstance(event, Exception)
            else:
                self.assertEqual(result.status, 503)
            self.assertEqual(exchange.call_count, 1)
            self.assertFalse(sleep.called)

    def test_stop_on_rate_limit_retry_after_and_tls_error(self):
        busy = response(503)
        busy.headers["Retry-After"] = "60"
        for event in (busy, response(429), ssl.SSLCertVerificationError()):
            exchange = Mock(side_effect=[event])
            sleep = Mock()
            with self.assertRaises(ClientError):
                Session(exchange, sleep).get(ENTRY)
            self.assertEqual(exchange.call_count, 1)
            self.assertFalse(sleep.called)

    def test_full_cookie_header_preserves_values_and_never_leaves_host(self):
        first, second = secrets.token_urlsafe(15), secrets.token_hex(12) + "=="
        raw = f"JSESSIONID={first}; probe={second}"
        def exchange(req):
            self.assertTrue(req.full_url == ORIGIN + CARDS)
            self.assertTrue(req.get_header("Cookie") == raw)
            return response()

        session = Session(exchange)
        session.import_cookie("Cookie: " + raw)
        session.get(CARDS)
        session.clear()
        self.assertFalse(session.contains_cookie_value(raw))

    def test_bare_session_and_full_cookie_send_the_same_single_header(self):
        sid = secrets.token_hex(16).upper()
        header = "JSESSIONID=" + sid
        for raw in (header, "Cookie: " + header, " " + sid + " "):
            with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
                connection = factory.return_value
                reply = connection.getresponse.return_value.__enter__.return_value
                reply.status, reply.length = 200, 0
                reply.headers, reply.read.return_value = response().headers, b""
                session = Session(https_exchange)
                session.import_cookie(raw)
                session.get(CARDS)
                sent = connection.request.call_args
                self.assertEqual(sent.args, ("GET", CARDS))
                self.assertTrue(sent.kwargs["headers"].get("Cookie") == header)
                session.clear()
                self.assertFalse(session.contains_cookie_value(sid))

    def test_invalid_bare_session_or_empty_session_among_other_cookies(self):
        sid = secrets.token_hex(16)
        for raw in (sid[:-1], sid + "0", sid[:-1] + "G", sid + "\n",
                    "JSESSIONID=; probe=" + sid):
            session = Session(self.fail)
            with self.assertRaises(ClientError) as caught:
                session.import_cookie(raw)
            self.assertFalse(sid in str(caught.exception))
            self.assertFalse(session.contains_cookie_value(sid))

    def test_bad_cookie_is_not_sent_or_echoed(self):
        value = secrets.token_urlsafe(8)
        for raw in ("", value, "n=" + value + "\r\nX: a", "n=" + value + "; Path=/",
                    "n=" + value + "; n=" + value):
            exchange = Mock()
            session = Session(exchange)
            with self.assertRaises(ClientError) as caught:
                session.import_cookie(raw)
            self.assertFalse(value in str(caught.exception))
            self.assertFalse(exchange.called)

    def test_cookie_rotation_with_specific_path_does_not_send_two_sessions(self):
        old, new, extra = (secrets.token_hex(16) for _ in range(3))
        first = response()
        first.headers["Set-Cookie"] = f"JSESSIONID={new}; Path=/new; HttpOnly; Secure"
        calls = []
        def exchange(req):
            calls.append(req.get_header("Cookie", ""))
            return first if len(calls) == 1 else response()
        session = Session(exchange)
        session.import_cookie(f"JSESSIONID={old}; probe={extra}")
        session.read_public("config", {})
        session.get(CARDS)
        session.read_public("jxrl", {"kcrwdm": "M002"})
        session.read_public("yxkc", {})
        self.assertTrue(old in calls[0])
        for raw in calls[1:]:
            self.assertEqual(raw.count("JSESSIONID="), 1)
            self.assertTrue(new in raw and old not in raw and extra in raw)
        self.assertTrue(session.contains_cookie_value(old))
        self.assertTrue(session.contains_cookie_value(new))
        session.clear()
        self.assertFalse(session.contains_cookie_value(old))
        self.assertFalse(session.contains_cookie_value(new))

    def test_course_requests_use_course_context_instead_of_homepage(self):
        calls = []
        def exchange(req):
            calls.append(req)
            return response()
        session = Session(exchange)
        session.get(CARDS)
        session.read_public("config", {})
        session.read_public("kxkc", {"page": 1, "rows": 50})
        session.read_public("yxkc", {"sort": "kcrwdm", "order": "asc"})
        session.read_public("jxrl", {"kcrwdm": "M002"})
        with self.assertRaises(ClientError):
            session.read_public("kcjj", {})
        self.assertEqual(len(calls), 5)
        session._add_once("M002", "大学艺术欣赏", "-1")
        self.assertEqual(calls[0].get_header("Referer"), ORIGIN + "/new/welcome.page")
        self.assertFalse(calls[0].has_header("X-requested-with"))
        for req in calls[1:]:
            self.assertEqual(req.get_header("Referer"), ORIGIN + "/xsxk.html?xklxdm=01")
            self.assertTrue(req.get_header("User-agent", "").startswith("HTU-Course-CLI/"))
            self.assertEqual(req.get_header("X-requested-with"), "XMLHttpRequest")
            if req.get_method() == "POST":
                self.assertEqual(req.get_header("Origin"), ORIGIN)
                self.assertIn("application/json", req.get_header("Accept", ""))
            else:
                self.assertFalse(req.has_header("Origin"))
                self.assertFalse(req.has_header("Content-type"))
                self.assertEqual(req.get_header("Accept"), "text/html, */*; q=0.01")
        self.assertEqual(calls[1].data, b"")
        self.assertEqual(calls[2].get_header("Content-type"),
                         "application/x-www-form-urlencoded; charset=UTF-8")

    def test_report_redirect_stage_and_duration_without_disclosing_request_or_destination(self):
        sid, query = secrets.token_hex(16), secrets.token_hex(12)
        for name, location, kind in (
            ("jxrl", ORIGIN + "/", "首页"),
            ("jxrl", "../../../", "首页"),
            ("jxrl", "../../../xsxk.html?xklxdm=01", "公共任选页"),
            ("jxrl", "../../welcome.page?ticket=" + query, "教务桌面"),
            ("yxkc", "//invalid.example/new/welcome.page?" + query, "未确认"),
            ("kxkc", "https://[malformed", "未确认"),
            ("jxrl", "/new/", "教务入口"),
            ("config", ORIGIN + "/new/welcome.page", "教务桌面"),
            ("yxkc", "https://invalid.example/?" + query, "未确认"),
            ("kxkc", None, "未确认"),
        ):
            exchange = Mock(return_value=response(302, location=location))
            session = Session(exchange, monotonic=Mock(side_effect=[0.0, 1.25]))
            session.import_cookie(sid)
            with self.assertRaises(ClientError) as err:
                session.read_public(name, {"_": query})
            text = str(err.exception)
            for value in ("HTTP 302", name, "1.25 秒", kind, "未跟随", "已携带"):
                self.assertIn(value, text)
            self.assertFalse(any(key in text for key in (sid, query, "invalid.example")))
            self.assertTrue(session.halted)
            with self.assertRaises(ClientError):
                session.get(CARDS)
            self.assertEqual(exchange.call_count, 1)

    def test_redirect_on_write_is_unknown_and_not_replayed(self):
        exchange = Mock(return_value=response(302, location="/"))
        session = Session(exchange)
        with self.assertRaisesRegex(UncertainWrite, "add.*HTTP 302.*首页"):
            session._add_once("M002", "大学艺术欣赏", "-1")
        self.assertTrue(session.add_attempted)
        self.assertTrue(session.halted)
        self.assertEqual(exchange.call_count, 1)

    def test_no_unconfirmed_get_path(self):
        exchange = Mock()
        for path in ("/xsxk.html?xklxdm=01", "/new/login", "/yzm", "//invalid.example/",
                     "/yzm?d=1&extra=1", ORIGIN + ENTRY, "/new/welcome.page?extra=1"):
            with self.assertRaises(ClientError):
                Session(exchange).get(path)
        self.assertFalse(exchange.called)

    def test_unparsed_writes_only_block_their_own_tasks_and_share_write_timeout(self):
        self.assertEqual(DROP, "/new/student/xsxk/xklx/01/cancel")
        result = response(body=b'{"code":0,"data":0}', kind="application/json")
        exchange = Mock(return_value=result)
        session = Session(exchange, timeouts=Timeouts(read=19, config=91, add=415))
        self.assertFalse(session.drop_attempted)
        self.assertIs(session._add_once("M001", "《大学》精读", "-1"), result)
        self.assertEqual(session.write_state("M001"), "unknown")
        with self.assertRaisesRegex(ClientError, "禁止重发"):
            session._add_once("M001", "《大学》精读", "-1")
        with self.assertRaisesRegex(ClientError, "禁止重发"):
            session._drop_once("B001", "M001", "《大学》精读")
        self.assertFalse(session.drop_attempted)
        self.assertIs(session._drop_once("B002", "M002", "大学艺术欣赏"), result)
        self.assertTrue(session.drop_attempted and session.add_attempted)
        with self.assertRaisesRegex(ClientError, "禁止重发"):
            session._drop_once("B002", "M002", "大学艺术欣赏")
        with self.assertRaisesRegex(ClientError, "禁止重发"):
            session._add_once("M002", "大学艺术欣赏", "-1")
        with self.assertRaises(ClientError):
            session.read_public("cancel", {})
        self.assertEqual((session.add_count, session.drop_count), (1, 1))
        self.assertEqual(session.write_state("M002"), "unknown")
        session.clear()
        self.assertEqual(session.write_state("M001"), "")
        self.assertEqual(session.write_state("M002"), "")
        add, drop = [c.args[0] for c in exchange.call_args_list]
        self.assertEqual((add.selector, drop.selector), (ADD, DROP))
        self.assertEqual(parse_qsl(drop.data.decode("ascii"), keep_blank_values=True), [
            ("jxbdm", "B002"), ("kcrwdm", "M002"), ("kcmc", "大学艺术欣赏"),
        ])
        for req in (add, drop):
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(req.read_timeout, 415)
            self.assertEqual(req.get_header("Content-type"),
                             "application/x-www-form-urlencoded; charset=UTF-8")
            self.assertEqual(req.get_header("Referer"), ORIGIN + "/xsxk.html?xklxdm=01")
            self.assertEqual(req.get_header("Origin"), ORIGIN)
            self.assertEqual(req.get_header("Accept"), "application/json, text/javascript, */*; q=0.01")
            self.assertEqual(req.get_header("X-requested-with"), "XMLHttpRequest")

    def test_cancel_connection_loss_only_allows_readback(self):
        for event in (TimeoutError(), ConnectionResetError(), http.client.IncompleteRead(b""),
                      ssl.SSLEOFError(), ssl.SSLZeroReturnError()):
            exchange = Mock(side_effect=[event, response()])
            session = Session(exchange, sleep=self.fail)
            with self.assertRaisesRegex(UncertainWrite, "退选.*未知"):
                session._drop_once("B002", "M002", "大学艺术欣赏")
            self.assertTrue(session.drop_attempted)
            self.assertFalse(session.add_attempted)
            with self.assertRaisesRegex(ClientError, "禁止重发"):
                session._drop_once("B002", "M002", "大学艺术欣赏")
            self.assertEqual(exchange.call_count, 1)
            self.assertEqual(session.read_public("yxkc", {}).status, 200)
            self.assertEqual(exchange.call_count, 2)

    def test_cancel_redirect_or_authentication_challenge_is_unknown_and_halts(self):
        for rep in (response(302, location="/"), response(401), response(403),
                    response(body=b"<input name=account><input name=pwd><input name=verifycode>")):
            exchange = Mock(return_value=rep)
            session = Session(exchange, sleep=self.fail)
            with self.assertRaisesRegex(UncertainWrite, "cancel"):
                session._drop_once("B002", "M002", "大学艺术欣赏")
            self.assertTrue(session.halted and session.drop_attempted)
            with self.assertRaises(ClientError):
                session.read_public("yxkc", {})
            self.assertEqual(exchange.call_count, 1)
