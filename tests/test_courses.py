import io
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.parse import parse_qs

from htu_cli.__main__ import main
from htu_cli.calendar import State
from htu_cli.course_demo import CourseSchool, _json
from htu_cli.courses import Catalog, online, safe_text
from htu_cli.demo import response
from htu_cli.transport import CARDS, PUBLIC, ClientError, Session
from tests import OfflineCase


class CourseTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.site = CourseSchool()
        self.calls = []

        def record(request):
            self.calls.append((request.get_method(), request.selector, request.data))
            return self.site(request)
        self.session = Session(record)
        self.session.import_cookie(self.site.cookie_header())
        self.catalog = Catalog(self.session)

    def test_observed_posts_pagination_and_priority(self):
        self.catalog.config()
        page = self.catalog.available(rows=50)
        self.assertEqual((len(page.rows), page.total), (50, 117))
        self.assertEqual(page.rows[0]["kcrwdm"], "M002")
        self.assertEqual(len(self.catalog.selected()), 1)
        self.assertEqual(self.calls, [
            ("POST", PUBLIC + "config", b""),
            ("POST", PUBLIC + "kxkc", b"page=1&rows=50&sort=kcrwdm&order=asc"),
            ("POST", PUBLIC + "yxkc", b"sort=kcrwdm&order=asc"),
        ])
        self.assertEqual(len(self.catalog.available().rows), 117)
        self.assertEqual(len(self.catalog.available(page=3, rows=50).rows), 17)
        self.assertEqual(len(self.calls), 5)

    def test_explicit_online_labels_and_guided_online_courses(self):
        for field in ("sksj", "xmmc", "kcmc", "jxbmc"):
            for text in ("线上", "线上课", "线上课程", "线上 + 线下指导", "线上课＋线下指导",
                         "上课方式：线上课程+线下指导", "【线上】模拟课", "教学班（线上课）"):
                with self.subTest(field=field, text=text):
                    self.assertTrue(online({field: text}))
        for text in ("线下指导", "非线上课程+线下指导", "不是线上+线下指导", "不含线上课＋线下指导",
                     "并非【线上】模拟课", "线上营销导论", "线上课程设计", None):
            with self.subTest(text=text):
                self.assertFalse(online({"kcmc": text}))

    def test_only_confirmed_search_key_and_no_seat_inference(self):
        page = self.catalog.available(name="大学")
        self.assertEqual(page.total, 3)
        self.assertEqual(parse_qs(self.calls[-1][2].decode()), {
            "page": ["1"], "rows": ["150"], "sort": ["kcrwdm"], "order": ["asc"],
            "searchKey": ["kcmc"], "searchValue": ["大学"],
        })
        self.assertTrue(online({"sksj": "线上课程 ＋ 线下指导"}))
        self.assertFalse(online({"pkrs": 0, "sksj": "待定"}))
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(ClientError):
            self.session.read_public("add", {})

    def test_jxrl_cache_parameters(self):
        with patch("htu_cli.courses.time.time_ns", return_value=1800000000123456789):
            self.assertEqual(self.catalog.calendar("M001").state, State.COMPLETE)
        self.assertEqual(self.calls, [
            ("GET", CARDS + "jxrl?xnxqdm=202602&kcrwdm=M001&_=1800000000123", None),
        ])

    def test_retired_command_and_loader_are_rejected_before_any_io(self):
        with redirect_stderr(io.StringIO()), patch("htu_cli.course_commands.run") as run:
            for mode in ("courses", "mock"):
                with self.assertRaises(SystemExit) as rejected:
                    main([mode, "intro", "P001"])
                self.assertEqual(rejected.exception.code, 2)
            run.assert_not_called()
        with self.assertRaises(ClientError):
            self.catalog.details.read("kcjj", "P001")
        self.assertFalse(self.calls)

    def test_calendar_ignores_hidden_login_text_and_never_follows_urls(self):
        page = response(body=("<template>请重新登录</template><a href='/other'>title</a>"
                              "<script>g.datagrid({data:[]})</script>").encode())
        with patch.object(self.session, "read_public", return_value=page) as read:
            self.assertTrue(self.catalog.calendar("M001").empty_grid)
            self.assertEqual(read.call_count, 1)
        self.assertFalse(self.session.halted)
        self.assertFalse(self.site.sid in safe_text(self.session, self.site.sid))

    def test_malformed_lists_and_ambiguous_targets_stop(self):
        for obj in ({"rows": [], "code": -1}, {"rows": [], "total": 3}, {"rows": [None]}, {}):
            with patch.object(self.session, "read_public", return_value=_json(obj)):
                with self.assertRaises(ClientError):
                    self.catalog.selected()
        self.site.rows.append(self.site.rows[0])
        with self.assertRaises(ClientError):
            self.catalog.available().target("M001")

    def test_logged_out_json_stops_current_session_even_with_http_ok(self):
        with patch.object(self.session, "read_public", return_value=_json({"code": -401})):
            with self.assertRaisesRegex(ClientError, "重新登录"):
                self.catalog.selected()
        self.assertTrue(self.session.halted)
        with self.assertRaises(ClientError):
            self.catalog.config()
        self.assertFalse(self.calls)

    def test_live_cookie_status_once_and_reconciliation_without_config(self):
        for action, expected in (
            ("status", [("POST", PUBLIC + "config"), ("GET", CARDS)]),
            ("selected", [("GET", CARDS), ("POST", PUBLIC + "yxkc")]),
        ):
            site = CourseSchool()
            with (
                patch("htu_cli.course_commands.https_exchange", site),
                patch("htu_cli.course_commands.require_terminal"),
                patch("htu_cli.terminal.require_terminal"),
                patch("getpass.getpass", return_value=site.cookie_header()),
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(main(["courses", "--live", "--auth", "cookie", action]), 0)
            self.assertEqual(site.trace, expected)
            self.assertEqual(site.writes, 0)

    def test_invalid_calendar_html_is_not_clear(self):
        for bad in (response(302), response(body=b"<html>login</html>"), _json({"data": []})):
            with patch.object(self.session, "read_public", return_value=bad):
                self.assertEqual(self.catalog.calendar("M001").state, State.FAILED)

    def test_command_opt_in_and_mock_read_commands(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), patch("htu_cli.course_commands.https_exchange") as real:
            self.assertEqual(main(["courses", "list"]), 1)
            self.assertEqual(main(["mock", "list", "--name", "大学"]), 0)
            self.assertEqual(main(["mock", "selected"]), 0)
            self.assertEqual(main(["mock", "compare", "M001", "M002"]), 0)
            self.assertEqual(main(["mock", "compare", "M003", "M005"]), 1)
            self.assertFalse(real.called)
        self.assertIn("不立即释放", output.getvalue())
        self.assertIn("人工核对", output.getvalue())

    def test_password_flow_keeps_rotated_cookie_through_search(self):
        school = CourseSchool()
        school.scenario = "success"
        school.authorized = False
        output = io.StringIO()
        with (
            redirect_stdout(output), redirect_stderr(output),
            patch("htu_cli.course_commands.https_exchange", school),
            patch("htu_cli.course_commands.require_terminal"),
            patch("htu_cli.terminal.require_terminal"),
            patch("getpass.getpass", return_value=school.password),
            patch("builtins.input", return_value=school.account),
            patch("htu_cli.terminal.Terminal.captcha", lambda _, image: school.code),
        ):
            self.assertEqual(main(["courses", "--live", "list", "--name", "大学"]), 0)
        self.assertEqual(school.trace[-3:], [
            ("GET", CARDS), ("POST", PUBLIC + "config"), ("POST", PUBLIC + "kxkc"),
        ])
        self.assertEqual(school.writes, 0)
        self.assertFalse(any(v in output.getvalue() for v in (school.password, school.sid)))
