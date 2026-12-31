"""使用实际网页脚本和离线状态检查启动、命令绑定与渲染。"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from htu_cli.web_runtime import Runtime
from tests import OfflineCase


@unittest.skipUnless(shutil.which("node"), "可选的前端回归测试需要已安装的 Node.js")
class BrowserScripts(OfflineCase):
    def test_page(self):
        runtime = Runtime()
        try:
            initial = runtime.state()
            runtime.dispatch(dict(op="login", mode="demo", epoch=initial["epoch"], seq=initial["seq"]))
            demo = runtime.state()
            runtime.dispatch(dict(op="query", epoch=demo["epoch"], seq=demo["seq"],
                                  page=1, size=150, q="星港", refresh=True))
            search = runtime.state()
        finally:
            runtime.close()
        folder = Path(__file__).resolve().parent
        check = subprocess.run([shutil.which("node"), str(folder / "web_ui.cjs")],
                               cwd=folder.parent, timeout=10, capture_output=True,
                               input=json.dumps([initial, demo, search]).encode("ascii"))
        self.assertEqual(check.returncode, 0, check.stderr.decode("utf-8", "replace"))
        self.assertIn(b"ok", check.stdout)
