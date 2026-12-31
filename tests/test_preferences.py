"""网页偏好只写入临时数据目录，不访问浏览器与教务服务。"""

import json
from unittest.mock import patch

from htu_cli.preferences import load_preferences, save_preferences
from htu_cli.transport import ClientError
from tests import OfflineCase


_SEARCH = "title t time weeks num st watch id credits hours cls mode grp loc act".split()
_MINE = "title t time weeks loc credits wd st num id hours cls mode grp".split()
_OTHER = {
    "watch": "title time num st recent watch".split(),
    "rec": "at title outcome reply".split(),
    "log": "at request kind st duration".split(),
    "net": "at verb endpoint http biz bytes duration".split(),
}


class PreferencesTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.path = self.data_dir / "preferences.json"
        self.default = {"theme": "sage", "cols": {}}

    def test_theme_and_views_roundtrip(self):
        self.assertEqual(load_preferences(), self.default)
        self.assertFalse(self.path.exists())
        for theme in ("sage", "sky", "peach"):
            prefs = {"theme": theme, "cols": {
                "search": {"order": [*_SEARCH[::-1], "candidate"], "hidden": ["time", "cls"]},
                "cand": {"order": _SEARCH, "hidden": _SEARCH[1:]},
                "mine": {"order": _MINE, "hidden": []},
            }}
            save_preferences(prefs)
            self.assertEqual(load_preferences(), prefs)
            self.assertEqual(json.loads(self.path.read_text("utf-8")), prefs)
        self.assertFalse(list(self.cache_dir.iterdir()))

    def test_invalid_keys_column_sets_and_duplicates_do_not_overwrite(self):
        save_preferences(self.default)
        bad_columns = [
            {"order": _MINE, "hidden": ["watch"]}, {"order": _SEARCH, "hidden": []},
            {"order": _MINE, "hidden": _MINE}, {"order": _MINE, "hidden": ["loc", "loc"]},
            {"order": _MINE, "hidden": [{}]}, {"order": _MINE, "hidden": "wd"},
            {"order": _MINE[:-1], "hidden": []}, {"order": _MINE[:-1] + ["t"], "hidden": []},
            {"order": _MINE, "hidden": [], "extra": 1}, None,
        ]
        for bad in ([], {}, {**self.default, "theme": "invalid"}, {**self.default, "secret": None},
                    {"theme": "peach", "cols": {"extra": {}}},
                    *({"theme": "sky", "cols": {"mine": spec}} for spec in bad_columns)):
            with self.assertRaises(ClientError):
                save_preferences(bad)
            self.assertEqual(load_preferences(), self.default)

    def test_watch_and_receipt_tabs_keep_independent_settings(self):
        prefs = {"theme": "sky", "cols": {
            page: {"order": names[::-1], "hidden": names[:1]} for page, names in _OTHER.items()
        }}
        save_preferences(prefs)
        saved = load_preferences()
        self.assertEqual(saved, prefs)
        saved["cols"]["log"]["order"].reverse()
        saved["cols"]["log"]["hidden"] = ["kind"]
        save_preferences(saved)
        self.assertEqual(load_preferences(), saved)
        for page in ("watch", "rec", "net"):
            self.assertEqual(saved["cols"][page], prefs["cols"][page])

    def test_watch_and_receipt_tabs_reject_invalid_columns(self):
        for page, names in _OTHER.items():
            for order, hidden in ((names[:-1], []), (names + ["intro", "cal"], []),
                                  (names, names), (names, ["candidate"])):
                with self.subTest(page=page, order=order, hidden=hidden):
                    with self.assertRaises(ClientError):
                        save_preferences({"theme": "sky", "cols": {page: {"order": order, "hidden": hidden}}})

    def test_damaged_or_duplicate_settings_fall_back(self):
        self.path.parent.mkdir(parents=True)
        for raw in (b"{", b"\xff", b'{"theme":"sky","theme":"sky","cols":{}}',
                    b'{"theme":"sky","cols":[]}', b" " * 16384 + b'{"theme":"sky","cols":{}}'):
            self.path.write_bytes(raw)
            self.assertEqual(load_preferences(), self.default)

    def test_failed_save_keeps_previous_settings(self):
        original = {"theme": "peach", "cols": {}}
        save_preferences(original)
        with patch("htu_cli.preferences.os.replace", side_effect=PermissionError):
            with self.assertRaises(ClientError):
                save_preferences(self.default)
        self.assertEqual(load_preferences(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
