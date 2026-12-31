"""用已有 Chrome 渲染隔离的演示页面，检查松手前后的 DOM 顺序与列设置。"""

import json
import os
import shutil
import subprocess
from pathlib import Path

from htu_cli.web import ASSETS
from htu_cli.web_runtime import Runtime
from tests import OfflineCase


def _chrome():
    for root in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.environ.get(root):
            path = Path(os.environ[root]) / "Google/Chrome/Application/chrome.exe"
            if path.is_file():
                return str(path)
    return shutil.which("google-chrome") or shutil.which("chromium")


class ColumnDragTests(OfflineCase):
    def test_pointer_drag(self):
        chrome = _chrome()
        if not chrome:
            self.skipTest("可选的列拖动渲染检查需要已安装的 Chrome 或 Chromium")
        runtime = Runtime()
        try:
            runtime.dispatch(dict(op="login", mode="demo", epoch=runtime.epoch, seq=runtime.serial_number))
            state = runtime.state()
            self.assertEqual(state["view"]["mode"], "offline")
        finally:
            runtime.close()

        # 单独的临时浏览器配置，只有静态演示页面，无本机服务地址或真实凭据。
        root = self.cache_dir.parent / "test-web"
        root.mkdir()
        for ext in ("*.js", "*.css"):
            for path in ASSETS.glob(ext):
                shutil.copyfile(path, root / path.name)
        harness = Path(__file__).with_name("web_drag.js").read_text(encoding="utf-8")
        (root / "web_drag.js").write_text("const demoState=" + json.dumps(state) + ";\n" + harness, encoding="utf-8")
        source = (ASSETS / "index.html").read_text(encoding="utf-8")
        source = source.replace('href="/ui.css"', 'href="ui.css"').replace('src="/', 'src="')
        source = source.replace("<head>", """<head>
<meta http-equiv="Content-Security-Policy" content="connect-src 'none'">
<script defer src="web_drag.js"></script>""")
        page = root / "index.html"
        page.write_text(source, encoding="utf-8")
        result = subprocess.run([
            chrome, "--headless", "--no-first-run", "--no-default-browser-check", "--disable-sync",
            "--disable-background-networking", "--disable-component-update", "--disable-extensions",
            "--host-resolver-rules=MAP * ~NOTFOUND", "--user-data-dir=" + str(root / "profile"),
            "--window-size=1440,850", "--virtual-time-budget=2500", "--dump-dom", page.as_uri()
        ], timeout=30, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[:240])
        title = result.stdout.decode("utf-8", "replace").partition("<title>")[2].partition("</title>")[0]
        self.assertEqual(title[:240], "拖动测试通过")
