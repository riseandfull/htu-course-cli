"""后台监控独立于浏览器。推进脚本时钟，阻断真实网络。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

from htu_cli.course_demo import _json
from htu_cli.desktop_model import Desk, Login, Readout
from htu_cli.enroll import Outcome
from htu_cli.transport import ADD, PUBLIC, ClientError, Timeouts
from htu_cli.web_demo import WebSchool
from htu_cli.web_monitor import Monitor
from tests import OfflineCase


class WebMonitorTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.desk = Desk("demo", Timeouts())
        self.addCleanup(self.desk.close)
        self.desk.login(Login(), Readout(self.fail))
        self.board = self.desk.board
        self.site = self.desk.school
        self.clock = 0
        self.record = Mock()
        self.mon = Monitor(self.desk, self.record, monotonic=lambda: self.clock)
        self.addCleanup(self.mon.end)
        self.site.trace.clear()

    def rows(self, *indices):
        rows = [self.site.rows[i - 1].copy() for i in indices]
        for row in rows:
            if row["kcrwdm"] not in self.board.watched:
                self.board.toggle(row)
        return rows

    def test_start_needs_watched_unique_matching_targets(self):
        self.assertEqual(self.mon.snapshot()["st"], "idle")
        with self.assertRaises(ClientError):
            self.mon.start(self.site.rows[:1], "auto", 5)
        r = self.rows(1)[0]
        for rows, mode, iv in (([r], "auto", 4), ([r], "bad", 5), ([], "auto", 5), ([r, r], "auto", 5),
                               ([dict(r, jxbdm="另一班")], "auto", 5), ([dict(r, pkrs=None)], "auto", 5)):
            with self.assertRaises(ClientError):
                self.mon.start(rows, mode, iv)
        self.assertFalse(self.mon.due())
        self.assertFalse(self.site.trace)
        self.assertFalse(self.desk.catalog.details.monitoring)

    def test_one_target_keeps_querying_past_lost_opportunity_without_page(self):
        self.mon.start(self.rows(10), "auto", 5)
        self.assertTrue(self.mon.due())
        self.assertTrue(self.desk.catalog.details.monitoring)
        self.mon.tick()
        self.clock += 4
        self.mon.tick()
        self.assertFalse(self.mon.due())
        self.assertEqual(len(self.site.trace), 1)
        self.clock += 1
        self.mon.tick()
        self.assertEqual(self.mon.updates[0]["jxbrs"], "59")
        self.assertEqual(self.board.candidates["M010"]["jxbrs"], "59")
        self.assertEqual(self.record.call_args.args[1], Outcome.FULL)
        self.clock += 86400
        self.mon.tick()
        state = self.mon.snapshot()
        self.assertEqual((state["q"], state["sub"], state["st"]), (3, 2, "ended"))
        self.assertEqual(state["tg"][0]["st"], "done")
        self.assertEqual(self.board.state("M010"), "已选上")
        self.assertFalse(self.desk.catalog.details.monitoring)
        self.assertEqual(len(self.board.receipts), 2)
        self.assertEqual(self.record.call_count, 2)
        self.assertEqual(self.record.call_args.args[1], Outcome.ACK)
        self.assertFalse(self.mon.due())

    def test_paused_plan_never_expands_without_explicit_start(self):
        self.mon.start(self.rows(1, 5, 15), "auto", 5)
        self.mon.tick()
        state = self.mon.snapshot()
        self.assertEqual([x["st"] for x in state["tg"]], ["done", "active", "active"])
        self.assertGreater(state["next"], 0)
        state["tg"][1]["st"] = "done"
        self.mon.pause()
        self.clock += 10
        self.rows(2)
        self.mon.tick()
        self.assertEqual(self.mon.snapshot()["st"], "paused")
        self.assertFalse(self.desk.catalog.details.monitoring)
        self.assertEqual(self.site.writes, 1)
        self.mon.remove("M015")
        self.mon.resume()
        self.site.rows[4]["jxbrs"] = "50"
        self.site.rows[14]["jxbrs"] = "50"
        self.mon.tick()
        state = self.mon.snapshot()
        self.assertEqual((state["q"], state["sub"], state["st"]), (2, 2, "ended"))
        self.assertEqual([x["st"] for x in state["tg"]], ["done", "done", "held"])
        self.assertEqual([r["kcrwdm"] for r in self.site.chosen], ["M006", "M001", "M005"])
        self.assertEqual(self.board.state("M006"), "已选上")

    def test_stop_during_read_cancels_authorization_without_blocking(self):
        self.mon.start(self.rows(1), "auto", 20)
        entered, release = Event(), Event()

        def exchange(req):
            if req.selector == PUBLIC + "yxkc":
                entered.set()
                self.assertTrue(release.wait(3))
            return self.site(req)

        self.desk.session._exchange = exchange
        with ThreadPoolExecutor(max_workers=1) as pool:
            tick = pool.submit(self.mon.tick)
            try:
                self.assertTrue(entered.wait(3))
                self.assertFalse(self.mon.due())
                self.assertEqual(self.mon.snapshot()["fly"], "query")
                self.mon.end()
                self.assertEqual(self.mon.snapshot()["st"], "ending")
            finally:
                release.set()
            tick.result(3)
        self.assertEqual(self.mon.snapshot()["st"], "ended")
        self.assertEqual(self.site.writes, 0)
        self.record.assert_not_called()

    def test_pause_during_write_collects_receipt_and_stops_remaining(self):
        self.mon.start(self.rows(2, 3), "auto", 5)

        def exchange(req):
            if req.selector == ADD:
                state = self.mon.snapshot()
                self.assertEqual((state["fly"], state["flyId"], state["sub"]), ("submit", "M002", 1))
                self.mon.pause()
                self.assertEqual(self.mon.snapshot()["st"], "pausing")
                with self.assertRaises(ClientError):
                    self.mon.resume()
            return self.site(req)

        self.desk.session._exchange = exchange
        self.mon.tick()
        self.assertEqual(self.mon.snapshot()["st"], "paused")
        self.assertEqual(self.board.state("M002"), "已选上")
        self.assertEqual((self.site.writes, self.record.call_count), (1, 1))
        self.desk.session._exchange = self.site
        self.mon.resume()
        self.mon.tick()
        self.assertEqual(self.site.writes, 1)
        self.clock += 5
        self.mon.tick()
        self.assertEqual((self.site.writes, self.record.call_count), (2, 2))

    def test_uncheck_running_target_during_write(self):
        self.mon.start(self.rows(1, 2, 3), "auto", 5)

        def exchange(req):
            if req.selector == ADD and self.site.writes == 0:
                self.mon.remove("M002")
                self.board.toggle(self.board.watched["M002"])
            return self.site(req)

        self.desk.session._exchange = exchange
        self.mon.tick()
        self.assertTrue(self.mon.running)
        self.assertEqual(self.site.writes, 1)
        self.clock += 5
        self.mon.tick()
        self.assertEqual([r["kcrwdm"] for r in self.site.chosen], ["M006", "M001", "M003"])
        self.assertEqual(self.mon.snapshot()["st"], "ended")

    def test_notify_only_uses_live_list(self):
        self.mon.start(self.rows(5, 1), "notify", 5)
        self.mon.tick()
        self.assertEqual(self.mon.snapshot()["chance"], "M001")
        self.assertEqual(self.site.trace, [("POST", PUBLIC + "kxkc")])
        self.assertFalse(self.mon.running)
        self.record.assert_not_called()

    def test_unchecking_cannot_expand_or_replace_authorized_class(self):
        self.mon.start(self.rows(1, 2), "auto", 5)
        self.board.candidates["M002"]["jxbdm"] = "另一班"
        self.mon.remove("M001")
        self.mon.tick()
        self.assertFalse(self.mon.running)
        self.assertIn("教学班已变化", self.mon.snapshot()["why"])
        self.assertFalse(self.site.trace)

    def test_paused_cannot_silently_resume_after_user_changes_group(self):
        self.mon.start(self.rows(1), "auto", 5)
        self.mon.pause()
        self.board.toggle(self.board.watched["M001"])
        self.rows(2)
        with self.assertRaises(ClientError):
            self.mon.resume()
        self.assertEqual(self.mon.snapshot()["st"], "paused")
        self.assertFalse(self.mon.due())
        self.assertFalse(self.site.trace)

    def test_full_single_answer_survives_pause_during_write(self):
        self.mon.start(self.rows(1), "auto", 5)
        def exchange(req):
            if req.selector == ADD:
                self.mon.pause()
                return _json({"code": -1, "message": "名额已满"})
            return self.site(req)
        self.desk.session._exchange = exchange
        self.mon.tick()
        self.assertEqual(self.mon.snapshot()["st"], "paused")
        self.assertEqual(self.record.call_args.args[1], Outcome.FULL)
        self.assertEqual(self.mon.snapshot()["sub"], 1)
        self.assertEqual(self.board.state("M001"), "未选上")

    def test_server_warning_ends_group_and_preserves_message(self):
        def exchange(req):
            if req.selector == ADD:
                return _json({"code": -1, "data": True, "message": "模拟服务警告。"})
            return self.site(req)
        self.desk.session._exchange = exchange
        self.mon.start(self.rows(1, 2), "auto", 5)
        self.mon.tick()
        state = self.mon.snapshot()
        self.assertEqual(state["st"], "ended")
        self.assertIn("模拟服务警告。", state["why"])
        self.assertEqual(self.record.call_args.args[1], Outcome.STOPPED)
        with self.assertRaises(ClientError):
            self.mon.resume()

    def test_timeout_after_write_only_reconciles_once(self):
        self.site.case = "timeout-unknown"
        self.mon.start(self.rows(1, 2), "auto", 5)
        self.mon.tick()
        self.clock += 86400
        self.mon.tick()
        self.assertEqual(self.site.writes, 1)
        self.assertEqual(self.site.trace.count(("POST", PUBLIC + "yxkc")), 2)
        self.assertEqual(self.record.call_args.args[1], Outcome.UNKNOWN)
        self.assertEqual(self.board.state("M001"), "待核对")
        self.assertEqual(self.mon.snapshot()["st"], "ended")
        with self.assertRaises(ClientError):
            self.mon.start(self.rows(1), "auto", 5)

    def test_read_timeouts_stop_after_bounded_backoff(self):
        self.mon.start(self.rows(5), "auto", 5)
        self.desk.session._exchange = Mock(side_effect=TimeoutError)
        for seconds in (0, 5, 10):
            self.clock += seconds
            self.assertTrue(self.mon.due())
            self.mon.tick()
            self.assertFalse(self.mon.due())
        state = self.mon.snapshot()
        self.assertEqual((state["q"], state["sub"], state["st"]), (3, 0, "ended"))
        self.assertIn("连续三轮", state["why"])
        self.record.assert_not_called()


class WebDemoMonitorTests(OfflineCase):
    def test_backend_needs_no_page_and_next_login_only_restores_list(self):
        school = WebSchool()
        desk = Desk("demo", Timeouts(), demo_school=school)
        self.addCleanup(desk.close)
        desk.login(Login(), Readout(self.fail))
        for row in school.initial_watched:
            desk.board.toggle(row)
        clock = 0
        receipts = []
        mon = Monitor(desk, lambda row, *_: receipts.append(row["kcrwdm"]), monotonic=lambda: clock)
        mon.start(list(desk.board.watched.values()), "auto", 5)
        mon.tick()
        self.assertEqual(receipts, ["T-301"])
        self.assertEqual([t["st"] for t in mon.snapshot()["tg"]], ["done", "active", "active"])
        clock = 5
        mon.tick()
        self.assertEqual(mon.snapshot()["q"], 2)
        self.assertEqual(receipts, ["T-301"])
        self.assertTrue(mon.running)
        school.release()
        clock = 10
        mon.tick()
        self.assertEqual(receipts, ["T-301", "T-312"])
        self.assertIn("排课重叠", mon.snapshot()["why"])
        self.assertFalse(mon.running)
        mon.end()
        desk.close()
        fresh = Desk("demo", Timeouts(), demo_school=WebSchool())
        self.addCleanup(fresh.close)
        fresh.login(Login(), Readout(self.fail))
        self.assertEqual(list(fresh.board.watched), ["T-301", "T-302", "T-312"])
        self.assertFalse(Monitor(fresh, self.fail).due())
