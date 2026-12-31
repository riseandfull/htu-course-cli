"""会话保存均在 OfflineCase 隔离的临时目录内完成，不使用真实凭据。"""

import os
import secrets
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from htu_cli.auth import authenticate
from htu_cli.cookie_store import CookieStore
from htu_cli.demo import DemoUser, MockSchool, response
from htu_cli.transport import ClientError, Session

from . import OfflineCase


class CookieStoreTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.store = CookieStore()
        self.assertEqual(self.store.path, self.cache_dir / "login-cookie.txt")

    def test_login_and_restore_after_session_clear(self):
        for use_cookie in (False, True):
            with self.subTest(use_cookie=use_cookie):
                school = MockSchool("cookie" if use_cookie else "success")
                session = Session(school)
                ui = DemoUser(school, emit=lambda _: None)
                self.assertTrue(authenticate(session, ui, use_cookie=use_cookie))
                calls = len(school.trace)
                self.store.save(session)
                self.assertEqual(len(school.trace), calls)
                self.assertTrue(self.store.exists())
                self.assertTrue(self.store.path.read_bytes() == school.cookie_header().encode("ascii"))
                session.clear()
                with self.assertRaises(ClientError):
                    self.store.save(session)
                new = Session(school)
                new.import_cookie(CookieStore().load())
                self.assertTrue(new.config_cookie() == school.cookie_header())

    def test_save_matches_next_config_after_rotation(self):
        seen = []
        current = secrets.token_hex(16)
        extra = secrets.token_hex(4)

        def exchange(request):
            seen.append(request.get_header("Cookie"))
            reply = response()
            reply.headers["Set-Cookie"] = f"JSESSIONID={current}; Path=/new; Secure; HttpOnly"
            reply.headers["Set-Cookie"] = f"other={secrets.token_hex(4)}; Path=/other"
            reply.headers["Set-Cookie"] = f"gone={secrets.token_hex(4)}; Path=/; Max-Age=0"
            return reply

        session = Session(exchange)
        session.import_cookie(f"Cookie: JSESSIONID={secrets.token_hex(16)}; probe={extra}")
        session.read_public("config", {})
        self.store.save(session)
        self.assertEqual(len(seen), 1)
        saved = self.store.load()
        self.assertTrue(saved == f"JSESSIONID={current}; probe={extra}")
        session.read_public("config", {})
        restored = Session(exchange)
        restored.import_cookie(saved)
        restored.read_public("config", {})
        self.assertTrue(saved == seen[1] == seen[2])

    def test_read_old_format_and_normalize(self):
        sid = secrets.token_hex(16).upper()
        named = f"JSESSIONID={sid}"
        for raw in (sid, named, f"Cookie: {named}"):
            self.store.path.write_bytes(raw.encode("ascii"))
            self.assertTrue(self.store.load() == named)

    def test_delete_only_affects_cookie_file(self):
        store = CookieStore(self.cache_dir / "nested")
        self.assertFalse(store.exists())
        with self.assertRaises(ClientError):
            store.load()
        store.delete()
        session = Session(MockSchool())
        session.import_cookie(secrets.token_hex(16))
        store.save(session)
        nearby = store.path.with_name("live")
        nearby.mkdir()
        store.delete()
        store.delete()
        self.assertFalse(store.exists())
        self.assertTrue(nearby.is_dir())

    def test_invalid_file_is_rejected_without_printing_content(self):
        key = secrets.token_hex(16).encode("ascii")
        pair = b"JSESSIONID=" + key
        for data in (b"", b"JSESSIONID=", pair + b"\n", pair + b"\x00", pair + b"\xff",
                     pair + b"\r\nCookie: " + pair, pair + b"; " + pair, pair + b"; Path=/",
                     b"pwd=" + key, b"verifycode=" + key, pair * 3000):
            self.store.path.write_bytes(data)
            with self.assertRaises(ClientError) as error:
                self.store.load()
            self.assertEqual(str(error.exception), "无法读取已保存的 Cookie，请重新登录。")

    def test_missing_cookie_and_login_fields_are_not_saved(self):
        session = Session(MockSchool())
        with self.assertRaises(ClientError):
            self.store.save(session)
        session.import_cookie(f"JSESSIONID={secrets.token_hex(16)}; password={secrets.token_hex(8)}")
        with self.assertRaises(ClientError):
            self.store.save(session)
        self.assertFalse(self.store.exists())

    def test_failed_replace_keeps_old_file_and_cleans_temporary_file(self):
        old = secrets.token_hex(16).encode("ascii")
        self.store.path.write_bytes(old)
        session = Session(MockSchool())
        session.import_cookie(secrets.token_hex(16))
        with patch("htu_cli.cookie_store.os.replace", side_effect=OSError(old)):
            with self.assertRaises(ClientError) as error:
                self.store.save(session)
        self.assertTrue(old.decode("ascii") not in str(error.exception))
        self.assertTrue(self.store.path.read_bytes() == old)
        self.assertEqual(list(self.cache_dir.iterdir()), [self.store.path])

    def test_reparse_point_refused_for_file_and_directory(self):
        session = Session(MockSchool())
        session.import_cookie(secrets.token_hex(16))
        self.store.save(session)
        original = Path.lstat
        for target in (self.store.path, self.cache_dir):
            def metadata(path):
                info = original(path)
                if path == target:
                    return SimpleNamespace(st_mode=info.st_mode, st_nlink=1,
                                           st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return info
            with patch.object(Path, "lstat", metadata):
                self.assertFalse(self.store.exists())
                with self.assertRaises(ClientError):
                    self.store.save(session)
                with self.assertRaises(ClientError):
                    self.store.load()
                with self.assertRaises(ClientError):
                    self.store.delete()
            self.assertTrue(self.store.path.exists())

    def test_hard_link_refused(self):
        original = self.cache_dir / "other"
        original.write_bytes(secrets.token_hex(16).encode("ascii"))
        os.link(original, self.store.path)
        self.assertFalse(self.store.exists())
        with self.assertRaises(ClientError):
            self.store.load()
        with self.assertRaises(ClientError):
            self.store.delete()
        self.assertTrue(original.exists())
