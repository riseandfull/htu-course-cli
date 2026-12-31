"""只处理已选栏中经本人核对的一个教学班，退选回执与清单一致后才允许重选。"""

from dataclasses import dataclass

from .courses import TERM, describe, json_reply, printable, reply_message, safe_text
from .transport import ClientError


@dataclass(frozen=True)
class Withdrawal:
    title: str
    rows: list[dict] | None = None
    verified: bool = False
    unknown: bool = False


def _identity(row, session):
    keys = ("jxbdm", "kcrwdm", "kcmc", "jxbmc", "teaxm")
    values = tuple(printable(row.get(key)) for key in keys)
    if not all(values[:4]) or not isinstance(row.get("kcmc"), str):
        raise ClientError("已选记录缺少班代码、任务号、课程名或教学班，停止退选。")
    if any(safe_text(session, v) != v for v in values if v):
        raise ClientError("无法完整展示退选目标，已停止。")
    return values


def withdraw(catalog, row, *, confirm, tell, progress, mock, clock=None, refresh=None,
             describe_target=describe):
    """保留旧版 clock 参数以兼容调用方。受理时间由教务判断，不使用本机时间推断。"""
    session = catalog.session
    identity = _identity(row, session)
    group, task, name = identity[:3]
    session.check_drop(task)
    preview = ("离线模拟 · 不会更改实际记录" if mock else
               "真实联网 · 此操作将退掉下列课程")
    text = (f"{preview}\n{describe_target(session, row)}\n\n"
            "学校实行名额缓释。退选后可能无法重新选回。只发送一次，不自动重试。\n"
            f"仅退选上方教学班，任务号 {task}。")
    if confirm(text) is not True:
        tell("未确认退选，没有提交。")
        return Withdrawal("已取消退选")
    catalog.details.interrupt_background()
    with session.write_phase():
        snapshot = (refresh or catalog.config)()
        if snapshot.term_id != TERM:
            raise ClientError("教务配置中的学期不明或已变更，未发送退选。")
        if snapshot.can_drop is False:
            reason = "当前教务配置为不可退选（iscancel=false），未发送退选。"
            if snapshot.message:
                reason += "\n服务器提示　" + snapshot.message
            raise ClientError(reason)
        if snapshot.can_drop is None:
            tell("教务配置未明确退选权限。将核对已选教学班，是否受理由教务系统决定。")
        rows = catalog.selected()
        target = [r for r in rows if printable(r.get("kcrwdm")) == task]
        if (len(target) != 1 or _identity(target[0], session) != identity
                or any(not printable(r.get("kcrwdm")) for r in rows)):
            raise ClientError("已选课程不唯一、已变化或缺少任务号。请刷新已选后核对，未发送退选。")
        return _send_and_check(catalog, group, task, name, tell, progress)


def _send_and_check(catalog, group, task, name, tell, progress):
    session = catalog.session
    progress(f"仅发送一次退选，读取超时为 {session.timeouts.add} 秒")
    start = session.monotonic()
    previous = session.write_state(task)
    acknowledged = False
    try:
        result = json_reply(session._drop_once(group, task, name))
    except KeyboardInterrupt:
        session.clear()
        tell("已停止等待，退选结果未知。请手动核对已选，切勿重发。")
        return Withdrawal("退选结果未知", unknown=True)
    except ClientError as exc:
        tell(str(exc))
        if session.halted:
            tell("会话已停止，退选结果未知。请手动核对已选，切勿重发。")
            return Withdrawal("退选结果未知", unknown=True)
    else:
        message = reply_message(session, result.get("message"))
        if message:
            tell("服务器提示　" + message)
        code = result.get("code")
        if type(code) is int:
            tell(f"cancel 返回 code={code}，耗时 {session.monotonic() - start:.2f} 秒。")
            if code == -401:
                session.clear()
                tell("当前会话未获认可，请重新登录后核对已选记录。未再次提交。")
                return Withdrawal("退选已停止")
            if code < 0:
                session._finish_write(task, previous)
                if code == -412:
                    tell("需要人工验证，已停止，未再次提交。")
                    return Withdrawal("退选需要验证")
                if result.get("data") or isinstance(result.get("data"), (dict, list)):
                    tell("请本人核对服务器警告，未自动确认或重发。")
                    return Withdrawal("退选需要人工核对")
                tell("服务器未接受本次退选，未再次提交。")
                return Withdrawal("教务未接受退选")
            # 只将实测的 0 作为肯定回执。未知正码不能套用 add 的规则。
            acknowledged = code == 0
    if not acknowledged:
        tell("本次退选结果未知，不会重发。")
    progress("正在只读核对已选课程")
    try:
        current = catalog.selected()
    except (ClientError, KeyboardInterrupt) as exc:
        if isinstance(exc, ClientError):
            tell(str(exc))
        else:
            session.clear()
        tell("对账未完成，请稍后手动查询已选记录，切勿直接重发。")
        return Withdrawal("退选结果未知", unknown=True)
    if any(not printable(r.get("kcrwdm")) or not printable(r.get("jxbdm")) for r in current):
        tell("对账清单中有标识不完整的记录，请人工核对。")
    elif any(printable(r.get("kcrwdm")) == task or printable(r.get("jxbdm")) == group
             for r in current):
        tell("已选清单中仍有对应任务或教学班，请稍后核对。")
    elif acknowledged:
        session._finish_write(task, "dropped")
        tell("已选清单中已无该任务及教学班。退选不保证名额立即释放。")
        return Withdrawal("退选成功，已核对已选清单", current, True)
    else:
        tell("本次已选清单未见该任务，仍无明确回执，请人工核实。")
    tell("不自动重发。")
    return Withdrawal("退选结果未知", current, unknown=True)
