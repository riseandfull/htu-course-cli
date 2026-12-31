"""只通过内存模拟端观察状态、时间与请求顺序，不等待真实时间。"""

import io
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from htu_cli.__main__ import main
from htu_cli.course_demo import CourseSchool, _json
from htu_cli.courses import Catalog
from htu_cli.transport import ADD, CARDS, PUBLIC, ClientError, Session, Timeouts
from tests import OfflineCase


class StatusTests(OfflineCase):
    def simulate(self, *args, case="ok", answer="y"):
        site = CourseSchool(case)
        output = io.StringIO()
        with (
            patch("htu_cli.course_demo.CourseSchool", return_value=site),
            patch("htu_cli.course_commands.https_exchange") as live,
            patch("builtins.input", return_value=answer),
            patch("time.sleep", side_effect=AssertionError("不应实际等待")),
            redirect_stdout(output), redirect_stderr(output),
        ):
            status = main(["mock", *args])
        self.assertFalse(live.called)
        return status, output.getvalue(), site

    def test_config_only_and_no_stage_mapping(self):
        for case, seconds, phase in (("first", "28.59", 0), ("second", "8.04", 2)):
            status, text, site = self.simulate("status", "--case", case, case=case)
            self.assertEqual(status, 0)
            self.assertEqual(site.trace, [("GET", CARDS), ("POST", PUBLIC + "config")])
            self.assertIn(f"耗时 {seconds} 秒", text)
            self.assertIn(f"xkkz.xkjd={phase}", text)
            self.assertIn('xksjd="0"', text)
            self.assertNotIn("非选课时间", text)
            self.assertNotIn("二选时间", text)
            self.assertIn("服务器判定时刻未确认", text)
            self.assertIn("本机北京时间", text)
            if case == "second":
                self.assertIn('qssj="2026-12-30 13:00:00"', text)
                self.assertIn('jssj="2026-12-31 23:59:59"', text)
            else:
                self.assertIn("qssj=未提供", text)

    def test_config_fields_are_scoped_and_not_merged(self):
        site = CourseSchool()
        data = {"xkkz": {"xkjd": 7, "xksjd": "09", "qssj": [], "private": site.sid},
                "xksjd": 0, "qssj": "13:00:00", "jssj": site.sid, "other": site.sid}
        catalog = Catalog(Session(lambda req: _json({"code": 0, "data": data})))
        catalog.session.import_cookie(site.cookie_header())
        shown = " ".join(catalog.config().fields)
        self.assertIn("data.xkkz.xkjd=7", shown)
        self.assertIn('data.xkkz.xksjd="09"', shown)
        self.assertIn("data.xksjd=0", shown)
        self.assertIn('data.qssj="13:00:00"', shown)
        self.assertIn("data.xkkz.qssj=未知", shown)
        self.assertFalse(site.sid in shown)
        self.assertNotIn("private", shown)
        self.assertNotIn("other", shown)

    def test_config_reply_only_shows_normalized_safe_message(self):
        site = CourseSchool()
        result = {"code": 0, "message": "  注意\r\n　临时调整。", "data": {}}
        catalog = Catalog(Session(lambda req: _json(result)))
        catalog.session.import_cookie(site.cookie_header())
        self.assertEqual(catalog.config().message, "注意 临时调整。")
        result.update(code=-15, data=None)
        with self.assertRaisesRegex(ClientError, "服务器提示　注意 临时调整。"):
            catalog.config()
        self.assertIsNone(catalog.snapshot)
        for code in (-15, -401):
            result.update(code=code, message="会话 " + site.sid)
            with self.assertRaises(ClientError) as error:
                catalog.config()
            self.assertIn("已隐藏", str(error.exception))
            self.assertFalse(site.sid in str(error.exception))
        self.assertTrue(catalog.session.halted)

    def test_missing_config_never_reuses_previous_values(self):
        _, text, _ = self.simulate("status", "--case", "missing", case="missing")
        for key in ("xkjd", "xksjd", "qssj", "jssj"):
            self.assertIn(key + "=未提供", text)
        self.assertNotIn('xksjd="0"', text)

    def test_config_timeout_prevents_further_requests(self):
        for seconds, case in (("28", "first"), ("8", "second")):
            status, text, site = self.simulate("--config-timeout", seconds, "add", "M002",
                                               "--normal", case=case)
            self.assertEqual(status, 1)
            self.assertIn("config 查询超时", text)
            self.assertIn(f"耗时 {seconds}.00 秒", text)
            self.assertEqual(site.trace, [("GET", CARDS), ("POST", PUBLIC + "config")])
            self.assertEqual(site.writes, 0)

    def test_manual_selected_does_not_wait_for_config(self):
        status, text, site = self.simulate("--config-timeout", "1", "selected", case="first")
        self.assertEqual(status, 0)
        self.assertIn("已选清单", text)
        self.assertEqual(site.trace, [("GET", CARDS), ("POST", PUBLIC + "yxkc")])

    def test_slow_ack_and_selected_record_can_coexist(self):
        status, text, site = self.simulate("add", "M002", "--normal", "--case", "slow-ok",
                                           "--add-timeout", "240", case="slow-ok")
        self.assertEqual(status, 0)
        self.assertIn("读取超时为 240 秒", text)
        self.assertIn("客户端耗时 150.00 秒", text)
        self.assertIn("add 返回 code=0", text)
        self.assertIn("选课成功", text)
        self.assertNotIn("结果未知", text)
        self.assertEqual(site.trace[-1], ("POST", ADD))
        session = Session(site)
        session.import_cookie(site.cookie_header())
        self.assertEqual(sum(r["kcrwdm"] == "M002" for r in Catalog(session).selected()), 1)
        self.assertEqual(site.writes, 1)

    def test_shorter_read_timeout_keeps_write_unknown(self):
        status, text, site = self.simulate("--add-timeout", "120", "add", "M002", "--normal",
                                           "--case", "slow-ok", case="slow-ok")
        self.assertEqual(status, 3)
        self.assertIn("120.00 秒", text)
        self.assertIn("结果未知", text)
        self.assertNotIn("选课成功", text)
        self.assertEqual(site.trace[-2:], [("POST", ADD), ("POST", PUBLIC + "yxkc")])
        self.assertEqual(site.writes, 1)

    def test_invalid_timeouts_rejected_before_auth(self):
        with patch("htu_cli.course_commands.https_exchange") as live, \
             patch("htu_cli.course_commands.require_terminal") as terminal, \
             redirect_stderr(io.StringIO()):
            for key, bad in (("connect", "0"), ("read", "-1"), ("config", "3601"), ("add", "0")):
                self.assertEqual(main(["courses", "--live", f"--{key}-timeout", bad, "status"]), 1)
            for bad in ("nan", "inf", "0.5"):
                with self.assertRaises(SystemExit):
                    main(["mock", "--config-timeout", bad, "status"])
            self.assertFalse(terminal.called or live.called)
        for bad in (float("inf"), None, True):
            with self.assertRaises(ClientError):
                Timeouts(add=bad)
