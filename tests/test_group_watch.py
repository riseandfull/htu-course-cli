"""分组监控的内存演练。测试环境禁止 DNS 和套接字联网。"""

from datetime import timedelta
from unittest.mock import Mock
from urllib.parse import parse_qs

from htu_cli.course_demo import CourseSchool, _json
from htu_cli.courses import Catalog, seat_opportunity
from htu_cli.enroll import Outcome
from htu_cli.selection import END_EXCLUSIVE, START
from htu_cli.transport import ADD, PUBLIC, ClientError, Session
from htu_cli.watch import GroupWatch
from tests import OfflineCase


class GroupWatchTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.site = CourseSchool()
        self.requests = []
        self.submitted = []
        self.interceptor = lambda request: None
        self.ui = Mock()
        self.ui.ask.side_effect = self.fail
        self.ui.confirm_enrollment.side_effect = self.fail
        self.now = START
        self.elapsed = 0

        def exchange(request):
            path = request.selector
            self.requests.append(path)
            if path == ADD:
                self.submitted.append(parse_qs(request.data.decode("ascii"))["kcrwdm"][0])
            return self.interceptor(request) or self.site(request)

        self.session = Session(exchange, sleep=self.fail)
        self.session.import_cookie(self.site.cookie_header())
        self.addCleanup(self.session.clear)
        self.catalog = Catalog(self.session)
        self.catalog.config()
        self.requests.clear()

    def start(self, *numbers, auto=True):
        rows = [self.site.rows[index - 1] for index in numbers]
        tasks = tuple(row["kcrwdm"] for row in rows) if auto else None
        return GroupWatch(self.catalog, rows, seat_opportunity, authorized_tasks=tasks,
                          clock=lambda: self.now, monotonic=lambda: self.elapsed)

    def advance(self, seconds=5):
        self.elapsed += seconds
        self.now += timedelta(seconds=seconds)

    def test_approval_is_bound_to_order_and_unique_tasks(self):
        items = self.site.rows[:2]
        for rows, approved in (([], None), (items * 2, None), (items, ("M001",)),
                               (items, ("M002", "M001")), (items, ["M001", "M002"])):
            with self.assertRaises(ClientError):
                GroupWatch(self.catalog, rows, seat_opportunity, authorized_tasks=approved)
        self.assertFalse(self.requests)
        self.assertFalse(self.catalog.details.monitoring)

    def test_one_fresh_page_per_round_and_one_selected_list_for_multiple_writes(self):
        watch = self.start(3, 5, 2)
        watch.pending["M003"]["kcmc"] = "不可通过窗口修改授权"
        self.assertEqual(watch.tick(self.ui).next_seconds, 5)
        self.assertEqual(self.requests, [PUBLIC+"kxkc", PUBLIC+"yxkc", ADD, ADD])
        self.assertEqual(self.submitted, ["M003", "M002"])
        self.assertEqual([result for _, result, _ in watch.updates], [Outcome.ACK, None, Outcome.ACK])
        self.assertEqual([r["kcrwdm"] for r in watch.selected], ["M006", "M003", "M002"])
        self.assertIn("选课成功", watch.updates[0][2])
        self.assertEqual(list(watch.pending), ["M005"])
        self.assertTrue(watch.active)
        self.advance(4)
        self.assertEqual(watch.tick(self.ui).next_seconds, 1)
        self.assertFalse(watch.updates)
        self.advance(1)
        self.assertEqual(watch.tick(self.ui).next_seconds, 5)
        self.assertEqual((watch.polls, watch.submissions), (2, 2))
        self.assertIsNone(watch.selected)
        self.assertEqual(self.requests[-1], PUBLIC+"kxkc")
        self.site.rows[4]["jxbrs"] = "59"
        self.advance()
        self.assertIs(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.submitted, ["M003", "M002", "M005"])
        self.assertFalse(watch.active)
        self.assertFalse(watch.pending)
        self.assertFalse(self.catalog.details.monitoring)

    def test_race_lost_then_submit_only_still_pending_target(self):
        def lose_once(request):
            if request.selector == ADD and len(self.submitted) == 1:
                return _json({"code": -1, "data": False, "message": "名额已满"})
        self.interceptor = lose_once
        watch = self.start(2, 3)
        self.assertEqual(watch.tick(self.ui).next_seconds, 5)
        self.assertEqual([outcome for row, outcome, report in watch.updates], [Outcome.FULL, Outcome.ACK])
        self.assertEqual(list(watch.pending), ["M002"])
        self.advance()
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.submitted, ["M002", "M003", "M002"])
        self.assertEqual(self.requests, [PUBLIC+"kxkc", PUBLIC+"yxkc", ADD, ADD,
                                         PUBLIC+"kxkc", PUBLIC+"yxkc", ADD])

    def test_skip_selected_and_same_name_including_earlier_success_this_round(self):
        self.site.rows[0]["kcmc"] = self.site.chosen[0]["kcmc"]
        self.site.rows[2]["kcmc"] = self.site.rows[1]["kcmc"]
        watch = self.start(6, 1, 2, 3, 4)
        self.site.rows.pop(5)  # 本人已选在可选清单中不再出现
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.submitted, ["M002", "M004"])
        self.assertFalse(watch.pending)
        for i in (0, 1, 3):
            self.assertIsNone(watch.updates[i][1])
            self.assertIn("跳过", watch.updates[i][2])

    def test_notice_does_not_submit_or_read_selected(self):
        watch = self.start(1, 2, 5, auto=False)
        result = watch.tick(self.ui)
        self.assertIsNone(result.next_seconds)
        self.assertIn("仅提醒", result.message)
        self.assertEqual(self.requests, [PUBLIC+"kxkc"])
        self.assertFalse(watch.active)

    def test_pagination_is_complete_and_uses_one_pass(self):
        self.site.rows.extend(dict(self.site.rows[0], kcrwdm=f"M{i}", kcmc=f"模拟课程{i}")
                              for i in range(118, 303))
        watch = self.start(150, 151, 302)
        self.assertIs(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.requests, [PUBLIC+"kxkc"] * 3 + [PUBLIC+"yxkc"] + [ADD] * 3)
        self.assertEqual(self.submitted, ["M150", "M151", "M302"])
        self.assertEqual((watch.polls, watch.submissions), (1, 3))

    def test_any_invalid_target_stops_before_first_write(self):
        for changes in ({"jxbdm": "其他班"}, {"jxbrs": None}, {"kcrwdm": "M002"}, {"kcrwdm": "改号"}):
            with self.subTest(changes=changes):
                original = self.site.rows[2]
                watch = self.start(2, 3)
                self.site.rows[2] = dict(original, **changes)
                with self.assertRaises(ClientError):
                    watch.tick(self.ui)
                self.assertFalse(watch.active)
                self.assertFalse(self.submitted)
                self.site.rows[2] = original

    def test_changed_total_or_repeated_row_on_later_page_blocks_whole_group(self):
        self.site.rows.extend(dict(self.site.rows[0], kcrwdm=f"M{i}", kcmc=f"模拟课程{i}")
                              for i in range(118, 152))
        for number, row in ((152, self.site.rows[-1]), (151, self.site.rows[1])):
            def second_page(request):
                if request.selector == PUBLIC + "kxkc" and b"page=2" in request.data:
                    return _json({"rows": [row], "total": number})
            self.interceptor = second_page
            watch = self.start(1, 151)
            with self.assertRaises(ClientError):
                watch.tick(self.ui)
            self.assertFalse(watch.active)
            self.assertFalse(self.submitted)

    def test_indeterminate_selected_record_stops_before_first_submission(self):
        self.site.chosen = [{"kcmc": "未知任务"}]
        watch = self.start(1, 2)
        with self.assertRaisesRegex(ClientError, "已选清单"):
            watch.tick(self.ui)
        self.assertIsNone(watch.selected)
        self.assertFalse(watch.active)
        self.assertFalse(self.submitted)

    def test_new_monitor_does_not_replay_a_previously_unknown_write(self):
        self.site.case = "timeout-unknown"
        watch = self.start(1, 2)
        self.assertIs(watch.tick(self.ui).outcome, Outcome.UNKNOWN)
        self.site.case = "ok"
        another = self.start(2, 1)
        with self.assertRaisesRegex(ClientError, "结果未知"):
            another.tick(self.ui)
        self.assertFalse(another.active)
        self.assertEqual(self.submitted, ["M001"])

    def test_verification_warning_denial_and_uncertain_write_stop_every_task(self):
        for case, expected in (("captcha", Outcome.STOPPED), ("warning", Outcome.STOPPED),
                               ("negative", Outcome.REJECTED), ("timeout-unknown", Outcome.UNKNOWN),
                               ("timeout-present", Outcome.PRESENT), ("disconnect", Outcome.UNKNOWN)):
            with self.subTest(case=case):
                self.site.case = case
                self.site.chosen = self.site.rows[5:6]
                self.requests.clear()
                self.submitted.clear()
                self.session._finish_write("M002", "")
                watch = self.start(2, 3)
                self.assertIs(watch.tick(self.ui).outcome, expected)
                self.assertEqual(watch.updates[0][1], expected)
                self.assertTrue(watch.updates[0][2])
                self.assertFalse(watch.active)
                self.advance()
                self.assertIsNone(watch.tick(self.ui).next_seconds)
                self.assertEqual(self.submitted, ["M002"])
                checks = 2 if expected in (Outcome.UNKNOWN, Outcome.PRESENT) else 1
                self.assertEqual(self.requests.count(PUBLIC+"yxkc"), checks)

    def test_stop_during_duplicate_check_or_just_before_first_send(self):
        watch = self.start(2, 3)
        def cancel(request):
            if request.selector == PUBLIC + "yxkc":
                watch.stop()
        self.interceptor = cancel
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertFalse(self.submitted)
        self.interceptor = lambda request: None
        watch = self.start(2, 3)
        self.ui.tell.side_effect = lambda text: watch.stop() if text.startswith("正在提交") else None
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertFalse(self.submitted)

    def test_stop_during_write_keeps_response_and_cancels_rest(self):
        watch = self.start(1, 2, 3)
        def pause(request):
            if request.selector == ADD:
                watch.stop()
        self.interceptor = pause
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual(self.submitted, ["M001"])
        self.assertEqual(watch.updates[0][1], Outcome.ACK)
        self.assertEqual(list(watch.pending), ["M002", "M003"])

    def test_server_time_rejection_stops_group_and_preserves_message(self):
        self.now = START - timedelta(hours=1)
        def closed(request):
            if request.selector == ADD:
                return _json({"code": -1, "data": False, "message": "尚未到选课时间"})
        self.interceptor = closed
        watch = self.start(1, 2)
        self.assertIs(watch.tick(self.ui).outcome, Outcome.STOPPED)
        self.assertFalse(watch.active)
        self.assertIn("尚未到选课时间", watch.updates[0][2])
        self.advance(7200)
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual(self.submitted, ["M001"])

    def test_backoff_and_submission_ignore_local_calendar(self):
        self.now = START - timedelta(seconds=2)
        watch = self.start(1, 2)
        self.interceptor = Mock(side_effect=TimeoutError)
        self.assertEqual(watch.tick(self.ui).next_seconds, 5)
        self.advance()
        self.assertEqual(watch.tick(self.ui).next_seconds, 10)
        self.now = END_EXCLUSIVE
        self.assertEqual(watch.tick(self.ui).next_seconds, 10)
        self.assertEqual(self.requests, [PUBLIC+"kxkc"] * 2)
        self.advance(10)
        self.interceptor = lambda request: None
        self.assertIs(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.submitted, ["M001", "M002"])
        self.assertFalse(watch.active)
