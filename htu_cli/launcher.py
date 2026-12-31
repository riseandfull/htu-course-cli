"""Windows 终端菜单。只分派固定的交互式启动参数，凭据由客户端读取。"""

from .__main__ import main
from .cookie_store import CookieStore
from .transport import ClientError


_MODES = {
    "1": ("interactive", "--mock"),
    "2": ("interactive", "--live", "--auth", "password"),
    "3": ("interactive", "--live", "--auth", "cookie"),
    "4": ("interactive", "--live", "--auth", "saved"),
}


def launch() -> int:
    print("河南师范大学教务  /  选课客户端\n")
    print("  1  离线模拟        使用模拟课程，无需账号")
    print("  2  账号密码登录    连接教务服务器，手动填写验证码")
    print("  3  Cookie 登录     连接教务服务器，支持完整 Cookie 或单独的 JSESSIONID 值")
    print("  4  用已保存的 Cookie 登录")
    print("  5  删除已保存的 Cookie（仅删除本地文件）")
    print("  0  退出\n")
    print("选择 2、3 或 4 将访问 jwc.htu.edu.cn。登录后可按 s 将 Cookie 明文保存到缓存目录。")
    while True:
        try:
            choice = input("请输入序号并按回车 > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n已退出。")
            return 130
        if choice == "0":
            return 0
        if choice == "5":
            try:
                store = CookieStore()
                existed = store.exists()
                store.delete()
                if existed:
                    print("已删除本地保存的 Cookie，教务系统中的会话未注销。")
                else:
                    print("本机没有已保存的 Cookie。")
            except ClientError as exc:
                print(f"提示　{exc}")
            continue
        if choice in _MODES:
            return main(_MODES[choice])
        print("请输入 1、2、3、4、5 或 0。")


if __name__ == "__main__":
    raise SystemExit(launch())
