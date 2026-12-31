"""在临时目录中验证旧版列设置的迁移与保存。"""

import json
from copy import deepcopy

from htu_cli.preferences import load_preferences, save_preferences
from htu_cli.transport import ClientError
from tests import OfflineCase


class PreferenceMigrationTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.data_dir.mkdir()
        self.path = self.data_dir / "preferences.json"
        old = "t watch id credits title weeks num st time hours cls mode grp loc act intro cal".split()
        mine = "title t time weeks loc credits wd st num id hours cls mode grp intro cal".split()
        self.legacy = {"theme": "peach", "cols": {
            "search": {"order": old, "hidden": ["watch", "st", "cls"]},
            "cand": {"order": old[::-1], "hidden": ["weeks"]},
            "mine": {"order": mine, "hidden": ["cal"]},
        }}

    def test_read_old_file_and_save_without_changing_other_columns(self):
        raw = json.dumps(self.legacy)
        self.path.write_text(raw, encoding="utf-8")
        expected = deepcopy(self.legacy)
        for view in expected["cols"].values():
            for key in ("order", "hidden"):
                view[key] = [col for col in view[key] if col not in ("intro", "cal")]
        expected["cols"]["search"]["order"].insert(1, "candidate")
        self.assertEqual(load_preferences(), expected)
        self.assertEqual(self.path.read_text("utf-8"), raw)
        save_preferences(load_preferences())
        self.assertEqual(json.loads(self.path.read_text("utf-8")), expected)
        self.assertEqual(load_preferences(), expected)
        self.assertFalse(list(self.cache_dir.iterdir()))

    def test_remove_retired_columns_keeps_custom_order_and_hidden_star(self):
        search = self.legacy["cols"]["search"]
        search["order"] = ["cal", *search["order"][:-2], "intro", "candidate"]
        search["hidden"] = ["candidate", "intro", "time", "cal", "loc"]
        save_preferences(self.legacy)
        prefs = load_preferences()
        self.assertEqual(prefs["cols"]["search"], {
            "order": "t watch id credits title weeks num st time hours cls mode grp loc act candidate".split(),
            "hidden": ["candidate", "time", "loc"],
        })
        self.assertEqual(prefs["theme"], "peach")
        for spec in prefs["cols"].values():
            self.assertTrue({"intro", "cal"}.isdisjoint(spec["order"] + spec["hidden"]))

    def test_only_retired_columns_visible_recovers_course_title(self):
        for visible in ({"intro"}, {"cal"}, {"intro", "cal"}):
            with self.subTest(visible=visible):
                for spec in self.legacy["cols"].values():
                    spec["hidden"] = [col for col in spec["order"] if col not in visible]
                save_preferences(self.legacy)
                prefs = load_preferences()
                self.assertEqual(prefs["theme"], "peach")
                for page, spec in prefs["cols"].items():
                    shown = set(spec["order"]) - set(spec["hidden"])
                    self.assertEqual(shown, {"title", "candidate"} if page == "search" else {"title"})
                save_preferences(prefs)
                self.assertEqual(load_preferences(), prefs)

    def test_older_page_can_save_and_newer_page_can_move_and_hide(self):
        original = deepcopy(self.legacy)
        save_preferences(self.legacy)
        self.assertEqual(original, self.legacy)
        prefs = load_preferences()
        search = prefs["cols"]["search"]
        self.assertEqual(search["order"][:3], ["t", "candidate", "watch"])
        self.assertNotIn("candidate", search["hidden"])
        search["order"].remove("candidate")
        search["order"].append("candidate")
        search["hidden"].append("candidate")
        save_preferences(prefs)
        self.assertEqual(load_preferences(), prefs)

    def test_incomplete_or_ambiguous_settings_are_not_migrated(self):
        for page, field, name in [
            ("search", "hidden", "candidate"), ("search", "order", "id"),
            ("search", "order", "unknown"), ("cand", "order", "candidate"),
            ("mine", "order", "candidate"),
        ]:
            with self.subTest(page=page, field=field, name=name):
                invalid = deepcopy(self.legacy)
                invalid["cols"][page][field].append(name)
                self.path.write_text(json.dumps(invalid), encoding="utf-8")
                self.assertEqual(load_preferences(), {"theme": "sage", "cols": {}})
                with self.assertRaises(ClientError):
                    save_preferences(invalid)

    def test_missing_columns_and_fully_hidden_legacy_table_are_invalid(self):
        spec = self.legacy["cols"]["search"]
        spec["hidden"] = spec["order"].copy()
        with self.assertRaises(ClientError):
            save_preferences(self.legacy)
        spec["hidden"] = []
        spec["order"].remove("watch")
        with self.assertRaises(ClientError):
            save_preferences(self.legacy)
