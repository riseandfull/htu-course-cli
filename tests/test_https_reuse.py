"""用模拟 HTTPS 连接检查会话复用、回收与写入异常，不访问外网。"""

from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
from threading import Event
from unittest.mock import MagicMock, patch

from htu_cli.demo import response
from htu_cli.transport import (
    ADD, DROP, HTTPS_IDLE_SECONDS, PUBLIC, ClientError, DetailCancelled, DetailRequest,
    Session, Timeouts, UncertainWrite, https_exchange,
)
from tests import OfflineCase


class HTTPSReuseTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.connections = []
        self.requests = []
        self.send_limits = []
        self.read_limits = []
        self.probe = self.enterContext(patch("select.select", return_value=([], [], [])))
        self.enterContext(patch("htu_cli.transport.ssl.SSLContext"))
        self.enterContext(patch("htu_cli.transport.http.client.HTTPSConnection", side_effect=self.connect))

    def connect(self, host, **options):
        conn = MagicMock()
        self.connections.append(conn)
        conn.sock.pending.return_value = 0
        conn.sock.settimeout(options["timeout"])

        def send(method, path, **kw):
            self.requests.append((method, path))
            self.send_limits.append(conn.sock.settimeout.call_args.args[0])

        conn.request.side_effect = send
        reply = MagicMock()
        reply.__enter__.return_value = reply
        reply.status, reply.length, reply.will_close = 200, 0, False
        reply.headers = response(kind="application/json").headers
        reply.read.return_value = b"{}"

        def receive():
            # 记录实际开始读取响应时的超时值，发送前可以单独设置连接超时。
            self.read_limits.append(conn.sock.settimeout.call_args.args[0])
            return reply

        conn.getresponse.side_effect = receive
        conn.getresponse.return_value = reply
        return conn

    def session(self, exchange=https_exchange, **options):
        session = Session(exchange, sleep=self.fail, **options)
        self.addCleanup(session.clear)
        return session

    def test_serial_reads_and_writes_share_connection_and_reset_read_timeout(self):
        session = self.session(timeouts=Timeouts(connect=4, config=90, read=35, add=420))
        for op in ("config", "kxkc", "yxkc"):
            session.read_public(op, {})
        session._add_once("M001", "模拟课", "-1")
        session.read_public("yxkc", {})
        self.assertEqual(len(self.connections), 1)
        self.assertEqual(self.requests, [("POST", PUBLIC + op)
                                         for op in ("config", "kxkc", "yxkc", "add", "yxkc")])
        self.assertEqual(self.send_limits, [4] * 5)
        self.assertEqual(self.read_limits, [90, 35, 35, 420, 35])
        self.connections[0].close.assert_not_called()
        session.clear()
        self.connections[0].close.assert_called_once()

    def test_wrapped_exchange_reuses_socket_and_reports_each_connection(self):
        steps = []

        def observe(request):
            result = https_exchange(request)
            steps.append((request.https_reused, request.connect_ms))
            return result

        session = self.session(observe)
        session.read_public("config", {})
        session.read_public("yxkc", {})
        self.assertEqual(len(self.connections), 1)
        self.connections[0].connect.assert_called_once()
        self.assertEqual([reused for reused, _ in steps], [False, True])
        self.assertGreaterEqual(steps[0][1], 0)
        self.assertEqual(steps[1][1], 0)

    def test_sessions_are_isolated_even_when_alternating_on_one_thread(self):
        first, second = self.session(), self.session()
        for session in (first, second, first):
            session.read_public("config", {})
        self.assertEqual(len(self.connections), 2)
        first.clear()
        self.connections[0].close.assert_called_once()
        self.connections[1].close.assert_not_called()
        second.read_public("yxkc", {})
        self.assertEqual([c.request.call_count for c in self.connections], [2, 2])

    def test_disabled_reuse_closes_each_connection_immediately(self):
        session = self.session(reuse_https=False)
        for op in ("config", "yxkc"):
            session.read_public(op, {})
        self.assertEqual(len(self.connections), 2)
        for conn in self.connections:
            conn.request.assert_called_once()
            conn.close.assert_called_once()

    def test_server_closing_connection_forces_fresh_one(self):
        session = self.session()
        session.read_public("config", {})
        first = self.connections[0]
        first.getresponse.return_value.will_close = True
        session.read_public("kxkc", {})
        first.close.assert_called_once()
        session.read_public("yxkc", {})
        self.assertEqual([c.request.call_count for c in self.connections], [2, 1])

    def test_idle_peer_disconnect_is_detected_before_sending_write(self):
        session = self.session()
        session.read_public("config", {})
        session.read_public("kxkc", {})
        first = self.connections[0]
        self.probe.return_value = ([first.sock], [], [])
        session._add_once("M001", "模拟课", "-1")
        first.close.assert_called_once()
        self.assertEqual([c.request.call_count for c in self.connections], [2, 1])
        self.assertEqual(self.requests[-1], ("POST", ADD))

    def test_idle_limit_resets_after_each_success_and_expires_at_boundary(self):
        session = self.session()
        with patch("htu_cli.transport.time.monotonic", return_value=0) as clock:
            session.read_public("config", {})
            for _ in range(2):
                clock.return_value += HTTPS_IDLE_SECONDS - 1
                session.read_public("kxkc", {})
            self.assertEqual(len(self.connections), 1)
            clock.return_value += HTTPS_IDLE_SECONDS
            session.read_public("yxkc", {})
        self.assertEqual([c.request.call_count for c in self.connections], [3, 1])
        self.connections[0].close.assert_called_once()

    def test_shorter_server_keep_alive_expires_one_second_early(self):
        session = self.session()
        with patch("htu_cli.transport.time.monotonic", return_value=0) as clock:
            session.read_public("config", {})
            first = self.connections[0]
            first.getresponse.return_value.headers["Keep-Alive"] = "max=100, timeout=5"
            session.read_public("kxkc", {})
            clock.return_value = 4
            session.read_public("yxkc", {})
        first.close.assert_called_once()
        self.assertEqual([c.request.call_count for c in self.connections], [2, 1])

    def test_cancelled_calendar_discards_connection_even_after_full_response(self):
        session = self.session()
        session.read_public("config", {})
        first = self.connections[0]
        detail = DetailRequest()

        def finish_after_cancel(size):
            detail.cancel()
            return b"<html>"

        first.getresponse.return_value.read.side_effect = finish_after_cancel
        with self.assertRaises(DetailCancelled):
            session.read_public("jxrl", {}, detail=detail)
        first.sock.shutdown.assert_called_once()
        first.close.assert_called_once()
        session.read_public("yxkc", {})
        self.assertEqual([c.request.call_count for c in self.connections], [2, 1])

    def test_parallel_calendars_never_borrow_the_same_connection(self):
        session = self.session()
        session.read_public("config", {})
        first = self.connections[0]
        entered, release = Event(), Event()

        def wait_for_other_calendar(size):
            entered.set()
            self.assertTrue(release.wait(4))
            return b"<html>"

        first.getresponse.return_value.read.side_effect = wait_for_other_calendar
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(session.read_public, "jxrl", {"kcrwdm": "M001"}, detail=DetailRequest())
            try:
                self.assertTrue(entered.wait(2))
                b = pool.submit(session.read_public, "jxrl", {"kcrwdm": "M002"}, detail=DetailRequest())
                self.assertEqual(b.result(timeout=2).status, 200)
                self.assertEqual([c.request.call_count for c in self.connections], [2, 1])
            finally:
                release.set()
            self.assertEqual(a.result(timeout=2).status, 200)
        session.clear()
        for conn in self.connections:
            conn.close.assert_called_once()

    def test_clear_during_read_does_not_return_late_connection_to_pool(self):
        session = self.session()
        session.read_public("config", {})
        first = self.connections[0]

        def read_and_logout(size):
            session.clear()
            return b"{}"

        first.getresponse.return_value.read.side_effect = read_and_logout
        with self.assertRaises(ClientError):
            session.read_public("yxkc", {})
        first.close.assert_called_once()

    def test_partial_response_is_discarded_before_next_read(self):
        session = self.session()
        session.read_public("config", {})
        first = self.connections[0]
        first.getresponse.return_value.length = 1
        with self.assertRaises(ClientError):
            session.read_public("kxkc", {})
        first.close.assert_called_once()
        session.read_public("yxkc", {})
        self.assertEqual([c.request.call_count for c in self.connections], [2, 1])

    def test_disconnect_on_reused_connection_never_replays_add_or_drop(self):
        for path in (ADD, DROP):
            with self.subTest(path=path):
                session = self.session()
                session.read_public("config", {})
                first = self.connections[-1]
                first.getresponse.side_effect = RemoteDisconnected()
                start = len(self.requests)
                with self.assertRaises(UncertainWrite):
                    if path == ADD:
                        session._add_once("M001", "模拟课", "-1")
                    else:
                        session._drop_once("B001", "M001", "模拟课")
                self.assertEqual(session.write_state("M001"), "unknown")
                first.close.assert_called_once()
                session.read_public("yxkc", {})
                self.assertIsNot(self.connections[-1], first)
                self.assertEqual(self.requests[start:], [("POST", path), ("POST", PUBLIC + "yxkc")])

    def test_session_halt_discards_the_idle_connection(self):
        session = self.session()
        session.read_public("config", {})
        conn = self.connections[0]
        conn.getresponse.return_value.status = 429
        with self.assertRaises(ClientError):
            session.read_public("kxkc", {})
        self.assertTrue(session.halted)
        conn.close.assert_called_once()
