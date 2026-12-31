"""网页演示的虚构教务服务。静态课程来自 data/demo，选退结果仅属于当前模拟会话。"""

import json
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from threading import Event
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from .course_demo import CourseSchool, _json
from .courses import TERM
from .demo import response
from .transport import ADD, CARDS, CATEGORY_ID, DROP, PUBLIC, ClientError

SEED = Path(__file__).resolve().parents[1] / "data" / "demo" / "courses.json"
CASES = ("ok", "slow", "empty", "partial", "reject", "verify", "unknown", "readfail")


def _summary(entry):
    short = []
    for segment in entry["segs"]:
        weeks = segment["weeks"]
        if len(weeks) == 1:
            label = str(weeks[0])
        elif weeks[1] - weeks[0] == 1:
            label = f"{weeks[0]}~{weeks[-1]}"
        else:
            label = ",".join(map(str, weeks))
        weekday = "一二三四五六日"[segment["wd"] - 1]
        periods = ",".join(f"{p:02}" for p in segment["ps"])
        short.append(f"{label}周 星期{weekday} 第{periods}节")
    if entry.get("partial"):
        short.append(entry["partial"])
    return "\n".join(short)


def _row(entry):
    return {
        "kcrwdm": entry["id"], "kcmc": entry["title"], "jxbmc": entry["sec"],
        "jxbdm": entry["sid"], "kcptdm": entry["did"], "teaxm": entry["t"],
        "xf": entry["credits"], "zxs": entry["hours"], "kcflmc": entry["cls"],
        "kcdlmc": entry["grp"], "pkrs": entry["c"], "jxbrs": entry["e"],
        "xmmc": "线上课程+线下指导" if entry["online"] else "线下课程",
        "sksj": _summary(entry),
    }


def _slots(entry):
    return {(week, s["wd"], period) for s in entry["segs"]
            for week in s["weeks"] for period in s["ps"]}


class WebSchool(CourseSchool):
    """模拟与真实模式经过相同的表单构造、回执解析、对账和教学日历解析。"""

    def __init__(self, case="ok"):
        super().__init__(case)
        if case not in CASES:
            raise ClientError("未知的离线演示场景。")
        try:
            seed = json.loads(SEED.read_text("utf-8"))
            self.term, self.category = seed["term"], seed["category"]
            self._monday = date.fromisoformat(seed["firstMonday"])
            self._times, self._topics = seed["periods"], seed["topics"]
            self.courses = {c["id"]: c for c in seed["courses"]}
            self._rows = {key: _row(c) for key, c in self.courses.items()}
            self.rows = list(self._rows.values())
            self.chosen = [self._rows[k] for k in seed["chosen"]]
            self.initial_candidates = [self._rows[k].copy() for k in seed["candidates"]]
            self.initial_watched = [self._rows[k].copy() for k in seed["watched"]]
        except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError):
            raise ClientError("无法读取演示课程，请检查 data/demo/courses.json。") from None
        self.can_drop = True
        self.weighted = False
        self.stop_event = Event()
        self._batch_number = None
        self._late = []

    @staticmethod
    def monotonic():
        # 网页端真实地等待慢读取和迟到回执，耗时也按真实等待时间显示。
        return monotonic()

    @contextmanager
    def batch(self):
        """原型的结果未知场景中，批次首门正常处理，之后才模拟丢失回执。"""
        self._batch_number = 0
        try:
            yield
        finally:
            self._batch_number = None

    def release(self, key="T-312"):
        row = self._rows.get(key)
        if not row or row["jxbrs"] is None or row["pkrs"] is None:
            raise ClientError("该模拟课程的人数无法核实。")
        if row["jxbrs"] >= row["pkrs"]:
            row["jxbrs"] -= 1

    def _config(self):
        control = {"xnxqdm": TERM, "xnxqmc": self.term, "xklxmc": self.category,
                   "xklxdm": CATEGORY_ID, "xkjd": 2}
        if self.can_drop is not None:
            control["iscancel"] = self.can_drop
        data = {"xkkz": control, "xklxdm": CATEGORY_ID,
                "enableXkqz": self.weighted, "xkjdmc": ["一选", "二选"]}
        return _json({"code": 0, "data": data, "message": "当前不允许退选。" if self.can_drop is False else ""})

    def _calendar(self, course):
        rows = []
        for s in course["segs"]:
            periods = s["ps"]
            start, end = self._times[periods[0]-1][0], self._times[periods[-1]-1][1]
            for week in s["weeks"]:
                day = self._monday + timedelta(weeks=week-1, days=s["wd"]-1)
                rows.append({"zc": week, "xq": s["wd"], "jcdm2": ",".join(map(str, periods)),
                             "qssj": f"{day} {start}:00", "jssj": f"{day} {end}:00",
                             "xs": len(periods), "pkrs": course["c"], "teaxms": course["t"],
                             "zdjxcdmc": s["loc"], "jxbmc": course["sec"]})
        rows.sort(key=lambda x: x["qssj"])
        for i, row in enumerate(rows):
            row.update(kxh=i+1, sknrjj="期末展示" if i == len(rows)-1 else self._topics[i % 14])
        if rows and course.get("partial"):
            rows.append({"zc": "待定", "sknrjj": course["partial"]})
        data = json.dumps(rows, ensure_ascii=False).replace("<", r"\u003c")
        return response(body=("<script>$('#demo').datagrid({data:" + data + "});</script>").encode())

    def _available(self, fields):
        keyword = fields.get("searchValue", [""])[0]
        matches = [r.copy() for r in self.rows if keyword in r["kcmc"]]
        if self.case == "empty":
            matches = []
        elif self.case == "partial":
            for r in matches:
                if r["kcrwdm"] in ("T-304", "T-308", "T-310"):
                    r["jxbrs"] = None
        size = int(fields["rows"][0])
        first = (int(fields["page"][0]) - 1) * size
        return _json({"rows": matches[first:first+size], "total": len(matches)})

    def _apply(self, op, row):
        if op == ADD and row not in self.chosen:
            self.chosen.append(row)
            if row["jxbrs"] is not None:
                row["jxbrs"] += 1
        elif op == DROP and row in self.chosen:
            # 退掉的名额不会立即释放。
            self.chosen.remove(row)

    def _settle(self):
        now = self.monotonic()
        while self._late and self._late[0][0] <= now:
            _, op, row = self._late.pop(0)
            self._apply(op, row)

    def _change(self, path, fields):
        adding = path == ADD
        expected = {"kcrwdm", "kcmc", "qz", "hlct"} if adding else {"jxbdm", "kcrwdm", "kcmc"}
        if set(fields) != expected or any(len(v) != 1 or not v[0] for v in fields.values()):
            raise ClientError("模拟表单字段与预期不符。")
        key = fields["kcrwdm"][0]
        row = self._rows.get(key)
        if not row or fields["kcmc"] != [row["kcmc"]]:
            raise ClientError("模拟教学班与课程名不符。")
        if adding:
            if fields["hlct"] != ["0"]:
                raise ClientError("未按首次表单提交。")
            self.writes += 1
            if self._batch_number is not None:
                self._batch_number += 1
        else:
            if fields["jxbdm"] != [row["jxbdm"]] or row not in self.chosen:
                raise ClientError("已选清单中未找到模拟教学班。")
            self.drops += 1
        if self.case == "reject" or (not adding and self.can_drop is False):
            reason = "当前不在选课时间内。" if adding else "当前不在退选时间内。"
            return _json({"code": -1, "message": reason})
        if self.case == "verify":
            return _json({"code": -412, "message": "教务要求完成人工验证。"})
        if adding:
            used, cap = row["jxbrs"], row["pkrs"]
            if used is not None and cap is not None and used >= cap:
                return _json({"code": -1, "message": "该教学班人数已满。"})
            slots = _slots(self.courses[key])
            for mine in self.chosen:
                if mine["kcmc"] == row["kcmc"]:
                    return _json({"code": -1, "message": "已选同名课程。"})
                if slots & _slots(self.courses[mine["kcrwdm"]]):
                    return _json({"code": -1, "message": f"与已选课程《{mine['kcmc']}》排课重叠。"})
        if self.case == "unknown" and self._batch_number != 1:
            # 模拟服务端在客户端对账后才完成操作，下一次只读查询可见结果。
            self._late.append((self.monotonic() + 6, path, row))
            raise TimeoutError
        self._apply(path, row)
        return _json({"code": 0, "message": "选课成功。" if adding else "退选成功。"})

    def __call__(self, request):
        url = urlsplit(request.full_url)
        path, method = url.path, request.get_method()
        if path == CARDS + "jxrl":
            if method != "GET" or request.get_header("Cookie") != self.cookie_header():
                raise ClientError("模拟课程资料请求无效。")
            self.trace.append((method, path))
            if self.case == "slow" and request.detail is not None:
                request.detail.stopped.wait(4)
                request.detail.check()
            if self.case == "readfail":
                raise TimeoutError
            query = parse_qs(url.query)
            course = self.courses.get(query["kcrwdm"][0])
            return self._calendar(course) if course else response(404)
        if path not in (PUBLIC + "config", PUBLIC + "kxkc", PUBLIC + "yxkc", ADD, DROP):
            return super().__call__(request)
        if method != "POST" or request.get_header("Cookie") != self.cookie_header():
            raise ClientError("模拟会话不匹配。")
        self.trace.append((method, path))
        if path == PUBLIC + "config":
            return self._config()
        if path in (PUBLIC + "kxkc", PUBLIC + "yxkc"):
            if self.case == "slow" and self.stop_event.wait(4):
                raise ClientError("已停止读取。")
            if self.case == "readfail":
                raise TimeoutError
        self._settle()
        if path == PUBLIC + "yxkc":
            return _json({"rows": self.chosen, "total": len(self.chosen)})
        fields = parse_qs(request.data.decode("ascii"), keep_blank_values=True)
        if path == PUBLIC + "kxkc":
            return self._available(fields)
        return self._change(path, fields)
