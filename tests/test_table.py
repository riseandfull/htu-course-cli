"""验证课程表字段、分页和名额信号。只使用合成数据。"""

import secrets

from htu_cli.course_demo import CourseSchool, _json
from htu_cli.courses import Catalog, course_value, describe, seat_opportunity
from htu_cli.transport import Session
from tests import OfflineCase


class TableTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.site = CourseSchool()
        self.session = Session(self.site)
        self.session.import_cookie(self.site.cookie_header())
        self.addCleanup(self.session.clear)

    def test_columns_match_the_same_course_snapshot(self):
        row = {"kcmc": "模拟课程", "kcrwdm": "M998", "pkrs": 100, "jxbrs": "72",
               "sksj": "第2周 星期二 第09,10节\n", "xf": 2, "teaxm": "模拟教师",
               "kcflmc": "模拟分类", "kcdlmc": "模拟大类", "jxbmc": "测试班2", "zxs": 36}
        text = describe(self.session, row)
        for value in ("课程名称=模拟课程", "教学班=测试班2", "限选=100", "已选=72",
                      "学时=36", "教师=模拟教师", "课程分类=模拟分类", "课程大类=模拟大类",
                      "后续上课时间=第2周 星期二 第09,10节", "学分=2", "kcrwdm=M998"):
            self.assertIn(value, text)
        self.assertNotIn("剩余", text)
        self.assertNotIn("可用", text)
        self.assertNotIn("\n", text)

    def test_seat_signal_is_only_based_on_concrete_counts(self):
        for limit, used, expected in (
            (100, "72", True), ("70", 70, False), (80, "82", False),
            ("50", 0, True), (None, 70, None), (100, None, None), (100, "", None),
            (100, True, None), (100, -1, None), (100, "2.5", None), (100, "7\n", None),
        ):
            row = {"pkrs": limit, "jxbrs": used}
            self.assertIs(seat_opportunity(row), expected)
        self.assertEqual(course_value(self.session, {"jxbrs": 0}, "jxbrs"), "0")
        self.assertEqual(course_value(self.session, {"pkrs": ""}, "pkrs"), "未知")
        self.assertEqual(course_value(self.session, {"xf": 1.5}, "xf"), "1.5")

    def test_multiline_schedule_keeps_readable_content_and_hides_credentials(self):
        sid = secrets.token_hex(16)
        self.session.import_cookie(sid)
        row = {"sksj": "第1周 星期三\r\n" + sid + "\n第2周 星期五\n\x1b[31m\n"}
        text = course_value(self.session, row, "sksj")
        self.assertIn("第1周 星期三", text)
        self.assertIn("第2周 星期五", text)
        self.assertFalse(sid in text)
        self.assertFalse(any(c in text for c in "\n\r\x1b"))

    def test_demo_uses_observed_keys_across_pages(self):
        catalog = Catalog(self.session)
        self.assertEqual(len(catalog.available(page=3, rows=50).rows), 17)
        rows = catalog.available().rows
        self.assertTrue(any(seat_opportunity(row) is False for row in rows))
        self.assertTrue(seat_opportunity(rows[0]))
        self.assertTrue({"teaxm", "zxs", "kcflmc", "kcdlmc", "jxbrs", "pkrs"} <= rows[0].keys())
        self.assertTrue({"teaxm", "xf", "kcflmc", "jxbmc"} <= catalog.selected()[0].keys())

    def test_status_uses_server_labels_and_preserves_boolean_types(self):
        data = {"xkjdmc": ["甲", "乙"], "enableXkqz": False,
                "xkkz": {"xkjd": 2, "iscancel": True, "xnxqdm": "202602", "xnxqmc": "模拟学期"}}
        session = Session(lambda req: _json({"code": 0, "data": data}))
        self.addCleanup(session.clear)
        first = Catalog(session).config()
        self.assertEqual((first.term_id, first.term, first.phase), ("202602", "模拟学期", "乙"))
        self.assertIs(first.can_drop, True)
        self.assertIs(first.weighted, False)
        data.update(enableXkqz="false")
        data["xkkz"].update(xkjd=0, iscancel="1")
        other = Catalog(session).config()
        self.assertIsNone(other.can_drop)
        self.assertIsNone(other.weighted)
        self.assertEqual(other.phase, "")

    def test_desktop_columns_and_local_page_filter(self):
        try:
            from htu_cli.desktop import AVAILABLE, CHOSEN, HEADERS, filter_page
        except ImportError as exc:
            if exc.name in ("tkinter", "_tkinter"):
                self.skipTest("没有 Tk")
            raise
        self.assertTrue({"课程名称", "教学班", "学分", "学时", "教师", "限选", "已选", "课程分类",
                         "课程大类", "后续上课时间", "选课"} <= {HEADERS[k] for k in AVAILABLE})
        self.assertTrue({"intro", "calendar"}.isdisjoint(AVAILABLE + CHOSEN))
        self.assertTrue({"课程名称", "课程分类", "教学班", "学分", "教师", "退选"}
                        <= {HEADERS[k] for k in CHOSEN})
        page = Catalog(self.session).available(page=1, rows=50)
        for key in ("teaxm", "kcflmc", "jxbmc"):
            hits = filter_page(page.rows, key, page.rows[0][key])
            self.assertIn(page.rows[0], hits)
            self.assertTrue(all(row in page.rows for row in hits))
        self.assertEqual(len(self.site.trace), 1)
