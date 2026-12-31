"""课程检索快照和监控目标。缓存只提供展示数据，不代表提交授权或个人已选结果。"""

import hashlib
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import detail_cache
from .courses import CATEGORY_ID, Page, printable
from .detail_cache import DetailCache, _unique
from .selection import BEIJING


# 固定可持久化字段，今后表格增加个人状态、操作或回执列时不自动放行。
_FIELDS = frozenset(("kcmc", "jxbmc", "xf", "zxs", "teaxm", "pkrs", "jxbrs", "kcflmc",
                     "kcdlmc", "sksj", "kcrwdm", "jxbdm", "kcptdm", "xmmc"))
_LIMIT = 2 * 1024 * 1024
_INVALID = (OSError, TypeError, ValueError, OverflowError, RecursionError, RuntimeError)
_STAMP = "%Y-%m-%d %H:%M:%S"


def _bytes(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


class BoardCache:
    def __init__(self, session, *, demo: bool, term: str, category: str = CATEGORY_ID,
                 web_demo: bool = False):
        # 复用课程资料缓存的根目录、模式划分以及敏感文本检查。
        self._base = DetailCache(session, demo=demo, term=term, web_demo=web_demo)
        self.category = category

    def _file(self, key, *, legacy=False):
        base = self._base
        if (not re.fullmatch("[0-9]{6}", base.term)
                or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,15}", self.category)):
            raise ValueError
        folder = base.directory
        if legacy:
            folder = detail_cache.DEFAULT_ROOT / base.scope
        elif key == "watched" and base.scope == "live":
            folder = detail_cache.data_root() / base.scope
        path = folder / base.term / ("board-" + self.category) / (key + ".json")
        if path.resolve() != path:
            raise ValueError
        return path

    def _page_key(self, name, number, rows):
        if (type(number) is not int or not 1 <= number <= 999999999
                or type(rows) is not int or rows not in (50, 150)
                or (name is not None and not isinstance(name, str))):
            raise ValueError
        name = name.strip() if name else ""
        self._base._check(name)
        # 文件名与内容都不保存检索输入原文。
        query = hashlib.sha256(name.encode("utf-8")).hexdigest()
        return f"page-{number}-{rows}-{query}"

    def _rows(self, records, *, watched):
        if not isinstance(records, list):
            raise ValueError
        result, tasks = [], set()
        for raw in records:
            if not isinstance(raw, dict):
                raise ValueError
            row = {key: value for key, value in raw.items() if key in _FIELDS}
            for key, value in row.items():
                if value is None:
                    continue
                if isinstance(value, str):
                    # 后续上课时间可由多行组成，保留原换行，逐段显示时沿用课程页规则。
                    text = value.replace("\r", "").replace("\n", "") if key == "sksj" else value
                    self._base._check(text)
                elif type(value) is int or (type(value) is float and key in ("xf", "zxs")
                                            and math.isfinite(value)):
                    self._base._check(str(value))
                else:
                    raise ValueError
            task = printable(row.get("kcrwdm"))
            if (not task or task in tasks or not isinstance(row.get("kcmc"), str)
                    or not printable(row["kcmc"])
                    or (watched and not any(printable(row.get(k)) for k in ("jxbdm", "jxbmc")))):
                raise ValueError
            tasks.add(task)
            result.append(row)
        return result

    def _write(self, key, records, total):
        path = self._file(key)
        data = {"version": "1", "scope": self._base.scope, "term": self._base.term,
                "category": self.category, "key": key, "saved": datetime.now(BEIJING).strftime(_STAMP),
                "rows": self._rows(records, watched=key == "watched"), "total": total}
        # 摘要检测磁盘损坏或误改。读入后还要独立校验字段和范围，不能用摘要代替确认。
        data["checksum"] = hashlib.sha256(_bytes(data)).hexdigest()
        raw = _bytes(data)
        if len(raw) > _LIMIT:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
        try:
            with tmp:
                tmp.write(raw)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return True

    def _read(self, key, *, legacy=False):
        with self._file(key, legacy=legacy).open("rb") as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(data, dict):
            raise ValueError
        if data.pop("checksum", None) != hashlib.sha256(_bytes(data)).hexdigest():
            raise ValueError
        records, total, stamp = data.pop("rows", None), data.pop("total", None), data.pop("saved", None)
        if (data != {"version": "1", "scope": self._base.scope, "term": self._base.term,
                     "category": self.category, "key": key}
                or datetime.strptime(stamp, _STAMP).strftime(_STAMP) != stamp
                or type(total) is not int or self._rows(records, watched=key == "watched") != records):
            raise ValueError
        return Page(records, total), stamp

    @staticmethod
    def _complete(page, number, rows):
        if not isinstance(page, Page) or type(page.total) is not int or page.total < 0:
            return False
        return len(page.rows) == min(rows, max(0, page.total - (number - 1) * rows))

    def save_page(self, name, number, rows, page: Page) -> bool:
        """只更新成功且行数完整的分页，不让不完整响应覆盖上次可用的快照。"""
        try:
            key = self._page_key(name, number, rows)
            return self._complete(page, number, rows) and self._write(key, page.rows, page.total)
        except _INVALID:
            return False

    def load_page(self, name, number, rows) -> tuple[Page, str] | None:
        try:
            page, stamp = self._read(self._page_key(name, number, rows))
            if self._complete(page, number, rows):
                return page, stamp
        except _INVALID:
            pass
        return None

    def save_watched(self, rows: list[dict]) -> bool:
        try:
            return self._write("watched", rows, len(rows))
        except _INVALID:
            return False

    def has_watch_file(self) -> bool:
        """空名单也是用户选择，不可用演示初始名单覆盖它。"""
        try:
            return self._file("watched").is_file() or (
                not self._base.web_demo and self._file("watched", legacy=True).is_file())
        except _INVALID:
            return False

    def load_watched(self) -> list[dict]:
        try:
            # 仅第一次兼容旧名单，新名单即使为空或损坏也不退回旧版本。
            legacy = not self._base.web_demo and not self._file("watched").exists()
            page, _ = self._read("watched", legacy=legacy)
            if len(page.rows) == page.total:
                if legacy:
                    self.save_watched(page.rows)
                return page.rows
        except _INVALID:
            pass
        return []
