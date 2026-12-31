"""终端交互。验证码仅供人工阅读，不保存图片。"""

import getpass
import shutil
import sys
import warnings

from PIL import Image, ImageOps

from .transport import ClientError


def require_terminal() -> None:
    if sys.stdin is not sys.__stdin__ or not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ClientError("请直接在交互式终端运行。为保护凭据，已拒绝重定向输入或输出。")


def read_secret(prompt: str) -> str:
    require_terminal()
    with warnings.catch_warnings():
        # 阻止 getpass 降级为回显的 readline。
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise ClientError("当前终端无法关闭回显，已取消。") from None


def render_captcha(image: Image.Image, columns: int, lines: int) -> str:
    # 每个字符上下各显示一个像素。按窗口大小等比缩放，保留原始颜色。
    width, height = image.size
    scale = min(2, (columns - 2) / width, 2 * (lines - 5) / height)
    if scale <= 0:
        raise ClientError("终端太小，请放大窗口或使用 --window。")
    size = max(1, int(width * scale)), max(1, int(height * scale))
    pixels = image.resize(size, Image.Resampling.LANCZOS)
    rows = []
    for y in range(0, size[1], 2):
        row = []
        for x in range(size[0]):
            r, g, b = pixels.getpixel((x, y))
            r2, g2, b2 = pixels.getpixel((x, min(y + 1, size[1] - 1)))
            row.append(f"\033[38;2;{r};{g};{b};48;2;{r2};{g2};{b2}m▀")
        rows.append("".join(row) + "\033[0m")
    return "\n".join(rows)


def _print_color(text: str) -> None:
    if sys.platform != "win32":
        print(text)
        return
    import ctypes
    import msvcrt

    handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdout.fileno()))
    mode = ctypes.c_ulong()
    kernel = ctypes.windll.kernel32
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)) or not kernel.SetConsoleMode(
        handle, mode.value | 0x0004  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    ):
        raise ClientError("当前终端无法显示彩色验证码，请使用 --window。")
    try:
        print(text, flush=True)
    finally:
        kernel.SetConsoleMode(handle, mode.value)


def _window_captcha(image: Image.Image) -> str:
    try:
        import tkinter as tk
        from PIL import ImageTk
    except ImportError:
        raise ClientError("缺少 Tk 或 ImageTk，请在 Windows Terminal 中使用默认显示方式。") from None

    answer = None
    try:
        root = tk.Tk()
        root.title("教务登录 · 人工验证码")
        root.resizable(False, False)
        preview = ImageTk.PhotoImage(ImageOps.contain(image, (560, 200)), master=root)
        tk.Label(root, image=preview).pack(padx=24, pady=14)
        tk.Label(root, text="请手动输入验证码，留空回车换一张").pack(padx=24)
        field = tk.Entry(root, justify="center", font=("Consolas", 16))
        field.pack(padx=24, pady=8)
        field.focus_set()

        def accept(event=None):
            nonlocal answer
            answer = field.get()
            root.destroy()

        tk.Button(root, text="确定", width=12, command=accept).pack(pady=(0, 16))
        root.bind("<Return>", accept)
        root.bind("<Escape>", lambda event: root.destroy())
        root.mainloop()
    except tk.TclError:
        raise ClientError("无法打开本机验证码窗口。") from None
    if answer is None:
        raise ClientError("已取消输入验证码。")
    return answer


class Terminal:
    def __init__(self, window: bool):
        self.window = window

    def tell(self, text: str) -> None:
        print(text)

    def ask(self, prompt: str) -> str:
        return input(prompt)

    def confirm_enrollment(self, task: str, *, monitor=False) -> bool:
        action = "授权持续监控并在有名额时自动选课" if monitor else "确认选课"
        return self._confirm_write(task, action)

    def confirm_withdrawal(self, task: str) -> bool:
        return self._confirm_write(task, "确认退选")

    def _confirm_write(self, task: str, action: str) -> bool:
        prompt = f"任务号 {task}，按 Y {action}，其他键取消 > "
        if sys.platform == "win32" and sys.stdin.isatty() and sys.stdout.isatty():
            import msvcrt

            print(prompt, end="", flush=True)
            key = msvcrt.getwch()
            if key in ("\x00", "\xe0"):
                msvcrt.getwch()  # 功能键的第二字节不应流入下一次输入。
            print()
        else:
            key = self.ask(prompt)
        return key in ("y", "Y")

    def secret(self, prompt: str) -> str:
        return read_secret(prompt)

    def captcha(self, image: Image.Image) -> str:
        if self.window:
            return _window_captcha(image)
        _print_color(render_captcha(image, *shutil.get_terminal_size()))
        return input("验证码（留空回车换一张）> ")
