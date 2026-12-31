"""固定教务站点、手动跳转、内存 Cookie。仅教学日历可共用两个读取通道。"""

import http.client
import re
import socket
import ssl
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from email.message import Message
from http.cookiejar import Cookie, CookieJar
from threading import Condition, Event, Lock, RLock
from typing import Callable
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request

HOST = "jwc.htu.edu.cn"
ORIGIN = "https://" + HOST
ENTRY = "/new/"
HOME = "/"
LOGIN = "/new/login"
WELCOME = "/new/welcome.page"
# 只为已核实的类别建立路由。卡片、请求来源、业务接口和本地快照共用此代码。
CATEGORY_ID = "01"
COURSE_PAGE = f"/xsxk.html?xklxdm={CATEGORY_ID}"
CARDS = "/new/student/xsxk/"
PUBLIC = CARDS + f"xklx/{CATEGORY_ID}/"
ADD = PUBLIC + "add"
DROP = PUBLIC + "cancel"
WRITES = {ADD: "选课", DROP: "退选"}
JSON_READS = (PUBLIC + "config", PUBLIC + "kxkc", PUBLIC + "yxkc")
HTML_READS = (CARDS + "jxrl",)
DETAIL_LIMIT = 2
MAX_BODY = 2 * 1024 * 1024
BACKOFF = (0.5, 1.0)
_LOGIN_FIELDS = re.compile(rb"""<input\b[^>]*?\sname\s*=\s*["']?(account|pwd|verifycode)(?=["'\s/>])""", re.I)


class ClientError(Exception):
    """只用固定的、允许向终端显示的错误说明。"""


class UncertainWrite(ClientError):
    """请求可能已经送达，禁止重放。"""


class DetailCancelled(ClientError):
    """只取消当前课程资料，不结束登录会话。"""


class DetailRequest:
    """一个日历任务独享的取消信号，跨多次退避共用。"""

    def __init__(self):
        self.stopped = Event()
        self._lock = Lock()
        self._socket = None

    def check(self):
        if self.stopped.is_set():
            raise DetailCancelled("已停止读取课程资料。") from None

    def cancel(self):
        self.stopped.set()
        with self._lock:
            sock = self._socket
            self._socket = None
        if sock is not None:
            # 只唤醒正在阻塞的收发。连接和响应仍由发起请求的线程负责关闭。
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def bind(self, sock):
        with self._lock:
            self.check()
            self._socket = sock

    def unbind(self):
        with self._lock:
            self._socket = None


@dataclass(frozen=True)
class Timeouts:
    """客户端的单次阻塞等待时间（秒），与学校的处理时限无关。"""
    connect: int = 8
    read: int = 60
    config: int = 60
    add: int = 300

    def __post_init__(self):
        for value in (self.connect, self.read, self.config, self.add):
            if type(value) is not int or not 1 <= value <= 3600:
                raise ClientError("超时参数须为 1 至 3600 之间的整数秒。")


class PortalRequest(Request):
    """超时仅交给客户端套接字，不加入请求头或表单。"""
    def __init__(self, path: str, data: bytes | None, timeouts: Timeouts):
        super().__init__(ORIGIN + path, data=data)
        self.detail: DetailRequest | None = None
        # 卡片由教务桌面打开，选课接口由公共任选页发起。只发送固定同站来源。
        endpoint = path.partition("?")[0]
        xhr = endpoint in JSON_READS or endpoint in HTML_READS or endpoint in WRITES
        if path == CARDS or xhr:
            self.add_header("User-Agent", "HTU-Course-CLI/1.0")
            self.add_header("Referer", ORIGIN + (COURSE_PAGE if xhr else WELCOME))
        if path == CARDS:
            self.add_header("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
        if xhr:
            self.add_header("X-Requested-With", "XMLHttpRequest")
            if endpoint in HTML_READS:
                self.add_header("Accept", "text/html, */*; q=0.01")
            else:
                self.add_header("Accept", "application/json, text/javascript, */*; q=0.01")
            if data is not None:
                self.add_header("Origin", ORIGIN)
        if data:
            content_type = "application/x-www-form-urlencoded"
            if endpoint in JSON_READS or endpoint in WRITES:
                content_type += "; charset=UTF-8"
            self.add_header("Content-Type", content_type)
        self.connect_timeout = timeouts.connect
        if endpoint in WRITES:
            self.read_timeout = timeouts.add
        elif endpoint == PUBLIC + "config":
            self.read_timeout = timeouts.config
        else:
            self.read_timeout = timeouts.read


@dataclass(repr=False)
class Reply:
    status: int
    headers: Message
    body: bytes

    def info(self) -> Message:
        # CookieJar 使用与 urllib 相同的响应接口。
        return self.headers


def redirect_hint(reply: Reply, requested: str = CARDS) -> str:
    """只描述已核实的站内地址，不输出 Location 中的用户数据或票据。"""
    unknown = "跳转目标未确认，请核对会话与权限。"
    location = reply.headers.get("Location", "").strip()
    if not location or not location.isprintable() or "\\" in location:
        return unknown
    # 浏览器可收到相对跳转。仅归一化用于说明目标，不作为可访问地址返回。
    try:
        target = urlsplit(urljoin(ORIGIN + requested.partition("?")[0], location))
    except ValueError:
        return unknown
    if target.scheme != "https" or target.netloc != HOST:
        return unknown
    route = target.path or HOME
    if route == COURSE_PAGE.partition("?")[0]:
        route += "?" + target.query
    for path, title in ((HOME, "教务首页"), (ENTRY, "教务入口"), (WELCOME, "教务桌面"),
                        (CARDS, "选课卡片"), (COURSE_PAGE, "公共任选页")):
        if route == path:
            if path == HOME:
                return "跳回教务首页。请核对当前会话，必要时重新登录。"
            return f"跳至{title}。请核对会话与权限。"
    return unknown


def _attach_cookies(jar: CookieJar, request: PortalRequest) -> bool:
    jar.add_cookie_header(request)
    # 手动导入的根路径 JSESSIONID 与后续 /new 范围的同名会话可能同时匹配。
    # CookieJar 按路径从长到短排列，只发第一个匹配会话，保留其他 Cookie。
    raw = request.get_header("Cookie", "")
    parts = raw.split("; ")
    kept = []
    found = False
    for part in parts:
        if part.startswith("JSESSIONID="):
            if found:
                continue
            found = True
        kept.append(part)
    if len(kept) != len(parts):
        request.add_unredirected_header("Cookie", "; ".join(kept))
    return found


def https_exchange(request: PortalRequest) -> Reply:
    """仅由显式启用联网的入口调用。无自动跳转、代理、重试或落盘。"""
    started = time.perf_counter()
    # 明确加载系统信任根，不读取 SSLKEYLOGFILE 等调试配置。
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    connection = http.client.HTTPSConnection(HOST, timeout=request.connect_timeout, context=context)
    detail = request.detail
    try:
        if detail is not None:
            detail.check()
            # 建连期间取消时不再发送 GET。先保留套接字引用，兼容响应头要求关闭连接的情形。
            connection.connect()
            detail.bind(connection.sock)
        connection.request(
            request.get_method(), request.selector, body=request.data,
            headers=dict(request.header_items()),
        )
        if connection.sock is not None:
            connection.sock.settimeout(request.read_timeout)
        with connection.getresponse() as response:
            received = time.perf_counter()
            request.wait_ms = round((received - started) * 1000, 2)
            request.http_status = response.status
            body = response.read(MAX_BODY + 1)
            request.download_ms = round((time.perf_counter() - received) * 1000, 2)
            if len(body) > MAX_BODY:
                raise ClientError("响应超过 2 MiB，已停止处理。")
            if response.length:
                raise http.client.IncompleteRead(body)
            return Reply(response.status, response.headers, body)
    finally:
        if detail is not None:
            detail.unbind()
        connection.close()


def _read_cookie_header(raw: str) -> list[tuple[str, str]]:
    if not raw.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ClientError("Cookie 包含非 ASCII 字符或控制字符。")
    raw = raw.strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:].strip()
    # 只有单独输入且符合已观察格式时才补名称，保留大小写和前导零。
    if re.fullmatch(r"[0-9a-fA-F]{32}", raw):
        return [("JSESSIONID", raw)]
    if "=" not in raw:
        raise ClientError("请输入单行 Cookie 请求头，或单独粘贴 32 位十六进制 JSESSIONID 值。")
    result = {}
    for pair in raw.split(";"):
        name, sep, value = pair.strip().partition("=")
        if (
            not sep
            or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
            or not re.fullmatch(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*", value)
            or name in result
            or name.lower() in {"domain", "path", "expires", "max-age", "samesite"}
        ):
            raise ClientError("请粘贴单行 Cookie 请求头，避免重名字段或 Set-Cookie 属性。")
        result[name] = value
    if result.get("JSESSIONID") == "":
        raise ClientError("JSESSIONID 不能为空。")
    if not any(result.values()):
        raise ClientError("Cookie 不能为空。")
    return list(result.items())


class Session:
    def __init__(self, exchange: Callable[[PortalRequest], Reply], sleep=time.sleep, *,
                 timeouts=Timeouts(), monotonic=time.monotonic):
        self._exchange = exchange
        self._sleep = sleep
        self.timeouts = timeouts
        self.monotonic = monotonic
        self._jar = CookieJar()
        self._io_lock = RLock()
        self._channels = Condition()
        self._exclusive_count = 0
        self._reading = 0
        self._cookie_lock = RLock()
        self._write_states: dict[str, str] = {}
        self.add_count = 0
        self.drop_count = 0
        self._halted = False
        self._previous_cookies = set()
        self._read_stop = ContextVar("read_stop", default=None)
        # 仅网页端启用本会话的内存网络面板。命令行无额外解析或记录开销。
        self.network = None

    @contextmanager
    def cancellable_read(self, signal):
        """仅供独立的只读任务使用。选退课的查重、提交和对账不进入这个上下文。"""
        token = self._read_stop.set(signal)
        try:
            yield
        finally:
            self._read_stop.reset(token)

    @property
    def add_attempted(self) -> bool:
        return self.add_count > 0

    @property
    def drop_attempted(self) -> bool:
        return self.drop_count > 0

    def write_state(self, task: str) -> str:
        """仅记录本会话内该任务的操作结果，不代替已选课程清单。"""
        return self._write_states.get(task, "")

    @contextmanager
    def _exclusive(self):
        """普通请求一旦排队，即停止接纳新的并发读取。选退课可嵌套占用独占通道。"""
        with self._channels:
            self._exclusive_count += 1
        try:
            with self._io_lock:
                with self._channels:
                    self._channels.wait_for(lambda: not self._reading)
                yield
        finally:
            with self._channels:
                self._exclusive_count -= 1
                self._channels.notify_all()

    @contextmanager
    def write_phase(self):
        """等待正在执行的读取结束，留出连续时段做最终检查、写入和对账。"""
        with self._exclusive():
            if self.halted:
                raise ClientError("会话已停止，不再发送请求。")
            yield

    def _check_write(self, task: str) -> str:
        if self.halted:
            raise ClientError("会话已停止，不再发送请求。")
        state = self.write_state(task)
        if state == "unknown":
            raise ClientError("该课程上次操作结果未知，请先核对已选记录。为避免重复操作，本会话禁止重发该任务。")
        return state

    def check_add(self, task: str) -> None:
        if self._check_write(task) == "selected":
            raise ClientError("该课程已选，禁止重发。仍可选择其他课程。")

    def check_drop(self, task: str) -> None:
        if self._check_write(task) == "dropped":
            raise ClientError("该课程已退选，禁止重发。仍可操作其他课程。")

    def _finish_write(self, task: str, state: str) -> None:
        # 未明确收到结果时保持 unknown。明确拒绝时还原本次操作前的状态。
        with self._cookie_lock:
            if self.halted:
                return
            if state:
                self._write_states[task] = state
            else:
                self._write_states.pop(task, None)

    @property
    def halted(self) -> bool:
        return self._halted

    def _stop(self, message: str, *, write_unknown=False):
        # 上层即使捕获了错误（例如对账失败），也不能恢复该次会话的请求。
        with self._cookie_lock:
            self._halted = True
        if write_unknown:
            raise UncertainWrite(message) from None
        raise ClientError(message) from None

    def import_cookie(self, raw: str) -> None:
        with self._cookie_lock:
            if self.halted:
                raise ClientError("会话已停止，不能再导入 Cookie。")
            for name, value in _read_cookie_header(raw):
                self._jar.set_cookie(Cookie(
                    version=0, name=name, value=value, port=None, port_specified=False,
                    domain=HOST, domain_specified=False, domain_initial_dot=False,
                    path="/", path_specified=True, secure=True, expires=None,
                    discard=True, comment=None, comment_url=None, rest={},
                ))

    def config_cookie(self) -> str:
        """仅在内存构造下一次查询配置的请求，不访问学校或输出请求头。"""
        with self._cookie_lock:
            if self.halted:
                raise ClientError("会话已停止，无法保存登录信息。")
            request = PortalRequest(PUBLIC + "config", b"", self.timeouts)
            _attach_cookies(self._jar, request)
            return request.get_header("Cookie", "")

    def contains_cookie_value(self, text: str) -> bool:
        with self._cookie_lock:
            values = self._previous_cookies | {c.value for c in self._jar if c.value}
        # 短标志值（如单个数字）不应导致所有课程号都被隐藏。
        return any(v == text or (len(v) >= 4 and v in text) for v in values)

    def _cookie_state(self):
        return {(c.name, c.domain, c.path, c.value, c.expires, c.secure) for c in self._jar}

    def _accept_cookies(self, reply, request, sent):
        """调用方持有 Cookie 锁。并发期间同名值若已经变化，迟到的响应不得把它改回去。"""
        if "Set-Cookie" not in reply.headers and "Set-Cookie2" not in reply.headers:
            return
        previous = tuple(self._jar)
        self._previous_cookies.update(c.value for c in previous if c.value)
        changed = {item[0] for item in sent ^ self._cookie_state()} if sent is not None else set()
        self._jar.extract_cookies(reply, request)
        if changed:
            # 仍让 CookieJar 检查其他名称的路径、域、失效时间等规则。
            for cookie in tuple(self._jar):
                if cookie.name in changed:
                    if cookie.value:
                        self._previous_cookies.add(cookie.value)
                    self._jar.clear(cookie.domain, cookie.path, cookie.name)
            for cookie in previous:
                if cookie.name in changed:
                    self._jar.set_cookie(cookie)

    def clear(self) -> None:
        # 注销不等慢请求返回，稍后到达的响应也不得恢复旧会话。
        with self._cookie_lock:
            self._halted = True
            self._jar.clear()
            self._previous_cookies.clear()
            self._write_states.clear()
            if self.network is not None:
                self.network.clear()

    def get(self, path: str) -> Reply:
        if path not in (HOME, ENTRY, WELCOME, CARDS) and not re.fullmatch(r"/yzm\?d=[0-9]+", path):
            raise ClientError("未确认的请求路径，已停止。")
        return self._request(path, None)

    def post_login(self, account: str, encrypted: str, code: str) -> Reply:
        body = urlencode({"account": account, "pwd": encrypted, "verifycode": code})
        return self._request(LOGIN, body.encode("ascii"))

    def read_public(self, operation: str, params: dict, *, detail: DetailRequest | None = None) -> Reply:
        if operation in ("config", "kxkc", "yxkc"):
            signal = self._read_stop.get()
            if signal is not None:
                with self._exclusive():
                    signal.check()
                    return self._request_locked(PUBLIC + operation, urlencode(params).encode("ascii"), detail=signal)
            return self._request(PUBLIC + operation, urlencode(params).encode("ascii"))
        if operation == "jxrl":
            return self._request(CARDS + operation + "?" + urlencode(params), None, detail=detail)
        raise ClientError("未知的只读操作。")

    def _add_once(self, task: str, name: str, weight: str) -> Reply:
        # 首次表单只发送抓包所见的四项。遇到验证要求时停止。
        data = urlencode({"kcrwdm": task, "kcmc": name, "qz": weight,
                          "hlct": "0"}).encode("ascii")
        with self._exclusive():
            with self._cookie_lock:
                self.check_add(task)
                self._write_states[task] = "unknown"
                self.add_count += 1
            return self._request_locked(ADD, data)

    def _drop_once(self, jxbdm: str, kcrwdm: str, kcmc: str) -> Reply:
        data = urlencode({"jxbdm": jxbdm, "kcrwdm": kcrwdm, "kcmc": kcmc}).encode("ascii")
        with self._exclusive():
            with self._cookie_lock:
                self.check_drop(kcrwdm)
                self._write_states[kcrwdm] = "unknown"
                self.drop_count += 1
            return self._request_locked(DROP, data)

    def _request(self, path: str, data: bytes | None, *, detail=None) -> Reply:
        if detail is None or data is not None or path.partition("?")[0] not in HTML_READS:
            with self._exclusive():
                return self._request_locked(path, data)
        # 资料 GET 各用独立 HTTPS 连接，排队期间仍可取消，不会干扰选退课。
        with self._channels:
            while self._exclusive_count or self._reading >= DETAIL_LIMIT:
                detail.check()
                self._channels.wait(0.05)
            detail.check()
            self._reading += 1
        try:
            return self._request_locked(path, data, detail=detail)
        finally:
            with self._channels:
                self._reading -= 1
                self._channels.notify_all()

    def _send_once(self, request):
        def send():
            if request.detail is None:
                return self._exchange(request)
            try:
                return self._exchange(request)
            finally:
                # 包括断开套接字引发的异常和无法中断的模拟传输，均不再重试。
                request.detail.check()

        if self.network is None:
            return send()
        return self.network.capture(self, request, send)

    def _request_locked(self, path: str, data: bytes | None, *, detail=None) -> Reply:
        if self._halted:
            raise ClientError("会话已停止，不再发送请求。")
        # 日历的网络、格式错误由资料加载器统一计次，不能叠加两层重试。
        delays = BACKOFF if data is None and path.partition("?")[0] not in HTML_READS else ()
        writing = WRITES.get(path)
        started = self.monotonic()
        for attempt in range(len(delays) + 1):
            request = PortalRequest(path, data, self.timeouts)
            request.detail = detail
            with self._cookie_lock:
                if self._halted:
                    raise ClientError("会话已停止，不再发送请求。")
                has_session = _attach_cookies(self._jar, request)
                sent_state = self._cookie_state() if detail is not None else None
            try:
                if detail is not None:
                    detail.check()
                reply = self._send_once(request)
            except ssl.SSLCertVerificationError:
                self._stop("HTTPS 证书或主机名校验失败，已停止。请勿忽略安全警告。")
            except (ssl.SSLEOFError, ssl.SSLZeroReturnError):
                if writing:
                    raise UncertainWrite(f"TLS 连接中断，{writing}结果未知。") from None
                raise ClientError("TLS 连接中断，已停止。") from None
            except ssl.SSLError:
                self._stop("TLS 连接或证书校验失败，已停止。")
            except (TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
                if attempt == len(delays):
                    if writing:
                        raise UncertainWrite(f"{writing}请求结果未知。") from None
                    if path.startswith(PUBLIC) and data is not None:
                        kind = "超时" if isinstance(exc, TimeoutError) else "中断"
                        raise ClientError(f"{path[len(PUBLIC):]} 查询{kind}，未获取结果，未重发。") from None
                    if data is not None:
                        raise ClientError("POST 请求中断，结果未知。未自动重发。") from None
                    raise ClientError("读取教务页面失败，已达到重试上限。") from None
            except (OSError, http.client.HTTPException, ValueError):
                if writing:
                    raise UncertainWrite(f"{writing}请求结果未知。") from None
                raise ClientError("网络连接或 HTTP 响应异常，已停止请求。") from None
            else:
                with self._cookie_lock:
                    if detail is not None:
                        detail.check()
                    if self._halted:
                        raise ClientError("会话已结束，已丢弃迟到的响应。")
                    self._accept_cookies(reply, request, sent_state)
                if reply.status == 429 or (
                    reply.status >= 400 and "Retry-After" in reply.headers
                ):
                    self._stop("服务器要求稍后再试，已停止，不会自动重发。")
                if path.startswith(CARDS):
                    operation = ("选课卡片页" if path == CARDS
                                 else path.partition("?")[0].rsplit("/", 1)[-1])
                    if 300 <= reply.status < 400 or reply.status in (401, 403):
                        elapsed = self.monotonic() - started
                        sent = "已携带" if has_session else "未携带"
                        reason = (redirect_hint(reply, path) + "未跟随跳转。" if reply.status < 400
                                  else "会话或权限待核实，已停止。")
                        self._stop(
                            f"{request.get_method()} {operation} 返回 HTTP {reply.status}"
                            f"（耗时 {elapsed:.2f} 秒，{sent} JSESSIONID）。{reason}",
                            write_unknown=bool(writing))
                    if reply.body.lstrip().startswith(b"<") and len({
                        key.lower() for key in _LOGIN_FIELDS.findall(reply.body)
                    }) == 3:
                        self._stop(f"{operation} 响应出现登录表单，会话可能已过期。已停止，请重新登录。",
                                   write_unknown=bool(writing))
                if reply.status not in (502, 503, 504) or attempt == len(delays):
                    return reply
            self._sleep(delays[attempt])
        raise AssertionError("请求流程异常")
