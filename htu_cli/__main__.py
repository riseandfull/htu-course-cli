"""命令行入口。默认只显示帮助。"""

import argparse
import sys
from datetime import datetime

from .selection import BEIJING, PERIOD, SelectionPlan
from .transport import ClientError, Session, https_exchange


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse 默认会复述未知参数，可能包含用户误粘贴的凭据。
        self.exit(2, "参数有误。请用 --help 查看用法，密码和 Cookie 只能在提示时输入。\n")


def parser() -> Parser:
    from .course_commands import commands, timeout_options
    root = Parser(prog="python -m htu_cli", description="河南师范大学教务终端客户端", epilog=PERIOD)
    group = root.add_subparsers(dest="command", title="命令")
    demo = group.add_parser("demo", help="离线运行模拟登录")
    demo.add_argument("scenario", nargs="?", default="success",
                      choices=("success", "retry", "mfa", "cookie", "expired"), help="模拟场景")
    demo.add_argument("--captcha", choices=("terminal", "window"), help="手动填写本地模拟验证码")
    preview = group.add_parser("preview", help="本地预览指定的选课目标")
    preview.add_argument("--course", metavar="目标", action="append", required=True,
                         help="逐项指定，可以多次使用")
    for command, description in (("login", "账号密码登录"), ("cookie", "检查已有 Cookie")):
        sub = group.add_parser(command, help=description + "（需 --live 联网）", allow_abbrev=False)
        timeout_options(sub, ("connect", "read"))
        if command == "cookie":
            timeout_options(sub, ("config",))
        sub.add_argument("--live", action="store_true", help="明确启用教务站点网络请求")
        if command == "login":
            sub.add_argument("--window", action="store_true", help="在本机 Tk 窗口查看并填写验证码")
    commands(group)
    return root


def main(argv=None) -> int:
    try:
        root = parser()
        args = root.parse_args(argv)
        if not args.command:
            root.print_help()
            return 0
        if args.command in ("courses", "mock", "interactive"):
            from .course_commands import run
            return run(args)
        if args.command == "preview":
            print(SelectionPlan(tuple(args.course)).preview(datetime.now(BEIJING)))
            return 0
        if args.command != "demo" and not args.live:
            raise ClientError("未启用联网。请用 demo 离线演练，真实请求需显式指定 --live。")
        from .auth import run_session

        if args.command == "demo":
            from .demo import DemoUser, MockSchool

            print("【离线模拟】不访问教务站点，不读取真实凭据。")
            school = MockSchool(args.scenario)
            use_cookie = args.scenario in ("cookie", "expired")
            read_captcha = None
            if args.captcha:
                if use_cookie:
                    raise ClientError("Cookie 模式没有验证码。")
                from .terminal import Terminal, require_terminal

                require_terminal()
                read_captcha = Terminal(args.captcha == "window").captcha
            user = DemoUser(school, read_captcha=read_captcha)
            outcome = run_session(Session(school), user, use_cookie=use_cookie)
        else:
            from .course_commands import check_cookie_config, timeout_settings
            from .terminal import Terminal, require_terminal

            timeouts = timeout_settings(args)
            require_terminal()
            use_cookie = args.command == "cookie"
            if use_cookie:
                print("已启用联网。本次只读检查公共任选配置和卡片页。")
            else:
                print("已启用联网。密码登录未经真实系统验证，登录后仅检查卡片页。")
            session = Session(https_exchange, timeouts=timeouts)
            outcome = run_session(session, Terminal(getattr(args, "window", False)),
                                  use_cookie=use_cookie,
                                  before_cookie_cards=check_cookie_config if use_cookie else None)
        return 0 if outcome else 1
    except ClientError as exc:
        print(f"提示：{exc}", file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print("\n操作已取消。", file=sys.stderr)
        return 130
    except ImportError:
        print("依赖缺失或无法加载，请核对 Python、cryptography、Pillow 和 json5。", file=sys.stderr)
    except Exception:
        # 不将原始异常、URL、请求体或服务器正文写入终端。
        print("处理异常，已安全停止。请先运行离线测试检查本地环境。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
