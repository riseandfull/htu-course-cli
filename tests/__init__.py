"""离线模拟测试。"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


class OfflineCase(unittest.TestCase):
    def setUp(self):
        # 测试不能依赖或改写用户磁盘中的课程资料。
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.cache_dir = directory / "cache"
        self.data_dir = directory / "data"
        self.cache_dir.mkdir()
        self.enterContext(patch("htu_cli.detail_cache.DEFAULT_ROOT", self.cache_dir))
        # 即使以后误接入真实传输，也在 DNS 解析与建立连接之前拦截。
        for name in ("socket.getaddrinfo", "socket.socket.connect", "socket.socket.connect_ex"):
            blocker = self.enterContext(patch(name, side_effect=AssertionError("测试禁止联网")))
            self.addCleanup(lambda check=blocker: self.assertFalse(check.called, "发生了联网尝试"))
