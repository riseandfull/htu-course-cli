"""可分享网络诊断的发送顺序、关联与隐私边界，使用合成内存传输。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

from htu_cli.course_demo import _calendar, _json
from htu_cli.demo import response
from htu_cli.network_trace import NetworkTrace
from htu_cli.transport import ADD, ENTRY, HOME, PUBLIC, DetailRequest, Session, UncertainWrite
from tests import OfflineCase


class NetworkEventTests(OfflineCase):
    def traced(self, exchange):
        self.events = []
        session = Session(exchange, sleep=lambda _: None)
        session.network = NetworkTrace(lambda event, fields: self.events.append((event, fields)))
        self.addCleanup(session.clear)
        return session

    def test_outbound_event_precedes_transport_and_omits_identifying_fields(self):
        marker = secrets.token_hex(7)
        sid, fresh = secrets.token_hex(16), secrets.token_hex(16)
        payload = dict(code=0, total="117", message=marker, rows=[
            dict(kcmc="测试课名", teaxm="测试老师", jxbdm="B-093", kcrwdm="T-549")])
        reply = response(body=json.dumps(payload).encode(), cookie=fresh, kind="application/json")
        reply.headers["X-Extra"] = marker

        def exchange(_):
            self.assertEqual([e for e, _ in self.events], ["request"])
            return reply

        session = self.traced(exchange)
        session.import_cookie("JSESSIONID=" + sid)
        with session.network.action("a9"):
            session.read_public("kxkc", dict(page=1, rows=150, sort="kcrwdm", order="asc",
                                             searchKey="kcmc", searchValue=marker, token=marker))
        self.assertEqual([e for e, _ in self.events], ["request", "response"])
        request, result = [item for _, item in self.events]
        self.assertEqual(request["params"], dict(page="1", rows="150", order="asc",
                                                 sort="kcrwdm", searchKey="kcmc"))
        self.assertIn("searchValue", request["formKeys"])
        self.assertEqual(request["path"], PUBLIC + "kxkc")
        self.assertEqual((result["status"], result["code"], result["rowCount"], result["total"]),
                         (200, 0, 1, 117))
        self.assertEqual(result["bodyKind"], "json")
        self.assertEqual(result["action"], "a9")
        self.assertEqual(result["requestId"], request["requestId"])
        encoded = json.dumps(self.events, ensure_ascii=False)
        for value in (marker, sid, fresh, "测试课名", "测试老师", "B-093", "T-549", "token",
                      "X-Extra", "preview", "message", "requestHeaders", "responseHeaders"):
            self.assertNotIn(value, encoded)
        self.assertIn("测试课名", session.network.read({"id": 1})["preview"])

    def test_form_and_redirect_do_not_leak_secrets(self):
        marker = secrets.token_hex(6)
        exchange = Mock(side_effect=[response(302, location="/?ticket=" + marker),
                                     response(body=marker.encode(), kind="image/png"),
                                     _json(dict(code=0, data=marker)),
                                     _json(dict(rows=[], total=marker, message=marker)),
                                     _json(dict(code=-412, message=marker, data=marker))])
        session = self.traced(exchange)
        with session.network.action(marker):
            session.get(ENTRY)
            session.get("/yzm?d=1743210987401")
            session.post_login(marker, marker, marker)
            session.read_public("kxkc", dict(page="123456789", rows=marker, sort=marker, order=marker,
                                             searchKey=marker, searchValue=marker))
        with session.network.action("a3"), session.network.target(marker):
            session._add_once(marker, marker, marker)
        self.assertEqual(self.events[1][1]["bodyKind"], "redirect")
        self.assertEqual(self.events[4][1]["formKeys"], [])
        self.assertEqual(self.events[6][1]["params"], {})
        entry = self.events[-1][1]
        self.assertEqual(entry["path"], ADD)
        self.assertEqual((entry["action"], entry["receipt"], entry["code"]), ("a3", "a3r1", -412))
        for value in (marker, "1743210987401", "123456789"):
            self.assertNotIn(value, json.dumps(self.events))

    def test_transport_failure_and_retry_metadata(self):
        marker = secrets.token_hex(8)
        exchange = Mock(side_effect=[TimeoutError(marker), response(503), response(200),
                                     ConnectionResetError(marker)])
        session = self.traced(exchange)
        session.get(HOME)
        with self.assertRaises(UncertainWrite):
            session._add_once("T-557", "模拟课", "-1")
        self.assertEqual([e for e, _ in self.events],
                         ["request", "error", "request", "response", "request", "response", "request", "error"])
        self.assertEqual([r["requestId"] for _, r in self.events], [1, 1, 2, 2, 3, 3, 4, 4])
        self.assertEqual(self.events[1][1]["error"], "请求超时")
        self.assertEqual(self.events[3][1]["status"], 503)
        self.assertEqual(self.events[-1][1]["error"], "连接中断")
        self.assertNotIn(marker, json.dumps(self.events))
        self.assertEqual(exchange.call_count, 4)

    def test_connection_timing_in_detail_and_sanitized_end_event(self):
        def exchange(req):
            req.https_reused = bool(req.data)
            req.connect_ms = 0 if req.https_reused else 18.25
            if req.https_reused:
                raise ConnectionResetError
            return _json({"code": 0})

        session = self.traced(exchange)
        session.read_public("config", {})
        with self.assertRaises(UncertainWrite):
            session._add_once("M001", "示例", "-1")
        for key, event, reused, ms in ((1, "response", False, 18.25), (2, "error", True, 0)):
            start, end = self.events[2 * key - 2:2 * key]
            self.assertNotIn("httpsReused", start[1])
            self.assertNotIn("connectMs", start[1])
            self.assertEqual(end[0], event)
            for record in (session.network.read({"id": key}), end[1]):
                self.assertIs(record["httpsReused"], reused)
                self.assertEqual(record["connectMs"], ms)

    def test_unmeasured_or_invalid_connection_metadata_is_unknown(self):
        marker = secrets.token_hex(12)
        pairs = iter([None, (marker, marker), (1, False), (0, -1), ({}, float("nan")), ([], float("inf"))])

        def exchange(req):
            fields = next(pairs)
            if fields is not None:
                req.https_reused, req.connect_ms = fields
            return _json({"code": 0})

        session = self.traced(exchange)
        for key in range(1, 7):
            session.read_public("config", {})
            for record in (session.network.read({"id": key}), self.events[-1][1]):
                self.assertIsNone(record["httpsReused"])
                self.assertIsNone(record["connectMs"])
                self.assertNotIn(marker, json.dumps(record, allow_nan=False))

    def test_calendar_handover_and_concurrent_activity(self):
        started, release = Event(), Event()
        background = DetailRequest()

        def exchange(req):
            if req.detail is background:
                started.set()
                release.wait(3)
            return _calendar("M001")

        session = self.traced(exchange)
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(session.read_public, "jxrl", {"kcrwdm": "M001"}, detail=background)
            try:
                self.assertTrue(started.wait(2))
                with session.network.action("a1"):
                    session.network.attach_calendar(background)
                with session.network.action("a2"):
                    session.read_public("jxrl", {"kcrwdm": "M002"}, detail=DetailRequest())
            finally:
                release.set()
            pending.result(3)
        self.assertEqual([(e, f["action"], f["requestId"]) for e, f in self.events],
                         [("request", "", 1), ("link", "a1", 1), ("request", "a2", 2),
                          ("response", "a2", 2), ("response", "a1", 1)])
        self.assertEqual(self.events[-1][1]["rowCount"], 1)
        self.assertEqual(self.events[-1][1]["bodyKind"], "calendar")
        self.assertNotIn("M001", json.dumps(self.events))

    def test_recording_failure_cannot_change_transport_outcome(self):
        exchange = Mock(side_effect=[_json(dict(code=0)), TimeoutError()])
        session = self.traced(exchange)
        session.network.on_event = Mock(side_effect=OSError())
        result = session._add_once("M001", "示例", "-1")
        self.assertEqual(result.status, 200)
        with self.assertRaises(UncertainWrite):
            session._add_once("M002", "示例", "-1")
        self.assertEqual(exchange.call_count, 2)
        self.assertEqual(session.network.on_event.call_count, 4)
        self.assertEqual(session.network.read({"id": 1})["code"], 0)
