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
