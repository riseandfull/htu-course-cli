"""离线验证列顺序、显隐配置以及 Tk 设置窗口。"""

import gc
import json
from unittest.mock import patch

from tests import OfflineCase


DEFAULTS = ("kcmc", "jxbrs", "pkrs", "teaxm", "xf")
HEADERS = dict(zip(DEFAULTS, ("课程名称", "已选", "限选", "教师", "学分")))


class ColumnTests(OfflineCase):
    def setUp(self):
        super().setUp()
        try:
            from htu_cli.desktop_columns import ColumnSettings
        except ImportError as exc:
            if exc.name in ("tkinter", "_tkinter"):
                self.skipTest("没有 Tk")
            raise
        self.settings_cls = ColumnSettings
        self.settings = ColumnSettings()

    def test_tab_layout_survives_restart_and_stays_local(self):
        self.assertEqual(self.settings.columns("search", DEFAULTS), DEFAULTS)
        self.assertFalse((self.cache_dir / "columns").exists())
        self.settings._save("search", list(reversed(DEFAULTS)), {"jxbrs"})
        self.assertTrue((self.data_dir / "columns/search.json").is_file())
        self.assertFalse((self.cache_dir / "columns").exists())
        self.settings._save("candidates", DEFAULTS, {"xf"})
        restored = self.settings_cls()
        self.assertEqual(restored.columns("search", DEFAULTS), ("xf", "teaxm", "pkrs", "kcmc"))
        self.assertEqual(restored.columns("candidates", DEFAULTS), DEFAULTS[:-1])
        self.assertEqual(restored.columns("selected", DEFAULTS), DEFAULTS)
        self.assertEqual(self.settings_cls(self.cache_dir / "other").columns("search", DEFAULTS), DEFAULTS)

    def test_manually_modified_and_damaged_files(self):
        # 旧列设置可读，新设置优先，保存时留存旧文件。
        path = self.cache_dir / "columns" / "search.json"
        path.parent.mkdir()
        data = {"version": 1, "order": ["removed", "pkrs", "pkrs", "kcmc", None, {}],
                "hidden": ["jxbrs", "removed", [], "jxbrs"]}
        path.write_text(json.dumps(data), encoding="utf-8-sig")
        self.assertEqual(self.settings.columns("search", DEFAULTS), ("pkrs", "kcmc", "teaxm", "xf"))
        for invalid in ("{", "[]", "x"*20000, json.dumps({**data, "hidden": DEFAULTS}),
                        json.dumps({**data, "order": "pkrs"}), json.dumps({**data, "version": 2})):
            path.write_text(invalid, encoding="utf-8")
            self.assertEqual(self.settings.columns("search", DEFAULTS), DEFAULTS)

    def test_failed_write_does_not_replace_previous_layout(self):
        old = self.cache_dir / "columns" / "search.json"
        old.parent.mkdir()
        old.write_text(json.dumps({"version": 1, "order": list(DEFAULTS), "hidden": ["pkrs"]}))
        self.settings._save("search", DEFAULTS, {"kcmc"})
        self.assertTrue(old.exists())
        with patch("htu_cli.desktop_columns.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.settings._save("search", DEFAULTS, set())
        self.assertEqual(self.settings.columns("search", DEFAULTS), DEFAULTS[1:])
        self.assertEqual(len(list(self.settings.directory.iterdir())), 1)

    def test_edit_reorder_visibility_save_cancel_and_reset(self):
        import tkinter as tk
        from htu_cli.desktop_style import theme
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("没有图形桌面")
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        root.withdraw()
        theme(root)

        def buttons(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Button):
                    yield child["text"], child
                yield from buttons(child)

        def interact(win, tree):
            win.update_idletasks()
            win.geometry(f"{win.dialog_width}x{win.winfo_reqheight()}")
            win.update()
            controls = dict(buttons(win))
            if action == "edit":
                self.assertEqual(controls["上移"]["state"], "disabled")
                controls["下移"].invoke()
                controls["移至最后"].invoke()
                self.assertEqual(tree.get_children()[-1], "kcmc")
                controls["移至最前"].invoke()
                tree.selection_set("pkrs")
                win.update()
                controls["上移"].invoke()
                self.assertEqual(tree.get_children()[:3], ("kcmc", "pkrs", "jxbrs"))
                controls["隐藏该列"].invoke()
                # 隐藏的子窗口没有屏幕坐标，只指定命中的单元格，仍由真实的 Tk 绑定处理。
                with (patch.object(tree, "identify_row", return_value="jxbrs"),
                      patch.object(tree, "identify_column", return_value="#3"),
                      patch.object(tree, "identify_region", return_value="cell")):
                    tree.event_generate("<ButtonRelease-1>", x=10, y=10)
                    win.update()
                self.assertEqual(tree.set("jxbrs", "visible"), "隐藏")
                for key in ("teaxm", "xf", "kcmc"):
                    tree.selection_set(key)
                    win.update()
                    controls["隐藏该列"].invoke()
                self.assertEqual(tree.set("kcmc", "visible"), "显示")
                warning.assert_called_once()
                tree.selection_set("pkrs")
                win.update()
                controls["隐藏该列"].invoke()
            else:
                controls["恢复默认"].invoke()
            controls["取消" if action == "cancel" else "保存"].invoke()

        with (patch("htu_cli.desktop_columns.dialog.wait", side_effect=interact),
              patch("htu_cli.desktop_columns.messagebox.showwarning") as warning):
            for action in ("edit", "cancel", "reset"):
                changed = self.settings.edit(root, "search", DEFAULTS, HEADERS)
                self.assertEqual(changed, action != "cancel")
                expected = DEFAULTS if action == "reset" else ("kcmc", "pkrs")
                self.assertEqual(self.settings_cls().columns("search", DEFAULTS), expected)
