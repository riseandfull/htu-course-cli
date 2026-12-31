"""按本地日期追加脱敏事件。只接收经过 DebugTrace 和 NetworkTrace 筛选的字段。"""

import json
import os
import stat
from datetime import datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from .detail_cache import data_root
from .transport import ClientError


_WRITE_LOCK = Lock()
_WRITE_ERROR = "日志写入失败，记录可能不完整。请检查 logs 目录的写入权限和磁盘空间。"


def _now():
    return datetime.now().astimezone()


def _append(path: Path, raw: bytes):
    """每条记录独立写入并同步到系统磁盘，不依赖进程退出或文件轮换。"""
    flags = (os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    if path.resolve() != path or path.is_symlink():
        raise OSError
    with os.fdopen(os.open(path, flags, 0o600), "a+b", buffering=0) as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            raise OSError
        # 异常断电留下的半行不能与下一条完整记录拼成同一行。
        if meta.st_size:
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                raw = b"\n" + raw
        if stream.write(raw) != len(raw):
            raise OSError
        os.fsync(stream.fileno())


class DailyLog:
    """同一个文件内的 run 只供区分本地会话，与教务认证信息无关。"""

    def __init__(self, mode="local"):
        self.root = data_root().parent / "logs"
        self.file = ""
        self.error = ""
        self.begin_run(mode)

    def begin_run(self, mode):
        # 每次登录都会创建新的网络记录器，单独编号以区分多次失败尝试。
        self.mode = mode if mode in ("demo", "online") else "local"
        self.run = "run-" + uuid4().hex[:12]
        self.seq = 0

    def _directory(self):
        if self.root.resolve() != self.root or self.root.is_symlink() or not self.root.is_dir():
            raise OSError
        return self.root

    def write(self, source, event, data):
        # 日志异常不影响选退课、监控和原始异常处理。失败提示保留到用户重新开启。
        try:
            with _WRITE_LOCK:
                now = _now()
                name = now.date().isoformat() + ".jsonl"
                self.file = "logs/" + name
                self.seq += 1
                entry = dict(time=now.isoformat(timespec="milliseconds"), run=self.run, seq=self.seq,
                             mode=self.mode, source=source, event=event, data=data)
                raw = json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                self.root.mkdir(exist_ok=True)
                _append(self._directory() / name, (raw + "\n").encode("utf-8"))
        except Exception:
            self.error = _WRITE_ERROR

    def open_folder(self):
        # 仅在用户点击时打开固定目录，不接受网页传来的文件或路径。
        try:
            if not self.file or not hasattr(os, "startfile"):
                raise OSError
            os.startfile(str(self._directory()), "explore")
        except (OSError, RuntimeError, ValueError) as exc:
            raise ClientError("无法打开日志文件夹，请到工具目录下查看 logs。") from exc
