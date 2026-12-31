"""按首次表单抓包和前端源码单次发送 add，独立报告回调与已选记录。"""

import re
from contextlib import nullcontext
from enum import Enum

from .courses import CATEGORY_ID, Catalog, Page, describe, json_reply, printable, reply_message, safe_text
from .selection import PERIOD
from .transport import ClientError, UncertainWrite


class Outcome(Enum):
    ACK = "页面会提示成功"
    PRESENT = "对账发现同一任务号"
    UNKNOWN = "结果未知"
    STOPPED = "已停止"
    FULL = "名额已满"
    NOT_OPEN = "非选课时间"
    REJECTED = "教务未接受"


# 按完整提示识别满额，避免把个人选课限制或需确认的警告当成可重试的拒绝。
_FULL_MESSAGE = re.compile(
    r"(?:选课失败[，,:：。])?(?:(?:该|本|此)?(?:门)?(?:教学班|课程|班级))?"
    r"(?:(?:(?:选课|已选)?人数|名额|容量|限选人数)?(?:已|已经)(?:选满|满员|满|达(?:到)?上限)"
    r"|(?:名额|余量)不足|无剩余名额|选课人数超出[，,]请选其他课程)[。！!]*"
)


# 只将完整的时间拒绝归入等待，含其他原因、验证或操作要求的回执交由用户处理。
_NOT_OPEN_MESSAGE = re.compile(
    r"(?:选课失败[，,:：。！!])?(?:当前|现在|目前|此时)?(?:还|尚)?"
    r"(?:(?:是?非|不是|并非|不在|未在|未到达?|没到|未进入)(?:本轮|本阶段)?选课(?:时间(?:段|范围)?|时段)内?"
    r"|选课(?:时间|时段)?(?:还|尚)?(?:未到|未开始|未开放|没开始))"
    r"(?:[，,。](?:不能|无法|不允许)(?:进行)?选课)?[。！!]*"
)


def _reconcile(catalog, target, ui):
    ui.tell("本次 add 结果未知，不会重发。先只读查询一次已选课程（yxkc）核对。")
    try:
        rows = catalog.selected()
    except ClientError as exc:
        ui.tell(str(exc))
        rows = []
    task = printable(target.get("kcrwdm"))
    matches = [row for row in rows if printable(row.get("kcrwdm")) == task]
    if len(matches) == 1 and all(
        printable(matches[0][field]) == printable(target[field])
        for field in ("kcmc", "jxbdm") if field in target and field in matches[0]
    ):
        ui.tell("已选清单中发现同一 kcrwdm。该记录不能证明本次请求成功，请勿重复提交。")
        return Outcome.PRESENT
    ui.tell("仍无法确认。服务器可能还在处理，未查到不代表失败。请稍后手动查询已选课程，切勿直接重试。")
    return Outcome.UNKNOWN


def attempt(catalog: Catalog, task: str, weighted: bool, ui, *, clock=None,
            candidate: dict | None = None, describe_target=describe, listed=False,
            batch_selected: list[dict] | None = None, before_send=None, direct_monitor=False) -> Outcome:
    """每次执行只有一个发送点。旧版 clock 参数仅保留调用兼容性，受理时间由教务判断。"""
    session = catalog.session
    session.check_add(task)
    # 检索页、候选和本轮监控都已有明确行。单次命令只有任务号，才需要查列表。
    if listed:
        if not isinstance(candidate, dict):
            raise ClientError("缺少明确的目标课程，未提交。")
        page = Page([candidate.copy()], 1)
    else:
        page = catalog.available()
    if len(page.rows) != page.total:
        raise ClientError("候选清单不完整，无法核对唯一性，不提交。")
    target = page.target(task)
    if not listed and candidate is not None and any(
        printable(candidate.get(key)) != printable(target.get(key))
        for key in ("kcrwdm", "kcmc", "jxbdm", "jxbmc")
    ):
        raise ClientError("课程或教学班信息与候选不一致，未提交。请移除旧候选，重新搜索并核对。")
    name = target["kcmc"]
    if (not isinstance(name, str) or safe_text(session, name) != name
            or safe_text(session, task) != task
            or not any(printable(target.get(k)) for k in ("jxbdm", "jxbmc"))):
        raise ClientError("目标无法安全完整展示，不提交。")
    ui.tell(PERIOD + " 时间仅供参考，是否受理以教务回执为准。")
    ui.tell(f"公共任选 {CATEGORY_ID} · 仅此一门。请核对学期、教学班和排课冲突。")
    ui.tell(describe_target(session, target))
    if weighted:
        weight = ui.ask("请按教务页面要求输入本次权重，留空取消 > ")
        if not printable(weight) or weight == "-1":
            raise ClientError("未确认有效的人工权重，已停止。")
    else:
        weight = "-1"
    ui.tell(f"本次 qz={weight}，初始 hlct=0。不会自动处理验证或警告。")
    if ui.confirm_enrollment(task) is not True:
        ui.tell("已取消，未发送选课请求。")
        return Outcome.STOPPED
    catalog.details.interrupt_background()
    # 逐门关联实际提交及其后续只读对账。批次共用的查重仍属于整次操作。
    with session.write_phase(), session.network.target(task) if session.network is not None else nullcontext():
        # 批量操作在同一个写入区间内读取一次完整清单，并逐门加入成功回执。
        selected = batch_selected
        if selected is None:
            # 直接监控只使用会话内已知状态。写入不明时仍须走独立的只读对账。
            selected = () if direct_monitor else catalog.selected()
        for row in selected:
            key = printable(row.get("kcrwdm"))
            if not key:
                raise ClientError("已选记录缺少可核对的任务号，不提交。")
            if key == task or row.get("kcmc") == name:
                raise ClientError("已选中存在相同任务号或同名课程，请人工核对，不提交。")
        ui.tell(f"正在提交选课请求，读取超时为 {session.timeouts.add} 秒。等待期间请勿重复提交。")
        if before_send is not None:
            # 查重期间用户仍可撤销本批或监控任务，已送达的请求继续接收回执。
            before_send()
        try:
            return _send_and_check(catalog, target, weight, ui, batch=batch_selected is not None,
                                   direct_monitor=direct_monitor)
        except KeyboardInterrupt:
            # 用户中断后不再发起网络请求，也不能声称服务器已取消执行。
            session.clear()
            ui.tell("已停止等待。本次 add 结果未知，请先手动查询已选课程核对，切勿重复提交。")
            return Outcome.UNKNOWN


def _send_and_check(catalog, target, weight, ui, *, batch=False, direct_monitor=False) -> Outcome:
    session = catalog.session
    task = printable(target["kcrwdm"])
    previous = session.write_state(task)
    started = session.monotonic()
    try:
        reply = session._add_once(task, target["kcmc"], weight)
    except UncertainWrite as exc:
        if session.halted:
            ui.tell(f"{exc} 本次 add 结果未知。请先手动查询已选课程，勿重复提交。")
            return Outcome.UNKNOWN
        ui.tell(f"add 未收到完整响应，客户端已等待 {session.monotonic() - started:.2f} 秒。")
        return _reconcile(catalog, target, ui)
    ui.tell(f"add 收到响应，客户端耗时 {session.monotonic() - started:.2f} 秒。")
    try:
        result = json_reply(reply)
    except ClientError:
        return _reconcile(catalog, target, ui)
    code = result.get("code")
    message = reply_message(session, result.get("message"))
    if message:
        ui.tell("服务器提示　" + message)
    if type(code) is not int:
        return _reconcile(catalog, target, ui)
    ui.tell(f"add 返回 code={code}。")
    if code >= 0:
        session._finish_write(task, "selected")
        ui.tell("按页面逻辑会显示成功。请在已选课程中核对实际记录，勿重复提交。")
        return Outcome.ACK
    if code == -401:
        session.clear()
        ui.tell("当前会话未获认可，请重新登录后核对已选记录。未再次提交。")
        return Outcome.STOPPED
    session._finish_write(task, previous)
    if code == -412:
        ui.tell("需要人工验证。暂无无浏览器完成方案，已停止。未访问验证链接、未再次提交。")
    elif result.get("data") or isinstance(result.get("data"), (dict, list)):
        # 网页的 JavaScript 把空对象、空数组也视为真，遇到这种警告同样交给用户。
        ui.tell("服务器警告需用户处理。未确认警告、未再次提交，请在教务系统核实。")
    elif _FULL_MESSAGE.fullmatch("".join(message.split())):
        ui.tell("服务器明确提示名额已满，本次未选上。")
        return Outcome.FULL
    elif direct_monitor and _NOT_OPEN_MESSAGE.fullmatch("".join(message.split())):
        ui.tell("教务提示非选课时间，本次未选上。")
        return Outcome.NOT_OPEN
    elif batch and message and "已隐藏" not in message and not re.search(
        "验证|警告|确认|继续|频繁|稍后|限制访问|重新登录|会话|未登录|非选课|选课时间|暂停|认证"
        "|时间|时段|未到|开始|开放|结束|截止|关闭|受理|未开启|已过期", "".join(message.split())
    ):
        return Outcome.REJECTED
    else:
        ui.tell(f"本次未选上，服务器返回负码 {code}，已停止，不重试。")
    return Outcome.STOPPED
