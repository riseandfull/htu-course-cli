"""把选课业务对象投影给本地 HTML 界面，只输出明确允许的字段。"""

import re
import time
from datetime import datetime

from .board import key_of
from .calendar import State
from .courses import course_value, online, safe_text
from .enroll import Outcome
from .selection import BEIJING
from .transport import ClientError


def millis():
    return int(time.time() * 1000)


def row_id(session, row):
    key = key_of(row)
    if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,31}", key) or key in ("__proto__", "constructor", "prototype")
            or safe_text(session, key) != key):
        raise ClientError("课程任务号缺失或格式待核对，无法安全显示。")
    return key


def index_rows(session, rows):
    indexed = {row_id(session, r): r for r in rows}
    if len(indexed) != len(rows):
        raise ClientError("列表有重复任务号，请核对教学班。")
    return indexed


def _hint(text):
    """列表里的时间只供扫读筛选。冲突和课表使用实际日历。"""
    out = []
    for part in text.split("  /  "):
        m = re.fullmatch(r"([\d,，、~～\-]+)周\s*(?:星期|周)([一二三四五六日天])\s*"
                         r"第?([\d,，、]+)节", part)
        if not m:
            continue
        try:
            weeks = set()
            for piece in re.split("[,，、]", m[1]):
                ab = [int(x) for x in re.split("[~～-]", piece)]
                if len(ab) > 2 or not 1 <= ab[0] <= ab[-1] <= 99:
                    raise ValueError
                weeks.update(range(ab[0], ab[-1] + 1))
            ps = sorted(set(int(x) for x in re.split("[,，、]", m[3])))
            if 1 <= ps[0] <= ps[-1] <= 99:
                out.append(dict(weeks=sorted(weeks), wd="一二三四五六日".index(m[2].replace("天", "日")) + 1,
                                ps=ps, loc="", hint=True))
        except ValueError:
            continue
    return out


def calendar_view(session, calendar):
    groups, meetings = {}, []
    for m in calendar.meetings:
        loc = safe_text(session, m.place)
        timing = f"{m.start:%H:%M}–{m.end:%H:%M}" if m.start and m.end else ""
        ps = sorted(m.periods)
        key = (m.weekday, tuple(ps), loc, timing)
        group = groups.setdefault(key, dict(wd=m.weekday, ps=ps, loc=loc, time=timing, weeks=[]))
        group["weeks"].append(m.week)
        meetings.append(dict(w=m.week, date=f"{m.start:%Y-%m-%d}" if m.start else "",
                             wd=m.weekday, ps=ps, topic=safe_text(session, m.sknrjj),
                             teacher=safe_text(session, m.teaxms), time=timing, loc=loc))
    for group in groups.values():
        group["weeks"] = sorted(set(group["weeks"]))
    status = ("ok" if calendar.state == State.COMPLETE else "empty" if calendar.empty_grid
              else "partial" if meetings else "fail")
    return dict(status=status, segs=list(groups.values()), meetings=meetings,
                partial="" if status == "ok" else calendar.reason or "排课不完整")


def course(session, row):
    def get(field):
        return course_value(session, row, field)

    def count(field):
        text = get(field)
        return int(text) if text.isascii() and text.isdigit() else None

    schedule = get("sksj")
    return dict(id=row_id(session, row), title=get("kcmc"), sec=get("jxbmc"), t=get("teaxm"),
                cls=get("kcflmc"), grp=get("kcdlmc"), credits=get("xf"), hours=get("zxs"),
                e=count("jxbrs"), c=count("pkrs"), sid=get("jxbdm"), did=get("kcptdm"),
                online=online(row), schedule=schedule, segs=_hint(schedule), partial="日历尚未核对")


def context(snapshot, stamp):
    if not snapshot:
        return dict(term="学期待核对", cat="类别待核对", phase="待核对", wd=None, mode="unknown", at=stamp)
    return dict(term=snapshot.term or "学期待核对", cat=snapshot.category or "公共任选",
                phase=snapshot.phase + "（推断）" if snapshot.phase else "阶段待核对",
                wd=snapshot.can_drop, mode={False: "normal", True: "weight", None: "unknown"}[snapshot.weighted],
                at=stamp, fields=list(snapshot.fields))


def list_view(desk, page, q, number, size):
    indexed = index_rows(desk.session, page.rows)
    saved = desk.board.source.startswith("缓存 ")
    stamp = millis()
    if saved:
        parsed = datetime.strptime(desk.board.source[3:], "%Y-%m-%d %H:%M:%S")
        stamp = int(parsed.replace(tzinfo=BEIJING).timestamp() * 1000)
    return dict(ids=list(indexed), src="snap" if saved else "live", q=q, size=size,
                page=number, total=page.total, at=stamp)


def reply(outcome, report):
    kind = {Outcome.ACK: "accepted", Outcome.FULL: "full", Outcome.REJECTED: "declined",
            Outcome.NOT_OPEN: "declined",
            Outcome.STOPPED: "actionRequired", Outcome.UNKNOWN: "uncertain",
            Outcome.PRESENT: "uncertain"}.get(outcome, "declined")
    return dict(o=kind, m=reason(report, outcome.value))


def reason(report, fallback):
    lines = report.splitlines()
    for line in reversed(lines):
        if line.startswith("服务器提示"):
            return line[5:].strip()
    return next((x for x in reversed(lines) if x.strip()), fallback)
