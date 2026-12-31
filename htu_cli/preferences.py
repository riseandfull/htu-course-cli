"""网页配色、列设置及开关保存在工具的数据目录，不依赖浏览器存储。"""

import json
import os
from tempfile import NamedTemporaryFile

from .detail_cache import _unique, data_root
from .transport import ClientError


_LIMIT = 16384
_THEMES = ("sage", "sky", "peach")
_COMMON = frozenset(("title", "t", "time", "weeks", "num", "st", "id", "credits", "hours",
                     "cls", "mode", "grp", "loc"))
_AVAILABLE = _COMMON | {"watch", "act"}
_COLUMNS = {
    "search": _AVAILABLE | {"candidate"}, "cand": _AVAILABLE, "mine": _COMMON | {"wd"},
    "watch": {"title", "time", "num", "st", "recent", "watch"},
    "rec": {"at", "title", "outcome", "reply"},
    "log": {"at", "request", "kind", "st", "duration"},
    "net": {"at", "verb", "endpoint", "http", "biz", "bytes", "duration"},
}
_RETIRED = frozenset(("intro", "cal"))


def _path():
    path = data_root() / "preferences.json"
    if path.resolve() != path:
        raise ValueError
    return path


def _normalize(prefs):
    """校验完整的新旧列集合，迁移时保留其余列的顺序与显隐。"""
    switches = {"debugEnabled", "removeOnDrop"}
    if (not isinstance(prefs, dict) or prefs.keys() - switches != {"theme", "cols"}
            or any(type(prefs[k]) is not bool for k in switches & prefs.keys())
            or prefs["theme"] not in _THEMES or not isinstance(prefs["cols"], dict)):
        return None
    cols = {}
    for page, spec in prefs["cols"].items():
        if page not in _COLUMNS or not isinstance(spec, dict) or spec.keys() != {"order", "hidden"}:
            return None
        current = _COLUMNS[page]
        allowed = current | _RETIRED if page in ("search", "cand", "mine") else current
        for names in spec.values():
            if (not isinstance(names, list) or len(names) > len(allowed)
                    or not all(isinstance(n, str) and n in allowed for n in names)
                    or len(set(names)) != len(names)):
                return None
        order, hidden = spec["order"], spec["hidden"]
        if not set(hidden) < set(order):
            return None
        if _RETIRED.intersection(order):
            if not _RETIRED.issubset(order):
                return None
            order = [name for name in order if name not in _RETIRED]
            hidden = [name for name in hidden if name not in _RETIRED]
            # 旧设置若只显示已删除的列，恢复课程名称，避免得到空表。
            if len(hidden) == len(order):
                hidden = [name for name in hidden if name != "title"]
        keys = set(order)
        if page == "search" and keys == _AVAILABLE:
            order = order.copy()
            order.insert(order.index("watch"), "candidate")
        elif keys != current:
            return None
        cols[page] = {"order": order, "hidden": hidden}
    return {**prefs, "cols": cols}


def load_preferences() -> dict:
    """损坏或不符合当前列定义的配置回退到原型默认值。"""
    try:
        with _path().open("rb") as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) <= _LIMIT:
            prefs = _normalize(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique))
            if prefs is not None:
                return prefs
    except (OSError, ValueError, RuntimeError):
        pass
    return {"theme": "sage", "cols": {}}


def save_preferences(prefs: dict) -> None:
    """整份写入，失败时保留上一次设置。"""
    prefs = _normalize(prefs)
    if prefs is None:
        raise ClientError("配色或列设置无效，请恢复默认后重试。")
    try:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False, mode="w", encoding="utf-8")
        try:
            with tmp:
                json.dump(prefs, tmp, ensure_ascii=False, indent=2)
            os.replace(tmp.name, path)
        finally:
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)
    except (OSError, ValueError, RuntimeError):
        raise ClientError("保存界面设置失败，请检查 data 目录是否可写。") from None
