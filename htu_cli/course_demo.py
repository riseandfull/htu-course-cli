"""公共任选的内存模拟端。只有合成的课程和时间数据，无外部 I/O。"""

import json
from urllib.parse import parse_qs, urlsplit

from .courses import seat_opportunity
from .demo import MockSchool, response
from .transport import ADD, DROP, CARDS, ENTRY, HOME, LOGIN, PUBLIC, ClientError

CASES = ("ok", "slow-ok", "warning", "captcha", "negative", "timeout-present", "timeout-unknown",
         "disconnect", "bad-reply", "closed")
STATUS_CASES = ("first", "second", "missing")
RELEASE_DEMO = "模拟名额缓释"


def _json(value):
    return response(body=json.dumps(value).encode(), kind="application/json")


def _courses():
    names = ["《大学》精读", "大学艺术欣赏", "大学写作", "模拟实验", "日历待核对", "模拟已选课"]
    for i in range(1, 118):
        yield {"kcmc": names[i - 1] if i <= len(names) else f"模拟课程{i:03}",
               **({"kcptdm": f"P{i:03}"} if i <= 2 else {}),
               "kcrwdm": f"M{i:03}", "jxbmc": f"模拟班{i}", "jxbdm": f"B{i:03}",
               "xf": 1 + i % 2, "zxs": 36 if i % 2 else 20, "teaxm": f"模拟教师{i}",
               "kcflmc": ("模拟人文", "模拟艺术", "模拟素养")[(i-1) % 3],
               "kcdlmc": "模拟通识", "xmmc": "模拟",
               "pkrs": 60, "jxbrs": "60" if i % 5 == 0 else str(30 + (i*7) % 29),
               "sksj": ("线上课程+线下指导" if i == 2 else
                        "第2周 星期二 第09,10节\n" if i in (1, 4) else
                        "第3周 星期二 第09,10节\n" if i == 3 else "见模拟教学日历")}


def _calendar(task):
    item = {"zc": "2", "xq": "2", "jcdm2": "09,10", "xs": 2,
            "qssj": "2027-03-02 19:30:00", "jssj": "2027-03-02 21:10:00",
            "zdjxcdmc": "模拟场地"}
    rows = []
    if task in ("M001", "M002", "M003", "M004"):
        if task == "M003":
            item.update(zc="3", qssj="2027-03-09 19:30:00", jssj="2027-03-09 21:10:00")
        rows.append(item)
        if task == "M004":
            rows.append({"zc": "待定", "xq": "2"})
    body = "<script>$('#mock').datagrid({data:" + json.dumps(rows) + "});</script>"
    return response(body=body.encode())


class CourseSchool(MockSchool):
    def __init__(self, case="ok"):
        super().__init__("cookie")
        self.case = case
        self.status_case = case
        self.rows = list(_courses())
        self._release_row = self.rows[9]
        self._release_row["kcmc"] = RELEASE_DEMO
        self._release_queries = 0
        self._release_missed = False
        self.chosen = [self.rows[5]]
        self.writes = 0
        self.drops = 0
        self.seconds = 0.0

    def monotonic(self):
        return self.seconds

    def _wait(self, request, delay):
        # 用虚拟时间模拟等待首个响应字节，离线演练不实际休眠。
        self.seconds += min(delay, request.read_timeout)
        if delay > request.read_timeout:
            raise TimeoutError

    def __call__(self, request):
        path = urlsplit(request.full_url).path
        if path in (CARDS, ENTRY, HOME, LOGIN, "/yzm"):
            return super().__call__(request)
        if request.get_header("Cookie") != self.cookie_header():
            raise ClientError("模拟会话不匹配。")
        method = request.get_method()
        self.trace.append((method, path))
        if method == "GET":
            query = parse_qs(urlsplit(request.full_url).query)
            if path == CARDS + "jxrl":
                return _calendar(query["kcrwdm"][0])
        if method != "POST":
            raise ClientError("未知模拟操作。")
        fields = parse_qs(request.data.decode("ascii"), keep_blank_values=True)
        if path == PUBLIC + "config":
            if self.status_case == "missing":
                return _json({"code": 0, "data": {}})
            control = {"xnxqdm": "202602", "xnxqmc": "2026-2027-2", "xklxmc": "公共任选",
                       "xklxdm": "01", "iscancel": True}
            data = {"xkkz": control, "xklxdm": "01", "enableXkqz": False,
                    "xkjdmc": ["一选", "二选", "退选", "补选"]}
            if self.status_case == "first":
                self._wait(request, 28.59)
                control.update(xkjd=0, iscancel=False)
                control.update(xksjd="0")
            if self.status_case == "second":
                self._wait(request, 8.04)
                control.update(xkjd=2, qssj="2026-12-30 13:00:00", jssj="2026-12-31 23:59:59")
                control.update(xksjd="0")
            return _json({"code": 0, "data": data})
        if path == PUBLIC + "kxkc":
            name = fields.get("searchValue", [""])[0]
            # 离线演练用查询轮次模拟名额变化，只对指定的合成课程生效。
            if name == RELEASE_DEMO and self.case == "ok":
                self._release_queries += 1
                if self._release_queries >= 2 and self._release_row not in self.chosen:
                    self._release_row["jxbrs"] = "59"
            matches = [row for row in self.rows if name in row["kcmc"]]
            limit = int(fields["rows"][0])
            start = (int(fields["page"][0]) - 1) * limit
            return _json({"rows": matches[start:start + limit], "total": len(matches)})
        if path == PUBLIC + "yxkc":
            return _json({"rows": self.chosen, "total": len(self.chosen)})
        if path == DROP:
            if list(fields) != ["jxbdm", "kcrwdm", "kcmc"]:
                raise ClientError("退选表单与抓包不符。")
            matches = [row for row in self.chosen if all([row[k]] == v for k, v in fields.items())]
            if len(matches) != 1:
                raise ClientError("模拟已选课程中没有唯一目标。")
            self.drops += 1
            if self.case == "closed":
                # 模拟配置允许退选，但提交时教务不受理；语句和业务码均为合成示例。
                return _json({"code": -1, "data": False, "message": "当前不在退选时间内。"})
            self.chosen.remove(matches[0])
            # 不自动改写可选清单人数，模拟退选后尚未释放名额。
            return _json({"code": 0, "data": 0, "message": "模拟退选成功 !"})
        if path == ADD:
            if (set(fields) != {"kcrwdm", "kcmc", "qz", "hlct"}
                    or fields["hlct"] != ["0"]
                    or any(len(values) != 1 or not values[0] for values in fields.values())):
                raise ClientError("模拟端拒绝不符合首次选课抓包的表单。")
            self.writes += 1
            if self.case == "closed":
                # 合成的教务拒绝回执，业务码与提示语均不代表真实系统。
                return _json({"code": -1, "data": False, "message": "当前不在选课时间内。"})
            if self.case == "captcha":
                return _json({"code": -412, "message": "模拟提示，请完成验证。"})
            if self.case == "warning":
                return _json({"code": -1, "data": True, "message": "模拟警告，是否继续？"})
            if self.case == "negative":
                return _json({"code": -1, "data": False, "message": "模拟拒绝。"})
            if self.case == "timeout-unknown":
                self.seconds += request.read_timeout
                raise TimeoutError
            if self.case == "disconnect":
                raise ConnectionResetError
            if self.case == "bad-reply":
                return response(body=b"<html>")
            if self.case == "slow-ok":
                # 真实记录只知道超过 120 秒。150 秒仅为可复现的模拟值。
                self._wait(request, 150)
            task = fields["kcrwdm"][0]
            target = next(row for row in self.rows if row["kcrwdm"] == task)
            if self.case == "ok" and task == self._release_row["kcrwdm"]:
                self._release_row["jxbrs"] = "60"
                if not self._release_missed:
                    self._release_missed = True
                    return _json({"code": -1, "data": False, "message": "该教学班名额已满"})
            elif self.case == "ok" and seat_opportunity(target) is False:
                return _json({"code": -1, "message": "该教学班名额已满"})
            self.chosen.append(target)
            if self.case == "timeout-present":
                self.seconds += request.read_timeout
                raise TimeoutError
            return _json({"code": 0, "message": "选课成功"})
        raise ClientError("模拟端拒绝未知路径。")
