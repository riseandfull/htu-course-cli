"""手工推进虚拟时钟，验证持续监控、自动选课和停止规则。全程禁网。"""

from datetime import timedelta
from unittest.mock import Mock
from urllib.parse import parse_qs

from htu_cli.course_demo import CourseSchool, _json
from htu_cli.courses import Catalog, seat_opportunity
from htu_cli.demo import response
from htu_cli.enroll import Outcome
from htu_cli.selection import END_EXCLUSIVE, START
from htu_cli.transport import ADD, PUBLIC, ClientError, Session
from htu_cli.watch import Watch, _Consent
from tests import OfflineCase


class WatchTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.school = CourseSchool()
        self.target = self.school.rows[1].copy()
        self.task = self.target["kcrwdm"]
        self.inputs = []
        self.ui = Mock()
        self.ui.ask.side_effect = self.fail
        self.now = START
        self.elapsed = 0
        self.interceptor = lambda req: None

        def exchange(req):
            self.inputs.append((req.selector, parse_qs(req.data.decode("ascii"))))
            return self.interceptor(req) or self.school(req)

        self.session = Session(exchange, sleep=self.fail, monotonic=self.school.monotonic)
        self.session.import_cookie(self.school.cookie_header())
        self.addCleanup(self.session.clear)
        self.catalog = Catalog(self.session)

    def start(self, eligible=True, *, auto=True, interval=120):
        return Watch(self.catalog, self.target,
                     eligible if callable(eligible) else lambda row: eligible,
                     interval=interval, authorized_task=self.task if auto else None,
                     clock=lambda: self.now, monotonic=lambda: self.elapsed)

    def test_direct_requires_explicit_authorization(self):
        with self.assertRaisesRegex(ClientError, "授权"):
            Watch(self.catalog, self.target, seat_opportunity, direct=True)
        self.assertFalse(self.inputs)
        self.assertFalse(self.catalog.details.monitoring)

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)
        self.elapsed += seconds

    def paths(self):
        return [path for path, form in self.inputs]

    def test_minimum_delay_and_a_day_without_catching_up(self):
        for interval in (0, -60, 4, 60.0, True):
            with self.assertRaises(ClientError):
                self.start(False, interval=interval)
        watch = self.start(False, interval=60)
        self.assertFalse(self.inputs)
        self.assertEqual(watch.tick(self.ui).next_seconds, 60)
        self.advance(59.3)
        self.assertEqual(watch.tick(self.ui).next_seconds, 1)
        self.assertEqual(len(self.inputs), 1)
        self.advance(24*3600)
        self.assertEqual(watch.tick(self.ui).next_seconds, 60)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] * 2)
        self.assertEqual(self.inputs[0][1]["searchValue"], [self.target["kcmc"]])
        self.assertEqual(self.inputs[0][1]["searchKey"], ["kcmc"])
        self.assertEqual(self.school.writes, 0)
        watch.stop()
        self.advance(120)
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual(len(self.inputs), 2)

    def test_demo_release_wait_full_then_success_without_second_authorization(self):
        self.catalog.config()
        row = self.catalog.available("缓释").target("M010")
        self.assertFalse(seat_opportunity(row))
        watch = Watch(self.catalog, row, seat_opportunity, authorized_task="M010",
                      clock=lambda: self.now, monotonic=lambda: self.elapsed)
        self.inputs.clear()
        self.assertEqual(watch.tick(self.ui).next_seconds, 5)
        self.assertEqual(watch.submissions, 0)
        self.advance(5)
        self.assertIn("名额已满", watch.tick(self.ui).message)
        self.assertEqual(watch.submissions, 1)
        self.advance(5)
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertFalse(watch.active)
        self.assertEqual((watch.polls, watch.submissions), (3, 2))
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] + [PUBLIC+"kxkc", PUBLIC+"yxkc", ADD] * 2)
        self.assertEqual(self.school.chosen[-1]["kcrwdm"], "M010")
        self.ui.confirm_enrollment.assert_not_called()

    def test_notice_only_stops_without_write_even_when_eligible(self):
        watch = self.start(auto=False)
        result = watch.tick(self.ui)
        self.assertIsNone(result.next_seconds)
        self.assertIsNone(result.outcome)
        self.assertEqual(result.row["kcrwdm"], self.task)
        self.assertFalse(watch.active)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"])

    def test_full_day_at_two_minute_intervals_and_one_late_opportunity(self):
        watch = self.start(lambda row: self.elapsed >= 86400)
        for _ in range(720):
            self.assertEqual(watch.tick(self.ui).next_seconds, 120)
            self.advance(120)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] * 720)
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.school.writes, 1)

    def test_same_watch_must_not_poll_concurrently(self):
        watch = self.start(False)
        def reenter(request):
            with self.assertRaises(ClientError):
                watch.tick(self.ui)
        self.interceptor = reenter
        self.assertEqual(watch.tick(self.ui).next_seconds, 120)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"])

    def test_exact_user_authorization_required(self):
        for value in ("", "确认选课 M002", self.task + " ", "M001", True, 1):
            with self.assertRaises(ClientError):
                Watch(self.catalog, self.target, lambda row: True, authorized_task=value)
        self.assertFalse(self.inputs)

    def test_consent_only_confirms_bound_task_once_and_never_answers_prompts(self):
        consent = _Consent(self.ui, self.task, lambda: None, self.session)
        self.assertIs(consent.confirm_enrollment(self.task), True)
        with self.assertRaises(ClientError):
            consent.confirm_enrollment(self.task)
        with self.assertRaises(ClientError):
            _Consent(self.ui, self.task, lambda: None, self.session).confirm_enrollment("M001")
        with self.assertRaises(ClientError):
            _Consent(self.ui, self.task, lambda: None, self.session).ask("继续提交？")
        self.ui.ask.assert_not_called()

    def test_no_local_date_gate_before_opening_or_after_scheduled_end(self):
        self.now = START - timedelta(minutes=1)
        watch = self.start(lambda row: self.elapsed >= 240)
        self.assertEqual(watch.tick(self.ui).next_seconds, 120)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"])
        self.advance(120)
        self.now = END_EXCLUSIVE - timedelta(seconds=1)
        self.assertEqual(watch.tick(self.ui).next_seconds, 120)
        self.advance(120)
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertEqual(self.school.writes, 1)
        self.assertFalse(watch.active)

    def test_server_time_refusal_is_shown_and_never_retried(self):
        self.now = START - timedelta(minutes=1)
        def closed(request):
            if request.selector == ADD:
                return _json({"code": -1, "data": False, "message": "当前非选课时间"})
        self.interceptor = closed
        watch = self.start()
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.STOPPED)
        self.assertTrue(any("当前非选课时间" in call.args[0] for call in self.ui.tell.call_args_list))
        self.assertEqual(self.paths(), [PUBLIC + "kxkc", PUBLIC + "config", PUBLIC + "yxkc", ADD])
        self.advance(3600)
        self.now = END_EXCLUSIVE
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertFalse(watch.active)
        self.assertEqual(self.paths().count(ADD), 1)

    def test_changed_duplicate_or_missing_target_is_terminal(self):
        for rows in ([], [self.target, self.target],
                     [dict(self.target, jxbdm="另一教学班")], [dict(self.target, kcmc="另一个名称")]):
            self.interceptor = lambda req: _json({"rows": rows, "total": len(rows)})
            watch = self.start()
            with self.assertRaises(ClientError):
                watch.tick(self.ui)
            self.assertFalse(watch.active)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] * 4)

    def test_unclear_eligibility_never_becomes_authorization(self):
        for unclear in (None, "是", 1):
            watch = self.start(unclear)
            with self.assertRaises(ClientError):
                watch.tick(self.ui)
            self.assertFalse(watch.active)
        self.assertEqual(self.school.writes, 0)

    def test_ordinary_mode_and_term_must_be_explicit_before_auto_submit(self):
        for data in (
            {}, {"xkkz": {"xnxqdm": "202602"}},
            {"enableXkqz": False},
            {"enableXkqz": False, "xkkz": {"xnxqdm": "202601"}},
            {"enableXkqz": True, "xkkz": {"xnxqdm": "202602"}},
            {"enableXkqz": "false", "xkkz": {"xnxqdm": "202602"}},
        ):
            with self.subTest(data=data):
                self.inputs.clear()
                self.catalog.snapshot = None
                def intercept(req):
                    if req.selector == PUBLIC + "config":
                        return _json({"code": 0, "data": data})
                self.interceptor = intercept
                watch = self.start()
                with self.assertRaisesRegex(ClientError, "学期|权重|普通模式"):
                    watch.tick(self.ui)
                self.assertFalse(watch.active)
                self.assertEqual(self.paths(), [PUBLIC + "kxkc", PUBLIC + "config"])
                self.assertFalse(self.session.add_attempted)

    def test_only_original_target_once_after_release_and_fresh_check(self):
        can_try = Mock(side_effect=[False, True])
        watch = self.start(can_try)
        self.target["kcrwdm"] = "M001"
        self.assertEqual(watch.tick(self.ui).next_seconds, 120)
        self.advance(120)
        result = watch.tick(self.ui)
        self.assertEqual(result.outcome, Outcome.ACK)
        self.assertFalse(watch.active)
        self.assertEqual(watch.task, self.task)
        self.assertIsNone(result.next_seconds)
        self.advance(120)
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] * 2 + [
            PUBLIC + "config", PUBLIC + "yxkc", ADD])
        self.assertEqual(self.inputs[-1][1], {
            "kcrwdm": [self.task], "kcmc": [self.target["kcmc"]], "qz": ["-1"], "hlct": ["0"]})
        self.assertEqual(self.school.writes, 1)
        self.ui.ask.assert_not_called()

    def test_full_after_availability_rechecks_every_five_seconds_until_success(self):
        self.catalog.config()
        self.inputs.clear()
        messages = ["该教学班名额已满", "选课失败：人数已达到上限！", "课程已选满"]
        def respond(request):
            if request.selector == ADD and messages:
                return _json({"code": -1, "message": messages.pop(0), "data": False})
        self.interceptor = respond
        watch = Watch(self.catalog, self.target, lambda row: True, authorized_task=self.task,
                      clock=lambda: self.now, monotonic=lambda: self.elapsed)
        for count in range(1, 4):
            result = watch.tick(self.ui)
            self.assertTrue(watch.active)
            self.assertEqual(result.next_seconds, 5)
            self.assertEqual(watch.submissions, count)
            self.assertEqual(watch.polls, count)
            self.assertEqual(self.session.write_state(self.task), "")
            self.advance(4)
            self.assertEqual(watch.tick(self.ui).next_seconds, 1)
            self.advance(1)
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertFalse(watch.active)
        self.assertFalse(self.catalog.details.monitoring)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc", PUBLIC + "yxkc", ADD] * 4)
        self.assertEqual(self.session.write_state(self.task), "selected")
        self.ui.confirm_enrollment.assert_not_called()

    def test_repeated_races_continue_until_user_cancels(self):
        self.catalog.config()
        self.inputs.clear()
        def full(request):
            if request.selector == ADD:
                return _json({"code": -1, "message": "选课人数已满", "data": False})
        self.interceptor = full
        watch = self.start(seat_opportunity, interval=5)
        for _ in range(100):
            self.assertEqual(watch.tick(self.ui).next_seconds, 5)
            self.advance(5)
        self.assertTrue(watch.active)
        watch.stop()
        self.advance(3600)
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual((watch.polls, watch.submissions), (100, 100))
        self.assertEqual(self.paths(), [PUBLIC+"kxkc", PUBLIC+"yxkc", ADD] * 100)
        self.ui.confirm_enrollment.assert_not_called()

    def test_ambiguous_or_warning_full_response_is_not_repeated(self):
        for code, data, text in ((-412, None, "已满"), (-1, True, "选课人数已满"),
                                 (-1, {}, "名额已满"), (-1, [], "该教学班名额已满"),
                                 (-1, False, "名额已满，确认继续吗？"), (-1, False, "本学期学分已满")):
            with self.subTest(code=code, text=text):
                self.inputs.clear()
                def respond(request):
                    if request.selector == ADD:
                        return _json({"code": code, "data": data, "message": text})
                self.interceptor = respond
                watch = self.start(interval=5)
                self.assertEqual(watch.tick(self.ui).outcome, Outcome.STOPPED)
                self.advance(5)
                self.assertIsNone(watch.tick(self.ui).next_seconds)
                self.assertEqual(self.paths().count(ADD), 1)

    def test_stop_during_duplicate_check_revokes_authorization(self):
        watch = self.start()
        def stop_on_read(request):
            if request.selector == PUBLIC + "yxkc":
                watch.stop()
        self.interceptor = stop_on_read
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertFalse(watch.active)
        self.assertEqual(self.paths()[-1], PUBLIC + "yxkc")
        self.assertFalse(self.session.add_attempted)

    def test_previous_enrollment_must_not_be_repeated(self):
        self.school.chosen.append(self.target)
        watch = self.start()
        with self.assertRaisesRegex(ClientError, "已选"):
            watch.tick(self.ui)
        self.assertFalse(watch.active)
        self.assertEqual(self.school.writes, 0)

    def test_another_task_does_not_disable_watch_backoff_or_one_shot_authorization(self):
        self.session._add_once("M001", "《大学》精读", "-1")
        self.interceptor = Mock(side_effect=TimeoutError)
        watch = self.start()
        self.assertEqual(watch.tick(self.ui).next_seconds, 120)
        self.advance(120)
        self.interceptor = lambda req: None
        self.assertEqual(watch.tick(self.ui).outcome, Outcome.ACK)
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual(self.session.add_count, 2)
        self.assertEqual(self.session.write_state("M001"), "unknown")
        self.assertEqual(self.session.write_state(self.task), "selected")
        with self.assertRaisesRegex(ClientError, "该课程已选"):
            self.start().tick(self.ui)
        self.assertEqual(self.paths().count(ADD), 2)

    def test_manual_stop_just_before_write_does_not_send(self):
        self.session._add_once("M001", "《大学》精读", "-1")
        watch = self.start()
        def stop_on_progress(text):
            if text.startswith("正在提交选课请求"):
                watch.stop()
        self.ui.tell.side_effect = stop_on_progress
        self.assertIsNone(watch.tick(self.ui).next_seconds)
        self.assertEqual(self.school.writes, 1)
        self.assertEqual(self.session.write_state(self.task), "")

    def test_halted_session_is_not_scheduled_to_resume_later(self):
        self.now = START - timedelta(hours=1)
        watch = self.start()
        self.session.clear()
        with self.assertRaises(ClientError):
            watch.tick(self.ui)
        self.assertFalse(watch.active)
        self.assertFalse(self.inputs)

    def test_timeout_and_verification_stop_with_no_replay(self):
        for case, expected in (("timeout-present", Outcome.PRESENT),
                               ("timeout-unknown", Outcome.UNKNOWN),
                               ("disconnect", Outcome.UNKNOWN), ("captcha", Outcome.STOPPED),
                               ("warning", Outcome.STOPPED), ("negative", Outcome.STOPPED)):
            with self.subTest(case=case):
                school = CourseSchool(case)
                session = Session(school, sleep=self.fail)
                session.import_cookie(school.cookie_header())
                self.addCleanup(session.clear)
                watch = Watch(Catalog(session), self.target, lambda row: True,
                              authorized_task=self.task, clock=lambda: START)
                self.assertEqual(watch.tick(self.ui).outcome, expected)
                self.assertFalse(watch.active)
                self.assertIsNone(watch.tick(self.ui).next_seconds)
                self.assertEqual(school.writes, 1)
                count = 2 if expected in (Outcome.PRESENT, Outcome.UNKNOWN) else 1
                self.assertEqual(school.trace.count(("POST", PUBLIC+"yxkc")), count)
                self.ui.ask.assert_not_called()

    def test_rate_limit_expired_or_broken_read_stops(self):
        for event in (response(429), response(302, location="/"), _json({"code": -401}),
                      ConnectionResetError()):
            with self.subTest(event=type(event).__name__):
                exchange = Mock(side_effect=[event])
                session = Session(exchange, sleep=self.fail)
                self.addCleanup(session.clear)
                watch = Watch(Catalog(session), self.target, lambda row: True,
                              authorized_task=self.task, clock=lambda: START)
                with self.assertRaises(ClientError):
                    watch.tick(self.ui)
                self.assertFalse(watch.active)
                self.assertIsNone(watch.tick(self.ui).next_seconds)
                self.assertEqual(exchange.call_count, 1)

    def test_only_two_read_timeouts_back_off_then_stop(self):
        self.interceptor = Mock(side_effect=TimeoutError)
        watch = self.start(interval=90)
        for i, delay in enumerate((90, 180), 1):
            result = watch.tick(self.ui)
            self.assertIn("超时", result.message)
            self.assertEqual(result.next_seconds, delay)
            self.advance(delay-1)
            self.assertEqual(watch.tick(self.ui).next_seconds, 1)
            self.assertEqual(len(self.inputs), i)
            self.advance(1)
        with self.assertRaisesRegex(ClientError, "超时"):
            watch.tick(self.ui)
        self.assertFalse(watch.active)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] * 3)

    def test_backoff_restarts_from_target_and_resets_after_complete_round(self):
        for path in ("config", "yxkc"):
            with self.subTest(path=path):
                self.inputs.clear()
                def intercept(req):
                    if req.selector == PUBLIC + path:
                        raise TimeoutError
                self.interceptor = intercept
                pause_round = self.elapsed + 120
                watch = self.start(lambda row: self.elapsed != pause_round)
                self.assertEqual(watch.tick(self.ui).next_seconds, 120)
                self.advance(120)
                n = len(self.inputs)
                self.assertEqual(watch.tick(self.ui).next_seconds, 120)
                self.assertEqual(self.paths()[n:], [PUBLIC + "kxkc"])
                self.advance(120)
                self.assertEqual(watch.tick(self.ui).next_seconds, 120)
                self.assertFalse(self.session.add_attempted)
                watch.stop()

    def test_read_backoff_is_independent_of_dates_and_ambiguous_errors_stop(self):
        self.now = END_EXCLUSIVE - timedelta(seconds=40)
        self.interceptor = Mock(side_effect=TimeoutError)
        watch = self.start()
        self.assertEqual(watch.tick(self.ui).next_seconds, 120)
        self.advance(120)
        self.interceptor = Mock(side_effect=ClientError("kxkc 查询超时，原因不明。"))
        with self.assertRaises(ClientError):
            watch.tick(self.ui)
        self.assertFalse(watch.active)
        self.assertEqual(self.paths(), [PUBLIC + "kxkc"] * 2)

    def test_reconciliation_timeout_must_not_restart_after_any_write(self):
        self.school.case = "timeout-unknown"
        def intercept(req):
            if req.selector == PUBLIC + "yxkc" and self.session.add_attempted:
                raise TimeoutError
        self.interceptor = intercept
        watch = self.start()
        result = watch.tick(self.ui)
        self.assertIsNone(result.next_seconds)
        self.assertEqual(result.outcome, Outcome.UNKNOWN)
        self.assertFalse(watch.active)
        self.assertEqual(self.school.writes, 1)
