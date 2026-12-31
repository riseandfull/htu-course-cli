"""用网页离线课程演练查询、选退、后台监控和不明结果，禁止访问教务地址。"""

from threading import Event
from unittest.mock import patch

from htu_cli.calendar import State, Verdict, compare
from htu_cli.courses import TERM, seat_opportunity
from htu_cli.desktop_model import Desk, Login, Readout
from htu_cli.enroll import Outcome
from htu_cli.transport import ADD, DROP, ClientError, Timeouts
from htu_cli.watch import GroupWatch
from htu_cli.web_demo import WebSchool
from tests import OfflineCase


class WebDemoTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.site = WebSchool()
        self.desk = Desk("demo", Timeouts(), demo_school=self.site)
        self.addCleanup(self.desk.close)
        self.ui = Readout(lambda kind, text: True)
        self.desk.login(Login(), self.ui)
        self.catalog = self.desk.catalog
        for row in self.site.initial_candidates:
            self.desk.keep(row)

    def test_original_catalog_and_two_classes(self):
        config = self.desk.snapshot
        self.assertEqual((config.term_id, config.term, config.category), (TERM, "2032 春季", "自由选修"))
        self.assertEqual(len(self.site.rows), 64)
        self.assertEqual(len(self.catalog.available(page=2, rows=50).rows), 14)
        self.assertEqual([row["kcrwdm"] for row in self.desk.selected()], ["T-303", "T-304", "T-317"])
        first, second = self.desk.search("星港", 1).rows
        self.assertEqual((first["kcrwdm"], second["kcrwdm"]), ("T-301", "T-305"))
        self.assertEqual((first["jxbrs"], first["pkrs"]), (34, 36))
        self.assertTrue(seat_opportunity(first))
        self.assertFalse(seat_opportunity(second))
        self.assertEqual(first["kcptdm"], "D-501")

    def test_calendar_slots_and_indeterminate_schedules(self):
        first, second = map(self.catalog.calendar, ("T-301", "T-302"))
        self.assertEqual(first.state, State.COMPLETE)
        self.assertEqual(first.meetings[0].start.isoformat(), "2032-03-09T16:00:00")
        self.assertEqual(first.meetings[-1].sknrjj, "期末展示")
        common = compare(first, second)
        self.assertEqual(common.overlaps, tuple((w, 2, p) for w in range(4, 11) for p in (7, 8)))
        odd, even = map(self.catalog.calendar, ("T-317", "T-318"))
        self.assertEqual(compare(odd, even).verdict, Verdict.SEPARATE)
        partial = self.catalog.calendar("T-313")
        self.assertEqual(partial.state, State.PARTIAL)
        self.assertEqual(len(partial.meetings), 8)
        self.assertTrue(self.catalog.calendar("T-316").empty_grid)
        self.assertEqual(len(self.catalog.calendar("T-314").meetings), 12)

    def test_refusal_verification_and_drop(self):
        course = self.desk.selected()[0]
        self.site.case = "reject"
        self.assertFalse(self.desk.drop(course, self.ui).verified)
        self.assertIn("当前不在退选时间内", self.ui.summary())
        self.assertIn(course, self.desk.selected())
        self.site.case = "verify"
        self.assertEqual(self.desk.submit("T-301", None, self.ui), Outcome.STOPPED)
        self.assertIn("人工验证", self.ui.summary())
        self.site.case = "ok"
        self.assertTrue(self.desk.drop(course, self.ui).verified)
        self.assertNotIn(course, self.desk.selected())
        self.assertEqual(self.site.writes, 1)
        self.assertEqual(self.site.drops, 2)
        self.assertEqual(len(WebSchool().chosen), 3)

    def test_slow_read_can_stop_and_other_read_scenarios(self):
        self.site.case = "slow"
        self.site.stop_event.set()
        with self.assertRaisesRegex(ClientError, "停止读取"):
            self.catalog.available()
        self.site.case = "readfail"
        with self.assertRaisesRegex(ClientError, "超时"):
            self.catalog.available()
        self.site.case = "empty"
        self.assertEqual(self.catalog.available().total, 0)
        self.site.case = "partial"
        self.assertIsNone(self.catalog.available().target("T-304")["jxbrs"])
        self.site.case = "ok"
        self.assertEqual(self.catalog.available().target("T-304")["jxbrs"], 21)

    def test_config_controls_use_real_permission_branch(self):
        self.site.can_drop, self.site.weighted = None, True
        snapshot = self.desk.refresh()
        self.assertIsNone(snapshot.can_drop)
        self.assertTrue(snapshot.weighted)
        self.site.can_drop = False
        with self.assertRaisesRegex(ClientError, "当前不允许退选"):
            self.desk.drop(self.desk.selected()[0], self.ui)
        self.assertEqual(self.site.drops, 0)

    def test_web_demo_data_are_separate_from_cli_and_real_cache(self):
        self.desk.search("", 1)
        self.desk.board.toggle(self.site.initial_watched[0])
        self.catalog.calendar("T-301")
        folder = self.data_dir / "demo" / "web" / TERM
        stored = list(folder.rglob("*.json"))
        self.assertEqual(len(stored), 3)
        self.assertFalse(list(self.cache_dir.rglob("*")))
        self.assertTrue(all(self.site.sid not in path.read_text("utf-8") for path in stored))
        other = Desk("demo", Timeouts())
        self.addCleanup(other.close)
        other.login(Login(), self.ui)
        self.assertFalse(other.board.watched)
        self.assertFalse(other.board.cache.load_page("", 1, 150))
        self.assertEqual(other.search("", 1).total, 117)

    def test_initial_watch_and_manual_release(self):
        rows = self.site.initial_watched
        keys = tuple(row["kcrwdm"] for row in rows)
        self.assertEqual(keys, ("T-301", "T-302", "T-312"))
        clock = 0
        group = GroupWatch(self.catalog, rows, seat_opportunity,
                           authorized_tasks=keys, monotonic=lambda: clock)
        self.addCleanup(group.stop)
        self.assertEqual(group.tick(self.ui).next_seconds, 5)
        self.assertEqual(list(group.pending), ["T-302", "T-312"])
        self.assertEqual(self.site.writes, 1)
        self.site.release("T-312")
        self.assertTrue(seat_opportunity(self.catalog.available().target("T-312")))
        # 新放出的班与第一门排课重叠，服务拒绝时应停止整组。
        clock = 5
        self.assertIsNone(group.tick(self.ui).next_seconds)
        self.assertEqual(self.site.writes, 2)
        self.assertNotIn("T-312", [r["kcrwdm"] for r in self.site.chosen])

    def test_unknown_batch_matches_prototype_and_resolves_without_replay(self):
        self.site.case = "unknown"
        board = self.desk.board
        with patch("htu_cli.web_demo.monotonic", return_value=100) as clock:
            with self.site.batch():
                report = board.batch(self.desk, board.group("全部"), self.ui, Event())
            self.assertEqual(board.outcomes, {
                "T-301": Outcome.ACK, "T-302": Outcome.FULL, "T-312": Outcome.FULL,
                "T-307": Outcome.REJECTED, "T-314": Outcome.UNKNOWN,
            })
            self.assertEqual(report.count("已跳过"), 1)
            self.assertEqual(report.count("未提交"), 2)
            self.assertEqual(board.state("T-314"), "待核对")
            self.assertEqual(self.site.writes, 5)
            clock.return_value = 107
            self.desk.selected()
            self.assertEqual(board.state("T-314"), "已选上")
            self.assertEqual(self.site.trace.count(("POST", ADD)), 5)

    def test_unknown_drop_only_disappears_after_delay(self):
        course = self.desk.selected()[0]
        self.site.case = "unknown"
        with patch("htu_cli.web_demo.monotonic", return_value=100) as clock:
            self.assertTrue(self.desk.drop(course, self.ui).unknown)
            self.assertIn(course, self.desk.selected())
            clock.return_value = 107
            self.assertNotIn(course, self.desk.selected())
        self.assertEqual(self.site.trace.count(("POST", DROP)), 1)
