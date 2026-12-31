"""测试预读、会话隔离和网络次数。只使用临时目录和合成课程。"""

import secrets
import ssl
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from unittest.mock import Mock, patch

from htu_cli.calendar import State, Verdict, compare, parse_calendar
from htu_cli.course_demo import CourseSchool, _json, _calendar
from htu_cli.courses import Catalog, Page
from htu_cli.demo import response
from htu_cli.transport import CARDS, PUBLIC, ClientError, DetailCancelled, Session
from tests import OfflineCase


class DetailTests(OfflineCase):
    def catalog(self, exchange, *, demo=False):
        session = Session(exchange, sleep=self.fail)
        if isinstance(exchange, CourseSchool):
            session.import_cookie(exchange.cookie_header())
        self.addCleanup(session.clear)
        catalog = Catalog(session, demo=demo)
        loader = catalog.details
        loader.interval = 0
        loader.backoff = (0, 0)
        self.addCleanup(loader.stop)
        return catalog

    def finish(self, loader):
        loader._worker.join(timeout=4)
        self.assertFalse(loader.running)

    @staticmethod
    def click(loader, stop, action, *args):
        with loader.cancellable(stop):
            return action(*args)

    def test_cancel_foreground_drops_cookie_and_result_then_allows_new_click(self):
        entered, release, stop = Event(), Event(), Event()
        marker = secrets.token_hex(16)

        def slow(request):
            entered.set()
            self.assertTrue(release.wait(3))
            return response(body=b"late", cookie=marker)

        exchange = Mock(side_effect=slow)
        catalog = self.catalog(exchange)
        loader = catalog.details
        with ThreadPoolExecutor() as pool:
            work = pool.submit(self.click, loader, stop, catalog.calendar, "M001")
            try:
                self.assertTrue(entered.wait(2))
                loader.interrupt_background()
                self.assertFalse(exchange.call_args.args[0].detail.stopped.is_set())
                loader.cancel(stop)
                self.assertTrue(stop.is_set())
            finally:
                release.set()
            with self.assertRaises(DetailCancelled):
                work.result(timeout=2)
        self.assertFalse(catalog.session.halted)
        self.assertFalse(catalog.session.contains_cookie_value(marker))
        self.assertIsNone(loader.cache.get("jxrl", "M001"))
        self.assertEqual(exchange.call_count, 1)
        exchange.side_effect = [_calendar("M001")]
        self.assertEqual(self.click(loader, Event(), catalog.calendar, "M001").state, State.COMPLETE)
        self.assertEqual(exchange.call_count, 2)

    def test_cancel_same_key_wakes_foreground_even_with_blocked_prefetch(self):
        entered, shared, release, stop = Event(), Event(), Event(), Event()

        def slow(request):
            entered.set()
            self.assertTrue(release.wait(3))
            return _calendar("M001")

        exchange = Mock(side_effect=slow)
        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.start(Page([{"kcrwdm": "M001"}], 1))
        self.assertTrue(entered.wait(2))
        job = loader._loading["jxrl", "M001"]
        wait = job.ready.wait

        def waiting():
            shared.set()
            wait(3)

        with patch.object(job.ready, "wait", waiting), ThreadPoolExecutor() as pool:
            task = pool.submit(self.click, loader, stop, catalog.calendar, "M001")
            try:
                self.assertTrue(shared.wait(2))
                loader.cancel(stop)
                with self.assertRaises(DetailCancelled):
                    task.result(timeout=1)
                self.assertTrue(loader.running)
            finally:
                release.set()
        self.finish(loader)
        self.assertFalse(loader._loading)
        self.assertFalse(loader._active)
        self.assertEqual(exchange.call_count, 1)
        self.assertIsNone(loader.cache.get("jxrl", "M001"))

    def test_cancel_backoff_wakes_without_more_attempts_or_next_key(self):
        retry, stop = Event(), Event()
        exchange = Mock(return_value=response(503))
        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.backoff = (5, 5)
        wait = loader._wait

        def waiting(seconds, *, job=None):
            if seconds:
                retry.set()
            wait(seconds, job=job)

        with patch.object(loader, "_wait", waiting), ThreadPoolExecutor() as pool:
            task = pool.submit(self.click, loader, stop, catalog.calendar, "M001")
            self.assertTrue(retry.wait(2))
            loader.cancel(stop)
            with self.assertRaises(DetailCancelled):
                task.result(timeout=1)
        with self.assertRaises(DetailCancelled):
            self.click(loader, stop, catalog.calendar, "M002")
        self.assertEqual(exchange.call_count, 1)

    def test_cancel_joined_download_does_not_stop_other_prefetch_channel(self):
        first, calendar, finish_calendar = Event(), Event(), Event()

        def exchange(request):
            if "kcrwdm=M002&" in request.selector:
                first.set()
                self.assertTrue(request.detail.stopped.wait(3))
                return response(body=b"late")
            calendar.set()
            self.assertTrue(finish_calendar.wait(3))
            return _calendar("M001")

        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.start(Page([{"kcrwdm": "M002"}, {"kcrwdm": "M001"}], 2))
        try:
            self.assertTrue(first.wait(2))
            self.assertTrue(calendar.wait(2))
            job = loader._loading["jxrl", "M002"]
            stop = Event()
            def cancel_when_joined():
                loader.cancel(stop)
                return True
            with patch.object(job.ready, "wait", cancel_when_joined), self.assertRaises(DetailCancelled):
                self.click(loader, stop, catalog.calendar, "M002")
            self.assertFalse(loader._loading["jxrl", "M001"].request.stopped.is_set())
        finally:
            finish_calendar.set()
        self.finish(loader)
        self.assertFalse(catalog.session.halted)
        self.assertEqual((loader.done, loader.failed), (2, 1))
        self.assertIsNone(loader.cache.get("jxrl", "M002"))
        self.assertEqual(loader.cache.get("jxrl", "M001").state, State.COMPLETE)

    def test_interrupted_background_leaves_existing_cache_and_resumes_other_keys(self):
        entered, release = Event(), Event()
        paths = []
        lock = Lock()

        def exchange(request):
            path = request.selector.partition("?")[0]
            with lock:
                paths.append(path)
                if len(paths) == 2:
                    entered.set()
            if "kcrwdm=M3&" not in request.selector:
                self.assertTrue(release.wait(3))
                raise ssl.SSLError
            return _calendar("M003")

        catalog = self.catalog(exchange)
        loader = catalog.details
        self.assertTrue(loader.cache.put("jxrl", "M0", parse_calendar(_calendar("M001").body.decode())))
        loader.start(Page([{"kcrwdm": "M0"}, {"kcrwdm": "M1"}, {"kcrwdm": "M2"}, {"kcrwdm": "M3"}], 4))
        self.assertTrue(entered.wait(2))
        loader.paused = True
        loader.monitoring = True
        loader.interrupt_background()
        release.set()
        loader._worker.join(timeout=0.15)
        self.assertTrue(loader.running)
        loader.monitoring = False
        self.assertTrue(loader.paused)
        loader._worker.join(timeout=0.15)
        self.assertTrue(loader.running)
        self.assertEqual(paths, [CARDS + "jxrl"] * 2)
        loader.paused = False
        self.finish(loader)
        self.assertFalse(catalog.session.halted)
        self.assertEqual(paths, [CARDS + "jxrl"] * 3)
        self.assertEqual(loader.cache.get("jxrl", "M0").state, State.COMPLETE)
        self.assertIsNone(loader.cache.get("jxrl", "M1"))
        self.assertIsNone(loader.cache.get("jxrl", "M2"))
        self.assertEqual(loader.cache.get("jxrl", "M3").state, State.COMPLETE)
        self.assertEqual((loader.done, loader.total, loader.failed), (4, 4, 2))

    def test_two_active_detail_reads_stop_together_on_throttling(self):
        entered, cancelled = Event(), Event()

        def throttled(request):
            if "kcrwdm=M001&" in request.selector:
                entered.set()
                if request.detail.stopped.wait(3):
                    cancelled.set()
                return _calendar("M001")
            self.assertTrue(entered.wait(2))
            return response(429)

        exchange = Mock(side_effect=throttled)
        loader = self.catalog(exchange).details
        loader.start(Page([{"kcptdm": "P1", "kcrwdm": "M001"}, {"kcrwdm": "M002"}], 2))
        self.finish(loader)
        self.assertTrue(cancelled.is_set())
        self.assertTrue(loader.stopped)
        self.assertIn("服务器要求稍后再试", loader.error)
        self.assertEqual(exchange.call_count, 2)
        self.assertFalse(list(self.cache_dir.rglob("*.json")))

    def test_slow_prefetch_caps_parallelism_and_completes_independent_keys(self):
        two, release = Event(), Event()
        lock = Lock()
        active = peak = 0

        def exchange(request):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 2:
                    two.set()
            try:
                self.assertTrue(release.wait(3))
                if request.selector.startswith(CARDS + "jxrl?"):
                    return _calendar("M001")
                return response(body=b"ok")
            finally:
                with lock:
                    active -= 1

        loader = self.catalog(exchange).details
        loader.start(Page([{"kcptdm": f"P{x}", "kcrwdm": f"M{x}"} for x in range(8)], 8))
        try:
            self.assertTrue(two.wait(2))
        finally:
            release.set()
        self.finish(loader)
        self.assertEqual(peak, 2)
        self.assertEqual((loader.done, loader.failed, loader.total), (8, 0, 8))
        self.assertEqual(len(list(self.cache_dir.rglob("*.json"))), 8)
        self.assertFalse(loader._loading)

    def test_monitoring_alone_pauses_background_and_permits_explicit_reads(self):
        exchange = Mock(side_effect=[_calendar("M001"), _calendar("M002")])
        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.monitoring = True
        loader.start(Page([{"kcrwdm": "M002"}], 1))
        loader._worker.join(timeout=0.15)
        self.assertTrue(loader.running)
        self.assertEqual(self.click(loader, Event(), catalog.calendar, "M001").state, State.COMPLETE)
        loader.monitoring = False
        self.finish(loader)
        self.assertEqual(loader.cache.get("jxrl", "M002").state, State.COMPLETE)

    def test_snapshot_is_only_retained_after_success(self):
        exchange = Mock(side_effect=[_json({"code": 0, "data": {}}), response(500)])
        catalog = self.catalog(exchange)
        self.assertIsNone(catalog.snapshot)
        snapshot = catalog.config()
        self.assertIs(catalog.snapshot, snapshot)
        with self.assertRaises(ClientError):
            catalog.config()
        self.assertIsNone(catalog.snapshot)

    def test_prefetch_deduplicates_keys_and_fresh_session_uses_disk(self):
        site = CourseSchool()
        site.rows = site.rows[:3]
        site.rows[2]["kcptdm"] = site.rows[1]["kcptdm"]
        first = self.catalog(site, demo=True)
        first.details.start()
        self.finish(first.details)
        self.assertEqual((first.details.done, first.details.failed, first.details.total), (3, 0, 3))
        self.assertEqual(site.trace.count(("POST", PUBLIC + "kxkc")), 1)
        self.assertEqual(site.trace.count(("GET", CARDS + "kcjj")), 0)
        self.assertEqual(site.trace.count(("GET", CARDS + "jxrl")), 3)
        self.assertEqual(len(list((self.data_dir / "demo").rglob("*.json"))), 3)
        self.assertFalse((self.cache_dir / "demo").exists())
        first.session.clear()
        second = self.catalog(self.fail, demo=True)
        second.details.start(Page(site.rows, 3))
        self.finish(second.details)
        self.assertFalse(second.details.error)
        self.assertEqual(second.details.done, 3)
        self.assertEqual(compare(second.calendar("M001"), second.calendar("M002")).verdict,
                         Verdict.OVERLAP)
        self.assertFalse((self.cache_dir / "live").exists())

    def test_legacy_cache_migrates_and_only_changed_or_new_tasks_read_again(self):
        site = CourseSchool()
        original, extra = site.rows[:2]
        first = self.catalog(site)
        # 旧文件只有任务号，没有排课摘要。
        self.assertEqual(first.calendar("M001").meetings[0].week, 2)
        site.trace.clear()
        first.details.start(Page([original], 1), fresh=False)
        self.finish(first.details)
        self.assertFalse(site.trace)
        second = self.catalog(site)
        counts = dict(original, jxbrs=21, pkrs=50, sksj=original["sksj"].strip())
        second.details.start(Page([extra, counts], 2))
        self.finish(second.details)
        self.assertEqual(site.trace, [("GET", CARDS + "jxrl")])
        changed = dict(counts, sksj="第3周 星期二 第09,10节")
        exchange = Mock(return_value=_calendar("M003"))
        third = self.catalog(exchange)
        third.details.start(Page([changed, extra], 2))
        self.finish(third.details)
        self.assertEqual(third.calendar("M001").meetings[0].week, 3)
        self.assertEqual(third.calendar("M002").meetings[0].week, 2)
        self.assertEqual(exchange.call_count, 1)
        self.assertIn("kcrwdm=M001", exchange.call_args.args[0].selector)

    def test_refresh_while_downloading_keeps_only_latest_calendar(self):
        started, release = Event(), Event()
        def send(request):
            if not started.is_set():
                started.set()
                release.wait(3)
                return _calendar("M001")
            return _calendar("M003")
        exchange = Mock(side_effect=send)
        catalog = self.catalog(exchange)
        loader = catalog.details
        row = {"kcrwdm": "M001", "sksj": "第2周 星期二 第09,10节"}
        loader.start(Page([row], 1))
        try:
            self.assertTrue(started.wait(2))
            loader.start(Page([dict(row, jxbrs=10)], 1))
            loader.start(Page([dict(row, sksj="第3周 星期二 第09,10节")], 1))
        finally:
            release.set()
        self.finish(loader)
        self.assertEqual((loader.total, loader.done, loader.failed), (1, 1, 0))
        self.assertEqual(loader.cache.get("jxrl", "M001").meetings[0].week, 3)
        self.assertEqual(exchange.call_count, 2)

    def test_no_memory_fallback_when_disk_is_changed_or_removed(self):
        exchange = Mock(side_effect=[_calendar("M001"), _calendar("M003"), _calendar("M005")])
        catalog = self.catalog(exchange)
        self.assertEqual(catalog.calendar("M001").meetings[0].week, 2)
        path = self.cache_dir / "live/202602/jxrl/id-M001.json"
        path.write_bytes(b"broken")
        self.assertEqual(catalog.calendar("M001").meetings[0].week, 3)
        path.unlink()
        self.assertTrue(catalog.calendar("M001").empty_grid)
        self.assertEqual(exchange.call_count, 3)

    def test_terminal_background_checks_term_before_reading_details(self):
        site = CourseSchool()
        site.rows = site.rows[:1]
        loader = self.catalog(site).details
        loader.start()
        self.finish(loader)
        self.assertEqual(site.trace[:2], [("POST", PUBLIC + "config"), ("POST", PUBLIC + "kxkc")])
        self.assertCountEqual(site.trace[2:], [("GET", CARDS + "jxrl")])
        self.assertEqual((loader.done, loader.failed), (1, 0))
        self.assertEqual(site.writes, 0)

    def test_terminal_background_stops_if_term_is_unknown(self):
        site = CourseSchool()
        site.status_case = "missing"
        loader = self.catalog(site).details
        loader.start()
        self.finish(loader)
        self.assertEqual(site.trace, [("POST", PUBLIC + "config")])
        self.assertIn("学期", loader.error)

    def test_preload_list_failure_does_not_disable_manual_detail_reads(self):
        exchange = Mock(side_effect=[response(503), _calendar("M001")])
        catalog = self.catalog(exchange, demo=True)
        catalog.details.start()
        self.finish(catalog.details)
        self.assertTrue(catalog.details.error)
        self.assertFalse(catalog.session.halted)
        self.assertEqual(catalog.calendar("M001").state, State.COMPLETE)
        self.assertEqual(exchange.call_count, 2)

    def test_temporary_failure_then_success_and_no_nested_retry(self):
        exchange = Mock(side_effect=[TimeoutError, response(503), _calendar("M002")])
        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.backoff = (0.5, 1)
        with patch.object(loader, "_wait") as wait:
            self.assertEqual(catalog.calendar("M002").state, State.COMPLETE)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [0, 0.5, 1])
        self.assertEqual(catalog.calendar("M002").state, State.COMPLETE)
        self.assertEqual(exchange.call_count, 3)

    def test_three_failures_skip_item_then_continue_next_without_loops(self):
        for error in (ConnectionResetError, response(504), _json({"code": -1})):
            with self.subTest(error=type(error).__name__):
                def per_key(request):
                    if "kcrwdm=X&" in request.selector:
                        if error is ConnectionResetError:
                            raise error
                        return error
                    return _calendar("M002")
                exchange = Mock(side_effect=per_key)
                catalog = self.catalog(exchange)
                loader = catalog.details
                page = Page([{"kcrwdm": "X"}, {"kcrwdm": "X"}, {"kcrwdm": "Z"}], 3)
                loader.start(page)
                self.finish(loader)
                loader.start(page)
                self.assertFalse(loader.error)
                self.assertEqual((loader.done, loader.failed, loader.total), (2, 1, 2))
                self.assertEqual(exchange.call_count, 4)
                self.assertIsNone(loader.cache.get("jxrl", "X"))
                self.assertEqual(loader.cache.get("jxrl", "Z").state, State.COMPLETE)
                (self.cache_dir / "live/202602/jxrl/id-Z.json").unlink()

    def test_stop_immediately_on_session_error_throttling_and_tls(self):
        for error in (response(302), response(429), response(403), _json({"code": -401}),
                      response(body="<div>请重新登录</div>".encode()),
                      ssl.SSLCertVerificationError()):
            with self.subTest(error=type(error).__name__):
                exchange = Mock(side_effect=[error])
                catalog = self.catalog(exchange)
                loader = catalog.details
                loader.start(Page([{"kcrwdm": "M002"}], 1))
                self.finish(loader)
                self.assertEqual(exchange.call_count, 1)
                self.assertTrue(loader.error)
                self.assertTrue(catalog.session.halted)
                self.assertEqual(list(self.cache_dir.rglob("*.json")), [])

    def test_paused_work_and_manual_click_share_one_successful_download(self):
        site = CourseSchool()
        catalog = self.catalog(site)
        loader = catalog.details
        loader.paused = True
        loader.start(Page([site.rows[0]], 1))
        self.assertEqual(catalog.calendar("M001").state, State.COMPLETE)
        self.assertEqual(site.trace, [("GET", CARDS + "jxrl")])
        loader.paused = False
        self.finish(loader)
        self.assertEqual(site.trace, [("GET", CARDS + "jxrl")])
        self.assertEqual((loader.done, loader.failed), (1, 0))

    def test_click_while_retry_paused_shares_the_original_three_attempts(self):
        paused = Event()
        def exchange(request):
            loader.paused = True
            paused.set()
            return response(503)
        sender = Mock(side_effect=exchange)
        catalog = self.catalog(sender)
        loader = catalog.details
        loader.start(Page([{"kcrwdm": "M003"}], 1))
        self.assertTrue(paused.wait(2))
        self.assertEqual(sender.call_count, 1)
        # 日历接口用 FAILED 保留不可解析的响应。
        self.assertEqual(catalog.calendar("M003").state, State.FAILED)
        self.finish(loader)
        self.assertEqual(sender.call_count, 3)
        self.assertEqual((loader.done, loader.failed), (1, 1))
        self.assertFalse(loader._loading)
        self.assertIsNone(loader.cache.get("jxrl", "M003"))

    def test_error_fragment_followed_by_successful_empty_calendar(self):
        exchange = Mock(side_effect=[response(body="<div>系统异常</div>".encode()),
                                     response(body=b"<script>bad()</script>"),
                                     _calendar("M005")])
        catalog = self.catalog(exchange)
        self.assertTrue(catalog.calendar("M005").empty_grid)
        self.assertTrue(self.catalog(self.fail).calendar("M005").empty_grid)
        self.assertEqual(exchange.call_count, 3)

    def test_same_key_click_and_foreground_post_are_serialized(self):
        entered, release = Event(), Event()
        paths = []
        def exchange(request):
            path = request.selector.partition("?")[0]
            paths.append(path)
            if path == CARDS + "jxrl":
                entered.set()
                if not release.wait(3):
                    raise AssertionError
                return _calendar("M001")
            return _json({"rows": []})

        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.start(Page([{"kcrwdm": "M001"}], 1))
        self.assertTrue(entered.wait(2))
        with ThreadPoolExecutor(max_workers=2) as pool:
            calendar = pool.submit(catalog.calendar, "M001")
            selected = pool.submit(catalog.selected)
            try:
                self.assertFalse(selected.done())
                self.assertFalse(calendar.done())
                self.assertEqual(paths, [CARDS + "jxrl"])
            finally:
                release.set()
            self.assertEqual(selected.result(timeout=3), [])
            self.assertEqual(calendar.result(timeout=3).state, State.COMPLETE)
        self.finish(loader)
        self.assertEqual(paths, [CARDS + "jxrl", PUBLIC + "yxkc"])

    def test_logout_during_inflight_request_discards_response_and_cookie(self):
        entered, release = Event(), Event()
        marker = secrets.token_hex(16)
        def exchange(request):
            entered.set()
            release.wait(3)
            return response(body=b"<p>late</p>", cookie=marker)
        catalog = self.catalog(exchange)
        loader = catalog.details
        loader.start(Page([{"kcptdm": "P001", "kcrwdm": "M002"}], 1))
        self.assertTrue(entered.wait(2))
        loader.stop()
        catalog.session.clear()
        release.set()
        self.finish(loader)
        self.assertFalse(catalog.session.contains_cookie_value(marker))
        self.assertEqual(list(self.cache_dir.rglob("*.json")), [])

    def test_disk_error_is_not_a_network_failure(self):
        exchange = Mock(return_value=_calendar("M002"))
        catalog = self.catalog(exchange)
        with patch.object(catalog.details.cache, "put", return_value=False):
            self.assertEqual(catalog.calendar("M002").state, State.COMPLETE)
            catalog.details.start(Page([{"kcrwdm": "M002"}], 1))
            self.finish(catalog.details)
        self.assertEqual(exchange.call_count, 1)
        self.assertEqual(catalog.details.failed, 1)

    def test_explicit_empty_grid_is_cached_but_conflicts_require_review(self):
        site = CourseSchool()
        catalog = self.catalog(site)
        self.assertTrue(catalog.calendar("M005").empty_grid)
        calendar = self.catalog(self.fail).calendar("M005")
        self.assertEqual(calendar.state, State.UNKNOWN)
        self.assertEqual(compare(calendar, calendar).verdict, Verdict.REVIEW)
        self.assertEqual(site.trace, [("GET", CARDS + "jxrl")])

    def test_partial_is_not_cached_or_treated_as_complete(self):
        site = CourseSchool()
        catalog = self.catalog(site)
        self.assertEqual(catalog.calendar("M004").state, State.PARTIAL)
        self.assertIsNone(catalog.details.cache.get("jxrl", "M004"))
        self.assertEqual(site.trace, [("GET", CARDS + "jxrl")])

    def test_term_change_keeps_details_separate(self):
        exchange = Mock(side_effect=[_calendar("M001"), _json({"code": 0, "data": {
            "xkkz": {"xnxqdm": "202701"}}}), _calendar("M003")])
        catalog = self.catalog(exchange)
        self.assertEqual(catalog.calendar("M001").meetings[0].week, 2)
        catalog.config()
        self.assertEqual(catalog.calendar("M001").meetings[0].week, 3)
        self.assertIn("xnxqdm=202701", exchange.call_args.args[0].selector)
        self.assertEqual(len(list(self.cache_dir.rglob("id-M001.json"))), 2)
