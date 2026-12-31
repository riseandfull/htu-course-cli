"""课程表列设置。各页面只保存列名、顺序和隐藏状态。"""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from tkinter import messagebox, ttk

from . import desktop_dialogs as dialog, detail_cache
from .desktop_style import GREEN, LINE, MUTED, box, button, label, rule


_TABS = {"search": "课程检索", "candidates": "我的候选", "selected": "已选课程"}
_LIMIT = 16384


class ColumnSettings:
    def __init__(self, root=None):
        self.directory = Path(detail_cache.data_root() if root is None else root).absolute() / "columns"
        self.legacy = detail_cache.DEFAULT_ROOT / "columns" if root is None else None

    def _path(self, tab):
        if tab not in _TABS:
            raise ValueError
        path = self.directory / f"{tab}.json"
        if path.resolve() != path:
            raise ValueError
        return path

    def _read(self, tab, defaults):
        try:
            path = self._path(tab)
            if self.legacy and not path.exists():
                path = self.legacy / path.name
                if path.resolve() != path:
                    raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(_LIMIT + 1)
            if len(raw) > _LIMIT:
                raise ValueError
            data = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(data, dict) or data.get("version") != 1:
                raise ValueError
            if not all(isinstance(data.get(k), list) for k in ("order", "hidden")):
                raise ValueError
            # 保留可识别的旧顺序，去掉重复和已废弃的列。升级新增列默认显示。
            order = list(dict.fromkeys(k for k in data["order"] if k in defaults))
            order.extend(k for k in defaults if k not in order)
            hidden = {k for k in data["hidden"] if k in defaults}
            if len(hidden) < len(order):
                return order, hidden
        except (OSError, ValueError, RuntimeError):
            pass
        return list(defaults), set()

    def columns(self, tab, defaults):
        order, hidden = self._read(tab, defaults)
        return tuple(k for k in order if k not in hidden)

    def _save(self, tab, order, hidden):
        path = self._path(tab)
        data = {"version": 1, "order": order, "hidden": [k for k in order if k in hidden]}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
        try:
            with tmp:
                json.dump(data, tmp, ensure_ascii=False, indent=2)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def edit(self, parent, tab, defaults, headers):
        """保存成功后返回 True。取消、关闭或 Esc 均不修改设置。"""
        order, hidden = self._read(tab, defaults)
        saved = False
        win, body = dialog.popup(parent, f"列设置 · {_TABS[tab]}", 520)
        label(body, "点击“显示”或“隐藏”切换状态。选中列后，用右侧按钮调整顺序。",
              13, MUTED).pack(fill="x", pady=(0, 12))
        main = box(body)
        main.pack(fill="both", expand=True)
        actions = box(main)
        actions.pack(side="right", fill="y", padx=(14, 0))
        area = box(main, highlightthickness=1, highlightbackground=LINE)
        area.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(area)
        # 小屏幕保留滚动条，避免下方的保存按钮移出屏幕。
        height = min(len(order), max(6, (win.winfo_screenheight() - 290) // 30))
        ttk.Style(win).configure("Columns.Treeview", rowheight=30)
        tree = ttk.Treeview(area, style="Columns.Treeview", show="headings", selectmode="browse",
                            columns=("index", "title", "visible"), height=height, yscrollcommand=scroll.set)
        scroll.configure(command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        for key, title, width in (("index", "顺序", 58), ("title", "列名", 150), ("visible", "状态", 82)):
            align = "w" if key == "title" else "center"
            tree.heading(key, text=title, anchor=align)
            tree.column(key, width=width, stretch=key == "title", anchor=align)
        tree.tag_configure("hidden", foreground=MUTED, background="#f3f7f6")

        def current():
            return tree.selection()[0] if tree.selection() else order[0]

        def controls(event=None):
            key = current()
            index = order.index(key)
            for btn in (up, first):
                btn.config(state="normal" if index else "disabled")
            for btn in (down, last):
                btn.config(state="normal" if index < len(order)-1 else "disabled")
            toggle_btn.config(text="显示该列" if key in hidden else "隐藏该列")
            count.config(text=f"已显示 {len(order) - len(hidden)} / {len(order)} 列")

        def render(selected):
            for i, key in enumerate(order):
                if tree.exists(key):
                    tree.move(key, "", i)
                else:
                    tree.insert("", i, iid=key)
                tree.item(key, values=(i+1, headers[key], "隐藏" if key in hidden else "显示"),
                          tags=("hidden",) if key in hidden else ())
            tree.selection_set(selected)
            tree.focus(selected)
            tree.see(selected)
            controls()

        def move(step):
            key = current()
            pos = max(0, min(len(order)-1, order.index(key) + step))
            order.remove(key)
            order.insert(pos, key)
            render(key)
            return "break"

        def toggle(key):
            if key in hidden:
                hidden.remove(key)
            elif len(hidden) + 1 == len(order):
                messagebox.showwarning("保留一列", "请至少显示一列。", parent=win)
            else:
                hidden.add(key)
            render(key)
            return "break"

        def click(event):
            key = tree.identify_row(event.y)
            if key and tree.identify_column(event.x) == "#3" and tree.identify_region(event.x, event.y) == "cell":
                return toggle(key)

        def reset():
            order[:] = defaults
            hidden.clear()
            render(order[0])

        def save():
            nonlocal saved
            try:
                self._save(tab, order, hidden)
            except (OSError, ValueError, RuntimeError):
                messagebox.showwarning("无法保存", "请检查工具目录下的 data 文件夹是否可写。", parent=win)
                return
            saved = True
            win.destroy()

        count = label(actions, "", 13, GREEN, True, anchor="center")
        count.pack(fill="x", pady=8)
        toggle_btn = button(actions, "", lambda: toggle(current()), "soft")
        toggle_btn.pack(fill="x", pady=(4, 10))
        rule(actions, pady=(0, 8))
        up = button(actions, "上移", lambda: move(-1), "soft")
        down = button(actions, "下移", lambda: move(1), "soft")
        first = button(actions, "移至最前", lambda: move(-len(order)), "plain")
        last = button(actions, "移至最后", lambda: move(len(order)), "plain")
        for btn in (up, down, first, last):
            btn.pack(fill="x", pady=3)
        tree.bind("<<TreeviewSelect>>", controls)
        tree.bind("<ButtonRelease-1>", click)
        tree.bind("<space>", lambda e: toggle(current()))
        tree.bind("<Alt-Up>", lambda e: move(-1))
        tree.bind("<Alt-Down>", lambda e: move(1))
        footer = box(body)
        footer.pack(fill="x", pady=(16, 0))
        button(footer, "恢复默认", reset, "plain").pack(side="left")
        button(footer, "保存", save).pack(side="right")
        button(footer, "取消", win.destroy, "plain").pack(side="right", padx=8)
        render(order[0])
        dialog.wait(win, tree)
        return saved
