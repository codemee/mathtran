"""桌面 App：pywebview 視窗載入本機 FastAPI。"""

from __future__ import annotations

import base64
import io
import math
import socket
import sys
import threading
import time
import zipfile
from pathlib import Path

import uvicorn
import webview

from . import APP_TITLE, winctl
from .core import i18n
from .server import app

MIN_WINDOW_SIZE = (640, 480)   # 邊緣縮放的最小尺寸（CSS 像素）；pywebview 的 min_size 也用它


# ---- Linux：開視窗前先檢查系統套件（缺了 pywebview 只會丟出一大段英文 traceback） ----
APT_GTK_DEV = "sudo apt install libcairo2-dev libgirepository-2.0-dev gir1.2-webkit2-4.1"
APT_WEBKIT = "sudo apt install gir1.2-webkit2-4.1"


def _webkit_typelib_ok() -> bool:
    """與 pywebview 的 GTK 後端相同的版本檢查順序（WebKit2 4.1 + Soup 3.0，不行再試 4.0 + Soup 2.4），
    再呼叫一次同樣的版本不會衝突。"""
    import gi

    try:
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
    except ValueError:
        return False
    for webkit, soup in (("4.1", "3.0"), ("4.0", "2.4")):
        try:
            gi.require_version("WebKit2", webkit)
            gi.require_version("Soup", soup)
            return True
        except ValueError:
            continue
    return False


def _running_from_source() -> bool:
    """從原始碼（uv run）執行時，套件不在 site-packages 裡。"""
    return "site-packages" not in Path(__file__).resolve().parts


def linux_gui_problem() -> tuple[str, list[str]] | None:
    """Linux 上開不了桌面視窗的原因：(i18n 訊息鍵, 參考安裝指令)；沒問題回傳 None。

    pywebview 在 Linux 需要 GTK（PyGObject + WebKitGTK）或 Qt（qtpy）其中之一。
    """
    if not sys.platform.startswith("linux"):
        return None
    import importlib.util

    if importlib.util.find_spec("qtpy") is not None:
        return None
    if importlib.util.find_spec("gi") is None:
        install = "uv sync --extra gtk" if _running_from_source() else 'uv tool install --reinstall "mathtran[gtk]"'
        return "gtk_missing", [APT_GTK_DEV, install]
    if not _webkit_typelib_ok():
        return "webkit_missing", [APT_WEBKIT]
    return None


def setup_message(key: str, commands: list[str]) -> str:
    """終端機與訊息視窗共用的完整說明。"""
    from .core.i18n import tr

    return "\n".join([tr(key), "", *(f"  {c}" for c in commands), "", tr("setup_distro_note"), tr("setup_or_serve")])


def show_setup_dialog(key: str, commands: list[str]) -> bool:
    """用訊息視窗告訴使用者缺了什麼、怎麼裝（從應用程式選單啟動時看不到終端機）。

    桌面視窗本身開不起來（缺的正是 GTK 的 Python 套件），所以優先用系統的 zenity（GTK 原生外觀），
    沒有 zenity 再退回 Python 內建的 tkinter。回傳是否成功顯示。
    """
    import shutil

    if shutil.which("zenity"):
        try:
            _zenity_setup_dialog(key, commands)
            return True
        except Exception:  # noqa: BLE001 - zenity 無法顯示（例如沒有圖形環境），改試 tkinter
            pass
    try:
        _tk_setup_dialog(key, commands)
        return True
    except Exception:  # noqa: BLE001 - 沒有 Tk 或沒有圖形環境：只印在終端機
        return False


def _clipboard_command() -> list[str] | None:
    """系統的剪貼簿工具（zenity 本身不能寫剪貼簿）。"""
    import os
    import shutil

    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return ["wl-copy"]
    if os.environ.get("DISPLAY"):
        if shutil.which("xclip"):
            return ["xclip", "-selection", "clipboard"]
        if shutil.which("xsel"):
            return ["xsel", "--clipboard", "--input"]
    return None


def _zenity_setup_dialog(key: str, commands: list[str]) -> None:
    """zenity 對話框：說明 + 等寬字型的指令；按「複製指令」複製後重新顯示，按鈕改成「已複製」。"""
    import subprocess
    from html import escape

    from .core.i18n import tr

    markup = (f"<b>{escape(tr(key))}</b>\n\n"
              + "\n".join(f"<tt>{escape(c)}</tt>" for c in commands)
              + f"\n\n<small>{escape(tr('setup_distro_note'))}\n{escape(tr('setup_or_serve'))}</small>")
    clip = _clipboard_command()
    copied = False
    while True:
        copy_label = tr("setup_copied") if copied else tr("setup_copy")
        args = ["zenity", "--info", f"--title={tr('setup_title')}", f"--text={markup}", "--width=600",
                "--icon=dialog-warning", f"--ok-label={tr('setup_close')}"]
        if clip:
            args.append(f"--extra-button={copy_label}")
        r = subprocess.run(args, capture_output=True, text=True, check=False)
        if r.returncode not in (0, 1):   # 0 關閉、1 按額外按鈕或 Esc；其他代表 zenity 本身失敗
            raise RuntimeError(f"zenity exited with {r.returncode}: {r.stderr.strip()}")
        if clip and r.returncode == 1 and r.stdout.strip() == copy_label:
            subprocess.run(clip, input="\n".join(commands), text=True, check=False, timeout=5)
            copied = True
            continue
        return


def _tk_setup_dialog(key: str, commands: list[str]) -> None:
    """沒有 zenity 時的備案：tkinter + ttk 主題。"""
    import tkinter as tk
    from tkinter import font, ttk

    from .core.i18n import tr

    root = tk.Tk()
    root.title(tr("setup_title"))
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    base = font.nametofont("TkDefaultFont")
    base.configure(size=11)
    frame = ttk.Frame(root, padding=20)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text=tr(key), wraplength=560, font=(base.actual("family"), 11, "bold")).pack(anchor="w")
    box = tk.Text(frame, height=len(commands), width=70, font=("monospace", 10), relief="solid", borderwidth=1,
                  padx=10, pady=8, highlightthickness=0)
    box.insert("1.0", "\n".join(commands))
    box.configure(state="disabled")   # 唯讀，但仍可選取、複製
    box.pack(fill="x", pady=12)
    ttk.Label(frame, text=tr("setup_distro_note") + "\n" + tr("setup_or_serve"), wraplength=560,
              foreground="#555").pack(anchor="w")
    bar = ttk.Frame(frame)
    bar.pack(fill="x", pady=(16, 0))

    def copy() -> None:
        root.clipboard_clear()
        root.clipboard_append("\n".join(commands))
        root.update()
        copy_btn.configure(text=tr("setup_copied"))

    ttk.Button(bar, text=tr("setup_close"), command=root.destroy).pack(side="right")
    copy_btn = ttk.Button(bar, text=tr("setup_copy"), command=copy)
    copy_btn.pack(side="right", padx=(0, 8))
    root.mainloop()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _unique_path(path: Path) -> Path:
    """檔案已存在就改成「名稱 (2).副檔名」，避免覆蓋使用者的檔案。"""
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem} ({n}){path.suffix}")).exists():
        n += 1
    return candidate


def extract_zip(data: bytes, folder: Path) -> list[str]:
    """把 zip 內的檔案解到 folder，回傳實際寫入的檔名。

    只取檔名（避免 ../ 路徑穿越），已存在的檔案不覆蓋（改名為「名稱 (2)」）。
    """
    names = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for member in zf.namelist():
            name = Path(member).name
            if not name:
                continue
            target = _unique_path(folder / name)
            target.write_bytes(zf.read(member))
            names.append(target.name)
    return names


# ---- 拖放（Linux 的 WebKitGTK 只把拖進來的東西當成路徑或網址，不交出檔案內容，要由這裡讀取） ----
DROP_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".docx"}   # 與頁面的 ALLOWED_EXT、DOCX_EXT 一致
IMAGE_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
EXT_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
            ".gif": "image/gif",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
MAX_DROP_BYTES = 200 * 1024 * 1024    # 一次拖放最多讀這麼多，避免誤拖整個家目錄把記憶體吃光
MAX_FETCH_BYTES = 30 * 1024 * 1024    # 從網頁拖進來的單張圖片上限
FETCH_TIMEOUT = 20


def paths_from_uri_list(text: str) -> list[Path]:
    """解析 text/uri-list（每行一個 URI，# 開頭是註解），只取本機的 file:// 路徑。"""
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname

    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        u = urlparse(line)
        if u.scheme != "file" or u.netloc not in ("", "localhost"):
            continue
        out.append(Path(url2pathname(unquote(u.path))))
    return out


def collect_dropped(paths: list[Path]) -> list[tuple[str, Path]]:
    """把拖進來的檔案與資料夾展開成 (顯示名稱, 路徑)，只留支援的類型。

    資料夾會遞迴展開，顯示名稱帶相對路徑（例如「題目/第一章/a.png」），與瀏覽器拖放資料夾時相同。
    """
    out = []
    for p in paths:
        if p.is_file():
            if p.suffix.lower() in DROP_EXTS:
                out.append((p.name, p))
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in DROP_EXTS and not f.name.startswith("."):
                    out.append(((Path(p.name) / f.relative_to(p)).as_posix(), f))
    return out


def read_dropped(paths: list[Path]) -> list[dict]:
    """讀出檔案內容，回傳給頁面：[{name, type, b64}]。超過總量上限的部分不讀。"""
    out, total = [], 0
    for name, p in collect_dropped(paths):
        size = p.stat().st_size
        if total + size > MAX_DROP_BYTES:
            break
        total += size
        out.append({"name": name, "type": EXT_MIME[p.suffix.lower()],
                    "b64": base64.b64encode(p.read_bytes()).decode("ascii")})
    return out


# ---- 系統剪貼簿（Api.clipboard_get / clipboard_set） ----
def _run_text(cmd: list[str], text: str | None = None) -> str | None:
    """執行剪貼簿工具：text 為 None 時讀取並回傳輸出，否則把 text 寫進去。失敗回傳 None。"""
    import os
    import subprocess

    env = {**os.environ, "LANG": os.environ.get("LANG") or "en_US.UTF-8"}   # pbcopy / pbpaste 沒有 LANG 會亂碼
    r = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8", timeout=5, env=env, check=False)
    return r.stdout if r.returncode == 0 else None


def _paste_command() -> list[str] | None:
    import os
    import shutil

    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        return ["wl-paste", "--no-newline"]
    if os.environ.get("DISPLAY"):
        if shutil.which("xclip"):
            return ["xclip", "-selection", "clipboard", "-o"]
        if shutil.which("xsel"):
            return ["xsel", "--clipboard", "--output"]
    return None


def _gtk_main_call(fn, timeout: float = 5.0):
    """GTK 只能在主執行緒操作；pywebview 的 js_api 在背景執行緒被呼叫，所以排進主迴圈並等結果。"""
    from gi.repository import GLib

    box: dict = {}
    done = threading.Event()

    def run() -> bool:
        try:
            box["value"] = fn()
        except Exception as e:  # noqa: BLE001 - 交給呼叫端處理
            box["error"] = e
        done.set()
        return False

    GLib.idle_add(run)
    if not done.wait(timeout):
        raise TimeoutError("GTK main loop did not respond")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _gtk_clipboard_get() -> str | None:
    from gi.repository import Gdk, Gtk

    return Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()


def _gtk_clipboard_set(text: str) -> bool:
    from gi.repository import Gdk, Gtk

    clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clip.set_text(text, -1)
    clip.store()   # 程式結束後剪貼簿內容仍保留
    return True


CF_UNICODETEXT = 13


def _win_clipboard_api():
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    return ctypes, user32, kernel32


def _win_clipboard_get() -> str | None:
    ctypes, user32, kernel32 = _win_clipboard_api()
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _win_clipboard_set(text: str) -> bool:
    ctypes, user32, kernel32 = _win_clipboard_api()
    data = (text + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0002, len(data))   # GMEM_MOVEABLE；成功交給剪貼簿後由系統釋放
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()


def _sniff_image(data: bytes) -> str | None:
    """從檔頭判斷圖片類型（有些網站的 Content-Type 不可靠）。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def fetch_image(url: str) -> dict:
    """下載從網頁拖進來的圖片，回傳 {name, type, b64}；不是支援的圖片就丟出 ValueError。"""
    from urllib.parse import unquote, urlparse
    from urllib.request import Request, urlopen

    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL: {url[:80]}")
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 MathTran", "Accept": "image/*"})
    with urlopen(req, timeout=FETCH_TIMEOUT) as r:   # noqa: S310 - 已限定 http/https
        data = r.read(MAX_FETCH_BYTES + 1)
    if len(data) > MAX_FETCH_BYTES:
        raise ValueError("image too large")
    mime = _sniff_image(data)
    if not mime:
        raise ValueError("not a PNG / JPEG / WebP / GIF image")
    stem = Path(unquote(u.path)).stem or "image"
    return {"name": stem + IMAGE_MIME[mime], "type": mime, "b64": base64.b64encode(data).decode("ascii")}


class Api:
    """暴露給前端的桌面專用功能（pywebview 預設擋下載，所以改用另存新檔對話框）。

    注意：pywebview 會遞迴走訪這個物件所有「不以底線開頭」的屬性。
    若把 window 放成公開屬性，會走進 WinForms 原生控制項而間歇性卡死，
    所以必須用 _window。
    """

    def __init__(self, custom_chrome: bool = False, mac_unified: bool = False) -> None:
        self._window: webview.Window | None = None
        # mac_unified：macOS 保留系統的紅黃綠按鈕，但標題列透明、網頁內容延伸到最上緣，工具列就是標題列
        self._mac_unified = mac_unified
        # custom_chrome：視窗沒有系統標題列與邊框，頁面自己畫最小化／最大化／關閉鈕、處理拖曳與邊緣縮放（只有 Windows）
        self._custom = custom_chrome
        self._maximized = False
        self._max_rect = None   # 最大化鈕在客戶區內的位置（實體像素），由頁面回報
        self._max_state = 0     # 游標在最大化鈕上：0 無、1 懸停、2 按下
        self._max_pushing = False
        self._resize = None
        self._moving = False
        self._gtk_drop = (0.0, "")   # Linux：最近一次 GTK 拖放的 (時間, URI 清單)

    # ---- 視窗代號與狀態 ----
    def _hwnd(self):
        if sys.platform != "win32" or self._window is None:
            return None
        try:
            return int(self._window.native.Handle.ToInt64())
        except Exception:  # noqa: BLE001 - 退回用標題找視窗
            return winctl.find_window(TITLE)

    def _apply_resizable_frame(self) -> None:
        """保留 WS_THICKFRAME（但不畫邊框）：FancyZones 等視窗管理程式靠它判斷視窗能不能縮放。
        Windows 11 另外保留原生邊框，貼齊版面選單才會出現。"""
        if not self._custom or self._window is None:
            return
        try:
            hwnd = self._hwnd()
            if hwnd:
                winctl.install_resizable_frame(hwnd, keep_native_frame=winctl.snap_layouts_supported())
        except Exception as e:  # noqa: BLE001 - 只是少了「可被視窗管理程式縮放」，不能讓程式掛掉
            print(f"cannot set the resizable-window style: {e}", file=sys.stderr)

    def _on_shown(self) -> None:
        self._hook_gtk_drop()
        self._apply_resizable_frame()
        if self._mac_unified:
            self._apply_mac_unified_titlebar()

    # ---- macOS：透明標題列 + 空 NSToolbar（docs/zh-TW/macos-titlebar.md） ----
    def _apply_mac_unified_titlebar(self) -> None:
        try:
            from AppKit import (
                NSColor, NSNotificationCenter, NSWindowStyleMaskFullSizeContentView, NSWindowTitleHidden,
            )
            from PyObjCTools import AppHelper
        except ImportError as e:
            self._mac_unified = False
            print(f"cannot set up the macOS transparent title bar: {e}", file=sys.stderr)
            return

        def apply():  # NSWindow 只能在主執行緒修改，而 shown 事件在背景執行緒觸發
            try:
                win = self._window.native   # pywebview 的 native 本身就是 NSWindow
                win.setStyleMask_(win.styleMask() | NSWindowStyleMaskFullSizeContentView)
                win.setTitlebarAppearsTransparent_(True)
                win.setTitleVisibility_(NSWindowTitleHidden)
                # pywebview 在非無框模式會把標題列檢視塗成 windowBackgroundColor（那條灰色），改回透明才看得到網頁
                win.contentView().superview().subviews().lastObject().setBackgroundColor_(NSColor.clearColor())
                self._install_mac_toolbar(win)
                nc = NSNotificationCenter.defaultCenter()
                for name in ("NSWindowDidEnterFullScreenNotification", "NSWindowDidExitFullScreenNotification"):
                    nc.addObserverForName_object_queue_usingBlock_(name, win, None, lambda _n: self._sync_mac_fullscreen(win))
            except Exception as e:  # noqa: BLE001 - 失敗就維持原本的系統標題列外觀
                print(f"cannot set up the macOS transparent title bar: {e}", file=sys.stderr)

        AppHelper.callAfter(apply)

    @staticmethod
    def _install_mac_toolbar(win) -> None:
        """裝一個空的 NSToolbar：讓 AppKit 自己把紅黃綠按鈕排在列高 MAC_TOOLBAR_HEIGHT 的中央，
        不要手動改 standardWindowButton 的 frame。實際的工具列仍是網頁畫的。主執行緒呼叫。"""
        from AppKit import NSToolbar

        toolbar = NSToolbar.alloc().initWithIdentifier_("mathtran-titlebar")
        toolbar.setShowsBaselineSeparator_(False)
        win.setToolbar_(toolbar)
        win.setToolbarStyle_(3)   # NSWindowToolbarStyleUnified（標題列 52pt）；4 較矮，2 會讓按鈕落到工具列下緣

    def _sync_mac_fullscreen(self, win) -> None:
        """原生全螢幕：隱藏空 NSToolbar（Tahoe 會自動隱藏而遮住網頁工具列），並通知網頁收掉左側讓位。"""
        fs = bool(win.styleMask() & (1 << 14))
        toolbar = win.toolbar()
        if toolbar is not None and toolbar.isVisible() == fs:
            toolbar.setVisible_(not fs)
        js = f"document.documentElement.classList.toggle('mac-fs', {'true' if fs else 'false'})"
        # evaluate_js 會等網頁回應，不能卡在主執行緒
        threading.Thread(target=lambda: self._window.evaluate_js(js), daemon=True).start()

    def window_mac_zoom(self) -> None:
        """雙擊工具列空白處＝系統的「縮放」（和點綠色按鈕、雙擊原生標題列相同，最大化／還原）。"""
        if not self._mac_unified or self._window is None:
            return
        try:
            from PyObjCTools import AppHelper

            win = self._window.native
            AppHelper.callAfter(lambda: win.zoom_(None))   # NSWindow 只能在主執行緒操作
        except Exception as e:  # noqa: BLE001
            print(f"cannot zoom the window: {e}", file=sys.stderr)

    def _sync_maximized(self) -> None:
        if self._custom:
            hwnd = self._hwnd()
            if hwnd:
                self._maximized = winctl.is_zoomed(hwnd)

    def window_state(self) -> dict:
        self._sync_maximized()
        state = {"custom": self._custom, "maximized": self._maximized}
        if self._mac_unified:   # 只有 macOS 透明標題列才多這個欄位
            state["mac_unified"] = True
        return state

    # ---- 自繪的視窗按鈕 ----
    def window_minimize(self) -> None:
        if self._custom and self._window is not None:
            self._window.minimize()

    def window_toggle_maximize(self) -> dict:
        """一律用系統的最大化（按鈕、Win+↑、貼齊、FancyZones 行為一致），還原會回到原本的大小與位置。"""
        hwnd = self._hwnd() if self._custom else None
        if hwnd:
            if winctl.is_zoomed(hwnd):
                winctl.restore(hwnd)
                self._maximized = False
            else:
                winctl.maximize(hwnd)
                self._maximized = True
        return self.window_state()

    def window_close(self) -> None:
        if self._window is not None:
            self._window.destroy()

    # ---- 移動：拖曳本身由 pywebview 的 .pywebview-drag-region 處理，這裡只負責通知系統 ----
    def window_move_begin(self) -> None:
        """FancyZones 要聽到「開始／結束移動」事件，才會在 Shift 拖曳時顯示區域並在放開時吸附。"""
        hwnd = self._hwnd() if self._custom and not self._maximized else None
        if hwnd and not self._moving:
            self._moving = True
            winctl.notify_move_size(hwnd, True)

    def window_move_end(self) -> None:
        if self._moving:
            self._moving = False
            hwnd = self._hwnd()
            if hwnd:
                winctl.notify_move_size(hwnd, False)

    # ---- 邊緣縮放：頁面在 pointerdown 時 begin，之後回報位移（實體像素），最後 end ----
    def resize_begin(self, edge, dpr=1.0) -> None:
        self._sync_maximized()
        hwnd = self._hwnd() if self._custom and not self._maximized else None
        if hwnd and edge in winctl.EDGES:
            self._resize = {"hwnd": hwnd, "rect": winctl.get_rect(hwnd), "dpr": max(0.5, min(float(dpr), 8.0)), "seq": 0}

    def resize_to(self, edge, dx, dy, seq) -> None:
        rs = self._resize
        if not rs or edge not in winctl.EDGES or int(seq) <= rs["seq"]:  # 橋接呼叫可能亂序：丟掉過期的
            return
        rs["seq"] = int(seq)
        min_w, min_h = (int(v * rs["dpr"]) for v in MIN_WINDOW_SIZE)
        winctl.set_rect(rs["hwnd"], *winctl.resized_rect(rs["rect"], edge, dx, dy, min_w, min_h))

    def resize_end(self) -> None:
        self._resize = None

    # ---- Windows 11 貼齊版面：最大化鈕上蓋一個透明子視窗（細節見 docs/zh-TW/windows-titlebar.md） ----
    def set_max_button(self, left, top, width, height, dpr) -> bool:
        """頁面回報最大化鈕的位置（CSS 像素；寬或高為 0 表示不在畫面上）。"""
        if not self._custom or not winctl.snap_layouts_supported() or self._window is None:
            return False
        try:
            left, top, width, height, dpr = (float(v) for v in (left, top, width, height, dpr))
        except (TypeError, ValueError):
            return False
        if not all(map(math.isfinite, (left, top, width, height, dpr))) or not 0.5 <= dpr <= 8 or not 0 <= width <= 400 or not 0 <= height <= 200:
            return False
        if width < 1 or height < 1:
            self._max_rect = None
        else:
            self._max_rect = (round(left * dpr), round(top * dpr), max(1, round(width * dpr)), max(1, round(height * dpr)))
        return self._place_max_overlay()

    def _place_max_overlay(self) -> bool:
        """覆蓋層必須在 UI 執行緒建立與使用，所以切過去做。"""
        if self._window is None or sys.platform != "win32" or not winctl.snap_layouts_supported():
            return False
        hwnd = self._hwnd()
        if not hwnd:
            return False
        rect = self._max_rect

        def run():
            try:
                winctl.place_max_button_overlay(hwnd, rect, self._push_max_state)
            except Exception as e:  # noqa: BLE001 - 只是少了貼齊版面選單，按鈕本身仍可用
                print(f"cannot place the maximize-button overlay: {e}", file=sys.stderr)

        try:
            from System import Func, Type

            self._window.native.Invoke(Func[Type](run))
        except Exception as e:  # noqa: BLE001
            print(f"cannot switch to the UI thread: {e}", file=sys.stderr)
            return False
        return True

    def _push_max_state(self, state) -> None:
        """覆蓋層（UI 執行緒）回報懸停／按下；在 UI 執行緒上 evaluate_js 會死鎖，所以交給背景執行緒，
        而且只推送最新狀態，快速切換時才不會亂序。"""
        self._max_state = state
        if self._max_pushing:
            return
        self._max_pushing = True

        def worker():
            sent = None
            try:
                while sent != self._max_state:
                    sent = self._max_state
                    self._window.evaluate_js(f"window.__maxButtonState && window.__maxButtonState({int(sent)})")
            except Exception:  # noqa: BLE001 - 頁面已關閉
                pass
            finally:
                self._max_pushing = False

        threading.Thread(target=worker, name="max-button-state", daemon=True).start()

    def save_file(self, name: str, data_b64: str) -> str | None:
        ext = Path(name).suffix.lstrip(".")
        result = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            save_filename=name,
            file_types=(f"{ext.upper()} (*.{ext})",),
        )
        if not result:
            return None
        path = Path(result if isinstance(result, str) else result[0])
        path.write_bytes(base64.b64decode(data_b64))
        return str(path)

    def save_zip_to_folder(self, zip_b64: str) -> dict | None:
        """批次匯出：讓使用者選資料夾，把 zip 內的檔案解開放進去（不覆蓋既有檔案）。"""
        result = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not result:
            return None
        folder = Path(result if isinstance(result, str) else result[0])
        names = extract_zip(base64.b64decode(zip_b64), folder)
        return {"dir": str(folder), "count": len(names), "names": names}

    # ---- 拖放：頁面拿不到檔案內容時（Linux WebKitGTK）才會呼叫 ----
    # WebKitGTK 不讓網頁讀到本機路徑（getData("text/uri-list") 是空的、files 也是空的），
    # 只有 GTK 的 drag-data-received 訊號拿得到，所以在這裡直接監聽，記下最近一次拖放的內容。
    def _hook_gtk_drop(self) -> None:
        view = self._gtk_view()
        if view is None:   # 不是 Linux 的 GTK 後端（例如 Qt）就沒有這個訊號
            return
        from gi.repository import GLib

        GLib.idle_add(lambda: view.webview.connect("drag-data-received", self._on_gtk_drag_data) and False)

    def _on_gtk_drag_data(self, widget, context, x, y, data, info, ts) -> bool:
        uris = list(data.get_uris() or []) or (data.get_text() or "").splitlines()
        self._gtk_drop = (time.monotonic(), "\n".join(uris))
        return False   # 讓 WebKit 照常處理，頁面才會收到 drop 事件

    def take_dropped_paths(self) -> list[dict]:
        """取出最近一次（10 秒內）從檔案總管拖進來的檔案與資料夾，讀出內容；取過就清掉，避免重複加入。"""
        stamp, text = self._gtk_drop
        self._gtk_drop = (0.0, "")
        if time.monotonic() - stamp > 10:
            return []
        return read_dropped(paths_from_uri_list(text))

    # ---- 剪貼簿：桌面版的右鍵「貼上」用 ----
    # 網頁直接讀剪貼簿（navigator.clipboard.readText）在 WebView2 會跳權限詢問、在 macOS 會多一個「貼上」泡泡、
    # WebKitGTK 預設不允許，所以改由 Python 讀寫系統剪貼簿。
    def clipboard_get(self) -> str | None:
        try:
            if sys.platform == "win32":
                return _win_clipboard_get()
            if sys.platform == "darwin":
                return _run_text(["pbpaste"])
            view = self._gtk_view()
            if view is not None:
                return _gtk_main_call(_gtk_clipboard_get)
            cmd = _paste_command()
            return _run_text(cmd) if cmd else None
        except Exception as e:  # noqa: BLE001 - 讀不到就讓頁面顯示「請改用 Ctrl+V」
            print(f"cannot read the clipboard: {e}", file=sys.stderr)
            return None

    def clipboard_set(self, text: str) -> bool:
        """頁面的 navigator.clipboard.writeText 失敗時才會用到。"""
        try:
            if sys.platform == "win32":
                return _win_clipboard_set(text)
            if sys.platform == "darwin":
                return _run_text(["pbcopy"], text) is not None
            if self._gtk_view() is not None:
                return bool(_gtk_main_call(lambda: _gtk_clipboard_set(text)))
            cmd = _clipboard_command()
            return bool(cmd) and _run_text(cmd, text) is not None
        except Exception as e:  # noqa: BLE001
            print(f"cannot write the clipboard: {e}", file=sys.stderr)
            return False

    def _gtk_view(self):
        if not sys.platform.startswith("linux") or self._window is None:
            return None
        try:
            from webview.platforms.gtk import BrowserView
        except Exception:  # noqa: BLE001 - 不是 GTK 後端
            return None
        return BrowserView.instances.get(self._window.uid)

    def fetch_dropped_image(self, url: str) -> dict:
        """從網頁拖進來的圖片網址 → 下載圖片。失敗時回傳 {error}，由頁面顯示。"""
        try:
            return fetch_image(url)
        except Exception as e:  # noqa: BLE001 - 錯誤原因要顯示給使用者，不能讓呼叫靜默失敗
            return {"error": str(e)}


TITLE = APP_TITLE   # 標題列顯示版本號（例如 "MathTran 0.1.1"）；設定圖示、截圖也用這個字串找視窗
ICON_PATH = Path(__file__).parent / "icon.ico"


def _set_window_icon() -> None:
    """Windows：把標題列與工作列圖示換成 icon.ico（pywebview 沒有提供此參數）。"""
    if sys.platform != "win32":
        return
    import ctypes

    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
    ]
    hwnd = None
    for _ in range(50):  # 等視窗建立，最多約 5 秒
        hwnd = user32.FindWindowW(None, TITLE)
        if hwnd:
            break
        time.sleep(0.1)
    if not hwnd:
        return
    IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x80
    for kind, px in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
        h = user32.LoadImageW(None, str(ICON_PATH), IMAGE_ICON, px, px, LR_LOADFROMFILE)
        if h:
            user32.SendMessageW(hwnd, WM_SETICON, kind, h)


# pywebview 自己建立 macOS 的 App／編輯／檢視選單，文字預設是英文，要自行提供翻譯
_ZH_TW_LOCALIZATION = {
    "global.quitConfirmation": "確定要結束嗎？",
    "global.ok": "好",
    "global.quit": "結束",
    "global.cancel": "取消",
    "global.saveFile": "儲存檔案",
    "cocoa.menu.about": "關於",
    "cocoa.menu.services": "服務",
    "cocoa.menu.view": "檢視",
    "cocoa.menu.edit": "編輯",
    "cocoa.menu.hide": "隱藏",
    "cocoa.menu.hideOthers": "隱藏其他",
    "cocoa.menu.showAll": "全部顯示",
    "cocoa.menu.quit": "結束",
    "cocoa.menu.fullscreen": "進入全螢幕",
    "cocoa.menu.cut": "剪下",
    "cocoa.menu.copy": "拷貝",
    "cocoa.menu.paste": "貼上",
    "cocoa.menu.selectAll": "全選",
    "windows.fileFilter.allFiles": "所有檔案",
    "windows.fileFilter.otherFiles": "其他檔案類型",
    "linux.openFile": "開啟檔案",
    "linux.openFiles": "開啟檔案",
    "linux.openFolder": "開啟資料夾",
}


def main(native_titlebar: bool = False) -> None:
    native_titlebar = native_titlebar or "--native-titlebar" in sys.argv[1:]   # 打包版的 MathTran.exe 直接讀命令列
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    # Windows 預設沒有系統標題列：工具列兼任標題列（docs/zh-TW/windows-titlebar.md）。
    # macOS 保留紅黃綠按鈕、標題列透明（docs/zh-TW/macos-titlebar.md）；Linux 與 --native-titlebar 維持系統標題列。
    custom = sys.platform == "win32" and not native_titlebar
    api = Api(custom_chrome=custom, mac_unified=sys.platform == "darwin" and not native_titlebar)
    # easy_drag=False：預設「整頁都能拖曳」會吃掉文字選取；只有 .pywebview-drag-region（工具列空白處）能拖，
    # DIRECT_TARGET_ONLY 讓區域內的按鈕仍可點擊。
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    api._window = webview.create_window(
        TITLE, f"http://127.0.0.1:{port}", width=1100, height=720, min_size=MIN_WINDOW_SIZE,
        js_api=api, frameless=custom, easy_drag=False,
    )
    api._window.events.shown += api._on_shown
    localization = _ZH_TW_LOCALIZATION if i18n.system_lang() == "zh-TW" else {}
    webview.start(_set_window_icon, localization=localization)
    server.should_exit = True


if __name__ == "__main__":
    main()
