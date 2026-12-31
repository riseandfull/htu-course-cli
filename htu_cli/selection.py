"""选课目标预览。这里没有任何网络或提交操作。"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .transport import ClientError

BEIJING = timezone(timedelta(hours=8))
START = datetime(2026, 12, 30, 13, tzinfo=BEIJING)
END_EXCLUSIVE = datetime(2027, 1, 1, tzinfo=BEIJING)
PERIOD = "页面提示的选课时间为 2026-12-30 13:00:00 至 12-31 23:59:59（按北京时间）。"


def in_window(now: datetime) -> bool:
    if now.utcoffset() is None:
        raise ClientError("检查选课时间需要带时区的时间。")
    return START <= now < END_EXCLUSIVE


@dataclass(frozen=True)
class SelectionPlan:
    targets: tuple[str, ...]

    def __post_init__(self):
        if not self.targets or not isinstance(self.targets, tuple):
            raise ClientError("需要明确指定选课目标。")
        for target in self.targets:
            if not target or not target.isprintable() or target != target.strip():
                raise ClientError("目标不能为空或包含控制字符、首尾空白。")
        if len(set(self.targets)) != len(self.targets):
            raise ClientError("目标重复，请逐项核对。")

    def preview(self, now: datetime) -> str:
        state = "在提示时段内" if in_window(now) else "不在提示时段内"
        lines = [PERIOD, f"按本机时间判断，当前{state}。实际开放情况以教务系统为准。"]
        lines.append(f"你指定了 {len(self.targets)} 个目标（仅本地预览）")
        lines.extend(f"  {n}. {target}" for n, target in enumerate(self.targets, 1))
        lines.append("预览不会触发选课请求，未查询、未提交。")
        return "\n".join(lines)
