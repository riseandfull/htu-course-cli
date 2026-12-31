"""仅在临时目录中验证日志落盘、跨日归档、崩溃恢复及脱敏。"""

import json
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from htu_cli.debug_trace import DebugTrace
from htu_cli.demo import response
from htu_cli.network_trace import NetworkTrace
from htu_cli.transport import ClientError, Session
from htu_cli.web_runtime import Runtime
from tests import OfflineCase


class DailyLogTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.root = self.cache_dir.parent / "logs"

    def entries(self):
        return [json.loads(line) for file in sorted(self.root.glob("*.jsonl"))
                for line in file.read_text(encoding="utf-8").splitlines()]

    def test_debug_before_cookie_login_survives_restart_and_redacts_failure(self):
        rt = Runtime()
        self.addCleanup(rt.close)
        self.assertFalse(rt.state()["debug"]["enabled"])
        rt.dispatch(dict(op="debug", epoch=rt.epoch, enabled=True))
        rt.close()
        rt = Runtime()
        self.addCleanup(rt.close)
        self.assertTrue(rt.state()["debug"]["enabled"])
        marker = secrets.token_hex(16)
        with patch("htu_cli.desktop_model.https_exchange", return_value=response(302, location="/")):
            for _ in range(2):
                with self.assertRaises(ClientError):
                    rt.dispatch(dict(op="login", epoch=rt.epoch, seq=rt.serial_number, mode="cookie",
                                     live=True, secret=marker))
        self.assertFalse(rt.state()["view"])
        rows = self.entries()
        self.assertNotIn(marker, json.dumps(rows))
        errors = [x for x in rows if x["event"] == "error" and x["data"]["action"] == "login"]
        self.assertEqual(len({x["run"] for x in errors}), 2)
        for error in errors:
            linked = [x for x in rows if x["source"] == "network" and x["run"] == error["run"]
                      and x["data"]["action"] == error["data"]["link"]]
            self.assertTrue(error["data"]["link"])
            self.assertEqual(linked[0]["mode"], "online")
            self.assertEqual(linked[-1]["data"]["status"], 302)
        rt.dispatch(dict(op="debug", epoch=rt.epoch, enabled=False))
        rt.close()
        fresh = Runtime()
        self.addCleanup(fresh.close)
        self.assertFalse(fresh.state()["debug"]["enabled"])

    def test_terminated_during_request(self):
        # 子进程在模拟传输刚开始时直接退出。故意不走 finally、close 或正常退出流程。
        program = """
import os, sys, socket
from pathlib import Path
from htu_cli import detail_cache
from htu_cli.debug_trace import DebugTrace
from htu_cli.network_trace import NetworkTrace
from htu_cli.transport import Session
def forbid(*args, **kwargs):
    raise AssertionError('测试禁止外部连接')
socket.getaddrinfo = socket.socket.connect = socket.socket.connect_ex = forbid
detail_cache.DEFAULT_ROOT = Path(sys.argv[1])
trace = DebugTrace('demo')
trace.read({'enabled':True})
session = Session(lambda req: os._exit(47))
session.network = NetworkTrace(trace.network)
with trace.operation('mine'), session.network.action('a8'):
    trace.attach('a8')
    session.read_public('yxkc', {'order':'asc','sort':'kcrwdm'})
"""
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", program, str(self.cache_dir)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 47, result.stderr.decode("utf-8", "replace"))
        rows = self.entries()
        self.assertEqual([x["event"] for x in rows], ["debug", "begin", "link", "request"])
        self.assertEqual(rows[-1]["data"]["name"], "yxkc")
        self.assertEqual(rows[-1]["data"]["action"], rows[2]["data"]["link"])
        self.assertEqual(rows[2]["data"]["id"], rows[1]["data"]["id"])
        self.assertEqual([x["seq"] for x in rows], [1, 2, 3, 4])
        self.assertEqual(len({x["run"] for x in rows}), 1)

    def test_day_change_inflight_and_new_session(self):
        day = datetime(2032, 6, 8, 23, 59, 59, tzinfo=timezone(timedelta(hours=8)))
        trace = DebugTrace("online")
        with patch("htu_cli.daily_log._now", return_value=day) as clock:
            def exchange(request):
                clock.return_value = day + timedelta(seconds=2)
                return response(body=b'{"code":0,"rows":[], "total":0}', kind="application/json")
            session = Session(exchange)
            self.addCleanup(session.clear)
            session.network = NetworkTrace(trace.network)
            trace.read({"enabled": True})
            session.read_public("kxkc", {"page": 1, "rows": 50})
            self.assertEqual(trace.stats()["file"], "logs/2032-06-09.jsonl")
            trace.close()
            new = DebugTrace("demo")
            new.read({"enabled": True})
        self.assertEqual(sorted(x.name for x in self.root.iterdir()), ["2032-06-08.jsonl", "2032-06-09.jsonl"])
        rows = self.entries()
        self.assertEqual([r["event"] for r in rows], ["debug", "request", "response", "debug", "debug"])
        self.assertEqual(rows[1]["data"]["requestId"], rows[2]["data"]["requestId"])
        self.assertEqual(rows[1]["run"], rows[2]["run"])
        self.assertNotEqual(rows[-1]["run"], rows[0]["run"])
        self.assertEqual(rows[-1]["seq"], 1)
        self.assertEqual(rows[1]["mode"], "online")
        self.assertEqual(rows[-1]["mode"], "demo")

    def test_disk_excludes_raw_payloads_and_secrets(self):
        secret, fresh, marker = secrets.token_hex(16), secrets.token_hex(16), secrets.token_hex(6)
        payload = {"code": 0, "message": marker, "rows": [{"kcmc": "虚构测试课", "teaxm": "虚构教师",
                   "kcrwdm": "T-650", "jxbdm": "B-320"}], "total": 1}
        result = response(body=json.dumps(payload).encode(), cookie=fresh, kind="application/json")
        trace = DebugTrace()
        session = Session(lambda req: result)
        self.addCleanup(session.clear)
        session.import_cookie("JSESSIONID=" + secret)
        session.network = NetworkTrace(trace.network)
        trace.read({"enabled": True, "events": [{"kind": "error", "action": marker, "name": marker,
                    "source": marker, "line": 52, "message": marker, "stack": marker}]})
        session.read_public("kxkc", {"searchKey": "kcmc", "searchValue": marker, "token": secret})
        with self.assertRaises(ValueError), trace.operation("query"):
            raise ValueError(marker)
        rows = self.entries()
        self.assertEqual(next(r["data"]["rowCount"] for r in rows if r["event"] == "response"), 1)
        text = json.dumps(rows, ensure_ascii=False)
        for denied in (secret, fresh, marker, "JSESSIONID", "虚构测试课", "虚构教师", "T-650",
                       "B-320", "token", "preview", "requestHeaders", "responseHeaders", "message",
                       "https://", str(self.cache_dir)):
            self.assertNotIn(denied, text)

    def test_write_failure_does_not_repeat_business_and_can_recover(self):
        trace = DebugTrace()
        send = Mock(return_value=response(body=b'{"code":0}', kind="application/json"))
        session = Session(send)
        self.addCleanup(session.clear)
        session.network = NetworkTrace(trace.network)
        with patch("htu_cli.daily_log.os.fsync", side_effect=OSError("不应回显本机信息")):
            state = trace.read({"enabled": True})
            self.assertTrue(state["enabled"])
            self.assertIn("写入失败", state["writeError"])
            self.assertNotIn("不应回显", state["writeError"])
            session._add_once("T-459", "演示教学班", "-1")
            self.assertEqual(send.call_count, 1)
        trace.read({"enabled": False})
        self.assertFalse(trace.read({"enabled": True})["writeError"])
        self.assertEqual(self.entries()[-1]["data"]["info"], "已开启")

    def test_disabled_clear_logout_and_local_folder(self):
        rt = Runtime()
        self.addCleanup(rt.close)

        def op(name, **args):
            return rt.dispatch(dict(op=name, epoch=rt.epoch, seq=rt.serial_number, **args))

        op("login", mode="demo")
        op("mine")
        self.assertFalse(self.root.exists())
        with patch("htu_cli.daily_log.os.startfile", create=True) as show:
            with self.assertRaises(ClientError):
                op("openLogs")
            self.assertFalse(show.called)
            state = op("debug", enabled=True)
            self.assertFalse(state["writeError"])
            self.assertTrue((self.root.parent / state["file"]).is_file())
            op("openLogs", path="不允许自定路径")
            show.assert_called_once_with(str(self.root), "explore")
        op("mine")
        op("debug", enabled=False)
        rows = self.entries()
        end = next(x for x in rows if x["event"] == "end" and x["data"]["action"] == "mine")
        linked = [x for x in rows if x["source"] == "network" and x["data"]["action"] == end["data"]["link"]]
        self.assertEqual([x["event"] for x in linked], ["request", "response"])
        self.assertTrue(all(x["data"]["name"] == "yxkc" for x in linked))
        self.assertEqual(linked[1]["data"]["status"], 200)
        op("mine")
        op("debug", clear=True)
        op("logout")
        self.assertEqual(self.entries(), rows)

    def test_file_limit_is_independent_from_page(self):
        with patch.object(DebugTrace, "LIMIT", 3):
            trace = DebugTrace()
        trace.read({"enabled": True})
        for _ in range(6):
            trace.read({"events": [{"kind": "ui", "action": "drag"}], "compact": True})
        self.assertEqual(trace.stats()["count"], 3)
        trace.read({"clear": True})
        self.assertEqual(len(self.entries()), 7)
        self.assertEqual(trace.stats()["count"], 0)
