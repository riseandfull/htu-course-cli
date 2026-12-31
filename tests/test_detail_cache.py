"""使用临时目录和模拟会话验证教学日历的磁盘缓存。"""

import json
import secrets
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from htu_cli.calendar import Calendar, State, Verdict, compare, parse_calendar
from htu_cli.detail_cache import DEFAULT_ROOT, DetailCache
from htu_cli.transport import Session
from tests import OfflineCase


def _calendar(**changes):
    row = dict(zc="2", xq=2, jcdm2="09,10", qssj="2027-03-0219:30:00",
               jssj="2027-03-02 21:10:00", kxh="02", xs=2, jxhjmc="模拟讲座",
               zdjxcdmc="模拟教室", pkrs=80, teaxms="模拟教师", jxbmc="模拟班", sknrjj="导论")
    row.update(changes)
    return parse_calendar("<script>g.datagrid({data:" + json.dumps([row]) + "})</script>")


class DetailCacheTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(TemporaryDirectory())) / "工具目录" / "cache"
        self.session = Session(self.fail)
        self.addCleanup(self.session.clear)
        self.cache = DetailCache(self.session, root=self.root)

    def test_file_based_hit_and_empty_calendar_are_distinct_from_miss(self):
        self.assertEqual(DEFAULT_ROOT, Path(__file__).resolve().parents[1] / "cache")
        self.assertIsNone(self.cache.get("jxrl", "M01"))
        self.assertFalse(self.root.exists())
        self.assertTrue(self.cache.put("jxrl", "M01", Calendar.empty()))
        other = DetailCache(Session(self.fail), root=self.root)
        self.assertEqual(other.get("jxrl", "M01"), Calendar.empty())
        self.assertTrue(other.put("jxrl", "M01", _calendar()))
        self.assertEqual(self.cache.get("jxrl", "M01"), _calendar())
        (self.root / "live/202602/jxrl/id-M01.json").unlink()
        self.assertIsNone(other.get("jxrl", "M01"))
        self.assertIsNone(self.cache.get("jxrl", "M01"))

    def test_isolated_by_mode_term_kind_and_id(self):
        self.assertTrue(self.cache.put("jxrl", 123, _calendar()))
        self.assertEqual(self.cache.get("jxrl", "123"), _calendar())
        self.assertIsNone(self.cache.get("jxrl", "0123"))
        self.assertIsNone(self.cache.get("kcjj", "123"))
        self.assertFalse(self.cache.put("kcjj", "123", _calendar()))
        for settings in (dict(demo=True), dict(term="202701")):
            other = DetailCache(self.session, root=self.root, **settings)
            self.assertIsNone(other.get("jxrl", 123))
            self.assertTrue(other.put("jxrl", "123", Calendar.empty()))
            self.assertEqual(self.cache.get("jxrl", 123), _calendar())

    def test_web_demo_and_terminal_demo_paths_are_distinct(self):
        terminal = DetailCache(self.session, demo=True)
        web = DetailCache(self.session, demo=True, web_demo=True)
        self.assertTrue(terminal.put("jxrl", "M1", _calendar()))
        self.assertIsNone(web.get("jxrl", "M1"))
        self.assertTrue(web.put("jxrl", "M1", Calendar.empty()))
        self.assertEqual(terminal.get("jxrl", "M1"), _calendar())
        self.assertTrue((self.data_dir / "demo/web/202602/jxrl/id-M1.json").is_file())
        self.assertFalse((self.cache_dir / "demo").exists())
        with self.assertRaises(ValueError):
            DetailCache(self.session, demo=False, web_demo=True)

    def test_calendar_round_trip_preserves_fields_but_discards_unrecognized_data(self):
        value = _calendar(extra="未识别字段")
        self.assertEqual(value.state, State.COMPLETE)
        self.assertTrue(self.cache.put("jxrl", "M01", value))
        raw = (self.root / "live/202602/jxrl/id-M01.json").read_text("utf-8")
        self.assertNotIn("未识别字段", raw)
        self.assertNotIn("<script", raw)
        loaded = DetailCache(Session(self.fail), root=self.root).get("jxrl", "M01")
        self.assertEqual(loaded, value)
        self.assertEqual(loaded.meetings[0].periods, {9, 10})
        self.assertEqual(loaded.meetings[0].start.minute, 30)

    def test_valid_empty_grid_persists_but_keeps_manual_review(self):
        value = parse_calendar("<script>g.datagrid({data:[]});</script>")
        self.assertTrue(value.empty_grid)
        self.assertEqual(value.state, State.UNKNOWN)
        self.assertTrue(self.cache.put("jxrl", "M005", value))
        other = DetailCache(Session(self.fail), root=self.root)
        loaded = other.get("jxrl", "M005")
        self.assertEqual(loaded, value)
        self.assertEqual(compare(loaded, _calendar()).verdict, Verdict.REVIEW)
        path = self.root / "live/202602/jxrl/id-M005.json"
        data = json.loads(path.read_text("utf-8"))
        self.assertEqual(data["value"], {"empty_grid": True})
        for invalid in ([], {}, {"empty_grid": 1}, {"empty_grid": False},
                        {"empty_grid": True, "data": []}):
            data["value"] = invalid
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIsNone(other.get("jxrl", "M005"))

    def test_missing_ambiguous_and_dynamic_grids_cannot_be_cached_as_empty(self):
        grid = "<script>g.datagrid({data:[]});</script>"
        for fragment in ("", "<section></section>", "[]", grid + grid,
                         "<script>g.datagrid({data:load()});</script>",
                         "<script>g.datagrid({data:[{}]});</script>"):
            value = parse_calendar(fragment)
            self.assertFalse(value.empty_grid)
            self.assertFalse(self.cache.put("jxrl", "M005", value))
        self.assertFalse(self.root.exists())

    def test_unconfirmed_calendars_are_never_saved(self):
        good = _calendar()
        for invalid in (Calendar(State.UNKNOWN), Calendar(State.COMPLETE), Calendar(State.FAILED),
                        _calendar(xq=1), _calendar(jcdm2="待定"), _calendar(jssj=None),
                        replace(good, empty_grid=True), Calendar(State.FAILED, empty_grid=True),
                        replace(good, meetings=(replace(good.meetings[0], start="待定"),))):
            self.assertFalse(self.cache.put("jxrl", "M01", invalid))
        self.assertFalse(self.root.exists())

    def test_rejects_credentials_hidden_messages_and_error_pages_before_creating_files(self):
        private = secrets.token_hex(9)
        self.session.import_cookie("JSESSIONID=" + private)
        self.assertFalse(self.cache.put("jxrl", private, _calendar()))
        for bad in (private, "正文" + private, "【内容可能包含敏感信息或控制字符，已隐藏】",
                    "https://invalid.example/", "令牌：" + private, "<script>void(0)</script>",
                    "未登录，请先登录", "HTTP 502", "服务器错误", '{"code":-401}', "隐藏\x1b"):
            self.assertFalse(self.cache.put("jxrl", "M01", bad))
        for field in ("teaxms", "zdjxcdmc", "sknrjj", "jxbmc"):
            self.assertFalse(self.cache.put("jxrl", "M01", _calendar(**{field: private})))
        self.assertFalse(self.root.exists())

    def test_corrupt_or_altered_data_is_a_miss(self):
        self.assertTrue(self.cache.put("jxrl", "M01", _calendar()))
        path = self.root / "live/202602/jxrl/id-M01.json"
        original = path.read_bytes()
        for data in (b"", b"\xff", b"{}", b"[]", b"{", b'"' + b"x" * 2_097_152 + b'"'):
            path.write_bytes(data)
            self.assertIsNone(self.cache.get("jxrl", "M01"))
        for change in ({"term": "202701"}, {"scope": "demo"}, {"key": "M02"},
                       {"version": 2}, {"value": []}, {"value": [{}]}, {"value": None}):
            path.write_text(json.dumps({**json.loads(original), **change}), encoding="utf-8")
            self.assertIsNone(self.cache.get("jxrl", "M01"))
        altered = json.loads(original)
        altered["value"][0]["xq"] = 1
        path.write_text(json.dumps(altered), encoding="utf-8")
        self.assertIsNone(self.cache.get("jxrl", "M01"))

    def test_invalid_paths_cannot_escape_the_cache(self):
        for term, kind, key in (("../", "jxrl", "M01"), ("202602", "../", "M01"),
                                ("202602", "add", "M01"), ("202602", "jxrl", r"..\outside"),
                                ("202602", "jxrl", "C:/test"), ("202602", "jxrl", "M01:stream")):
            cache = DetailCache(self.session, root=self.root, term=term)
            self.assertFalse(cache.put(kind, key, _calendar()))
            self.assertIsNone(cache.get(kind, key))
        self.assertFalse(self.root.parent.exists())

    def test_failed_replace_preserves_old_content_and_removes_temporary_file(self):
        self.assertTrue(self.cache.put("jxrl", "M01", _calendar()))
        with patch("htu_cli.detail_cache.os.replace", side_effect=PermissionError):
            self.assertFalse(self.cache.put("jxrl", "M01", Calendar.empty()))
        self.assertEqual(self.cache.get("jxrl", "M01"), _calendar())
        self.assertFalse(list(self.root.rglob("*.tmp")))
        with patch.object(Path, "open", side_effect=PermissionError):
            self.assertIsNone(self.cache.get("jxrl", "M01"))
