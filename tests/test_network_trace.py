"""网络面板的测试全部使用临时目录、合成凭据和内存传输。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

from htu_cli.course_demo import _calendar, _json
from htu_cli.demo import response
from htu_cli.network_trace import NetworkTrace
from htu_cli.transport import (
    ADD, ENTRY, HOME, ClientError, DetailCancelled, DetailRequest, Session, UncertainWrite,
    https_exchange,
)
from htu_cli.web_runtime import Runtime
from tests import OfflineCase


class NetworkTraceTests(OfflineCase):
    def traced(self, exchange):
        s = Session(exchange, sleep=lambda _: None)
        s.network = NetworkTrace()
        self.addCleanup(s.clear)
        return s

    def test_runtime_returns_only_counts_until_requested_and_clears_with_epoch(self):
        rt = Runtime()
        self.addCleanup(rt.close)
        rt.dispatch(dict(op="login", mode="demo", epoch=rt.epoch, seq=rt.serial_number))
        epoch = rt.epoch
        state = rt.state()
        self.assertEqual(set(state["net"]), {"version", "count", "total"})
        self.assertNotIn("history", state)
        self.assertGreater(state["net"]["count"], 0)
        trace = rt.desk.session.network
        seq = rt.serial_number
        listing = rt.dispatch(dict(op="network", epoch=epoch, q="kxkc", method="POST"))
        self.assertEqual(listing["matched"], 1)
        item = listing["items"][0]
        self.assertEqual(item["name"], "kxkc")
        self.assertNotIn("preview", item)
        detail = rt.dispatch(dict(op="network", epoch=epoch, id=item["id"]))
        self.assertEqual(detail["form"]["rows"], "150")
        self.assertIn("kcmc", detail["preview"])
        self.assertNotIn(rt.desk.school.sid, json.dumps(detail))
        self.assertEqual(seq, rt.serial_number)
        rt.dispatch(dict(op="logout", epoch=epoch, seq=seq))
        self.assertEqual(trace.stats()["count"], 0)
        with self.assertRaises(ClientError):
            rt.dispatch(dict(op="network", epoch=epoch, id=item["id"]))

    def test_password_and_captcha_payload_never_saved_or_repeated(self):
        account, pwd, captcha = [secrets.token_hex(8) for _ in range(3)]
        sid, extra = secrets.token_hex(16), secrets.token_hex(10)
        redirect = response(302, location="/?ticket=" + extra, cookie=sid)
        payload = _json({"code": 0, "message": pwd, "data": {"url": "https://invalid/" + extra}})
        images = response(body=captcha.encode(), kind="image/png")
        exchange = Mock(side_effect=[redirect, images, payload])
        session = self.traced(exchange)
        session.get(ENTRY)
        session.get("/yzm?d=10021")
        session.post_login(account, pwd, captcha)
        result = [session.network.read({"id": k}) for k in (1, 2, 3)]
        self.assertEqual(exchange.call_count, 3)
        self.assertEqual(result[0]["status"], 302)
        self.assertEqual(result[1]["type"], "image/png")
        self.assertEqual(result[2]["form"], {})
        self.assertTrue(all(not r["preview"] for r in result))
        self.assertFalse(any(x in json.dumps(result) for x in (
            account, pwd, captcha, sid, extra, "Cookie", "Authorization", "Location")))

    def test_request_response_headers_params_and_details_are_whitelisted(self):
        old, fresh, token = secrets.token_hex(8), secrets.token_hex(8), secrets.token_hex(8)
        payload = dict(rows=[dict(kcmc="示例课程", kcrwdm="T-001", jxbmc=old, teaxm=fresh, token=token)],
                       total=1, message="token=" + token, secret=token)
        result = response(body=json.dumps(payload).encode(), cookie=fresh, kind="application/json;charset=UTF-8")
        result.headers["Date"] = "Sun, 12 Apr 2026 08:12:03 GMT"
        result.headers["X-Private"] = token
        result.headers["Cache-Control"] = "no-store, max-age=0"
        session = self.traced(lambda request: result)
        session.import_cookie("JSESSIONID=" + old)
        session.read_public("kxkc", {"rows": 50, "searchKey": "kcmc", "searchValue": "示例", "token": token})
        detail = session.network.read({"id": 1})
        self.assertEqual(detail["type"], "application/json")
        self.assertEqual(detail["responseHeaders"]["Date"], result.headers["Date"])
        self.assertIn("Cache-Control", detail["responseHeaders"])
        self.assertEqual(detail["requestHeaders"]["X-Requested-With"], "XMLHttpRequest")
        self.assertEqual(detail["bytes"], len(result.body))
        self.assertEqual(detail["form"]["searchValue"], "示例")
        self.assertEqual(json.loads(detail["preview"])["rows"][0]["kcmc"], "示例课程")
        self.assertFalse(any(x in json.dumps(detail) for x in (old, fresh, token)))
        self.assertEqual(session.network.read({"q": "示例"})["matched"], 1)

    def test_static_calendar_only_and_malformed_body_is_not_echoed(self):
        marker = secrets.token_hex(8)
        invalid_html = ("<script>alert('" + marker + "')</script>").encode()
        exchange = Mock(side_effect=[_calendar("M001"), response(body=invalid_html), response(body=marker.encode())])
        session = self.traced(exchange)
        for i in (1, 2):
            session.read_public("jxrl", {"xnxqdm": "202602", "kcrwdm": f"M00{i}", "secret": marker})
        session.read_public("yxkc", {})
        detail = session.network.read({"id": 1})
        self.assertNotIn(marker, json.dumps(detail))
        self.assertEqual(detail["query"]["kcrwdm"], "M001")
        self.assertEqual(json.loads(detail["preview"])["data"][0]["jcdm2"], "09,10")
        for i in (2, 3):
            unknown = session.network.read({"id": i})
            self.assertFalse(unknown["preview"])
            self.assertNotIn(marker, json.dumps(unknown))

    def test_each_attempt_is_recorded_and_unknown_write_remains_single(self):
        marker = secrets.token_hex(8)
        exchange = Mock(side_effect=[TimeoutError(marker), response(503), response(200),
                                     _json({"code": -412, "message": "请本人处理", "data": marker}),
                                     ConnectionResetError(marker)])
        session = self.traced(exchange)
        session.get(HOME)
        session._add_once("M101", "模拟一", "-1")
        with self.assertRaises(UncertainWrite):
            session._add_once("M102", "模拟二", "-1")
        self.assertEqual(exchange.call_count, 5)
        self.assertEqual(session.network.stats()["total"], 5)
        failed = session.network.read({"status": "failed"})
        self.assertEqual([r["id"] for r in failed["items"]], [5, 4, 2, 1])
        self.assertEqual(session.network.read({"status": "5xx"})["matched"], 1)
        self.assertEqual(session.network.read({"method": "GET"})["matched"], 3)
        self.assertEqual(session.network.read({"q": "-412"})["matched"], 1)
        self.assertNotIn(marker, json.dumps([session.network.read({"id": k}) for k in range(1, 6)]))
        detail = session.network.read({"id": 5})
        self.assertEqual(detail["path"], ADD)
        self.assertEqual(detail["form"]["hlct"], "0")
        self.assertEqual(detail["readTimeout"], 300)
        self.assertTrue(detail["error"])

    def test_pending_visible_and_cancellation_or_logout_cannot_repopulate(self):
        started, release = Event(), Event()

        def delayed(_):
            started.set()
            release.wait(3)
            return _calendar("M001")

        session = self.traced(delayed)
        with ThreadPoolExecutor(max_workers=1) as worker:
            for clear in (False, True):
                started.clear()
                release.clear()
                stop = DetailRequest()
                future = worker.submit(session.read_public, "jxrl", {"kcrwdm": "M001"}, detail=stop)
                try:
                    self.assertTrue(started.wait(2))
                    pending = session.network.read({"status": "pending"})
                    self.assertEqual(pending["matched"], 1)
                    self.assertIsNone(pending["items"][0]["ms"])
                    if clear:
                        session.clear()
                    stop.cancel()
                finally:
                    release.set()
                with self.assertRaises(DetailCancelled):
                    future.result(3)
                self.assertEqual(session.network.stats()["count"], 0 if clear else 1)
                self.assertEqual(session.network.read({"status": "pending"})["matched"], 0)
                if not clear:
                    self.assertEqual(session.network.read({"id": 1})["error"], "请求已取消")

    def test_timing_and_sizes_from_mock_https(self):
        with patch("htu_cli.transport.http.client.HTTPSConnection") as factory:
            reply = factory.return_value.getresponse.return_value.__enter__.return_value
            reply.status, reply.length, reply.will_close = 200, 0, False
            reply.headers = response(kind="application/json").headers
            reply.read.return_value = b'{"code":0,"data":{}}'
            session = self.traced(https_exchange)
            session.read_public("config", {})
            record = session.network.read({"id": 1})
            self.assertIs(record["httpsReused"], False)
            for field in ("ms", "connectMs", "waitMs", "downloadMs"):
                self.assertGreaterEqual(record[field], 0)
            self.assertEqual(record["requestBytes"], 0)
            self.assertEqual(record["code"], 0)
            self.assertEqual(record["bytes"], len(reply.read.return_value))
            with patch("htu_cli.transport.select.select", return_value=([], [], [])):
                session.read_public("config", {})
            reused = session.network.read({"id": 2})
            self.assertIs(reused["httpsReused"], True)
            self.assertEqual(reused["connectMs"], 0)
            factory.return_value.connect.assert_called_once()

    def test_pagination_and_preview_limits(self):
        result = _json({"total": 150, "rows": [{"kcmc": "甲" * 500} for _ in range(150)]})
        session = self.traced(lambda request: result)
        for _ in range(5):
            session.read_public("kxkc", {"rows": 150})
        self.assertEqual(session.network.stats()["total"], 5)
        self.assertEqual(session.network.stats()["count"], 5)
        self.assertEqual([r["id"] for r in session.network.read({"size": 2})["items"]], [5, 4])
        self.assertEqual(session.network.read({"size": 2, "page": 2})["items"][0]["id"], 3)
        detail = session.network.read({"id": 5})
        self.assertLessEqual(len(detail["preview"]), 16384)
        self.assertIn("50 行", detail["note"])
        for invalid in (dict(id=0), dict(id=True), dict(size=101), dict(page=False), dict(link="a3r"),
                        dict(q=[]), dict(method="TRACE"), dict(status="all"), dict(link=[])):
            with self.assertRaises(ClientError):
                session.network.read(invalid)

    def test_entire_session_survives_past_old_log_limits(self):
        session = self.traced(lambda req: response())
        for _ in range(1010):
            session.get(HOME)
        trace = session.network
        self.assertEqual(trace.stats()["count"], 1010)
        self.assertEqual(trace.read({"id": 1})["status"], 200)
        self.assertEqual(trace.read({"page": 21})["items"][-1]["id"], 1)


class OperationLinkTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.rt = Runtime()
        self.addCleanup(self.rt.close)
        # 仅在专门测试中手动推进后台任务，使前台缓存和共享下载场景确定。
        with patch("htu_cli.details.Details.start"):
            self.run_op("login", mode="demo")

    def run_op(self, op, **params):
        return self.rt.dispatch(dict(op=op, epoch=self.rt.epoch, seq=self.rt.serial_number, **params))

    def targets(self, *keys):
        rows = {r["id"]: r for r in self.rt.state()["view"]["courses"]}
        return dict(ids=list(keys), confirm=[[k, rows[k]["title"], rows[k]["sid"], rows[k]["sec"]]
                                             for k in keys])

    def requests(self, row):
        return list(reversed(self.run_op("network", link=row["key"])["items"]))

    def test_login_and_cached_read_have_independent_operation_ids(self):
        login = self.rt.state()["acts"][0]
        names = [x["name"] for x in self.requests(login)]
        self.assertIn("config", names)
        self.assertIn("kxkc", names)
        self.run_op("query")
        cached = self.rt.state()["acts"][0]
        self.assertNotEqual(login["key"], cached["key"])
        self.assertEqual(self.requests(cached), [])
        self.run_op("query", refresh=True)
        self.assertEqual([x["name"] for x in self.requests(self.rt.state()["acts"][0])], ["kxkc"])

    def test_same_course_add_and_cancel_never_share_requests(self):
        target = self.targets("T-301")
        self.run_op("add", weighted=False, **target)
        self.run_op("mine")
        self.run_op("drop", **target)
        state = self.rt.state()
        drop, add = state["view"]["receipts"]
        self.assertEqual(drop["id"], add["id"])
        self.assertNotEqual(drop["key"], add["key"])
        for row, act, expected in (
            (add, state["acts"][2], ["yxkc", "add"]),
            (drop, state["acts"][0], ["config", "yxkc", "cancel", "yxkc"]),
        ):
            requests = self.requests(row)
            self.assertEqual(requests, self.requests(act))
            self.assertEqual([r["name"] for r in requests], expected)
            for item in requests:
                self.assertEqual(item["receipt"], row["key"])
                self.assertEqual(item["action"], act["key"])
                self.assertEqual(self.run_op("network", id=item["id"])["receipt"], row["key"])

    def test_batch_only_shares_initial_check_and_preserves_unknown_reconciliation(self):
        self.run_op("demo", case="unknown")
        self.run_op("batch", **self.targets(*self.rt.state()["view"]["cand"]))
        state = self.rt.state()
        batch = self.requests(state["acts"][0])
        receipts = state["view"]["receipts"]
        self.assertEqual(len(receipts), 5)
        self.assertEqual(len({r["key"] for r in receipts}), 5)
        self.assertEqual(len(batch), 7)
        self.assertEqual(batch[0]["receipt"], "")
        for row in receipts:
            requests = self.requests(row)
            self.assertEqual(requests[0], batch[0])
            expected = ["yxkc", "add"] + (["yxkc"] if row["o"] == "uncertain" else [])
            self.assertEqual([item["name"] for item in requests], expected)
            self.assertTrue(all(q["receipt"] == row["key"] for q in requests[1:]))
            detail = self.run_op("network", id=requests[1]["id"])
            self.assertEqual(detail["form"]["kcrwdm"], row["id"])

    def test_monitor_round_has_only_each_courses_own_submission(self):
        finished = Event()
        monitor = self.rt.monitor
        tick = monitor.tick

        def signal():
            tick()
            finished.set()

        self.rt.desk.school.rows[1]["jxbrs"] = 0
        with patch.object(monitor, "tick", side_effect=signal):
            self.run_op("start", mode="auto", interval=5, **self.targets("T-301", "T-302"))
            self.assertTrue(finished.wait(3))
            with self.rt.serial:
                state = self.rt.state()
        action = state["acts"][0]
        self.assertEqual(action["kind"], "write")
        self.assertEqual([r["name"] for r in self.requests(action)], ["add", "add"])
        self.assertEqual(len(state["view"]["receipts"]), 2)
        for row in state["view"]["receipts"]:
            linked = self.requests(row)
            self.assertEqual([x["name"] for x in linked], ["add"])
            self.assertEqual(linked[-1]["receipt"], row["key"])
            self.assertEqual(self.run_op("network", id=linked[-1]["id"])["form"]["kcrwdm"], row["id"])

    def test_concurrent_manual_calendars_and_later_disk_hit(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(self.run_op, "doc", kind="cal", id=k) for k in ("T-301", "T-302")]
            for fut in pending:
                fut.result(3)
        for action in self.rt.state()["acts"][:2]:
            requests = self.requests(action)
            self.assertEqual([r["name"] for r in requests], ["jxrl"])
            self.assertIn(self.run_op("network", id=requests[0]["id"])["query"]["kcrwdm"], action["text"])
        self.run_op("doc", kind="cal", id="T-301")
        self.assertEqual(self.requests(self.rt.state()["acts"][0]), [])

    def test_manual_calendar_sharing_a_pending_background_transfer(self):
        session = self.rt.desk.session
        entered, release, attached = Event(), Event(), Event()
        send, attach = session._exchange, session.network.attach_calendar

        def block(req):
            entered.set()
            release.wait(3)
            return send(req)

        def bind(req):
            attach(req)
            attached.set()

        with (patch.object(session, "_exchange", side_effect=block),
              patch.object(session.network, "attach_calendar", side_effect=bind),
              ThreadPoolExecutor(max_workers=2) as io):
            background = io.submit(self.rt.desk.catalog.details.read, "jxrl", "T-301", background=True)
            try:
                self.assertTrue(entered.wait(2))
                manual = io.submit(self.run_op, "doc", kind="cal", id="T-301")
                self.assertTrue(attached.wait(2))
                action = self.rt.state()["acts"][0]
                self.assertTrue(self.requests(action)[0]["pending"])
            finally:
                release.set()
            background.result(3)
            manual.result(3)
        linked = self.requests(action)
        self.assertEqual([item["name"] for item in linked], ["jxrl"])
        self.assertFalse(linked[0]["pending"])
