"""磁盘保存完整日历或确定为空的静态表。无网络调用或进程内副本。"""

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from .calendar import Calendar, Meeting, State, _meeting


DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "cache"
_LIMIT = 2 * 1024 * 1024
_INVALID = (OSError, TypeError, ValueError, OverflowError, RecursionError, RuntimeError)
_DETAILS = ("kxh", "jxhjmc", "xs", "pkrs", "teaxms", "jxbmc", "sknrjj")
_UNSAFE = re.compile(
    r"https?://|cookie|sessionid|token|authorization|bearer\s|verifycode|captcha|"
    r"(?:pwd|password|account|ticket|session|secret|账号|密码|密钥|令牌|验证码)\s*[:=：]|"
    r"[a-z0-9_-]{32,}|已隐藏】|<[/!a-z][^>]*>|\*{4,}", re.I)


def data_root() -> Path:
    """默认在 cache 旁保存用户数据。自定义存储根目录时不越出该目录。"""
    return (DEFAULT_ROOT.parent if DEFAULT_ROOT.name == "cache" else DEFAULT_ROOT) / "data"


def _unique(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError
    return obj


def _row(item):
    """按日历解析器接受的静态字段保存，不保存 HTML、脚本或未识别的列。"""
    if (not isinstance(item, Meeting) or not isinstance(item.start, datetime)
            or not isinstance(item.end, datetime)):
        raise ValueError
    return {
        "zc": item.week, "xq": item.weekday, "jcdm2": ",".join(map(str, sorted(item.periods))),
        "qssj": item.start.isoformat(" "), "jssj": item.end.isoformat(" "),
        "zdjxcdmc": item.place, **{key: getattr(item, key) for key in _DETAILS},
    }


class DetailCache:
    def __init__(self, session, *, term="202602", demo=False, root=None, web_demo=False):
        if web_demo and not demo:
            raise ValueError("在线资料不能使用网页演示目录。")
        self.session = session
        self.root = (data_root() if demo else DEFAULT_ROOT) if root is None else Path(root).absolute()
        self.scope = "demo" if demo else "live"
        self.web_demo = web_demo
        self.directory = self.root / self.scope
        if web_demo:
            self.directory /= "web"
        self.term = str(term)
        # 仅绑定排课标识，实际日历始终从磁盘读取。
        self._schedule = {}
        self._live = set()
        self._changed = set()

    def bind_calendar(self, key, row, *, fresh):
        """用任务所在教学班和排课摘要判定是否需要更新。历史快照不能覆盖新查询。"""
        if not fresh and key in self._schedule:
            return False
        fields = [re.sub(r"\s+", "", str(row.get(k) or ""))
                  for k in ("kcmc", "jxbdm", "jxbmc", "sksj")]
        stamp = hashlib.sha256(json.dumps(fields).encode("ascii")).hexdigest()
        changed = key in self._schedule and stamp != self._schedule[key]
        self._schedule[key] = stamp
        if fresh:
            self._live.add(key)
        if changed:
            self._changed.add(key)
        return changed

    def _check(self, text):
        if text and (not text.isprintable() or _UNSAFE.search(text)
                     or self.session.contains_cookie_value(text)):
            raise ValueError

    def _path(self, kind, key):
        if (kind != "jxrl" or not re.fullmatch(r"[0-9]{6}", self.term)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,31}", key)):
            raise ValueError
        self._check(key)
        # 固定前缀避免把任务号当作 Windows 保留设备名。
        path = self.directory / self.term / kind / f"id-{key}.json"
        if path.resolve() != path:
            raise ValueError
        return path

    def _decode(self, value):
        if isinstance(value, dict) and len(value) == 1 and value.get("empty_grid") is True:
            return Calendar.empty()
        if not isinstance(value, list) or not 1 <= len(value) <= 1000:
            raise ValueError
        meetings = []
        for row in value:
            if not isinstance(row, dict):
                raise ValueError
            for field in row.values():
                if isinstance(field, str):
                    self._check(field)
            item = _meeting(row)
            # 复用网页解析时对周次、节次、日期和星期的一致性检查。
            if _row(item) != row:
                raise ValueError
            meetings.append(item)
        return Calendar(State.COMPLETE, tuple(meetings))

    def _metadata(self, kind, key):
        return dict(version=1, scope=self.scope, term=self.term, kind=kind, key=key)

    def get(self, kind, key, *, adopt=False):
        """空日历以显式空表标记保存。未命中、文件损坏、不可读均返回 None。"""
        try:
            if type(key) is int:
                key = str(key)
            path = self._path(kind, key)
            with path.open("rb") as stream:
                raw = stream.read(_LIMIT + 1)
            if len(raw) > _LIMIT:
                return None
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            if not isinstance(data, dict):
                return None
            value = data.pop("value", None)
            stamp = data.pop("schedule", None)
            if stamp is not None:
                if not isinstance(stamp, str) or not re.fullmatch(r"[a-f0-9]{64}", stamp):
                    return None
                if key in self._live and self._schedule[key] != stamp:
                    return None
                if adopt and key not in self._live:
                    # 课程检索快照可能更旧，后续实时更新应与日历自身的版本比较。
                    self._schedule[key] = stamp
            elif key in self._changed:
                return None
            if data == self._metadata(kind, key):
                result = self._decode(value)
                if adopt and not stamp and key in self._schedule:
                    # 旧缓存无摘要，第一次命中时补齐，写盘失败也不会重新请求。
                    self.put(kind, key, result)
                return result
        except _INVALID:
            pass
        return None

    def put(self, kind, key, value):
        """临时文件写在目标目录中，写入失败时保留原缓存。"""
        try:
            if type(key) is int:
                key = str(key)
            path = self._path(kind, key)
            if not isinstance(value, Calendar):
                return False
            if value.empty_grid is True and value.state == State.UNKNOWN and not value.meetings:
                value = {"empty_grid": True}
            elif (value.empty_grid is False and value.state == State.COMPLETE
                  and not value.reason and 1 <= len(value.meetings) <= 1000):
                value = [_row(item) for item in value.meetings]
            else:
                return False
            self._decode(value)
            data = {**self._metadata(kind, key), "value": value}
            if key in self._schedule:
                data["schedule"] = self._schedule[key]
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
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
        except _INVALID:
            return False
