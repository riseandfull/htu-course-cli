"""只解析教学日历片段中的静态数据。无脚本执行、文件读取或网络操作。"""

import math
import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from html.parser import HTMLParser

import json5


class State(Enum):
    COMPLETE = "可比较"
    PARTIAL = "部分可读"
    UNKNOWN = "信息不足"
    FAILED = "解析失败"


@dataclass(frozen=True)
class Meeting:
    week: int
    weekday: int
    periods: frozenset[int]
    start: datetime | None
    end: datetime | None
    place: str | None
    # 仅保留已观察到的日历列，其他返回字段不进入展示对象。
    kxh: int | str | None = None
    jxhjmc: str | None = None
    xs: int | float | str | None = None
    pkrs: int | str | None = None
    teaxms: str | None = None
    jxbmc: str | None = None
    sknrjj: str | None = None


@dataclass(frozen=True)
class Calendar:
    state: State
    meetings: tuple[Meeting, ...] = ()
    reason: str = ""
    empty_grid: bool = False

    @classmethod
    def empty(cls):
        """静态表格可读但没有排课，不能据此排除冲突。"""
        return cls(State.UNKNOWN, reason="教学日历返回空排课表", empty_grid=True)


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inline = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            fields = dict(attrs)
            self.inline = "src" not in fields and fields.get("type", "") in (
                "", "text/javascript", "application/javascript", "module"
            )

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline = False

    def handle_data(self, data):
        if self.inline:
            self.parts.append(data)


# 匹配时跳过字符串和注释，防止把其中的示例代码当作初始化调用。
_TOKEN = re.compile(
    r"""'(?:\\.|[^'\\\r\n])*'|"(?:\\.|[^"\\\r\n])*"|//[^\r\n]*|/\*.*?\*/"""
    r"""|[/'"\x60]|\.\s*datagrid\s*\(""", re.S
)


def _reject_constant(value):
    raise ValueError


def extract_rows(fragment: str) -> list | None:
    """只接受唯一、完整的静态 datagrid 配置。拒绝动态表达式和歧义。"""
    if not isinstance(fragment, str) or len(fragment) > 256_000:
        raise ValueError
    parser = _Scripts()
    parser.feed(fragment)
    parser.close()
    matches = []
    for script in parser.parts:
        if "datagrid" not in script:
            continue
        for token in _TOKEN.finditer(script):
            part = token.group()
            if part.startswith("."):
                matches.append((script, token.end()))
            elif len(part) == 1:
                # 不尝试解释正则、模板字符串、未闭合的引号或注释。
                raise ValueError
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError
    script, pos = matches[0]
    options, error, end = json5.parse(
        script, start=pos, consume_trailing=False, allow_duplicate_keys=False,
        parse_constant=_reject_constant,
    )
    if error or not isinstance(options, dict) or not script[end:].lstrip().startswith(")"):
        raise ValueError
    rows = options.get("data")
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ValueError
    return rows


def _number(value) -> int:
    if type(value) is int:
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
        number = int(value)
    else:
        raise ValueError
    if not 1 <= number <= 999:
        raise ValueError
    return number


def _timestamp(value) -> datetime:
    # 两种实测格式只差日期与时间之间的一个空格。严格检查长度再解析日期。
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2} ?[0-9]{2}:[0-9]{2}:[0-9]{2}", value):
        raise ValueError
    if len(value) == 18:
        value = value[:10] + " " + value[10:]
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")


def _detail(row, key):
    value = row.get(key)
    if key in ("kxh", "xs", "pkrs") and type(value) is int and value >= 0:
        return value
    if key == "xs" and type(value) is float and math.isfinite(value) and value >= 0:
        return value
    if isinstance(value, str):
        text = re.sub(r"[\r\n]+", " ", value).strip(" ")
        if text and text.isprintable():
            return text
    return None


def _meeting(row: dict) -> Meeting:
    week, weekday = _number(row.get("zc")), _number(row.get("xq"))
    if weekday > 7:
        raise ValueError
    raw = row.get("jcdm2")
    values = raw.split(",") if isinstance(raw, str) else [raw]
    periods = frozenset(_number(v.strip() if isinstance(v, str) else v) for v in values)
    if len(periods) != len(values):
        raise ValueError
    place = _detail(row, "zdjxcdmc")
    start = end = None
    try:
        a, b = _timestamp(row.get("qssj")), _timestamp(row.get("jssj"))
        if a < b and a.date() == b.date() and a.isoweekday() == weekday:
            start, end = a, b
    except ValueError:
        pass
    return Meeting(week, weekday, periods, start, end, place,
                   kxh=_detail(row, "kxh"), jxhjmc=_detail(row, "jxhjmc"),
                   xs=_detail(row, "xs"), pkrs=_detail(row, "pkrs"),
                   teaxms=_detail(row, "teaxms"), jxbmc=_detail(row, "jxbmc"),
                   sknrjj=_detail(row, "sknrjj"))


def parse_calendar(fragment: str) -> Calendar:
    try:
        rows = extract_rows(fragment)
    except (ValueError, TypeError, RecursionError, OverflowError, AssertionError, IndexError):
        return Calendar(State.FAILED, reason="静态配置无法安全、唯一地解析")
    if rows is None:
        return Calendar(State.UNKNOWN, reason="未发现可用的静态排课明细")
    if not rows:
        return Calendar.empty()
    meetings = []
    issues = set()
    for row in rows:
        try:
            if not isinstance(row, dict):
                raise ValueError
            item = _meeting(row)
        except ValueError:
            issues.add("有明细缺少可识别的周次、星期或节次")
            continue
        if item.start is None:
            issues.add("日期时间缺失、异常或与星期不一致")
        meetings.append(item)
    if not meetings:
        return Calendar(State.UNKNOWN, reason="；".join(sorted(issues)))
    state = State.PARTIAL if issues else State.COMPLETE
    return Calendar(state, tuple(meetings), "；".join(sorted(issues)))


class Verdict(Enum):
    OVERLAP = "候选排课重叠"
    REVIEW = "需人工核对"
    SEPARATE = "两门候选的已解析排课未见重叠"


@dataclass(frozen=True)
class Comparison:
    verdict: Verdict
    overlaps: tuple[tuple[int, int, int], ...]
    incomplete: bool


def compare(left: Calendar, right: Calendar) -> Comparison:
    def slots(calendar):
        return {(m.week, m.weekday, p) for m in calendar.meetings for p in m.periods}

    a, b = slots(left), slots(right)
    overlaps = tuple(sorted(a & b))
    incomplete = not a or not b or any(c.state != State.COMPLETE for c in (left, right))
    if overlaps:
        verdict = Verdict.OVERLAP
    elif incomplete:
        verdict = Verdict.REVIEW
    else:
        verdict = Verdict.SEPARATE
    return Comparison(verdict, overlaps, incomplete)
