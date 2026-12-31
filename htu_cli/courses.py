"""公共任选的只读操作。Cookie 登录可先用 config 检查会话，再验证卡片。"""

import json
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from itertools import combinations

from .calendar import Calendar, State, compare, parse_calendar
from .details import Details
from .selection import BEIJING, PERIOD, in_window
from .transport import CATEGORY_ID, ClientError, Reply, Session

TERM = "202602"
NOTICE = ("博约课正选启用名额缓释。退选不立即释放名额，选课结束前随机释放。"
          "超过 5 个待释放名额时后续释放会加快，未选满可在补选时补入。")

COURSE_FIELDS = {
    "kcmc": "课程名称", "jxbmc": "教学班", "xf": "学分", "zxs": "学时", "teaxm": "教师",
    "pkrs": "限选", "jxbrs": "已选", "kcflmc": "课程分类", "kcdlmc": "课程大类",
    "sksj": "后续上课时间", "kcrwdm": "任务号", "jxbdm": "班代码", "kcptdm": "平台 ID",
}


def printable(value) -> str:
    if type(value) is int:
        return str(value)
    if isinstance(value, str) and value.isprintable() and value == value.strip():
        return value
    return ""


def safe_text(session: Session, value) -> str:
    """仅展示所需字段，避免终端控制符、凭据和验证链接。"""
    if not isinstance(value, str) or not value:
        return ""
    if (not value.isprintable() or session.contains_cookie_value(value)
            or re.search(r"(?i)https?://|jsessionid|cookie|token|authorization|bearer\s|"
                         r"(?:pwd|password|密钥|令牌|密码)\s*[:=：]|[a-z0-9_-]{40,}", value)):
        return "【内容可能包含敏感信息或控制字符，已隐藏】"
    return value


def reply_message(session: Session, value) -> str:
    """保留回执提示文字，合并换行和全角空格，过滤凭据、链接和控制字符。"""
    if not isinstance(value, str):
        return ""
    return safe_text(session, re.sub(r"[\r\n\t　]+", " ", value).strip())


def _people(value) -> int | None:
    text = printable(value)
    return int(text) if re.fullmatch("[0-9]{1,9}", text) else None


def seat_opportunity(row: dict) -> bool | None:
    """只比较列表人数。学校启用名额缓释，人数差不保证实时可用。"""
    cap, used = _people(row.get("pkrs")), _people(row.get("jxbrs"))
    return None if cap is None or used is None else used < cap


def course_value(session, row, key):
    value = row.get(key)
    if key == "sksj" and isinstance(value, str):
        # 网页的后续上课时间常有尾换行，也可有多段，不原样输出控制字符。
        parts = [safe_text(session, segment.strip(" "))
                 for segment in re.split(r"\r\n|\n|\r", value) if segment.strip(" ")]
        return "  /  ".join(parts) or "未知"
    if key in ("jxbrs", "pkrs") and _people(value) is None:
        return "未知"
    if key in ("xf", "zxs") and type(value) is float and math.isfinite(value):
        value = str(value)
    return safe_text(session, printable(value)) or "未知"


@dataclass(frozen=True)
class ConfigSnapshot:
    code: int
    elapsed: float
    fields: tuple[str, ...]
    can_drop: bool | None = None
    weighted: bool | None = None
    term_id: str = ""
    term: str = ""
    phase: str = ""
    category_id: str = ""
    category: str = ""
    message: str = ""

    @property
    def summary(self):
        drop = {True: "可退选", False: "不可退选", None: "退选待核对"}[self.can_drop]
        phase = self.phase + "（推断）" if self.phase else "阶段待核对"
        category = f"{self.category}  ·  " if self.category else ""
        return f"{self.term or '学期待核对'}  ·  {category}{phase}  ·  {drop}"


def _category_id(session, data):
    """旧配置可以缺少代码。若提供了代码，各层都须与当前请求使用的类别一致。"""
    category_id = ""
    for prefix, obj in (("data", data), ("data.xkkz", data.get("xkkz"))):
        if not isinstance(obj, dict) or "xklxdm" not in obj:
            continue
        category_id = obj["xklxdm"]
        if category_id != CATEGORY_ID:
            text = printable(category_id)
            actual = text if re.fullmatch("[0-9]{1,8}", text) and not session.contains_cookie_value(text) else "未知"
            raise ClientError(f"选课类别不一致，{prefix}.xklxdm 为 {actual}，当前仅支持公共任选 {CATEGORY_ID}。"
                              "已停止本次会话，请核对教务页面的选课类型。")
    return category_id


def _snapshot(session, code, elapsed, data, message=""):
    category_id = _category_id(session, data)
    control = data.get("xkkz")
    control = control if isinstance(control, dict) else {}
    def plain(value):
        text = printable(value)
        return text if len(text) <= 64 and safe_text(session, text) == text else ""

    def flag(value):
        return value if type(value) is bool else None

    # 仅作界面提示。单次网页样本中 xkjd=2 对应数组第二项，未知时不猜阶段。
    stage = control.get("xkjd")
    names = data.get("xkjdmc")
    phase = ""
    if type(stage) is int and isinstance(names, list) and 1 <= stage <= len(names):
        phase = plain(names[stage - 1])
    # 名称只用于展示，不能由名称推断类别代码或切换接口。
    category = plain(control.get("xklxmc")) or plain(data.get("xklxmc"))
    if not re.fullmatch(r"[\u4e00-\u9fff][\u4e00-\u9fff 0-9（）()·-]{0,23}", category):
        category = ""
    return ConfigSnapshot(code, elapsed, _status_fields(session, data),
                          can_drop=flag(control.get("iscancel")), weighted=flag(data.get("enableXkqz")),
                          term_id=plain(control.get("xnxqdm")), term=plain(control.get("xnxqmc")),
                          phase=phase, category_id=category_id, category=category, message=message)


def _status_fields(session: Session, data) -> tuple[str, ...]:
    """仅展示观察过的键。保留层级和 JSON 类型，不为数字赋予阶段含义。"""
    data = data if isinstance(data, dict) else {}
    control = data.get("xkkz")
    control = control if isinstance(control, dict) else {}
    fields = []
    for key in ("xkjd", "xksjd", "qssj", "jssj", "xklxdm"):
        found = False
        sources = [("data.xkkz.", control)]
        if key != "xkjd":
            sources.append(("data.", data))
        for prefix, container in sources:
            if key not in container:
                continue
            found = True
            value = container[key]
            if type(value) is int and len(str(value)) <= 20:
                text = str(value)
            elif isinstance(value, str) and 0 < len(value) <= 64 and safe_text(session, value) == value:
                text = json.dumps(value, ensure_ascii=False)
            else:
                text = "未知"
            fields.append(f"{prefix}{key}={text}")
        if not found and key != "xklxdm":
            fields.append(f"{key}=未提供")
    return tuple(fields)


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError
        obj[key] = value
    return obj


def json_reply(reply: Reply) -> dict:
    if reply.status != 200:
        raise ClientError(f"公共任选请求返回 HTTP {reply.status}，未跟随跳转。")
    try:
        obj = json.loads(reply.body.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ClientError("公共任选响应不是可确认的 JSON。") from None
    if not isinstance(obj, dict):
        raise ClientError("公共任选响应结构不明。")
    return obj


def _fragment(reply: Reply) -> str:
    if reply.status != 200 or reply.headers.get_content_type() != "text/html":
        raise ClientError("未得到预期的 HTML 片段。")
    try:
        text = reply.body.decode("utf-8-sig")
    except UnicodeError:
        raise ClientError("HTML 编码待确认。") from None
    if re.search(r"<(?:html|form)\b", text, re.I):
        raise ClientError("收到整页或表单，无法确认会话或片段格式。")
    return text


def _rows(obj: dict) -> list[dict]:
    if "code" in obj and (type(obj["code"]) is not int or obj["code"] < 0):
        raise ClientError("课程列表返回异常 code，不能据此判断已选状态。")
    rows = obj.get("rows")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ClientError("未得到可用的 rows 数组。")
    return rows


def _total(value) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch("[0-9]{1,9}", value):
        return int(value)
    raise ClientError("无法确认列表总数。")


def online(row: dict) -> bool:
    # 只参考明确的授课方式文字，不按空课表或课程类别推断。
    marker = r"线上(?:课程?)?"
    for field in ("sksj", "kcmc", "jxbmc", "xmmc"):
        text = row.get(field)
        if not isinstance(text, str):
            continue
        label = re.sub(r"\s+", "", text).replace("＋", "+")
        if re.search(r"(?:非|不是|不属于|不含|不采用|没有|取消|无)[:：\[【（(]*线上", label):
            continue
        # 普通课程名中也可能出现“线上”，仅采信独立标签或明确的混合指导模式。
        if (re.fullmatch(marker, label) or re.search(marker + r"\+线下指导", label)
                or re.search(r"[\[【（(]" + marker + r"[\]】）)]", label)):
            return True
    return False


@dataclass
class Page:
    rows: list[dict]
    total: int

    def target(self, task: str) -> dict:
        if not printable(task):
            raise ClientError("请明确指定一个 kcrwdm。")
        matches = [row for row in self.rows if printable(row.get("kcrwdm")) == task]
        if len(matches) != 1 or not printable(matches[0].get("kcmc")):
            raise ClientError("候选任务未找到、名称缺失或不唯一，已停止。")
        return matches[0]


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.extend(data.split())


class Catalog:
    def __init__(self, session: Session, *, demo=False, cache_root=None):
        self.session = session
        self.snapshot = None
        self._term_checked = demo
        self.details = Details(session, self._fetch_detail, self._preload_page, term=TERM,
                               demo=demo, root=cache_root)

    def _preload_page(self, page=1):
        # 密码登录后，后台按需核对学期，不阻塞用户直接进入菜单查已选。
        loader = self.details
        if not self._term_checked:
            self.config()
        if loader.stopped:
            raise ClientError("已停止读取原学期的课程资料。")
        if not self._term_checked:
            raise ClientError("当前学期不明确，已暂停资料预读。")
        return self.available(page=page)

    def _read_json(self, reply: Reply) -> dict:
        obj = json_reply(reply)
        # 实测未登录的 config 也会返回 HTTP 200。不要输出可能含跳转信息的 data。
        if obj.get("code") == -401:
            message = reply_message(self.session, obj.get("message"))
            self.session.clear()
            raise ClientError("教务接口返回 HTTP 200、code=-401，当前会话未获认可。"
                              "请重新登录，使用刚成功加载公共任选的请求中的 Cookie。"
                              + (f"\n服务器提示　{message}" if message else ""))
        return obj

    def config(self) -> ConfigSnapshot:
        self.snapshot = None
        started = self.session.monotonic()
        try:
            reply = self.session.read_public("config", {})
        except ClientError as exc:
            if "耗时" in str(exc):
                raise
            elapsed = self.session.monotonic() - started
            raise ClientError(f"{exc} config 客户端耗时 {elapsed:.2f} 秒。") from None
        elapsed = self.session.monotonic() - started
        obj = self._read_json(reply)
        message = reply_message(self.session, obj.get("message"))
        if type(obj.get("code")) is int and obj["code"] < 0:
            raise ClientError(f"教务配置查询未通过（code={obj['code']}）。"
                              + (f"\n服务器提示　{message}" if message else ""))
        if type(obj.get("code")) is not int or not isinstance(obj.get("data"), dict):
            raise ClientError("config 未返回预期的 code/data，停止后续操作。")
        try:
            snapshot = _snapshot(self.session, obj["code"], elapsed, obj["data"], message)
        except ClientError:
            # 类别发生变化时即使学期相同也不能再沿用原有列表、资料和写入目标。
            self._term_checked = False
            self.session.clear()
            self.details.stop()
            raise
        self._term_checked = bool(re.fullmatch("[0-9]{6}", snapshot.term_id))
        if snapshot.term_id and snapshot.term_id != self.details.cache.term:
            # 学期变化后不能继续把新课写入上一学期，也不能沿用旧日历。
            old = self.details
            running = old.running
            old.stop()
            self.details = Details(self.session, self._fetch_detail, self._preload_page,
                                   term=snapshot.term_id, demo=old.cache.scope == "demo",
                                   root=old.cache.root)
            if not self._term_checked:
                self.details.stop()
            elif running:
                self.details.start()
        self.snapshot = snapshot
        return snapshot

    def available(self, name=None, page=1, rows=150) -> Page:
        if type(page) is not int or page < 1 or rows not in (50, 150):
            raise ClientError("请使用正整数页码，每页 50 或 150 条。")
        fields = {"page": page, "rows": rows, "sort": "kcrwdm", "order": "asc"}
        if name is not None:
            if not printable(name):
                raise ClientError("请输入非空课程名称。")
            fields.update(searchKey="kcmc", searchValue=name)
        data = self._read_json(self.session.read_public("kxkc", fields))
        items, total = _rows(data), _total(data.get("total"))
        if len(items) > min(total, rows):
            raise ClientError("列表返回数量与分页不一致。")
        return Page(sorted(items, key=lambda row: not online(row)), total)

    def selected(self) -> list[dict]:
        data = self._read_json(self.session.read_public("yxkc", {"sort": "kcrwdm", "order": "asc"}))
        items = _rows(data)
        if "total" in data and _total(data["total"]) != len(items):
            raise ClientError("已选清单可能不完整，需人工核对。")
        return items

    def calendar(self, task: str) -> Calendar:
        if not printable(task):
            raise ClientError("请提供明确的课程任务号。")
        return self.details.read("jxrl", printable(task))

    def _fetch_detail(self, key, *, detail):
        params = {"xnxqdm": self.details.cache.term, "kcrwdm": key, "_": time.time_ns() // 1_000_000}
        reply = self.session.read_public("jxrl", params, detail=detail)
        detail.check()
        if reply.body.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"{"):
            # 有些失效会话仍返回 HTTP 200 和 JSON 错误码。
            try:
                self._read_json(reply)
            except ClientError:
                if self.session.halted:
                    raise
        try:
            text = _fragment(reply)
        except ClientError:
            return Calendar(State.FAILED, reason="日历响应格式或会话待核对")
        # 会话失效时可能只返回一段登录提示。只检查可见文本，忽略脚本。
        parser = _VisibleText()
        try:
            parser.feed(text)
            parser.close()
        except (ValueError, AssertionError):
            return Calendar(State.FAILED, reason="日历片段解析失败")
        content = " ".join(parser.parts)
        detail.check()
        if re.match(r"^(?:未登录|请(?:先|重新)?登录|会话(?:已)?(?:过期|超时)|登录(?:已)?失效)", content):
            self.session.clear()
            raise ClientError("课程资料提示登录状态失效，请重新登录。")
        return parse_calendar(text)


def describe(session, row):
    parts = [f"{key}={course_value(session, row, key)}" for key in ("kcrwdm", "jxbdm")]
    for key, title in COURSE_FIELDS.items():
        if key not in ("kcrwdm", "jxbdm") and (key in row or key in ("kcmc", "jxbmc")):
            parts.append(f"{title}={course_value(session, row, key)}")
    if "xmmc" in row:
        parts.append("xmmc=" + course_value(session, row, "xmmc"))
    return ("[线上优先] " if online(row) else "") + "  ".join(parts)


def show_config(catalog: Catalog, tell, *, with_time=False) -> None:
    tell(f"查询一次 config，读取超时 {catalog.session.timeouts.config} 秒。")
    snapshot = catalog.config()
    tell(f"config 返回 code={snapshot.code}，客户端耗时 {snapshot.elapsed:.2f} 秒。")
    tell("  " + "  ".join(snapshot.fields))
    tell(snapshot.summary)
    tell("阶段名称按返回数组推断。服务器判定时刻未确认，不能据此判定是否开放。")
    if with_time:
        now = datetime.now(BEIJING)
        state = "在提示时段内" if in_window(now) else "不在提示时段内"
        tell(PERIOD)
        tell(f"本机北京时间 {now:%Y-%m-%d %H:%M:%S}，仅按上述时间比较，当前{state}。")


def show_selected(catalog: Catalog, tell) -> None:
    rows = catalog.selected()
    tell(f"已选清单返回 {len(rows)} 条。")
    for row in rows:
        tell(describe(catalog.session, row))


def show_comparison(catalog: Catalog, page: Page, tasks: list[str], tell, *, spacing=0) -> bool:
    if not tasks or len(set(tasks)) != len(tasks):
        raise ClientError("请逐项指定不同的候选课程任务号。")
    rows = [page.target(task) for task in tasks]
    if len(tasks) > 1:
        tell("仅检查指定候选课之间的重叠，不覆盖既有课表。线上课也参与比较。")
    else:
        tell("教学日历 · 仅展示指定课程的排课明细。")
    calendars = {}
    complete = True
    for task, row in zip(tasks, rows):
        if calendars and spacing and catalog.details.cache.get("jxrl", task) is None:
            time.sleep(spacing)
        tell(describe(catalog.session, row))
        calendar = catalog.calendar(task)
        calendars[task] = calendar
        if calendar.state != State.COMPLETE:
            complete = False
            tell(f"  {calendar.state.value}，{calendar.reason}，需人工核对。")
        for m in calendar.meetings:
            periods = "、".join(str(p) for p in sorted(m.periods))
            times = (f"{m.start:%Y-%m-%d %H:%M}–{m.end:%H:%M}" if m.start else "日期时间待核对")
            place = safe_text(catalog.session, m.place) or "地点未知"
            tell(f"  第{m.week}周 星期{m.weekday} 第{periods}节  {times}  {place}")
    for a, b in combinations(tasks, 2):
        result = compare(calendars[a], calendars[b])
        reason = "，另有未知明细，需人工核对" if result.overlaps and result.incomplete else ""
        tell(f"{a} / {b}  {result.verdict.value}{reason}")
        for week, day, period in result.overlaps:
            tell(f"  第{week}周 星期{day} 第{period}节")
    return complete
