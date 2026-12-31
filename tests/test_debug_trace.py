"""调试记录从终端取得可定位的信息，不持久化请求内容、课程信息与凭据。"""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from htu_cli.debug_trace import DebugTrace
from htu_cli.transport import ClientError
from htu_cli.web_runtime import Runtime
from tests import OfflineCase


class TraceTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.trace = DebugTrace()
        self.trace.read(dict(enabled=True))

    def test_browser_allowlist_and_compact(self):
        private = "不应原样保存的页面输入"
        events = [
            dict(kind="ui", action="enrollGo", source="ui.js", line=12, column=8, link=private, value=private),
            dict(kind="error", action="windowError", source="columns.js", line=33, name="TypeError", message=private),
            dict(kind="rejection", action=private, source=private, line=private, name=private, stack=private),
            dict(kind="ui", action={}, source=[], line=True, name=[]),
            dict(kind=private, info=private), private,
        ]
        report = self.trace.read(dict(events=events, compact=True))
        self.assertEqual(set(report), {"enabled", "count", "version", "file", "writeError"})
        self.assertEqual(report["count"], 5)
        items = self.trace.read({})["items"]
        self.assertNotIn(private, json.dumps(items, ensure_ascii=False))
        self.assertTrue(all(x["link"] == "" for x in items))
        self.assertEqual(items[1]["action"], "other")
        self.assertEqual(items[2]["info"], "TypeError · columns.js:33")
        self.assertEqual(items[3]["info"], "ui.js:12:8")
        for invalid in (dict(events=events * 7), dict(enabled=1), dict(clear="yes"), dict(compact=1)):
            with self.assertRaises(ClientError):
                self.trace.read(invalid)
        self.assertEqual(report, self.trace.stats())

    def test_ring_atomic_snapshot_and_per_thread_links(self):
        def work(n):
            with self.trace.operation("doc"):
                self.trace.attach(f"a{n}")
                self.trace.outcome(False, "accepted")
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(work, range(1, 5)))
        snap = self.trace.read({})
        for n in range(1, 5):
            self.assertEqual([x["kind"] for x in snap["items"] if x["link"] == f"a{n}"],
                             ["end", "status", "begin"])
        snap["items"][0]["info"] = "changed"
        self.assertNotEqual(self.trace.read({})["items"][0]["info"], "changed")
        for _ in range(13):
            self.trace.read(dict(events=[dict(kind="ui", action="click")] * 40, compact=True))
        latest = self.trace.read({})
        self.assertEqual(latest["count"], DebugTrace.LIMIT)
        ids = [i["id"] for i in latest["items"]]
        self.assertEqual(ids, sorted(set(ids), reverse=True))
        self.assertGreater(latest["version"], snap["version"])

    def test_diagnostics_cannot_mask_the_original_error(self):
        with patch("htu_cli.debug_trace._exception", side_effect=ValueError):
            with self.assertRaisesRegex(RuntimeError, "原始错误"):
                with self.trace.operation("query"):
                    self.trace.attach("外部输入")
                    raise RuntimeError("原始错误")
        self.assertEqual(self.trace.read({})["items"][0]["link"], "")
        with patch("htu_cli.debug_trace.datetime") as clock:
            clock.now.side_effect = OSError
            with self.trace.operation("mine"):
                self.trace.attach("a1")
        self.assertEqual(self.trace.stats()["count"], 2)


class RuntimeDebugTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.rt = Runtime()
        self.addCleanup(self.rt.close)
        self.run_op("login", mode="demo")

    def run_op(self, op, **fields):
        return self.rt.dispatch(dict(op=op, epoch=self.rt.epoch, seq=self.rt.serial_number, **fields))

    def targets(self, key):
        row = next(c for c in self.rt.state()["view"]["courses"] if c["id"] == key)
        return dict(ids=[key], confirm=[[key, row["title"], row["sid"], row["sec"]]])

    def test_polling_silent_disable_clear_and_logout(self):
        self.assertFalse(self.run_op("state")["debug"]["enabled"])
        self.run_op("mine")
        self.assertEqual(self.run_op("debug")["items"], [])
        seq = self.rt.serial_number
        with self.rt.serial:
            started = self.run_op("debug", enabled=True)
            for _ in range(5):
                state = self.run_op("state", since=self.rt.version)
                self.assertEqual(state["debug"]["version"], started["version"])
                self.assertNotIn("items", state["debug"])
                self.assertEqual(self.run_op("debug"), started)
        self.assertEqual(self.rt.serial_number, seq)
        self.run_op("mine")
        stopped = self.run_op("debug", enabled=False)
        self.assertFalse(stopped["enabled"])
        self.run_op("refresh")
        self.assertEqual(self.run_op("debug", events=[dict(kind="ui", action="close")]), stopped)
        self.assertEqual(self.run_op("debug", clear=True)["items"], [])
        self.run_op("debug", enabled=True)
        old, epoch = self.rt.debug, self.rt.epoch
        self.run_op("logout")
        self.assertEqual(old.stats()["count"], 0)
        self.assertTrue(self.rt.state()["debug"]["enabled"])
        self.assertEqual([x["action"] for x in self.run_op("debug")["items"]], ["debug"])
        self.run_op("login", mode="demo")
        with self.assertRaises(ClientError):
            self.rt.dispatch(dict(op="debug", epoch=epoch, enabled=True))
        self.assertTrue(any(x["action"] == "login" for x in self.run_op("debug")["items"]))

    def test_outcome_exception_location_and_network_link(self):
        self.run_op("debug", enabled=True)
        self.run_op("add", weighted=False, **self.targets("T-301"))
        marker = "不能出现在日志中的错误内容"
        with patch.object(self.rt, "_search", side_effect=RuntimeError(marker)):
            with self.assertRaises(RuntimeError):
                self.run_op("query", q=marker)
        items = self.run_op("debug")["items"]
        self.assertNotIn(marker, json.dumps(items, ensure_ascii=False))
        self.assertNotIn("T-301", json.dumps(items))
        error = next(x for x in items if x["kind"] == "error")
        self.assertRegex(error["info"], r"RuntimeError · web_runtime\.py:\d+ · \d+ ms")
        actions = {x["key"] for x in self.rt.state()["acts"]}
        self.assertIn(error["link"], actions)
        added = [x for x in items if x["action"] == "add"]
        self.assertEqual([x["kind"] for x in added], ["end", "status", "begin"])
        self.assertIn(added[0]["link"], actions)
        self.assertEqual(len({x["link"] for x in added}), 1)

    def test_monitor_and_calendar_without_state_poll(self):
        self.run_op("debug", enabled=True)
        self.run_op("preload", paused=True)
        tick = Event()
        original = self.rt.monitor.tick

        def observe_tick():
            original()
            tick.set()

        with patch.object(self.rt.monitor, "tick", observe_tick):
            self.run_op("start", mode="notify", interval=5, **self.targets("T-302"))
            self.assertTrue(tick.wait(4))
        with self.rt.serial:
            items = self.run_op("debug")["items"]
        self.assertTrue(any(x["kind"] == "monitor" and "查询 1" in x["info"] for x in items))
        self.assertTrue(any(x["kind"] == "calendar" and "暂停" in x["info"] for x in items))
        self.assertTrue(any(x["action"] == "watch" and x["kind"] == "end" and x["link"] for x in items))
        self.assertEqual(self.rt.desk.school.writes, 0)

    def test_background_failure_and_close(self):
        self.run_op("debug", enabled=True)
        old = self.rt.debug
        self.rt.desk.catalog.details._abort(ClientError("后台错误内容"))
        errors = [i for i in self.run_op("debug")["items"] if i["kind"] == "error"]
        self.assertEqual(errors[0]["action"], "preload")
        self.assertNotIn("后台错误内容", errors[0]["info"])
        self.rt.close()
        old.failure("preload", RuntimeError())
        self.assertEqual(old.read({})["items"], [])
