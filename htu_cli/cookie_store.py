"""按用户要求明文保存本人教务 Cookie，独立于课程资料和请求摘要。"""

import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import detail_cache
from .transport import ClientError, Session, _read_cookie_header


_MAX_BYTES = 64 * 1024
_ERRORS = (OSError, ValueError, TypeError, ClientError)


def _normalize(raw: str) -> str:
    if len(raw) > _MAX_BYTES:
        raise ValueError
    pairs = _read_cookie_header(raw)
    # 避免把误粘贴的登录表单、密码、验证码或独立认证头写成 Cookie。
    if any(name.lower() in {"account", "pwd", "password", "verifycode", "captchatoken",
                            "authorization", "access_token", "refresh_token"}
           for name, _ in pairs):
        raise ValueError
    text = "; ".join(f"{name}={value}" for name, value in pairs)
    if len(text) > _MAX_BYTES:
        raise ValueError
    return text


class CookieStore:
    """只保存选课配置实际使用的一行 Cookie 请求头值，不保存完整请求和响应。"""

    def __init__(self, root=None):
        directory = detail_cache.DEFAULT_ROOT if root is None else root
        self.path = Path(directory).absolute() / "login-cookie.txt"

    def _check_path(self) -> bool:
        # 从根目录逐层检查。Windows 的目录联接也可能重定向写入位置。
        for part in (*reversed(self.path.parents), self.path):
            try:
                info = part.lstat()
            except FileNotFoundError:
                return False
            if (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError
            if part == self.path:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError
            elif not stat.S_ISDIR(info.st_mode):
                raise ValueError
        return True

    def exists(self) -> bool:
        try:
            return self._check_path()
        except _ERRORS:
            return False

    def load(self) -> str:
        try:
            if not self._check_path():
                raise ValueError
            with self.path.open("rb") as stream:
                return _normalize(stream.read(_MAX_BYTES + 1).decode("ascii"))
        except _ERRORS:
            raise ClientError("无法读取已保存的 Cookie，请重新登录。") from None

    def save(self, session: Session) -> None:
        try:
            data = _normalize(session.config_cookie()).encode("ascii")
            self._check_path()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._check_path()
            tmp = NamedTemporaryFile(dir=self.path.parent, prefix=".login-", suffix=".tmp", delete=False)
            try:
                with tmp:
                    tmp.write(data)
                self._check_path()
                os.replace(tmp.name, self.path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        except _ERRORS:
            raise ClientError("无法保存登录 Cookie，请检查当前会话及缓存目录权限。") from None

    def delete(self) -> None:
        try:
            if self._check_path():
                self.path.unlink(missing_ok=True)
        except _ERRORS:
            raise ClientError("无法删除已保存的 Cookie，请检查缓存目录权限。") from None
