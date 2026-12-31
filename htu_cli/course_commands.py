"""公共任选命令。模拟端与真实端共用业务逻辑，只有真实端持有 HTTPS 传输。"""

import argparse

from .auth import run_session
from .cookie_store import CookieStore
from .courses import NOTICE, Catalog, describe, show_comparison, show_config, show_selected
from .enroll import Outcome, attempt
from .interactive import CourseMenu
from .selection import END_EXCLUSIVE, START
from .terminal import Terminal, require_terminal
from .transport import ClientError, Session, Timeouts, https_exchange


class _SavedCookieTerminal(Terminal):
    """只在选择 saved 的 Cookie 登录流程中读取本地文件，不回退到其他认证方式。"""

    def secret(self, prompt: str) -> str:
        return CookieStore().load()


def timeout_options(parser, names):
    labels = {"connect": "连接", "read": "普通读取（含 yxkc）",
              "config": "config 读取", "add": "add 读取"}
    for name in names:
        default = getattr(Timeouts(), name)
        parser.add_argument(f"--{name}-timeout", type=int, metavar="秒", default=argparse.SUPPRESS,
                            help=f"{labels[name]}超时，默认 {default} 秒，可设 1 至 3600")


def timeout_settings(args) -> Timeouts:
    return Timeouts(**{name: getattr(args, name + "_timeout")
                       for name in ("connect", "read", "config", "add")
                       if hasattr(args, name + "_timeout")})


def _network_options(command, *, shortcut=False):
    network = command.add_mutually_exclusive_group()
    network.add_argument("--live", action="store_true", help="明确启用真实教务请求")
    if shortcut:
        network.add_argument("--mock", action="store_true", help="使用内存模拟端（默认）")
    command.add_argument("--auth", choices=("password", "cookie", "saved"), default="password",
                          help="默认密码登录，cookie 手动输入，saved 使用明文保存的 Cookie（需 --live）")
    command.add_argument("--window", action="store_true", help="本机验证码窗口")


def commands(group):
    from .course_demo import CASES, STATUS_CASES

    shortcut = group.add_parser("interactive", help="交互式终端菜单，默认离线模拟", allow_abbrev=False)
    shortcut.set_defaults(action="interactive")
    _network_options(shortcut, shortcut=True)
    timeout_options(shortcut, ("connect", "read", "config", "add"))
    shortcut.add_argument("--case", choices=CASES, help="仅离线演练时指定选课响应")
    for mode, text in (("mock", "公共任选离线演练"), ("courses", "公共任选真实操作，需 --live")):
        command = group.add_parser(mode, help=text, allow_abbrev=False)
        timeout_options(command, ("connect", "read", "config", "add"))
        if mode == "courses":
            _network_options(command)
        actions = command.add_subparsers(dest="action", required=True, title="操作")
        menu = actions.add_parser("interactive", help="一次登录，进入交互式菜单", allow_abbrev=False)
        if mode == "mock":
            menu.add_argument("--case", choices=CASES, default="ok", help="模拟选课响应")
        status = actions.add_parser("status", help="只读查看一次 config 原始状态字段", allow_abbrev=False)
        timeout_options(status, ("config",))
        if mode == "mock":
            status.add_argument("--case", choices=STATUS_CASES, default="second", help="模拟配置快照")
        listing = actions.add_parser("list", help="可选课程，当前页线上优先", allow_abbrev=False)
        listing.add_argument("--name", help="按课程名称搜索")
        listing.add_argument("--page", type=int, default=1)
        listing.add_argument("--rows", type=int, choices=(50, 150), default=150)
        actions.add_parser("selected", help="只读查看已选清单")
        comp = actions.add_parser("compare", help="查看日历或比较指定候选")
        comp.add_argument("tasks", metavar="kcrwdm", nargs="+")
        add = actions.add_parser("add", help="只选一个明确指定的任务，需手动确认", allow_abbrev=False)
        timeout_options(add, ("add",))
        add.add_argument("task", metavar="kcrwdm")
        modes = add.add_mutually_exclusive_group(required=True)
        modes.add_argument("--normal", action="store_true", help="已核对为普通模式，qz=-1")
        modes.add_argument("--weighted", action="store_true", help="已核对启用权重，运行时手动输入")
        if mode == "mock":
            add.add_argument("--case", choices=CASES, default="ok", help="模拟响应")


def check_cookie_config(session, ui):
    """先在同一会话内检查已实测的只读配置，卡片检查仍由登录流程完成。"""
    show_config(Catalog(session), ui.tell, with_time=True)


def _action(args, catalog, ui, *, configured=False):
    session = catalog.session
    # 手工对账只依赖已选列表，不因 config 等待超时而无法查验。
    if args.action == "selected":
        show_selected(catalog, ui.tell)
        return True
    if not configured:
        show_config(catalog, ui.tell, with_time=args.action == "status")
    if args.action == "status":
        return True
    ui.tell("公共任选 · 观察到的学期为 2026-2027-2，当前学期需自行核实。")
    ui.tell(NOTICE)
    if args.action == "list":
        page = catalog.available(args.name, args.page, args.rows)
        ui.tell(f"查询共 {page.total} 条，第 {args.page} 页返回 {len(page.rows)} 条。")
        for row in page.rows:
            ui.tell(describe(session, row))
    elif args.action == "compare":
        return show_comparison(catalog, catalog.available(), args.tasks, ui.tell,
                               spacing=0.5 if args.command == "courses" else 0)
    elif args.action == "add":
        if args.command == "mock":
            ui.tell("【离线模拟】使用模拟教务回执，不会实际选课。")
        return attempt(catalog, args.task, args.weighted, ui)
    return True


def run(args) -> int:
    timeouts = timeout_settings(args)
    menu = args.action == "interactive"
    mock = args.command == "mock" or (args.command == "interactive" and not args.live)
    saved = getattr(args, "auth", None) == "saved"
    if saved and not args.live:
        raise ClientError("使用已保存的 Cookie 需明确指定 --live，未读取本地凭据。")
    ui = Terminal(getattr(args, "window", False))
    case = getattr(args, "case", None)
    if not mock and case is not None:
        raise ClientError("联网模式不能使用模拟场景。")

    def ready(session):
        if saved:
            # 仅已保存登录且卡片检查通过后，才用站点更新的会话替换原文件。
            try:
                store = CookieStore()
                if store.exists():
                    store.save(session)
            except ClientError as exc:
                ui.tell(f"当前会话可用，但未能更新本地 Cookie。{exc}")
        if menu:
            moment = END_EXCLUSIVE if case == "closed" else START
            clock = (lambda: moment) if mock else None
            catalog.details.start()
            try:
                return CourseMenu(catalog, ui, mock=mock, clock=clock,
                                  configured=precheck is not None).run()
            finally:
                catalog.details.stop()
        return _action(args, catalog, ui, configured=precheck is not None)

    if mock:
        from .course_demo import CourseSchool
        from .demo import DemoUser
        ui.tell("【离线模拟】仅使用合成数据，不访问学校。")
        school = CourseSchool(case or "ok")
        use_cookie = not menu or getattr(args, "auth", "password") == "cookie"
        if menu:
            school.status_case = "second"
        if not use_cookie:
            school.scenario = "success"
            school.authorized = False
        session = Session(school, timeouts=timeouts, monotonic=school.monotonic)
        login_ui = DemoUser(school)
    else:
        if not args.live:
            raise ClientError("未启用联网。请使用 mock 演练，真实操作需 courses --live。")
        require_terminal()
        ui.tell("【真实联网】仅使用本人账号。密码登录和客户端选课尚未实测。")
        if args.action == "add":
            ui.tell("【真实选课】确认后将向学校发送一次选课请求。")
        session = Session(https_exchange, timeouts=timeouts)
        login_ui = _SavedCookieTerminal(False) if saved else ui
        use_cookie = args.auth in ("cookie", "saved")
        if saved:
            ui.tell("正在使用缓存目录中的明文 Cookie。通过登录检查后会更新本地文件。")
    # 手动对账保持独立，不让耗时较长的配置接口阻塞已选查询。
    catalog = Catalog(session, demo=mock)
    def check_config(session, actor):
        show_config(catalog, actor.tell, with_time=True)
    precheck = check_config if use_cookie and not mock and args.action != "selected" else None
    try:
        result = run_session(session, login_ui, use_cookie=use_cookie,
                             before_cookie_cards=precheck, on_ready=ready)
    finally:
        if menu:
            ui.tell("本次内存会话已清除，搜索结果和候选已丢弃。")
    if result in (Outcome.UNKNOWN, Outcome.PRESENT):
        if not mock:
            ui.tell(f"手动核对命令　python -m htu_cli courses --live --auth {args.auth} selected")
        return 3
    return 0 if result is True or result is Outcome.ACK else 1
