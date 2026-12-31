"""密码登录、人工二次认证和已有会话检查。只依赖已提供的页面线索。"""

import json
import re
import time
from html.parser import HTMLParser
from io import BytesIO
from typing import Callable, Protocol, TypeVar

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PIL import Image

from .transport import (
    CARDS, COURSE_PAGE, ENTRY, HOME, ORIGIN, WELCOME, ClientError, Reply, Session, redirect_hint,
)

CARD_HINT = COURSE_PAGE
_CARD_PREFIX, _, _CATEGORY = CARD_HINT.rpartition("=")
_CARD_LINK = re.compile(re.escape(_CARD_PREFIX + "=") + r"([0-9]{1,8})")
MAX_IMAGES = 3


class Interaction(Protocol):
    def tell(self, text: str) -> None: ...
    def ask(self, prompt: str) -> str: ...
    def secret(self, prompt: str) -> str: ...
    def captcha(self, image: Image.Image) -> str: ...


def encrypt_password(password: str, verifycode: str) -> str:
    """对齐页面的 CryptoJS 原始密钥和 ciphertext 十六进制输出。"""
    key = (verifycode * 4).encode("utf-8")
    if len(key) not in (16, 24, 32):
        raise ClientError("验证码拼接后的字节数不符合标准 AES 密钥长度。")
    pad = padding.PKCS7(128).padder()
    padded = pad.update(password.encode("utf-8")) + pad.finalize()
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return (enc.update(padded) + enc.finalize()).hex()


def _expect_ok(reply: Reply, stage: str) -> None:
    if reply.status != 200:
        raise ClientError(f"{stage}收到 HTTP {reply.status}，已停止。")


def _known_page(url: object) -> str:
    # 只匹配完整字符串，不解析或转发未知查询、片段、相对路径和跨站目标。
    for path in (HOME, ENTRY, WELCOME, CARDS):
        if url in (path, ORIGIN + path):
            return path
    raise ClientError("页面跳转目标缺失或未经确认，已停止，未访问该目标。")


def _open_login_page(session: Session) -> None:
    entry = session.get(ENTRY)
    if entry.status != 302 or _known_page(entry.headers.get("Location")) != HOME:
        raise ClientError("登录入口未按已知流程跳转至首页，未发送账号密码。")
    _expect_ok(session.get(HOME), "登录首页")


def _load_image(reply: Reply) -> Image.Image:
    _expect_ok(reply, "验证码")
    try:
        with Image.open(BytesIO(reply.body), formats=("PNG", "JPEG", "GIF", "BMP", "WEBP")) as source:
            if source.width > 1600 or source.height > 600:
                raise ClientError("验证码图片尺寸异常，已停止。")
            rgba = source.convert("RGBA")
            canvas = Image.new("RGB", source.size, "white")
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            return canvas
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ClientError("无法读取验证码图片，未发送账号密码。") from None


def _result(reply: Reply) -> tuple[int, dict]:
    _expect_ok(reply, "登录接口")
    try:
        obj = json.loads(reply.body.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise ClientError("登录响应不是可识别的 UTF-8 JSON，未重发。") from None
    if not isinstance(obj, dict) or type(obj.get("code")) is not int:
        raise ClientError("登录响应缺少整数 code，需核对实际协议。")
    return obj["code"], obj


def _safe_message(message: object, session: Session, secrets: tuple[str, ...]) -> str:
    # message 也可能混入凭据、调试信息、终端控制符或带令牌的链接。
    if (
        isinstance(message, str)
        and re.fullmatch(r"[\u4e00-\u9fff ，。！、？：（）【】,.!?]{1,100}", message)
        and not any(item and item in message for item in secrets)
        and not session.contains_cookie_value(message)
    ):
        return message
    return "服务端未提供可安全显示的简短提示。"


class CardHints(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs = set()
        self.categories: set[str] = set()

    @property
    def has_hint(self):
        return _CATEGORY in self.categories

    def handle_starttag(self, tag, attrs):
        if tag == "input":
            self.inputs.add(dict(attrs).get("name"))
        # 仅提取已观察到的相对路径中的数字代码。绝不跟随页面地址或拼接新接口。
        links = [value for name, value in attrs if name == "data-href"]
        if len(links) == 1 and (match := _CARD_LINK.fullmatch(links[0] or "")):
            self.categories.add(match.group(1))


def check_cards(session: Session, ui: Interaction, reply: Reply | None = None) -> bool:
    if reply is None:
        reply = session.get(CARDS)
    if 300 <= reply.status < 400:
        raise ClientError(f"选课卡片页返回 HTTP {reply.status}，{redirect_hint(reply)}未跟随跳转。")
    _expect_ok(reply, "选课卡片页")
    if reply.headers.get_content_type() != "text/html" or not reply.body.strip():
        raise ClientError("未收到预期的卡片页 HTML，无法确认会话。")
    hints = CardHints()
    # 已知字段都是 ASCII。忽略未确认的中文编码，不输出个人页面内容。
    hints.feed(reply.body.decode("utf-8", errors="replace"))
    hints.close()
    if {"account", "pwd", "verifycode"} <= hints.inputs:
        raise ClientError("卡片页出现密码登录表单，可能需要重新登录。")
    codes = sorted(code for code in hints.categories if not session.contains_cookie_value(code))
    found = "、".join(codes[:10]) + (" 等" if len(codes) > 10 else "")
    if not hints.has_hint:
        if hints.categories:
            session.clear()
            raise ClientError(f"卡片页发现选课类别 {found or '（代码已隐藏）'}，未找到公共任选 {_CATEGORY}。"
                              "请核对教务页面的选课类型。未切换到其他类别。")
        ui.tell("卡片页返回 HTML，但未发现已知入口标记。会话状态待确认。")
        return False
    if len(hints.categories) > 1:
        ui.tell(f"卡片页发现选课类别 {found}，本次只使用公共任选 {_CATEGORY}。")
    ui.tell("卡片页出现公共任选入口标记。该标记不能证明身份或选课资格。")
    return True


def _after_login(session: Session, ui: Interaction, result: dict) -> bool:
    data = result.get("data")
    target = _known_page(data.get("url") if isinstance(data, dict) else None)
    ui.tell("登录接口返回非负 code，正在检查已知页面。")
    reply = session.get(target)
    if target == CARDS:
        return check_cards(session, ui, reply)
    _expect_ok(reply, "登录后页面")
    return check_cards(session, ui)


def _second_factor(session: Session, ui: Interaction) -> bool:
    ui.tell("需要手机扫码。请自行在学校提供的认证界面完成本次会话的验证。")
    ui.tell("本程序没有二维码协议，无法展示二维码。若无法完成，可退出后使用已有 Cookie。")
    if ui.ask("已完成本次认证并检查一次卡片页？输入 y 继续，其余退出 > ").strip().lower() != "y":
        return False
    return check_cards(session, ui)


def password_login(session: Session, ui: Interaction) -> bool:
    account = ui.ask("教务账号 > ").strip()
    if not account:
        raise ClientError("账号不能为空。")
    _open_login_page(session)
    for index in range(MAX_IMAGES):
        image = _load_image(session.get(f"/yzm?d={time.time_ns() // 1_000_000}"))
        with image:
            code = ui.captcha(image).strip()
        if not code:
            continue
        if len(code.encode("utf-8")) not in (4, 6, 8):
            ui.tell("验证码长度与标准 AES 不兼容，未发送登录请求。")
        else:
            password = ui.secret("教务密码（不回显）> ")
            if not password:
                raise ClientError("密码不能为空。")
            encrypted = encrypt_password(password, code)
            status, result = _result(session.post_login(account, encrypted, code))
            if status >= 0:
                return _after_login(session, ui, result)
            if status == -302:
                return _second_factor(session, ui)
            message = _safe_message(result.get("message"), session, (account, password, encrypted, code))
            ui.tell(f"登录未通过。{message}")
        if index + 1 < MAX_IMAGES:
            again = ui.ask("输入 y 刷新验证码并手动重试，其余退出 > ")
            if again.strip().lower() != "y":
                return False
    ui.tell("本次验证码次数已用完。")
    return False


_Result = TypeVar("_Result")


def authenticate(session: Session, ui: Interaction, *, use_cookie: bool,
                 before_cookie_cards: Callable[[Session, Interaction], None] | None = None) -> bool:
    """验证一次会话。调用者持有会话，负责失败、退出或切换用户时清理。"""
    if not use_cookie:
        return password_login(session, ui)
    session.import_cookie(ui.secret("Cookie 请求头或 32 位 JSESSIONID 值（不回显）> "))
    if before_cookie_cards is not None:
        before_cookie_cards(session, ui)
    return check_cards(session, ui)


def run_session(session: Session, ui: Interaction, *, use_cookie: bool,
                before_cookie_cards: Callable[[Session, Interaction], None] | None = None,
                on_ready: Callable[[Session], _Result] | None = None) -> bool | _Result:
    try:
        ready = authenticate(session, ui, use_cookie=use_cookie,
                             before_cookie_cards=before_cookie_cards)
        if ready and on_ready is not None:
            return on_ready(session)
        return ready
    finally:
        session.clear()
