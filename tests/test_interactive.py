"""用内存模拟端走完整个终端菜单，任何真实连接都会被拦截。"""

import io
import ssl
import sys
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from htu_cli.__main__ import main
from htu_cli.cookie_store import CookieStore
from htu_cli.course_demo import CourseSchool, _json
from htu_cli.demo import response
from htu_cli.interactive import CourseMenu
from htu_cli.terminal import Terminal
from htu_cli.transport import ADD, CARDS, DROP, LOGIN, PUBLIC, Session
from htu_cli.watch import Watch
from tests import OfflineCase

SEARCH = ["2", "大学"]
PICK = SEARCH + ["5", "#1"]
CONFIRM = ["9", "@1", "1", "y"]


class MenuTests(OfflineCase):
    def play(self, keys, *, args=None, case="ok", intercept=None):
        self.site = CourseSchool(case)
        initial = self.site.sid
        self.events = []
        self.menu = None
        out = io.StringIO()
        dispatch = CourseSchool.__call__

        def exchange(site, request):
            path = request.selector.partition("?")[0]
            self.events.append(path)
            if intercept:
                answer = intercept(site, path)
                if answer is not None:
                    return answer
            return dispatch(site, request)

        def capture(*pos, **kw):
            self.menu = CourseMenu(*pos, **kw)
            return self.menu

        with (
            patch.object(CourseSchool, "__call__", exchange),
            patch("htu_cli.course_demo.CourseSchool", return_value=self.site),
            patch("htu_cli.course_commands.CourseMenu", side_effect=capture),
            patch("htu_cli.course_commands.https_exchange") as network,
            patch("getpass.getpass", side_effect=AssertionError("模拟模式不能索要真实凭据")),
            patch("builtins.input", side_effect=keys) as typed,
            redirect_stdout(out), redirect_stderr(out),
        ):
            self.code = main(args or ["interactive", "--case", case])
        self.output = out.getvalue()
        self.reads = typed.call_count
        self.assertFalse(network.called)
        self.assertIsNotNone(self.menu)
        self.assertEqual(self.menu.candidates, {})
        self.assertEqual(self.menu.page.rows, [])
        self.assertIsNone(self.menu.search_name)
        self.assertTrue(self.menu.session.halted)
        for value in (initial, self.site.sid, self.site.password, self.site.account):
            self.assertFalse(value in self.output)
            self.assertFalse(self.menu.session.contains_cookie_value(value))
        self.assertIn("内存会话已清除", self.output)

    def test_one_login_through_all_actions_then_block_only_same_task(self):
        self.play(["1", *SEARCH, "4", "#2", "5", "#1 #2", "7",
                   *CONFIRM, "9", "@1", "8", "0"])
        self.assertEqual(self.code, 0)
        self.assertEqual(self.events.count(LOGIN), 1)
        self.assertEqual(self.events.count(CARDS), 1)
        self.assertEqual(self.events.count(PUBLIC + "config"), 1)
        self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)
        self.assertNotIn(CARDS + "kcjj", self.events)
        # 单独查看 #2 后比较 #1 与 #2，第二次读取 #2 应复用缓存。
        self.assertEqual(self.events.count(CARDS + "jxrl"), 2)
        self.assertEqual(self.events[-3:], [PUBLIC + "yxkc", ADD, PUBLIC + "yxkc"])
        self.assertEqual(self.site.writes, 1)
        for text in ("xkkz.xkjd=2", "第9、10节", "候选排课重叠",
                     "该课程已选", "已选清单返回 2 条"):
            self.assertIn(text, self.output)
        self.assertLess(self.output.index("大学艺术欣赏"), self.output.index("《大学》精读"))

    def test_multiple_tasks_and_reenroll_only_after_confirmed_removal(self):
        self.play([*SEARCH, "5", "#1 #2", *CONFIRM, "9", "@2", "1", "Y",
                   "d", "M002", "Y", "d", "M001", "y",
                   *CONFIRM, "8", "0"])
        self.assertEqual(self.code, 0)
        self.assertEqual(self.events.count(LOGIN), 1)
        self.assertEqual((self.site.writes, self.site.drops), (3, 2))
        self.assertEqual((self.menu.session.add_count, self.menu.session.drop_count), (3, 2))
        self.assertEqual([row["kcrwdm"] for row in self.site.chosen], ["M006", "M002"])
        self.assertIn("[已退选]", self.output)

    def test_unknown_task_does_not_block_another_or_lose_the_unknown_exit_code(self):
        def timeout_first(site, path):
            if path == ADD and self.events.count(ADD) == 1:
                raise TimeoutError
        self.play([*SEARCH, "5", "#1 #2", *CONFIRM, "9", "@2", "1", "Y",
                   "9", "@1", "0"], intercept=timeout_first)
        self.assertEqual(self.code, 3)
        self.assertEqual(self.events.count(ADD), 2)
        self.assertEqual(self.events[self.events.index(ADD) + 1], PUBLIC + "yxkc")
        self.assertEqual([row["kcrwdm"] for row in self.site.chosen], ["M006", "M001"])
        self.assertIn("禁止重发该任务", self.output)

    def test_watch_then_drop_only_the_chosen_task(self):
        self.play([*PICK, "w", "@1", "", "2", "Y", "8",
                   "d", "M002", "Y", "8", "0"])
        self.assertEqual(self.code, 0)
        self.assertEqual((self.site.writes, self.site.drops), (1, 1))
        self.assertIn("已选清单返回 2 条", self.output)
        self.assertIn("退选成功，已核对", self.output)
        self.assertIn("已选清单返回 1 条", self.output)
        self.assertIn("已选 44 / 限选 60", self.output)

    def test_watch_notice_and_wrong_authorization_never_write(self):
        self.play([*PICK, "w", "@1", "", "1", "w", "@1", "60", "2", "确认选课 M001",
                   "d", "M006", "n", "0"])
        self.assertIn("仅提醒，未提交", self.output)
        self.assertEqual((self.site.writes, self.site.drops), (0, 0))

    def test_drop_single_key_is_explicit_and_checks_target(self):
        for answer in ("", "N", "确认退选 M006", "Y", "y"):
            self.play(["d", "M006", answer, "0"])
            accepted = answer in ("Y", "y")
            self.assertEqual(self.events.count(DROP), int(accepted))
            self.assertEqual(self.site.drops, int(accepted))
            self.assertIn("仅退选上方教学班，任务号 M006", self.output)
            self.assertNotIn("逐字", self.output)
            if not accepted:
                self.assertNotIn(PUBLIC + "config", self.events)

    def test_server_rejects_drop_with_time_message_and_keeps_selection(self):
        self.play(["d", "M006", "Y", "8", "0"], case="closed")
        self.assertEqual(self.events.count(DROP), 1)
        self.assertIn("服务器提示　当前不在退选时间内。", self.output)
        self.assertEqual([row["kcrwdm"] for row in self.site.chosen], ["M006"])
        self.assertIn("已选清单返回 1 条", self.output)

    def test_windows_drop_confirmation_requires_one_key_and_no_enter(self):
        console = Mock()
        output = io.StringIO()
        with (
            patch.dict(sys.modules, msvcrt=console),
            patch("htu_cli.terminal.sys.platform", "win32"),
            patch("htu_cli.terminal.sys.stdin") as source,
            redirect_stdout(output), patch.object(output, "isatty", return_value=True),
            patch("builtins.input", side_effect=AssertionError("不应要求输入确认语或回车")),
        ):
            source.isatty.return_value = True
            for key in ("Y", "y", "n", "\r", "\x1b", " "):
                console.getwch.return_value = key
                self.assertIs(Terminal(False).confirm_withdrawal("M006"), key in ("Y", "y"))
            self.assertEqual(console.getwch.call_count, 6)
        self.assertIn("任务号 M006，按 Y 确认退选", output.getvalue())

    def test_default_watch_requires_authorization_without_second_confirmation(self):
        for answer in ("", "N", "y", "Y"):
            keys = [*PICK, "w", "@1", "", "", answer, "0"]
            self.play(keys)
            self.assertEqual(self.reads, len(keys))
            self.assertEqual(self.site.writes, int(answer in ("y", "Y")))
            self.assertIn("每轮不查人数和已选", self.output)
            self.assertIn("非选课时间或名额已满时，等待 5 秒后继续提交", self.output)
            self.assertNotIn("自动选课一次", self.output)

    def test_watch_submits_directly_through_early_and_full_with_one_authorization(self):
        elapsed = 0

        def simulate_wait(seconds):
            nonlocal elapsed
            self.assertEqual(seconds, 5)
            self.assertLess(elapsed, 10)
            elapsed += seconds

        def intercept(site, path):
            if path == ADD and self.events.count(ADD) == 1:
                return _json({"code": -1, "data": False, "message": "当前不在选课时间内。"})
            if path == ADD and self.events.count(ADD) == 2:
                return _json({"code": -1, "data": False, "message": "该教学班名额已满"})

        def simulated_watch(*args, **kwargs):
            return Watch(*args, **kwargs, monotonic=lambda: elapsed)

        keys = [*PICK, "w", "@1", "", "", "Y", "0"]
        with patch("htu_cli.interactive.Watch", side_effect=simulated_watch), patch(
            "htu_cli.interactive.time.sleep", side_effect=simulate_wait
        ):
            self.play(keys, intercept=intercept)
        self.assertEqual(self.reads, len(keys))
        self.assertEqual(self.code, 0)
        self.assertEqual(elapsed, 10)
        self.assertEqual(self.events[-3:], [ADD] * 3)
        self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)
        self.assertNotIn(PUBLIC + "yxkc", self.events)
        self.assertEqual(self.events.count(PUBLIC + "config"), 1)
        self.assertEqual(self.site.writes, 1)
        self.assertIn("该教学班名额已满", self.output)
        self.assertIn("当前不在选课时间内。", self.output)
        self.assertIn("第 3 轮 · 提交 3 次", self.output)

    def test_auto_watch_halts_on_warning_verification_or_unknown_result(self):
        for case in ("warning", "captcha", "negative", "timeout-unknown", "timeout-present"):
            with patch("htu_cli.interactive.time.sleep", side_effect=AssertionError("应立即结束监控")):
                self.play([*PICK, "w", "@1", "5", "", "Y", "0"], case=case)
            self.assertEqual(self.events.count(ADD), 1)
            self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)
            self.assertEqual(self.events.count(PUBLIC + "yxkc"), int(case.startswith("timeout")))
            self.assertEqual(self.code, 3 if case.startswith("timeout") else 1)

    def test_watch_rejects_too_short_or_malformed_interval_before_authorization(self):
        for seconds in ("4", "0", "1.5", "-20", "86401"):
            self.play([*PICK, "w", "@1", seconds, "0"])
            self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)
            self.assertEqual(self.site.writes, 0)
            self.assertIn("5 至 86400", self.output)

    def test_full_watch_can_be_stopped_during_wait(self):
        with patch("htu_cli.interactive.time.sleep", side_effect=KeyboardInterrupt) as sleep:
            self.play(["2", "日历待核对", "5", "#1", "w", "@1", "", "", "Y", "0"])
        sleep.assert_called_once_with(5)
        self.assertIn("已停止监控", self.output)
        self.assertEqual(self.site.writes, 1)
        self.assertEqual(self.events[-1], ADD)
        self.assertNotIn(PUBLIC + "yxkc", self.events)

    def test_aliases_and_cookie_flow(self):
        for args in (["mock", "interactive"], ["interactive", "--mock"],
                     ["interactive", "--auth", "cookie"]):
            self.play(["8", "8", "q"], args=args)
            self.assertEqual(self.code, 0)
            self.assertEqual(self.events.count(LOGIN), 0 if "cookie" in args else 1)
            self.assertEqual(self.events[-3:], [CARDS, PUBLIC + "yxkc", PUBLIC + "yxkc"])
            self.assertFalse(self.site.writes)

    def test_candidates_survive_search_and_local_removal_is_not_drop(self):
        self.play([*PICK, "2", "精读", "5", "M001", "4", "@1", "7",
                   "6", "@1", "6", "", "0"])
        self.assertEqual(self.code, 0)
        self.assertIn("教学日历", self.output)
        self.assertIn("M002 / M001", self.output)
        self.assertIn("已从本地候选移除 M002", self.output)
        self.assertIn("@1    《大学》精读", self.output)
        self.assertEqual(self.events.count(PUBLIC + "kxkc"), 2)
        self.assertEqual(self.events.count(PUBLIC + "config"), 1)
        self.assertFalse(self.site.writes)

    def test_no_ambiguous_refs_no_implicit_add_no_partial_changes(self):
        self.play(["9", *SEARCH, "5", "#1 #99", "6", "5", "#1 #1",
                   "5", "#1", "9", "#1", "9", "M001", "9", "@1", "",
                   "9", "@1", "1", "确认选课 M001", "0"])
        for text in ("候选为空", "重复候选", "只能选择已明确加入候选", "已取消"):
            self.assertIn(text, self.output)
        self.assertNotIn("候选 2 门", self.output)
        self.assertNotIn(ADD, self.events)
        self.assertNotIn(PUBLIC + "yxkc", self.events)

    def test_recheck_new_search_against_candidate_without_third_lookup(self):
        def changed(site, path):
            if path == PUBLIC + "kxkc" and self.events.count(path) == 2:
                site.rows[1]["jxbdm"] = "B999"
        self.play([*PICK, *SEARCH, "9", "@1", "0"], intercept=changed)
        self.assertIn("与候选不一致", self.output)
        self.assertEqual(self.events.count(PUBLIC + "kxkc"), 2)
        self.assertNotIn(ADD, self.events)
        self.assertNotIn(PUBLIC + "yxkc", self.events)

    def test_manual_enrollment_respects_last_term_and_weight_settings(self):
        for term, weighted in (("", False), ("202701", False), ("202602", None), ("202602", True)):
            def change(site, path):
                if path == PUBLIC + "config":
                    return _json({"code": 0, "data": {"xkkz": {"xnxqdm": term},
                                                        "enableXkqz": weighted}})
            self.play([*PICK, *CONFIRM, "0"], intercept=change)
            self.assertIn("未提交", self.output)
            self.assertNotIn(ADD, self.events)
            self.assertNotIn(PUBLIC + "yxkc", self.events)
            self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)

    def test_manual_weight_and_recheck_after_cancel(self):
        def enable_weights(site, path):
            if path == PUBLIC + "config" and self.events.count(path) == 2:
                return _json({"code": 0, "data": {"xkkz": {"xnxqdm": "202602"},
                                                    "enableXkqz": True}})
        self.play([*PICK, "9", "@1", "1", "n", "1", "9", "M002", "2", "7", "Y", "0"],
                  intercept=enable_weights)
        self.assertEqual(self.events.count(PUBLIC + "config"), 2)
        self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)
        self.assertIn("本次 qz=7", self.output)
        self.assertEqual(self.events.count(ADD), 1)
        self.assertEqual(self.events.count(PUBLIC + "yxkc"), 1)
        self.assertEqual(self.events.count(LOGIN), 1)

    def test_paging_and_candidate_actions_do_not_issue_extra_reads(self):
        self.play(["2", "", "n", "r", "5", "#1", "5", "#11", "p", "6", "", "0"])
        self.assertIn("当前 11–20", self.output)
        self.assertIn("当前显示的搜索结果序号", self.output)
        self.assertIn("候选 1 门", self.output)
        self.assertEqual(self.events.count(PUBLIC + "kxkc"), 1)
        self.assertEqual(self.events[-1], PUBLIC + "kxkc")

    def test_retired_menu_number_does_not_request_and_uncertain_calendar(self):
        self.play(["2", "", "3", "5", "#3 #5", "7", "0"])
        self.assertIn("请输入菜单中的数字或快捷键", self.output)
        self.assertNotIn("课程简介", self.output)
        self.assertNotIn(CARDS + "kcjj", self.events)
        self.assertIn("需人工核对", self.output)
        self.assertFalse(self.site.writes)

    def test_server_rejects_time_but_duplicate_is_checked_locally(self):
        self.play([*PICK, *CONFIRM, "0"], case="closed")
        self.assertIn("当前不在选课时间内。", self.output)
        self.assertEqual(self.events.count(ADD), 1)
        self.play(["2", "已选课", "5", "#1", "9", "@1", "1", "y", "0"])
        self.assertIn("已选中存在", self.output)
        self.assertNotIn(ADD, self.events)

    def test_unknown_is_sticky_after_manual_selected_and_further_attempt(self):
        for case in ("timeout-present", "timeout-unknown", "disconnect"):
            self.play([*PICK, *CONFIRM, "9", "@1", "8", "0"], case=case)
            self.assertEqual(self.code, 3)
            self.assertEqual(self.site.writes, 1)
            self.assertEqual(self.events[-3:], [ADD, PUBLIC + "yxkc", PUBLIC + "yxkc"])
            self.assertIn("结果未知", self.output)
            self.assertIn("禁止重发该任务", self.output)

    def test_verification_and_warning_never_continue(self):
        for case, message in (("captcha", "需要人工验证"), ("warning", "服务器警告")):
            self.play([*PICK, *CONFIRM, "0"], case=case)
            self.assertEqual(self.code, 1)
            self.assertIn(message, self.output)
            self.assertEqual(self.site.writes, 1)
            self.assertEqual(self.events[-1], ADD)

    def test_security_and_expiry_stop_session(self):
        for event in (ssl.SSLCertVerificationError(), response(429), response(302),
                      response(401), response(403), response(body=(
                          b'<input name="account"><input name=pwd><input name="verifycode">'
                      ))):
            def expired(site, path):
                if path == PUBLIC + "yxkc":
                    if isinstance(event, Exception):
                        raise event
                    return event
            self.play([*PICK, "8", "1", "0"], intercept=expired)
            self.assertEqual(self.code, 1)
            self.assertEqual(self.events[-1], PUBLIC + "yxkc")
            self.assertEqual(self.reads, len(PICK) + 1)

    def test_interrupt_and_eof_clear_before_write(self):
        for event in (KeyboardInterrupt(), EOFError()):
            self.play([*PICK, "9", "@1", "1", event])
            self.assertEqual(self.code, 130)
            self.assertNotIn(ADD, self.events)

    def test_expiry_during_add_never_reauthenticates_or_replays(self):
        def expire(site, path):
            if path == ADD:
                return response(302, location="/")
        self.play([*PICK, *CONFIRM, "9", "0"], intercept=expire)
        self.assertEqual(self.code, 3)
        self.assertEqual(self.events.count(LOGIN), 1)
        self.assertEqual(self.events.count(ADD), 1)
        self.assertEqual(self.events[-1], ADD)
        self.assertIn("结果未知", self.output)

    def test_interrupt_during_write_ends_session_without_extra_requests(self):
        def interrupt(site, path):
            if path == ADD:
                raise KeyboardInterrupt
        self.play([*PICK, *CONFIRM, "8", "0"], intercept=interrupt)
        self.assertEqual(self.code, 3)
        self.assertEqual(self.events[-1], ADD)
        self.assertIn("手动查询已选课程", self.output)

    def test_live_cli_wiring_is_mocked_and_requires_opt_in(self):
        site = CourseSchool()
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange", site),
            patch("htu_cli.course_commands.require_terminal"),
            patch("htu_cli.terminal.require_terminal"),
            patch("getpass.getpass", return_value=site.cookie_header()) as secret,
            patch("builtins.input", side_effect=["1", "2", "大学", "8", "0"]),
            redirect_stdout(out), redirect_stderr(out),
        ):
            self.assertEqual(main(["courses", "interactive"]), 1)
            self.assertEqual(main(["interactive", "--live", "--case", "ok"]), 1)
            self.assertFalse(site.trace)
            self.assertEqual(main(["courses", "--live", "--auth", "cookie", "interactive"]), 0)
        self.assertEqual(secret.call_count, 1)
        self.assertEqual(site.trace, [("POST", PUBLIC + "config"), ("GET", CARDS),
                                      ("POST", PUBLIC + "config"),
                                      ("POST", PUBLIC + "kxkc"), ("POST", PUBLIC + "yxkc")])
        self.assertFalse(site.sid in out.getvalue())

    def test_saved_cookie_is_only_read_if_live_and_explicitly_requested(self):
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange") as network,
            patch.object(CookieStore, "load") as load,
            patch.object(CookieStore, "save") as save,
            patch("builtins.input", side_effect=["s", "0"]),
            redirect_stdout(out), redirect_stderr(out),
        ):
            self.assertEqual(main(["interactive", "--auth", "saved"]), 1)
            self.assertEqual(main(["interactive", "--mock", "--auth", "saved"]), 1)
            self.assertEqual(main(["courses", "--auth", "saved", "status"]), 1)
            self.assertEqual(main(["interactive", "--mock"]), 0)
        load.assert_not_called()
        save.assert_not_called()
        network.assert_not_called()
        self.assertIn("--live", out.getvalue())

    def test_saved_cookie_login_updates_only_after_successful_checks(self):
        site = CourseSchool()
        old = site.sid
        store = CookieStore()
        self.assertEqual(store.path.parent, self.cache_dir)
        out = io.StringIO()

        def rotate(req):
            reply = site(req)
            if req.selector == PUBLIC + "config":
                site.sid = CourseSchool().sid
                return response(body=reply.body, kind="application/json", cookie=site.sid)
            return reply

        with (
            patch("htu_cli.course_commands.require_terminal"),
            patch("htu_cli.terminal.require_terminal"),
            patch("getpass.getpass", return_value=site.cookie_header()) as secret,
            patch("builtins.input", side_effect=["s", "0", "0"]),
            redirect_stdout(out), redirect_stderr(out),
        ):
            with patch("htu_cli.course_commands.https_exchange", site):
                self.assertEqual(main(["interactive", "--live", "--auth", "cookie"]), 0)
            self.assertTrue(store.load() == site.cookie_header())
            site.trace.clear()
            with patch("htu_cli.course_commands.https_exchange", rotate):
                self.assertEqual(main(["interactive", "--live", "--auth", "saved"]), 0)
            self.assertEqual(site.trace, [("POST", PUBLIC + "config"), ("GET", CARDS)])
            self.assertTrue(store.load() == site.cookie_header())
            site.trace.clear()
            with patch("htu_cli.course_commands.https_exchange", site):
                self.assertEqual(main(["courses", "--live", "--auth", "saved", "selected"]), 0)
            self.assertEqual(site.trace, [("GET", CARDS), ("POST", PUBLIC + "yxkc")])
        secret.assert_called_once()
        self.assertFalse(any(v in out.getvalue() for v in (old, site.sid)))

    def test_saved_cookie_rejected_does_not_refresh_or_prompt_for_credentials(self):
        site = CourseSchool()
        store = CookieStore()
        self.assertEqual(store.path.parent, self.cache_dir)
        source = Session(site)
        source.import_cookie(site.cookie_header())
        store.save(source)
        source.clear()
        expired = _json({"code": -401, "message": site.sid})
        out = io.StringIO()
        with (
            patch("htu_cli.course_commands.https_exchange", return_value=expired) as network,
            patch("htu_cli.course_commands.require_terminal"),
            patch.object(CookieStore, "save") as save,
            patch("getpass.getpass") as secret,
            patch("builtins.input") as prompt,
            redirect_stdout(out), redirect_stderr(out),
        ):
            self.assertEqual(main(["courses", "--live", "--auth", "saved", "status"]), 1)
        network.assert_called_once()
        self.assertEqual(network.call_args.args[0].selector, PUBLIC + "config")
        prompt.assert_not_called()
        secret.assert_not_called()
        save.assert_not_called()
        self.assertIn("code=-401", out.getvalue())
        self.assertFalse(site.sid in out.getvalue())
