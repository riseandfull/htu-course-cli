"""网页教务网络面板。可分享的诊断事件单独生成，禁止转存页面详情。"""

import json
import math
import re
import ssl
import time
import zlib
from contextlib import contextmanager
from threading import Lock, local
from urllib.parse import parse_qsl, urlencode

from .calendar import extract_rows
from .transport import (
    ADD, CARDS, DROP, ENTRY, HOME, HOST, LOGIN, ORIGIN, PUBLIC, WELCOME,
    ClientError, DetailCancelled, redirect_hint,
)

_PREVIEW = 16_384
_SUMMARY = ("id", "at", "method", "name", "path", "status", "ms", "bytes", "code",
            "error", "pending", "type", "action", "receipt")
_PAGES = {ENTRY: "入口", HOME: "首页", WELCOME: "教务桌面", LOGIN: "登录",
          "/yzm": "验证码", CARDS: "选课卡片"}
_PARAMS = {
    PUBLIC + "kxkc": ("page", "rows", "sort", "order", "searchKey", "searchValue"),
    PUBLIC + "yxkc": ("sort", "order"),
    CARDS + "jxrl": ("xnxqdm", "kcrwdm", "_"),
    "/yzm": ("d",),
    ADD: ("kcrwdm", "kcmc", "qz", "hlct"),
    DROP: ("jxbdm", "kcrwdm", "kcmc"),
}
_ROUTES = frozenset(_PAGES) | frozenset(_PARAMS) | {PUBLIC + "config"}
_PUBLIC_VALUES = {
    "rows": ("50", "150"), "sort": ("kcrwdm",), "order": ("asc",),
    "searchKey": ("kcmc", "teaxm", "kcflmc", "jxbmc"), "hlct": ("0",),
}
_COURSE = ("kcrwdm", "kcmc", "jxbdm", "jxbmc", "kcptdm", "teaxm", "xf", "zxs",
           "pkrs", "jxbrs", "kcflmc", "kcdlmc", "xmmc", "sksj")
_TIMETABLE = ("zc", "xq", "jcdm2", "qssj", "jssj", "xs", "pkrs", "teaxms",
              "zdjxcdmc", "jxbmc", "kxh", "jxhjmc", "sknrjj")
_CONFIG = ("xnxqdm", "xnxqmc", "xklxdm", "xklxmc", "xkjd", "xksjd", "qssj", "jssj",
           "iscancel", "enableXkqz")
_PRIVATE = re.compile(
    r"(?i)://|[<>&?%=]|cookie|sessionid|token|authorization|bearer|verifycode|captcha|"
    r"pwd|password|passwd|secret|ticket|account|密钥|令牌|密码|[a-z0-9_-]{24,}"
)
_REQUEST_HEADERS = ("Accept", "Content-Type", "Origin", "Referer", "User-Agent", "X-Requested-With")
_DATE = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT"
_RESPONSE_HEADERS = {
    "Content-Type": (r"(?:application/(?:json|octet-stream)|text/(?:html|plain|javascript)|"
                     r"image/(?:gif|jpeg|png|webp))(?:\s*;\s*charset=['\"]?(?:utf-8|gbk|gb2312)['\"]?)?"),
    "Content-Length": r"\d{1,12}", "Content-Encoding": "gzip|deflate|br|identity",
    "Transfer-Encoding": "chunked|identity", "Connection": "keep-alive|close",
    "Date": _DATE, "Last-Modified": _DATE, "Expires": _DATE + "|-?1|0",
    "Retry-After": _DATE + r"|\d{1,9}", "Pragma": "no-cache",
    "Cache-Control": r"(?:no-store|no-cache|private|public|must-revalidate|max-age=\d{1,9}|,|\s)+",
}


def _arguments(path, raw, clean):
    allowed = _PARAMS.get(path)
    if not allowed or not raw:
        return {}
    return {k: clean(v) for k, v in parse_qsl(raw, keep_blank_values=True, max_num_fields=20)
            if k in allowed}


def _request(session, request):
    path, _, query = request.selector.partition("?")
    # 完整 URL 只用固定的门户路径和过滤后的参数重建。绝不保存原始表单和头。
    if path not in _ROUTES:
        path = ""
    clean = _filter(session)
    args = _arguments(path, query, clean)
    form = _arguments(path, request.data.decode("ascii"), clean) if request.data and path != LOGIN else {}
    headers = {"Host": HOST}
    for name in _REQUEST_HEADERS:
        value = request.get_header(name.capitalize())
        if value:
            headers[name] = value
    if request.data is not None:
        headers["Content-Length"] = str(len(request.data))
    return dict(
        method=request.get_method(), name=_PAGES.get(path, path.rsplit("/", 1)[-1]), path=path,
        url=ORIGIN + path + ("?" + urlencode(args) if args else ""), query=args, form=form,
        requestHeaders=headers, requestBytes=len(request.data or b""),
        connectTimeout=request.connect_timeout, readTimeout=request.read_timeout,
        responseHeaders={}, preview="", note="", httpsReused=None, connectMs=None,
        waitMs=None, downloadMs=None,
        status=None, ms=None, bytes=None, code=None, pending=True, type="", error="",
    )


def _filter(session, headers=None):
    # 接收到的 Cookie 尚未合并进 CookieJar，先防止本次响应的其他字段回显其值。
    incoming = []
    if headers is not None:
        for key in ("Set-Cookie", "Set-Cookie2"):
            for line in headers.get_all(key, ()):
                value = line.split(";", 1)[0].partition("=")[2].strip(' "')
                if value:
                    incoming.append(value)

    def clean(value, *, header=False):
        if value is None or type(value) is bool:
            return value
        if type(value) in (int, float) and not -1e15 < value < 1e15:
            return None
        if type(value) not in (int, float, str):
            return "已省略"
        text = str(value)
        if (len(text) > 600 or not text.replace("\n", "").replace("\r", "").isprintable()
                or (not header and _PRIVATE.search(text)) or session.contains_cookie_value(text)
                or any(c == text or len(c) >= 4 and c in text for c in incoming)):
            return "已隐藏"
        return value

    return clean


def _preview(item, reply, clean):
    path, raw = item["path"], reply.body
    if 300 <= reply.status < 400:
        item["_bodyKind"] = "redirect"
        item["note"] = redirect_hint(reply, path) + "未记录跳转地址。"
        return
    if path in _PAGES or not path:
        item["_bodyKind"] = "omitted"
        item["note"] = "登录、验证码及门户页面仅记录请求元数据。"
        return
    if not raw:
        item["_bodyKind"] = "empty"
        item["note"] = "响应正文为空。"
        return

    def fields(row, keys):
        return {k: clean(row[k]) for k in keys if k in row} if isinstance(row, dict) else {}

    if path == CARDS + "jxrl":
        rows = extract_rows(raw.decode("utf-8-sig"))
        if rows is None:
            item["note"] = "未识别静态日历数据，HTML 和脚本已省略。"
            return
        item.update(_bodyKind="calendar", _rowCount=len(rows))
        data = {"data": [fields(row, _TIMETABLE) for row in rows[:50]]}
        item["note"] = f"仅展示 HTML 中的静态日历数据，共 {len(rows)} 行，最多预览 50 行。"
    else:
        obj = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(obj, dict):
            raise ValueError
        item["_bodyKind"] = "json"
        data = fields(obj, ("code", "message", "total"))
        code = data.get("code")
        if type(code) in (str, int) and re.fullmatch(r"-?[0-9]{1,9}", str(code)):
            item["code"] = int(code)
        item["note"] = "仅展示已识别的业务字段。"
        if path == PUBLIC + "config" and isinstance(obj.get("data"), dict):
            config = obj["data"]
            data["data"] = fields(config, _CONFIG)
            if isinstance(config.get("xkkz"), dict):
                data["data"]["xkkz"] = fields(config["xkkz"], _CONFIG)
            if isinstance(config.get("xkjdmc"), list):
                data["data"]["xkjdmc"] = [clean(n) for n in config["xkjdmc"][:16]]
        elif path in (PUBLIC + "kxkc", PUBLIC + "yxkc") and isinstance(obj.get("rows"), list):
            rows = obj["rows"]
            item["_rowCount"] = len(rows)
            total = data.get("total")
            if type(total) in (int, str) and re.fullmatch(r"[0-9]{1,6}", str(total)):
                item["_total"] = int(total)
            data["rows"] = [fields(row, _COURSE) for row in rows[:50]]
            item["note"] += f"本次返回 {len(rows)} 行，最多预览 50 行。"
        elif path in (ADD, DROP) and type(obj.get("data")) is bool:
            data["data"] = obj["data"]
    preview = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
    if len(preview) > _PREVIEW:
        item["note"] += f"内容过长，仅展示前 {_PREVIEW} 个字符。"
    item["preview"] = preview[:_PREVIEW]


def _response(session, reply, item):
    item.update(status=reply.status, bytes=len(reply.body))
    clean = _filter(session, reply.headers)
    for key, pattern in _RESPONSE_HEADERS.items():
        value = reply.headers.get(key, "").strip()
        if (value and len(value) <= 160 and re.fullmatch(pattern, value, re.I | re.ASCII)
                and clean(value, header=True) == value):
            item["responseHeaders"][key] = value
    item["type"] = item["responseHeaders"].get("Content-Type", "").split(";")[0]
    _preview(item, reply, clean)


def _error(exc):
    # 异常消息、URL、堆栈中均可能有敏感数据。
    if isinstance(exc, DetailCancelled):
        return "请求已取消"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "HTTPS 证书校验失败"
    if isinstance(exc, ssl.SSLError):
        return "TLS 连接异常"
    if isinstance(exc, TimeoutError):
        return "请求超时"
    if isinstance(exc, ConnectionError):
        return "连接中断"
    return "请求未完成"


def _number(value, low, high):
    if type(value) in (int, float) and low <= value <= high:
        return value
    return None


def _shareable(event, item, record):
    """请求仅记允许的字段名和少量固定参数。响应仅记状态、格式、数量和耗时。"""
    path = item["path"] if item["path"] in _ROUTES else ""
    action = item["action"] if re.fullmatch(r"a[1-9][0-9]{0,15}", item["action"]) else ""
    receipt = item["receipt"]
    if not action or not re.fullmatch(action + r"r[1-9][0-9]{0,15}", receipt):
        receipt = ""
    fields = dict(requestId=item["id"], action=action, receipt=receipt,
                  method=item["method"] if item["method"] in ("GET", "POST") else "",
                  name=_PAGES.get(path, path.rsplit("/", 1)[-1]), path=path)
    if event == "request":
        allowed = _PARAMS.get(path, ())
        params = {}
        for name in ("query", "form"):
            values = record[name]
            keys = [key for key in allowed if key in values]
            fields[name + "Keys"] = keys
            for key in keys:
                value = values[key]
                if value in _PUBLIC_VALUES.get(key, ()) or (
                        key == "page" and re.fullmatch(r"[1-9][0-9]{0,3}", value)):
                    params[key] = value
        fields.update(params=params, requestBytes=record["requestBytes"],
                      connectTimeout=_number(record["connectTimeout"], 1, 3600),
                      readTimeout=_number(record["readTimeout"], 1, 3600))
    elif event != "link":
        # type 只来自 _RESPONSE_HEADERS 匹配的 MIME，error 只来自 _error 的固定文案。
        fields.update(status=_number(item["status"], 100, 599), code=_number(item["code"], -99999, 99999),
                      type=item["type"], error=item["error"], bytes=item["bytes"],
                      bodyKind="error" if event == "error" else record.get("_bodyKind", "unrecognized"),
                      rowCount=record.get("_rowCount"), total=record.get("_total"))
        fields["httpsReused"] = record["httpsReused"] if type(record["httpsReused"]) is bool else None
        for key in ("ms", "connectMs", "waitMs", "downloadMs"):
            fields[key] = _number(record[key], 0, 86_400_000)
    return fields


class NetworkTrace:
    """请求按发起顺序编号。已完成的详情按条压缩，只有查看某条时才解压。"""

    # 调用方在同一线程完成一项业务操作。后台预读和并行日历各有独立上下文。
    _scope = local()

    def __init__(self, on_event=None):
        self._lock = Lock()
        self._items = []
        self._version = 0
        self._closed = False
        self.on_event = on_event

    def _emit(self, event, item, record=None):
        """同步通知本机诊断模块。只传独立的白名单对象，不传网络面板原数据。"""
        notify = self.on_event
        if notify is None:
            return
        try:
            fields = _shareable(event, item, record)
            notify(event, fields)
        except Exception:
            # 记录失败不得中止发送、覆盖原始异常，或影响写入结果。
            pass

    @classmethod
    @contextmanager
    def action(cls, key):
        state = cls._scope
        state.key, state.targets, state.receipt = key, {}, ""
        try:
            yield
        finally:
            state.__dict__.clear()

    @classmethod
    def receipt(cls, task):
        state = cls._scope
        if not getattr(state, "key", ""):
            return ""
        return state.targets.setdefault(task, f"{state.key}r{len(state.targets) + 1}")

    @contextmanager
    def target(self, task):
        self._scope.receipt = self.receipt(task)
        try:
            yield
        finally:
            self._scope.receipt = ""

    def attach_calendar(self, request):
        """前台接手预读时，按同一下载对象关联已经发出和将要发出的请求。"""
        action = getattr(self._scope, "key", "")
        if not action:
            return
        with self._lock:
            if self._closed:
                return
            request.trace_action = action
            for key in getattr(request, "trace_ids", ()):
                self._items[key - 1]["action"] = action
                self._version += 1
                self._emit("link", self._items[key - 1])

    def _begin(self, record, request):
        item = {k: record[k] for k in _SUMMARY if k in record}
        item["action"] = getattr(self._scope, "key", "")
        item["receipt"] = getattr(self._scope, "receipt", "")
        item["_details"] = record
        item["_search"] = " ".join((record["url"], str(record["form"]), record["name"])).casefold()
        with self._lock:
            if self._closed:
                return None
            key = len(self._items) + 1
            item.update(id=key, at=int(time.time() * 1000))
            if request.detail is not None and record["path"] == CARDS + "jxrl":
                detail = request.detail
                item["action"] = getattr(detail, "trace_action", item["action"])
                detail.trace_ids = (*getattr(detail, "trace_ids", ()), key)
            self._items.append(item)
            self._version += 1
            self._emit("request", item, record)
            return key

    def _finish(self, key, record, result):
        record.update(result)
        details = {k: v for k, v in record.items() if k not in _SUMMARY and not k.startswith("_")}
        try:
            packed = zlib.compress(json.dumps(details, ensure_ascii=False, separators=(",", ":"),
                                               allow_nan=False).encode(), level=2)
        except Exception:
            packed = dict(details, preview="", note="预览不可用。")
        with self._lock:
            if not self._closed:
                item = self._items[key - 1]
                item.update({k: v for k, v in result.items() if k in _SUMMARY})
                item["_details"] = packed
                self._version += 1
                self._emit("error" if result.get("error") else "response", item, record)

    def capture(self, session, request, send):
        # 记录与业务隔离。任何预览解析问题都不能影响写入结果或触发额外传输。
        try:
            record = _request(session, request)
            key = self._begin(record, request)
        except Exception:
            key = None
        if key is None:
            return send()
        started = time.perf_counter()
        result = {}
        try:
            reply = send()
        except Exception as exc:
            result.update(error=_error(exc), status=getattr(request, "http_status", None))
            raise
        else:
            result["ms"] = round((time.perf_counter() - started) * 1000, 2)
            result.update(path=record["path"], responseHeaders={})
            try:
                _response(session, reply, result)
            except Exception:
                result.update(preview="", note="响应格式未识别或无法安全解析，正文已省略。")
            return reply
        finally:
            result.setdefault("ms", round((time.perf_counter() - started) * 1000, 2))
            reused = getattr(request, "https_reused", None)
            result.update(pending=False, httpsReused=reused if type(reused) is bool else None)
            for field, attr in (("connectMs", "connect_ms"), ("waitMs", "wait_ms"), ("downloadMs", "download_ms")):
                result[field] = _number(getattr(request, attr, None), 0, 86_400_000)
            self._finish(key, record, result)

    def clear(self):
        with self._lock:
            self._items.clear()
            self._version += 1
            self._closed = True

    def _stats(self):
        return dict(version=self._version, total=len(self._items), count=len(self._items))

    def stats(self):
        with self._lock:
            return self._stats()

    def read(self, args):
        if "id" in args:
            key = args["id"]
            with self._lock:
                if type(key) is not int or not 1 <= key <= len(self._items):
                    raise ClientError("该请求已不在当前会话的网络记录中。")
                item = self._items[key - 1]
                summary = {k: item[k] for k in _SUMMARY}
                data = item["_details"]
            details = json.loads(zlib.decompress(data)) if isinstance(data, bytes) else data
            return {**details, **summary}
        page, size = args.get("page", 1), args.get("size", 50)
        method, status, q = args.get("method", ""), args.get("status", ""), args.get("q", "")
        link = args.get("link", "")
        if (type(page) is not int or page < 1 or type(size) is not int or not 1 <= size <= 100
                or not isinstance(q, str) or len(q) > 150 or method not in ("", "GET", "POST")
                or not isinstance(link, str) or (link and not re.fullmatch(r"a[1-9]\d{0,18}(?:r[1-9]\d{0,18})?", link))
                or status not in ("", "failed", "pending", "2xx", "3xx", "4xx", "5xx")):
            raise ClientError("网络记录查询条件无效。")
        term = q.strip().casefold()
        action, _, receipt = link.partition("r")

        def include(r):
            # 批次、监控轮次的共用清单属于本操作的每张回执，其他教学班的提交不得混入。
            if link and (r["action"] != action or (receipt and r["receipt"] not in ("", link))):
                return False
            if method and r["method"] != method:
                return False
            http = r["status"] or 0
            if status == "failed" and not (r["error"] or http >= 400 or (r["code"] or 0) < 0):
                return False
            if status == "pending" and not r["pending"]:
                return False
            if status.endswith("xx") and http // 100 != int(status[0]):
                return False
            return not term or term in r["_search"] or any(term in str(r[k]).casefold() for k in (
                "method", "status", "code", "error", "type"))

        with self._lock:
            rows = [r for r in self._items if include(r)] if (term or method or status or link) else self._items
            page = min(page, max(1, math.ceil(len(rows) / size)))
            end = len(rows) - (page-1)*size
            items = [{k: r[k] for k in _SUMMARY} for r in reversed(rows[max(0,end-size):end])]
            return dict(**self._stats(), page=page, size=size, matched=len(rows), items=items)
