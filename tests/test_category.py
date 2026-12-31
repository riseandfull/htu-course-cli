"""只使用合成卡片和配置验证选课类别识别，不请求未知类别。"""

from htu_cli.auth import CardHints, check_cards, run_session
from htu_cli.course_demo import CourseSchool, _json
from htu_cli.calendar import Calendar
from htu_cli.courses import CATEGORY_ID, Catalog
from htu_cli.demo import DemoUser, response
from htu_cli.transport import CARDS, PUBLIC, ClientError, Session
from tests import OfflineCase


class CategoryTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.site = CourseSchool()
        self.messages = []
        self.ui = DemoUser(self.site, self.messages.append)
        self.calls = []

    def session(self, exchange):
        def record(req):
            self.calls.append(req.selector)
            return exchange(req)
        session = Session(record)
        session.import_cookie(self.site.cookie_header())
        self.addCleanup(session.clear)
        return session

    def test_only_known_card_shape_and_numeric_codes(self):
        hints = CardHints()
        for link in ("02", "02", "003", "1", "", "０１", "01#x", "01&extra=1", "x", "123456789"):
            hints.feed(f'<a data-href="/xsxk.html?xklxdm={link}"></a>')
        hints.feed('<div data-href="https://invalid.example/xsxk.html?xklxdm=01"></div>')
        hints.feed('<div data-href="/xsxk.html?xklxdm=01" data-href="/xsxk.html?xklxdm=04"></div>')
        hints.feed('<script>const html = \'<div data-href="/xsxk.html?xklxdm=01">\';</script>')
        hints.feed('<div data-href></div>')
        hints.close()
        self.assertEqual(hints.categories, {"02", "003", "1"})
        self.assertFalse(hints.has_hint)

    def test_other_categories_are_reported_without_following_them(self):
        def cards(req):
            return response(body=('<div data-href="/xsxk.html?xklxdm=12"></div>'
                                  '<div data-href="/xsxk.html?xklxdm=02"></div>'
                                  f'<div data-href="/xsxk.html?xklxdm={self.site.sid}"></div>').encode())
        session = self.session(cards)
        with self.assertRaisesRegex(ClientError, "02、12.*未找到公共任选 01") as caught:
            run_session(session, self.ui, use_cookie=True, on_ready=self.fail)
        self.assertNotIn(self.site.sid, str(caught.exception))
        self.assertEqual(self.calls, [CARDS])
        self.assertTrue(session.halted)

    def test_primary_card_remains_usable_when_several_are_present(self):
        cards = b'<a data-href="/xsxk.html?xklxdm=04"></a><a data-href="/xsxk.html?xklxdm=01"></a>'
        session = self.session(lambda req: response(body=cards))
        self.assertTrue(check_cards(session, self.ui))
        self.assertIn("01、04", self.messages[0])
        self.assertFalse(session.halted)
        self.assertEqual(self.calls, [CARDS])

    def test_changed_category_invalidates_prior_session_before_any_course_request(self):
        for bad in ({"xklxdm": "03"}, {"xkkz": {"xklxdm": "02"}},
                    {"xklxdm": "01", "xkkz": {"xklxdm": "07"}},
                    {"xklxdm": "01", "xkkz": {"xklxdm": None}},
                    {"xklxdm": 1}, {"xklxdm": True}, {"xklxdm": self.site.sid}):
            self.calls.clear()
            def exchange(req):
                if len(self.calls) == 1:
                    return self.site(req)
                return _json({"code": 0, "data": bad})
            session = self.session(exchange)
            catalog = Catalog(session)
            snapshot = catalog.config()
            self.assertEqual(snapshot.category_id, CATEGORY_ID)
            self.assertEqual(snapshot.category, "公共任选")
            self.assertIn("公共任选", snapshot.summary)
            self.assertIn('data.xklxdm="01"', snapshot.fields)
            self.assertIn('data.xkkz.xklxdm="01"', snapshot.fields)
            self.assertTrue(catalog.details.cache.put("jxrl", "M001", Calendar.empty()))
            with self.assertRaisesRegex(ClientError, "选课类别不一致") as caught:
                catalog.config()
            self.assertNotIn(self.site.sid, str(caught.exception))
            self.assertTrue(session.halted and catalog.details.stopped)
            self.assertIsNone(catalog.snapshot)
            for action in (catalog.available, catalog.selected, lambda: catalog.calendar("M001"),
                           lambda: session.check_add("M001"), lambda: session.check_drop("M001")):
                with self.assertRaises(ClientError):
                    action()
            self.assertEqual(self.calls, [PUBLIC+"config"] * 2)

    def test_partial_config_and_safe_category_display(self):
        data = {}
        catalog = Catalog(self.session(lambda req: _json({"code": 0, "data": data})))
        snapshot = catalog.config()
        self.assertEqual((snapshot.category, snapshot.category_id), ("", ""))
        data.update(xkkz={"xklxdm": "01", "xklxmc": self.site.sid})
        snapshot = catalog.config()
        self.assertEqual(snapshot.category_id, "01")
        self.assertNotIn(self.site.sid, snapshot.summary)
        data.update(xklxdm="01", xkkz={"xklxmc": "公共任选（补选）"})
        self.assertIn("公共任选（补选）", catalog.config().summary)
        data.update(xkkz={"xklxmc": "类别\n错误"})
        self.assertEqual(catalog.config().category, "")
