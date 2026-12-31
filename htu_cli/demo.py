"""完全离线的教务模拟端。所有模拟凭据只在当前进程中随机生成。"""

import hmac
import json
import re
import secrets
from email.message import Message
from io import BytesIO
from urllib.parse import parse_qs
from urllib.request import Request

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image, ImageDraw

from .transport import CARDS, ENTRY, HOME, LOGIN, ORIGIN, ClientError, Reply

def response(status=200, body=b"", kind="text/html", *, location=None, cookie=None):
    headers = Message()
    headers["Content-Type"] = kind
    if location:
        headers["Location"] = location
    if cookie:
        headers["Set-Cookie"] = f"JSESSIONID={cookie}; Path=/; Secure; HttpOnly"
    return Reply(status, headers, body)


def _check(condition):
    if not condition:
        raise ClientError("离线模拟发现请求与预期不符。")


class MockSchool:
    def __init__(self, scenario="success"):
        self.scenario = scenario
        self.account = secrets.token_hex(5)
        self.password = secrets.token_urlsafe(16) + " 汉字 "
        self.sid = secrets.token_hex(20)
        self.code = ""
        self.posts = 0
        self.authorized = scenario == "cookie"
        self.trace = []

    def cookie_header(self):
        return f"JSESSIONID={self.sid}"

    def _captcha(self):
        self.code = f"{secrets.randbelow(10000):04d}"
        self.sid = secrets.token_hex(20)
        image = Image.new("RGB", (100, 32), "white")
        ImageDraw.Draw(image).text((18, 2), self.code, fill="navy", font_size=23)
        stream = BytesIO()
        image.save(stream, format="PNG")
        return response(200, stream.getvalue(), "image/png", cookie=self.sid)

    def _login(self, request):
        _check(request.get_header("Content-type") == "application/x-www-form-urlencoded")
        fields = parse_qs(request.data.decode("ascii"), strict_parsing=True)
        _check(set(fields) == {"account", "pwd", "verifycode"})
        _check(fields["account"] == [self.account] and fields["verifycode"] == [self.code])
        _check(len(fields["pwd"]) == 1)
        encrypted = fields["pwd"][0]
        _check(re.fullmatch("[0-9a-f]+", encrypted))
        # 模拟端独立解密并检查填充，不复用客户端加密函数。
        key = self.code.encode("utf-8") * 4
        dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
        plain = dec.update(bytes.fromhex(encrypted)) + dec.finalize()
        expected = self.password.encode("utf-8")
        count = 16 - len(expected) % 16
        _check(hmac.compare_digest(plain, expected + bytes([count]) * count))
        self.posts += 1
        if self.scenario == "retry" and self.posts == 1:
            payload = {"code": -1, "message": "模拟验证码已失效，请重试。"}
        elif self.scenario == "mfa":
            payload = {"code": -302}
        else:
            self.authorized = True
            payload = {"code": 0, "data": {"url": ORIGIN + ENTRY}}
        self.sid = secrets.token_hex(20)
        return response(200, json.dumps(payload).encode(), "application/json", cookie=self.sid)

    def __call__(self, request: Request) -> Reply:
        method, path = request.get_method(), request.selector
        _check(request.full_url == ORIGIN + path)
        self.trace.append((method, path.split("?")[0]))
        if (method, path) == ("GET", ENTRY) and not self.authorized:
            return response(302, location=ORIGIN + HOME, cookie=self.sid)
        _check(request.get_header("Cookie") == self.cookie_header())
        if method == "GET" and path in (HOME, ENTRY):
            return response(body=b"<html></html>")
        if method == "GET" and re.fullmatch(r"/yzm\?d=[0-9]{13}", path):
            return self._captcha()
        if (method, path) == ("POST", LOGIN):
            return self._login(request)
        if (method, path) == ("GET", CARDS):
            if not self.authorized:
                return response(302, location=ORIGIN + HOME)
            return response(body=b'<div data-href="/xsxk.html?xklxdm=01"></div>')
        raise ClientError("模拟端拒绝未知请求。")


class DemoUser:
    """只与 MockSchool 配合使用，模拟人工操作，无识别或联网逻辑。"""

    def __init__(self, school: MockSchool, emit=print, read_captcha=None):
        self.school = school
        self.tell = emit
        self.read_captcha = read_captcha

    def ask(self, prompt):
        if not self.school.posts:
            return self.school.account
        if self.school.scenario == "mfa":
            self.tell("【模拟】用户已手动完成二次认证。")
            self.school.authorized = True
        else:
            self.tell("【模拟】用户选择刷新验证码并重新输入。")
        return "y"

    def secret(self, prompt):
        if self.school.scenario in ("cookie", "expired"):
            return self.school.cookie_header()
        return self.school.password

    def captcha(self, image):
        _check(image.size == (100, 32))
        if self.read_captcha:
            self.tell("【模拟】请只输入本地图片中的数字，无需真实账号或密码。")
            answer = self.read_captcha(image).strip()
            if answer != self.school.code:
                self.tell("【模拟】未填写或输入不匹配。")
                return ""
            return answer
        self.tell("【模拟】已读取内存图片，模拟用户手动填写验证码。")
        return self.school.code
