"""只使用合成会话、临时目录和内存教务服务验证检索快照与监控列表。"""

import hashlib
import json
from unittest.mock import patch

from htu_cli.board_cache import BoardCache
from htu_cli.course_demo import CourseSchool
from htu_cli.courses import Catalog, Page, online
from htu_cli.transport import Session
from tests import OfflineCase


class BoardCacheTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.school = CourseSchool()
        self.session = Session(self.school)
        self.session.import_cookie(self.school.cookie_header())
        self.addCleanup(self.session.clear)
        self.catalog = Catalog(self.session, demo=True)
        self.cache = self._board()
        self.folder = self.data_dir / "demo" / "202602" / "board-01"
        self.rows = [self.school.rows[1].copy(), self.school.rows[0].copy()]

    def _board(self, *, demo=True, term="202602", category="01"):
        return BoardCache(self.session, demo=demo, term=term, category=category)

    def test_live_snapshots_and_watches_use_different_directories(self):
        board = self._board(demo=False)
        self.assertFalse(board.has_watch_file())
        self.assertTrue(board.save_page("", 1, 50, Page(self.rows, 2)))
        self.assertTrue(board.save_watched(self.rows))
        self.assertTrue(board.has_watch_file())
        path = "live/202602/board-01"
        self.assertTrue((self.data_dir / path / "watched.json").is_file())
        self.assertFalse((self.cache_dir / path / "watched.json").exists())
        self.assertFalse(list(self.data_dir.rglob("page-*.json")))
        self.assertEqual(len(list((self.cache_dir / path).glob("page-*.json"))), 1)

    def test_watch_migration_is_validated_and_not_repeated_after_clearing(self):
        for demo, scope in [(False, "live"), (True, "demo")]:
            board = self._board(demo=demo)
            location = f"{scope}/202602/board-01/watched.json"
            current = self.data_dir / location
            old = self.cache_dir / location
            old.parent.mkdir(parents=True)
            old.write_bytes(b"{}")
            self.assertEqual(board.load_watched(), [])
            self.assertFalse(current.exists())
            self.assertTrue(board.save_watched(self.rows))
            old.write_bytes(current.read_bytes())
            current.unlink()
            self.assertTrue(board.has_watch_file())
            self.assertEqual(board.load_watched(), self.rows)
            self.assertTrue(old.exists() and current.exists())
            self.assertTrue(board.save_watched([]))
            self.assertTrue(board.has_watch_file())
            self.assertEqual(board.load_watched(), [])
            current.write_bytes(b"{")
            self.assertEqual(board.load_watched(), [])

    def test_web_demo_does_not_share_terminal_snapshots_or_watch_lists(self):
        web = BoardCache(self.session, demo=True, web_demo=True, term="202602")
        self.assertTrue(self.cache.save_watched(self.rows))
        self.assertTrue(self.cache.save_page("", 1, 50, Page(self.rows, 2)))
        self.assertFalse(web.has_watch_file())
        self.assertEqual(web.load_watched(), [])
        self.assertIsNone(web.load_page("", 1, 50))
        self.assertTrue(web.save_watched([]))
        self.assertTrue(web.has_watch_file())
        self.assertTrue(web.save_page("", 1, 50, Page([], 0)))
        self.assertEqual(len(list((self.data_dir / "demo/web/202602/board-01").glob("*.json"))), 2)
        self.assertFalse((self.cache_dir / "demo").exists())
        self.assertEqual(self.cache.load_watched(), self.rows)
        self.assertEqual(self.cache.load_page("", 1, 50)[0].total, 2)

    def test_round_trip_across_restarts_by_page_size_number_and_query(self):
        self.assertIsNone(self.cache.load_page(None, 1, 150))
        self.assertEqual(self.cache.load_watched(), [])
        cases = [("", 1, 150), ("", 1, 50), ("", 2, 50), ("", 3, 50),
                 ("大学", 1, 150), ("无对应课程", 1, 150)]
        pages = []
        for name, number, size in cases:
            page = self.catalog.available(name or None, number, size)
            pages.append(page)
            self.assertTrue(self.cache.save_page(name, number, size, page))
        self.school.trace.clear()
        for (name, number, size), page in zip(cases, pages):
            cached, stamp = self._board().load_page(name or None, number, size)
            self.assertEqual(cached, page)
            self.assertRegex(stamp, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        page, _ = self.cache.load_page(" 大学 ", 1, 150)
        self.assertTrue(online(page.rows[0]))
        self.assertIsNone(self.cache.load_page("大学", 1, 50))
        self.assertIsNone(self.cache.load_page("大学", 2, 150))
        self.assertFalse(self.school.trace)
        self.assertEqual(len(list(self.folder.glob("page-*.json"))), len(cases))
        self.assertFalse(any("无对应课程" in p.name + p.read_text("utf-8") for p in self.folder.iterdir()))

    def test_ordered_targets_no_authorization_personal_state_or_unknown_fields(self):
        row = dict(self.rows[0], selected=True, add={"code": 0}, auto=True, auth=self.school.sid,
                   token=self.school.sid, password=self.school.sid, result="模拟写入回执")
        self.assertTrue(self.cache.save_watched([row, self.rows[1]]))
        self.assertTrue(self.cache.save_page(None, 1, 50, Page([row], 1)))
        for p in self.folder.iterdir():
            body = p.read_text("utf-8")
            self.assertFalse(self.school.sid in body)
            self.assertNotIn("模拟写入回执", body)
        self.assertEqual(self._board().load_watched(), self.rows)
        self.assertEqual(self.cache.load_page("", 1, 50)[0].rows, self.rows[:1])
        self.assertTrue(self.cache.save_watched(self.rows[::-1]))
        self.assertEqual(self._board().load_watched(), self.rows[::-1])
        self.assertTrue(self.cache.save_watched([]))
        self.assertEqual(self._board().load_watched(), [])

    def test_namespaces_are_distinct_and_paths_cannot_escape(self):
        page = Page(self.rows, len(self.rows))
        self.assertTrue(self.cache.save_page(None, 1, 50, page))
        self.assertTrue(self.cache.save_watched(self.rows))
        for other in (self._board(demo=False), self._board(term="202701"), self._board(category="02")):
            self.assertIsNone(other.load_page("", 1, 50))
            self.assertEqual(other.load_watched(), [])
        for other in (self._board(term=""), self._board(term="../202602"),
                      self._board(category=".."), self._board(category="../x"), self._board(category="C:")):
            self.assertFalse(other.save_page("", 1, 50, page))
            self.assertFalse(other.save_watched(self.rows))
        for name, number, size in [(self.school.sid, 1, 50), (None, True, 50),
                                   ("", 0, 50), ("", 1, 99), ("", "2", 50)]:
            self.assertFalse(self.cache.save_page(name, number, size, page))
            self.assertIsNone(self.cache.load_page(name, number, size))

    def test_reject_secrets_malformed_fields_or_incomplete_responses_preserving_old_cache(self):
        page = Page(self.rows, 2)
        self.assertTrue(self.cache.save_page("", 1, 50, page))
        self.assertTrue(self.cache.save_watched(self.rows))
        for changes in ({"teaxm": self.school.sid}, {"kcmc": "<script>test</script>"},
                        {"kcrwdm": None}, {"jxbmc": {"name": "模拟班"}}, {"xf": float("nan")},
                        {"sksj": "第2周\n验证码=" + self.school.sid}, {"jxbrs": True}):
            invalid = dict(self.rows[0], **changes)
            self.assertFalse(self.cache.save_watched([invalid]))
            self.assertFalse(self.cache.save_page("", 1, 50, Page([invalid], 1)))
        self.assertFalse(self.cache.save_watched([self.rows[0]] * 2))
        self.assertFalse(self.cache.save_watched([dict(self.rows[0], jxbdm=None, jxbmc="")]))
        self.assertFalse(self.cache.save_page("", 1, 50, Page(self.rows, 3)))
        self.assertFalse(self.cache.save_page("", 1, 50, Page(self.rows, 1)))
        self.assertEqual(self.cache.load_page("", 1, 50)[0], page)
        self.assertEqual(self.cache.load_watched(), self.rows)

    def test_corrupted_or_modified_cache_is_not_used(self):
        self.assertTrue(self.cache.save_watched(self.rows))
        self.assertTrue(self.cache.save_page("", 1, 50, Page(self.rows, 2)))
        watch_file = self.folder / "watched.json"
        page_file, = self.folder.glob("page-*.json")
        original = watch_file.read_bytes()
        for raw in (b"{", b"[]", b"{}", b"\xff", b'{"k": 0,"k":1}',
                    original.replace(b"M002", b"M005"), b" " * (2 * 1024 * 1024 + 1)):
            watch_file.write_bytes(raw)
            self.assertEqual(self.cache.load_watched(), [])
        obj = json.loads(original)
        obj.pop("checksum")
        obj["rows"][0]["auto"] = True
        body = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        obj["checksum"] = hashlib.sha256(body).hexdigest()
        watch_file.write_text(json.dumps(obj), encoding="utf-8")
        self.assertEqual(self.cache.load_watched(), [])
        page_file.write_bytes(original)
        self.assertIsNone(self.cache.load_page(None, 1, 50))

    def test_failed_replacement_keeps_previous_complete_snapshot(self):
        self.assertTrue(self.cache.save_watched(self.rows))
        with patch("htu_cli.board_cache.os.replace", side_effect=OSError):
            self.assertFalse(self.cache.save_watched([]))
        self.assertEqual(self.cache.load_watched(), self.rows)
        self.assertFalse(list(self.folder.glob("*.tmp")))
