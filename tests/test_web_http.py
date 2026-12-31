"""只向本测试新建的 127.0.0.1 监听端口发请求，网页外的连接均由 OfflineCase 阻断。"""

import json
import re
import socket
import time
from http.client import HTTPConnection
from threading import Event, Thread
from unittest.mock import patch

from htu_cli.web import LocalServer
from htu_cli.transport import CARDS, PUBLIC
from tests import OfflineCase


class LocalHTTPTests(OfflineCase):
    def setUp(self):
        # 只将原生连接方法用于下方指定端口。服务端及业务代码不能进行 DNS 或外部连接。
        self._connect = socket.socket.connect
        super().setUp()
        self.server = self.enterContext(LocalServer(0))
        self.assertEqual(self.server.server_address, ("127.0.0.1", self.server.server_port))
        worker = Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, *, headers=None, body=None, status=200):
        # 每次建立独立的浏览器连接，响应后立即关闭。
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            self._connect(client, ("127.0.0.1", self.server.server_port))
            http = HTTPConnection(*self.server.server_address)
            http.sock = client
            try:
                http.request(method, path, headers=headers or {}, body=body)
                with http.getresponse() as reply:
                    self.assertEqual(reply.status, status)
                    self.assertEqual(reply.getheader("Cache-Control"), "no-store")
                    self.assertEqual(reply.getheader("X-Content-Type-Options"), "nosniff")
                    return reply.headers.get_content_type(), reply.read()
            finally:
                http.close()

    def page(self):
        mime, html = self.request("GET", "/")
        self.assertEqual(mime, "text/html")
        found = re.search(rb'<meta name="page-key" content="([^"]+)"', html)
        self.assertIsNotNone(found)
        key = found[1].decode("ascii")
        self.assertTrue(key == self.server.nonce)
        self.headers = {"Origin": self.server.origin, "X-Page-Key": key,
                        "Content-Type": "application/json"}

    def api(self, op, **args):
        mime, raw = self.request("POST", "/api", headers=self.headers,
                                 body=json.dumps(dict(op=op, **args)).encode())
        self.assertEqual(mime, "application/json")
        self.assertFalse(self.server.nonce.encode() in raw)
        result = json.loads(raw)
        self.assertIs(result.get("ok"), True)
        return result["data"]

    def command(self, op, state, **args):
        return self.api(op, epoch=state["epoch"], seq=state["seq"], **args)

    def test_debug_on_login_page_and_first_request(self):
        self.page()
        state = self.api("state")
        self.assertFalse(state["view"])
        enabled = self.command("debug", state, enabled=True)
        self.assertTrue(enabled["enabled"])
        self.request("GET", "/" + enabled["file"], status=404)
        self.command("login", state, mode="demo")
        self.page()
        active = self.api("state")
        trace = self.command("debug", active)
        login = next(x for x in trace["items"] if x["action"] == "login" and x["kind"] == "end")
        self.assertTrue(login["link"])
        path = self.data_dir.parent / trace["file"]
        events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(x["source"] == "network" and x["mode"] == "demo"
                            and x["data"]["action"] == login["link"] for x in events))
        self.command("debug", active, enabled=False)
        self.command("logout", active)
        self.assertFalse(self.api("state")["debug"]["enabled"])

    def test_only_public_assets_served(self):
        self.page()
        for path in ("/api", "/index.html", "/cache/login-cookie.txt", "/data/preferences.json",
                     "/../htu_cli/web.py", "/ui.js?extra"):
            _, body = self.request("GET", path, status=404)
            self.assertFalse(body)
        self.request("GET", "/", status=404, headers={"Host": "invalid.local"})
        with patch("htu_cli.web.ASSETS", self.data_dir / "missing"):
            self.request("GET", "/ui.css", status=404)
        for path, mime in (("/ui.css", "text/css"), ("/ui.js", "text/javascript"),
                           ("/network.js", "text/javascript"), ("/columns.js", "text/javascript"),
                           ("/debug.js", "text/javascript"), ("/bridge.js", "text/javascript")):
            content_type, body = self.request("GET", path)
            self.assertEqual(content_type, mime)
            self.assertTrue(body)

    def test_post_requires_same_origin_key_host_and_json(self):
        self.page()
        payload = b'{"op":"state"}'
        for change in ({"Origin": ""}, {"Origin": "null"}, {"Origin": "https://example.invalid"},
                       {"Host": "invalid.local"}, {"X-Page-Key": ""}, {"X-Page-Key": "invalid"},
                       {"Content-Type": "text/plain"}):
            headers = {k: v for k, v in {**self.headers, **change}.items() if v}
            self.request("POST", "/api", headers=headers, body=payload, status=403)
        self.request("POST", "/", headers=self.headers, body=payload, status=403)
        for body in (b"{", b"[]", b'{"op":true}'):
            self.request("POST", "/api", headers=self.headers, body=body, status=400)
        self.request("POST", "/api", headers=self.headers, body=b"", status=413)
        self.assertEqual(self.api("state")["view"], {})

    def test_offline_session_outlives_browser_connections(self):
        self.page()
        initial = self.api("state")
        self.command("login", initial, mode="demo")
        self.page()
        state = self.api("state")
        self.assertNotEqual(initial["epoch"], state["epoch"])
        self.assertEqual(state["view"]["mode"], "offline")
        self.assertEqual(state["view"]["list"]["total"], 64)
        self.command("query", state, q="星港")
        self.page()
        again = self.api("state")
        self.assertEqual(again["epoch"], state["epoch"])
        self.assertEqual(again["view"]["list"]["ids"], ["T-301", "T-305"])
        self.command("logout", again)
        self.assertEqual(self.api("state")["view"], {})
        self.assertFalse(list(self.cache_dir.iterdir()))
        self.assertTrue((self.data_dir / "demo/web").is_dir())

    def test_debug_reopen_and_follow_network_link(self):
        self.page()
        self.command("login", self.api("state"), mode="demo")
        state = self.api("state")
        self.command("debug", state, enabled=True)
        self.command("query", state, q="星港", refresh=True)
        self.page()
        again = self.api("state")
        self.assertTrue(again["debug"]["enabled"])
        log = self.command("debug", again, enabled=False)
        row = next(x for x in log["items"] if x["kind"] == "end" and x["action"] == "query")
        self.assertTrue(any(x["key"] == row["link"] for x in again["acts"]))
        requests = self.command("network", again, link=row["link"])["items"]
        self.assertTrue(any(r["name"] == "kxkc" for r in requests))
        self.assertEqual(log, self.command("debug", again))
        self.assertEqual(self.command("debug", again, clear=True)["count"], 0)
        self.assertEqual(requests, self.command("network", again, link=row["link"])["items"])

    def test_refresh_queries_school_without_repeating_unchanged_calendars(self):
        self.page()
        self.command("login", self.api("state"), mode="demo")
        desk = self.server.runtime.desk
        school = desk.school

        def finish():
            deadline = time.monotonic() + 6
            while desk.catalog.details.running and time.monotonic() < deadline:
                time.sleep(.02)
            state = self.api("state")
            self.assertFalse(state["pre"]["running"])
            self.assertEqual(state["pre"]["n"], len(school.rows))
            self.assertFalse(state["pre"]["error"])
            return state

        def count(state):
            return next(c["e"] for c in state["view"]["courses"] if c["id"] == "T-312")

        first = finish()
        self.assertNotIn(("GET", CARDS+"kcjj"), school.trace)
        self.assertEqual(school.trace.count(("GET", CARDS+"jxrl")), len(school.rows))
        before = count(first)
        school.release()
        school.trace.clear()
        self.command("query", first, refresh=False)
        cached = finish()
        self.assertEqual(cached["view"]["list"]["src"], "snap")
        self.assertEqual(count(cached), before)
        self.assertEqual(school.trace, [])
        self.command("query", cached, refresh=True)
        updated = finish()
        self.assertEqual(updated["view"]["list"]["src"], "live")
        self.assertEqual(count(updated), before-1)
        self.assertEqual(school.trace, [("POST", PUBLIC+"kxkc")])
        self.command("query", updated, refresh=False)
        self.assertEqual(count(finish()), before-1)
        self.assertEqual(len(school.trace), 1)

        # 名额变动复用旧日历，实际排课摘要变动只需重新读取对应的任务。
        row = next(r for r in school.rows if r["kcrwdm"] == "T-301")
        row["sksj"] = "1~4周 星期三 第01,02节"
        school.trace.clear()
        self.command("query", self.api("state"), q="星港", refresh=True)
        finish()
        self.assertEqual(school.trace, [("POST", PUBLIC+"kxkc"), ("GET", CARDS+"jxrl")])

    def test_monitor_ticks_after_last_page_disconnects(self):
        self.page()
        self.command("login", self.api("state"), mode="demo")
        state = self.api("state")
        row = next(c for c in state["view"]["courses"] if c["id"] == "T-301")
        monitor = self.server.runtime.monitor
        tick = monitor.tick
        disconnected, finished = Event(), Event()

        def after_disconnect():
            if disconnected.wait(4):
                tick()
                finished.set()

        with patch.object(monitor, "tick", after_disconnect):
            self.command("start", state, ids=[row["id"]], mode="notify", interval=5,
                         confirm=[[row[k] for k in ("id", "title", "sid", "sec")]])
            disconnected.set()
            self.assertTrue(finished.wait(4), "浏览器断开后监控没有执行")
        self.page()
        saved = self.api("state")["monitor"]
        self.assertEqual((saved["st"], saved["q"], saved["sub"]), ("ended", 1, 0))
        self.assertEqual(saved["chance"], row["id"])
