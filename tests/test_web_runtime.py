"""用临时目录和内存教务端验证终端常驻服务，不依赖浏览器或外部网络。"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from htu_cli.course_demo import CourseSchool
from htu_cli.transport import ADD, DROP, PUBLIC, ClientError
from htu_cli.watch import _Consent
from htu_cli.web_runtime import Runtime
from tests import OfflineCase


class RuntimeTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.rt = Runtime()
        self.addCleanup(self.rt.close)

    def command(self, op, **fields):
        return dict(op=op, epoch=self.rt.epoch, seq=self.rt.serial_number, **fields)

    def run_op(self, op, **fields):
        return self.rt.dispatch(self.command(op, **fields))

    def login(self):
        self.run_op("login", mode="demo")
        self.school = self.rt.desk.school
        return self.rt.state()["view"]

    def targets(self, *ids):
        # 和页面一样，只用已展示的课程信息核对目标，不从后台读取原始行。
        rows = {r["id"]: r for r in self.rt.state()["view"]["courses"]}
        confirm = [[key, rows[key]["title"], rows[key]["sid"], rows[key]["sec"]] for key in ids]
        return dict(ids=list(ids), confirm=confirm)

    def test_demo_context_and_same_session_on_new_page(self):
        initial = self.rt.state()
        self.assertFalse(initial["saved"])
        self.assertFalse(initial["view"])
        with self.assertRaisesRegex(ClientError, "未选择联网"):
            self.run_op("login", mode="cookie")
        view = self.login()
        self.assertEqual(view["mode"], "offline")
        self.assertEqual(view["ctx"]["term"], "2032 春季")
        self.assertEqual(view["ctx"]["cat"], "自由选修")
        self.assertEqual(view["watch"], ["T-301", "T-302", "T-312"])
        self.assertEqual(view["personal"]["T-303"], "enrolled")
        self.assertEqual(view["personal"]["T-301"], "notEnrolled")
        self.assertEqual(view["list"]["total"], len(self.school.rows))
        self.run_op("query", q="星港")
        old = self.rt.state()
        first_desk = self.rt.desk
        self.assertEqual(old["view"]["list"]["ids"], ["T-301", "T-305"])
        self.assertNotIn("view", self.rt.dispatch({"op": "state", "since": old["version"]}))
        # 新页面没有前一页的版本号，可以直接从脚本恢复整个视图。
        fresh = self.rt.dispatch({"op": "state"})
        self.assertIs(self.rt.desk, first_desk)
        self.assertEqual(fresh["epoch"], old["epoch"])
        self.assertEqual(fresh["view"]["list"], old["view"]["list"])
        self.assertFalse(self.school.sid in json.dumps(fresh, ensure_ascii=False))
        self.assertNotEqual(initial["epoch"], fresh["epoch"])
        self.assertFalse(list(self.cache_dir.iterdir()))

    def test_web_rejects_removed_login_flow_before_creating_session(self):
        with patch("htu_cli.web_runtime.Desk") as desk:
            for mode in ("account", "password"):
                with self.assertRaisesRegex(ClientError, "仅支持离线体验和 Cookie 登录"):
                    self.run_op("login", mode=mode, live=True)
            with self.assertRaises(ClientError):
                self.run_op("answer", id=0, value="")
            desk.assert_not_called()
        self.assertNotIn("challenge", self.rt.state())
        self.assertFalse(self.rt.state()["view"])
        self.assertFalse(list(self.cache_dir.iterdir()))
        self.assertEqual(self.login()["mode"], "offline")

    def test_remembered_synthetic_session_uses_only_cache_cookie_file(self):
        school = CourseSchool()
        with patch("htu_cli.desktop_model.https_exchange", new=school):
            self.run_op("login", mode="cookie", live=True, remember=True, secret=school.cookie_header())
            path = self.cache_dir / "login-cookie.txt"
            self.assertTrue(path.read_text("ascii") == school.cookie_header())
            self.assertTrue(self.rt.state()["saved"])
            self.run_op("logout")
            self.run_op("login", mode="saved", live=True)
            self.assertEqual(self.rt.state()["view"]["mode"], "online")
            self.assertFalse(school.sid in json.dumps(self.rt.state()))
            self.assertFalse(any(school.sid.encode() in f.read_bytes() for f in self.data_dir.rglob("*.json")))
            self.run_op("forget")
            self.assertFalse(path.exists())
            self.assertFalse(self.rt.state()["saved"])

    def test_terminal_keeps_monitoring_across_two_intervals_without_page(self):
        v = self.login()
        times, third_round = [], Event()
        original = self.rt.desk.session._exchange
        posts = []

        def observe(req):
            if req.get_method() == "POST":
                posts.append(req.selector)
            # 第一轮提交三门，之后两轮仅提交仍未选上的两门。
            if req.selector == ADD and len(posts) in (1, 4, 6):
                times.append(time.monotonic())
                if len(times) == 3:
                    third_round.set()
            return original(req)

        self.rt.desk.session._exchange = observe
        previous = self.rt.state()
        self.run_op("start", mode="auto", interval=5, **self.targets(*v["watch"]))
        # 等待第三轮服务端请求，不查询状态、不调 tick、不改时钟，期间没有任何页面请求。
        self.assertTrue(third_round.wait(15), "终端未在无页面请求时独立调度监控")
        with self.rt.serial:
            state = self.rt.dispatch({"op": "state"})
        self.assertEqual(state["epoch"], previous["epoch"])
        self.assertEqual(state["monitor"]["st"], "running")
        self.assertEqual(state["monitor"]["q"], 3)
        self.assertEqual(state["monitor"]["sub"], 7)
        self.assertEqual(posts, [ADD] * 7)
        self.assertEqual(state["view"]["personal"]["T-301"], "enrolled")
        self.assertEqual([r["id"] for r in reversed(state["view"]["receipts"])],
                         ["T-301"] + ["T-302", "T-312"] * 3)
        self.assertEqual([x["st"] for x in state["monitor"]["tg"]], ["done", "active", "active"])
        self.assertTrue(all(b - a >= 5 for a, b in zip(times, times[1:])))
        self.run_op("pause")
        self.assertEqual(self.rt.state()["monitor"]["st"], "paused")
        self.run_op("resume")
        self.assertEqual(self.rt.state()["monitor"]["st"], "running")
        self.run_op("end")
        self.assertEqual(self.rt.state()["monitor"]["st"], "ended")
        self.assertFalse(self.rt.monitor.due())
        self.assertEqual(self.school.writes, 7)

    def test_close_stops_scheduler_and_invalidates_session(self):
        self.login()
        self.run_op("start", mode="notify", interval=10, **self.targets("T-302"))
        desk = self.rt.desk
        old = self.command("toggle", id="T-302")
        self.rt.close()
        self.assertFalse(self.rt.thread.is_alive())
        self.assertTrue(desk.session.halted)
        self.assertFalse(self.rt.state()["view"])
        with self.assertRaises(ClientError):
            self.rt.dispatch(old)

    def test_persisted_lists_and_preferences_never_restore_automatic_consent(self):
        self.login()
        self.run_op("toggle", id="T-302")
        self.run_op("toggle", id="T-318")
        self.run_op("candidate", id="T-315")
        self.run_op("prefs", prefs=dict(theme="peach", cols={}))
        self.run_op("start", mode="notify", interval=5, **self.targets("T-312"))
        original = self.rt.state()
        self.run_op("logout")
        self.assertIsNone(self.rt.state()["monitor"])
        self.assertFalse(self.rt.state()["view"])
        view = self.login()
        self.assertNotEqual(self.rt.epoch, original["epoch"])
        self.assertEqual(view["watch"], original["view"]["watch"])
        self.assertNotIn("T-315", view["cand"])
        self.assertEqual(self.rt.state()["monitor"]["st"], "idle")
        self.assertFalse(view["receipts"])
        self.assertEqual(view["list"]["src"], "snap")
        self.assertEqual(self.school.writes, 0)
        self.rt.close()
        fresh = Runtime()
        self.addCleanup(fresh.close)
        self.assertEqual(fresh.state()["prefs"]["theme"], "peach")
        fresh.dispatch(dict(op="login", mode="demo", epoch=fresh.epoch, seq=fresh.serial_number))
        self.assertEqual(fresh.state()["view"]["watch"], view["watch"])
        self.assertEqual(fresh.state()["monitor"]["st"], "idle")

    def test_authorization_and_sequence_reject_wrong_course_or_replay(self):
        self.login()
        mismatch = self.targets("T-301")
        mismatch["confirm"][0][2] = "另一个教学班"
        for op in ("start", "batch", "add"):
            with self.assertRaisesRegex(ClientError, "不一致"):
                self.run_op(op, mode="auto", interval=5, weighted=False, **mismatch)
        with self.assertRaises(ClientError):
            self.run_op("batch", **self.targets("T-301", "T-301"))
        with self.assertRaises(ClientError):
            self.run_op("drop", **self.targets("T-301"))
        with self.assertRaises(ClientError):
            self.run_op("add", weighted=True, **self.targets("T-301"))
        self.assertEqual((self.school.writes, self.school.drops), (0, 0))
        self.assertEqual(self.rt.state()["monitor"]["st"], "idle")
        request = self.command("add", weighted=False, **self.targets("T-301"))
        self.assertEqual(self.rt.dispatch(request)["o"], "accepted")
        with self.assertRaisesRegex(ClientError, "已处理"):
            self.rt.dispatch(request)
        self.assertEqual(self.school.writes, 1)
        self.run_op("logout")
        self.login()
        request["seq"] = self.rt.serial_number
        with self.assertRaisesRegex(ClientError, "会话已变化"):
            self.rt.dispatch(request)
        self.assertEqual(self.school.writes, 0)

    def test_persistent_options_survive_layout_changes_and_invalid_updates(self):
        self.run_op("prefs", prefs={"removeOnDrop": True})
        self.run_op("debug", enabled=True)
        self.run_op("prefs", prefs=dict(theme="sky", cols={}))
        for invalid in ({"removeOnDrop": 1}, {"debugEnabled": False}, {"extra": True}):
            with self.assertRaises(ClientError):
                self.run_op("prefs", prefs=invalid)
        fresh = Runtime()
        self.addCleanup(fresh.close)
        self.assertEqual(fresh.state()["prefs"], dict(theme="sky", cols={}, debugEnabled=True, removeOnDrop=True))
        self.assertTrue(fresh.state()["debug"]["enabled"])
        with patch("htu_cli.web_runtime.save_preferences", side_effect=ClientError("模拟写入失败")):
            with self.assertRaises(ClientError):
                self.run_op("debug", enabled=False)
        self.assertTrue(self.rt.state()["debug"]["enabled"])

    def test_optional_cleanup_only_removes_verified_task(self):
        self.login()
        self.run_op("toggle", id="T-305")
        self.run_op("add", weighted=False, **self.targets("T-301"))
        self.run_op("mine")
        self.run_op("prefs", prefs={"removeOnDrop": True})
        self.run_op("demo", case="reject")
        self.assertEqual(self.run_op("drop", **self.targets("T-301"))["o"], "declined")
        before = self.rt.state()["view"]
        self.run_op("demo", case="ok")
        result = self.run_op("drop", **self.targets("T-301"))
        self.assertEqual(result["o"], "withdrawn")
        self.assertIn("已从本地名单移除", result["cleanup"])
        for group in ("cand", "watch"):
            self.assertIn("T-301", before[group])
            self.assertIn("T-305", before[group])
            self.assertEqual(self.rt.state()["view"][group], [k for k in before[group] if k != "T-301"])
        self.run_op("logout")
        self.assertNotIn("T-301", self.login()["watch"])
        self.assertTrue(self.rt.state()["prefs"]["removeOnDrop"])

    def test_cleanup_error_does_not_reclassify_verified_drop(self):
        self.login()
        self.run_op("add", weighted=False, **self.targets("T-301"))
        self.run_op("mine")
        with patch.object(self.rt.desk.board.cache, "save_watched", return_value=False):
            result = self.run_op("drop", removeOnDrop=True, **self.targets("T-301"))
        self.assertEqual(result["o"], "withdrawn")
        self.assertIn("未完成", result["cleanup"])
        self.assertEqual(self.school.drops, 1)
        view = self.rt.state()["view"]
        self.assertNotIn("T-301", view["mine"]["items"])
        self.assertIn("T-301", view["watch"])
        self.assertIn("未完成", view["receipts"][0]["m"])

    def test_cleanup_when_target_only_in_candidates_or_in_neither_list(self):
        view = self.login()
        self.assertNotIn("T-303", view["watch"])
        if "T-303" not in view["cand"]:
            self.run_op("candidate", id="T-303")
        with patch.object(self.rt.desk.board.cache, "save_watched") as save:
            result = self.run_op("drop", removeOnDrop=True, **self.targets("T-303"))
            self.assertEqual(result["o"], "withdrawn")
            self.assertNotIn("T-303", self.rt.state()["view"]["cand"])
            self.assertEqual(view["watch"], self.rt.state()["view"]["watch"])
            self.run_op("add", weighted=False, **self.targets("T-303"))
            self.run_op("mine")
            result = self.run_op("drop", removeOnDrop=True, **self.targets("T-303"))
            self.assertEqual(result["o"], "withdrawn")
            self.assertNotIn("cleanup", result)
            save.assert_not_called()

    def test_default_drop_preserves_lists(self):
        self.login()
        self.run_op("add", weighted=False, **self.targets("T-301"))
        self.run_op("mine")
        self.assertEqual(self.run_op("drop", **self.targets("T-301"))["o"], "withdrawn")
        for group in ("cand", "watch"):
            self.assertIn("T-301", self.rt.state()["view"][group])

    def test_withdraw_refusal_and_confirmed_removal(self):
        self.login()
        self.run_op("demo", case="reject")
        result = self.run_op("drop", **self.targets("T-303"))
        self.assertEqual(result, {"o": "declined", "m": "当前不在退选时间内。"})
        view = self.rt.state()["view"]
        self.assertIn("T-303", view["mine"]["items"])
        self.assertTrue(view["receipts"][0]["drop"])
        self.assertIn(result["m"], view["receipts"][0]["m"])
        self.run_op("demo", case="ok")
        self.assertEqual(self.run_op("drop", **self.targets("T-303"))["o"], "withdrawn")
        view = self.rt.state()["view"]
        self.assertNotIn("T-303", view["mine"]["items"])
        self.assertEqual(view["personal"]["T-303"], "notEnrolled")
        self.assertEqual(self.school.trace.count(("POST", DROP)), 2)

    def test_unknown_withdraw_after_earlier_add_keeps_review_state(self):
        self.login()
        self.run_op("add", weighted=False, **self.targets("T-301"))
        self.run_op("mine")
        self.run_op("demo", case="unknown")
        self.assertEqual(self.run_op("drop", removeOnDrop=True, **self.targets("T-301"))["o"], "uncertain")
        self.assertIn("T-301", self.rt.state()["view"]["watch"])
        self.assertIn("T-301", self.rt.state()["view"]["cand"])
        self.assertEqual(self.rt.state()["view"]["personal"]["T-301"], "needsReview")
        with self.assertRaises(ClientError):
            self.run_op("drop", **self.targets("T-301"))
        self.assertEqual(self.school.drops, 1)

    def test_batch_routes_unknown_to_review_and_never_replays_during_sync(self):
        view = self.login()
        self.run_op("demo", case="unknown")
        batch = self.run_op("batch", **self.targets(*view["cand"]))
        self.assertEqual(batch["st"], "done")
        self.assertEqual([r["st"] for r in batch["rows"]],
                         ["accepted", "full", "skip", "full", "declined", "review", "unsent", "unsent"])
        state = self.rt.state()
        self.assertEqual(batch, state["batch"])
        self.assertEqual(state["view"]["receipts"][0]["o"], "uncertain")
        self.assertEqual(state["view"]["personal"]["T-314"], "needsReview")
        self.assertEqual(self.school.writes, 5)
        with self.assertRaises(ClientError):
            self.run_op("add", weighted=False, **self.targets("T-314"))
        with patch.object(self.school, "monotonic", return_value=time.monotonic() + 10):
            self.run_op("mine")
        view = self.rt.state()["view"]
        self.assertIn("T-314", view["mine"]["items"])
        self.assertEqual(view["personal"]["T-314"], "enrolled")
        self.assertEqual(self.school.writes, 5)

    def test_manual_verification_stops_remaining_batch(self):
        self.login()
        self.run_op("demo", case="verify")
        result = self.run_op("batch", **self.targets("T-301", "T-302"))
        self.assertEqual([r["st"] for r in result["rows"]], ["todo", "unsent"])
        self.assertIn("人工验证", result["why"])
        self.assertEqual(self.school.writes, 1)

    def test_stop_during_slow_read_keeps_last_visible_list(self):
        view = self.login()
        self.run_op("demo", case="slow")
        started = Event()
        send = self.rt.desk.session._exchange

        def exchange(req):
            if req.selector == PUBLIC + "kxkc":
                started.set()
            return send(req)

        self.rt.desk.session._exchange = exchange
        with ThreadPoolExecutor(max_workers=1) as pool:
            reading = pool.submit(self.run_op, "query", refresh=True, q="星港")
            self.assertTrue(started.wait(2))
            self.assertEqual(self.rt.state()["job"]["op"], "query")
            with self.assertRaises(ClientError):
                self.run_op("mine")
            self.run_op("stop")
            with self.assertRaises(ClientError):
                reading.result(2)
        state = self.rt.state()
        self.assertIsNone(state["job"])
        self.assertEqual(state["acts"][0]["st"], "stopped")
        self.assertEqual(state["view"]["list"], view["list"])
        self.run_op("demo", case="ok")
        self.run_op("query", q="星港", refresh=True)
        self.assertEqual(self.rt.state()["view"]["list"]["ids"], ["T-301", "T-305"])

    def test_documents_are_cancellable_and_cached_outside_live_cache(self):
        with patch("htu_cli.details.Details.start"):
            self.login()
        started = Event()
        send = self.rt.desk.session._exchange

        def block(req):
            started.set()
            req.detail.stopped.wait(3)
            req.detail.check()
            return send(req)

        with patch.object(self.rt.desk.session, "_exchange", side_effect=block):
            with ThreadPoolExecutor(max_workers=1) as pool:
                reading = pool.submit(self.run_op, "doc", kind="cal", id="T-301")
                self.assertTrue(started.wait(2))
                self.run_op("stop", scope="doc", kind="cal", id="T-305")
                self.assertFalse(reading.done())
                self.run_op("stop", scope="doc", kind="cal", id="T-301")
                with self.assertRaises(ClientError):
                    reading.result(2)
        self.assertEqual(self.rt.docs, {})
        with patch.object(self.rt.desk.session, "_exchange", side_effect=AssertionError):
            with self.assertRaisesRegex(ClientError, "未知资料类型"):
                self.run_op("doc", kind="desc", id="T-301")
        cal = self.run_op("doc", kind="cal", id="T-301")
        self.assertEqual(cal["status"], "ok")
        self.assertEqual(cal["meetings"][0]["ps"], [7, 8])
        self.assertEqual(self.run_op("doc", kind="cal", id="T-313")["status"], "partial")
        with patch.object(self.rt.desk.session, "_exchange", side_effect=AssertionError):
            self.assertEqual(self.run_op("cached", ids=["T-301", "T-313"]), {"T-301": cal})
            self.assertEqual(self.run_op("doc", kind="cal", id="T-301")["status"], "ok")
        self.assertFalse(list(self.cache_dir.iterdir()))

    def test_stop_batch_waits_for_inflight_and_skips_later_jobs(self):
        self.login()
        started, release = Event(), Event()
        send = self.rt.desk.session._exchange

        def exchange(req):
            if req.selector == ADD:
                started.set()
                self.assertTrue(release.wait(3))
            return send(req)

        self.rt.desk.session._exchange = exchange
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.run_op, "batch", **self.targets("T-301", "T-314"))
            try:
                self.assertTrue(started.wait(2))
                self.run_op("stop", scope="doc", kind="cal", id="T-301")
                self.assertFalse(self.rt.state()["batch"]["stop"])
                self.run_op("stop", scope="batch")
                self.assertTrue(self.rt.state()["batch"]["stop"])
            finally:
                release.set()
            batch = future.result(3)
        self.assertEqual([r["st"] for r in batch["rows"]], ["accepted", "unsent"])
        self.assertEqual(self.school.writes, 1)

    def test_manual_drop_pauses_group_and_waits_for_inflight_submission(self):
        v = self.login()
        send = self.rt.desk.session._exchange
        started, release, pause_called = Event(), Event(), Event()
        pause = self.rt.monitor.pause

        def pause_group():
            pause()
            pause_called.set()

        def exchange(req):
            if req.selector == ADD:
                started.set()
                self.assertTrue(release.wait(3))
            return send(req)

        self.rt.desk.session._exchange = exchange
        with patch.object(self.rt.monitor, "pause", side_effect=pause_group):
            with patch.object(self.rt.monitor, "due", return_value=False):
                self.run_op("start", mode="auto", interval=5, **self.targets(*v["watch"]))
            self.rt.wake.set()
            with ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    self.assertTrue(started.wait(2))
                    self.assertEqual(self.rt.state()["monitor"]["flyId"], "T-301")
                    job = pool.submit(self.run_op, "drop", **self.targets("T-303"))
                    self.assertTrue(pause_called.wait(2))
                    self.assertEqual(self.rt.state()["monitor"]["st"], "pausing")
                    self.assertEqual(self.school.drops, 0)
                finally:
                    release.set()
                self.assertEqual(job.result(3)["o"], "withdrawn")
        self.assertEqual(self.rt.state()["monitor"]["st"], "paused")
        self.assertEqual((self.school.writes, self.school.drops), (1, 1))

    def test_remove_before_direct_submission_revokes_pending_authorization(self):
        self.login()
        for op in ("toggle", "candidate"):
            with self.subTest(op=op):
                self.run_op("demo", reset=True)
                desk, monitor = self.rt.desk, self.rt.monitor
                entered, release, revoked = Event(), Event(), Event()
                confirm, remove = _Consent.confirm_enrollment, monitor.remove

                def wait_for_user(consent, task):
                    entered.set()
                    self.assertTrue(release.wait(4))
                    return confirm(consent, task)

                def remove_target(key):
                    remove(key)
                    revoked.set()

                watch = self.rt.state()["view"]["watch"]
                with (patch.object(_Consent, "confirm_enrollment", wait_for_user),
                      patch.object(monitor, "remove", side_effect=remove_target),
                      ThreadPoolExecutor(max_workers=1) as pool):
                    try:
                        self.run_op("start", mode="auto", interval=5, **self.targets(*watch))
                        self.assertTrue(entered.wait(2))
                        job = pool.submit(self.run_op, op, id="T-301")
                        # 此时已进入提交流程，取消授权不能等到监控线程释放串行锁。
                        self.assertTrue(revoked.wait(2))
                    finally:
                        release.set()
                    job.result(3)
                view = self.rt.state()["view"]
                self.assertNotIn("T-301", view["watch"])
                self.assertEqual("T-301" in view["cand"], op == "toggle")
                self.assertFalse(desk.school.writes)
                self.assertNotIn(("POST", ADD), desk.school.trace)
                self.assertTrue(monitor.running)
                self.run_op("end")
