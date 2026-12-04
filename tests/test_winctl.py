"""無框桌面視窗（Windows）：縮放計算、客戶區計算、JS 橋接（用假視窗）。"""

import sys

import pytest

from mathtran import desktop, winctl

R = (100, 200, 1000, 700)  # x, y, w, h
MIN = (900, 600)
MONITOR = (0, 0, 1920, 1080)
WORK = (0, 0, 1920, 1040)  # 下方有 40 像素的工作列


@pytest.mark.parametrize("edge,dx,dy,expected", [
    ("e", 50, 999, (100, 200, 1050, 700)),     # 右邊：只改寬
    ("s", 999, 40, (100, 200, 1000, 740)),     # 下邊：只改高
    ("se", 30, 20, (100, 200, 1030, 720)),
    ("w", -40, 0, (60, 200, 1040, 700)),       # 左邊往外拉：x 跟著動，右邊不動
    ("n", 0, -30, (100, 170, 1000, 730)),      # 上邊往外拉：y 跟著動，下邊不動
    ("nw", -10, -20, (90, 180, 1010, 720)),
    ("ne", 10, -20, (100, 180, 1010, 720)),
    ("sw", -10, 20, (90, 200, 1010, 720)),
])
def test_resized_rect_edges(edge, dx, dy, expected):
    assert winctl.resized_rect(R, edge, dx, dy, *MIN) == expected


def test_resized_rect_respects_minimum_and_keeps_opposite_edge_fixed():
    assert winctl.resized_rect(R, "e", -500, 0, *MIN)[2] == 900
    x, y, w, h = winctl.resized_rect(R, "w", 500, 0, *MIN)
    assert w == 900 and x + w == R[0] + R[2]
    x, y, w, h = winctl.resized_rect(R, "n", 0, 500, *MIN)
    assert h == 600 and y + h == R[1] + R[3]


def test_resized_rect_rejects_bad_input():
    with pytest.raises(ValueError):
        winctl.resized_rect(R, "x", 1, 1, *MIN)
    assert winctl.resized_rect(R, "e", 10**9, 0, *MIN)[2] == 1000 + winctl.MAX_DELTA


def test_client_rect_is_the_whole_window_so_no_frame_is_drawn():
    assert winctl.client_rect_for_zoomed((100, 100, 900, 700), MONITOR, WORK, zoomed=False) == (100, 100, 900, 700)


def test_client_rect_of_a_system_maximized_window_is_clamped_to_the_work_area():
    for overhang in (7, 8, 14, 16):
        proposed = (-overhang, -overhang, 1920 + overhang, 1040 + overhang)
        assert winctl.client_rect_for_zoomed(proposed, MONITOR, WORK, zoomed=True) == WORK


def test_client_rect_of_fullscreen_is_left_alone():
    assert winctl.client_rect_for_zoomed(MONITOR, MONITOR, WORK, zoomed=True) == MONITOR


def test_native_frame_keeps_system_left_right_bottom_and_reclaims_only_the_titlebar():
    """貼齊版面需要原生邊框：左、右、下取系統算的，上緣收回給頁面。"""
    proposed = (100, 100, 900, 700)
    default = (108, 131, 892, 692)  # 系統的客戶區：左右下各縮 8，上面是標題列
    assert winctl.client_rect_with_native_frame(proposed, default, MONITOR, WORK, zoomed=False) == (108, 100, 892, 692)


def test_native_frame_leaves_maximized_and_fullscreen_to_the_whole_window_rules():
    overhang = (-8, -8, 1928, 1048)
    assert winctl.client_rect_with_native_frame(overhang, (0, 0, 1, 1), MONITOR, WORK, zoomed=True) == WORK
    assert winctl.client_rect_with_native_frame(MONITOR, (0, 0, 1, 1), MONITOR, WORK, zoomed=False) == MONITOR


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_winctl_does_not_change_the_shared_user32_function_signatures():
    """ctypes.windll.user32 是整個行程共用的：對它設 argtypes 會害 pywebview 自己的 SetWindowPos 壞掉
    （移動視窗時它對 cx/cy 傳 None），變成「縮放後視窗拖不動」。winctl 必須用自己的 WinDLL。"""
    import ctypes

    winctl._user32()
    shared = ctypes.windll.user32
    assert shared.SetWindowPos.argtypes is None
    assert shared.GetWindowRect.argtypes is None


# ---- JS 橋接（假視窗） ----
class FakeWindow:
    def __init__(self):
        self.calls = []

    def minimize(self):
        self.calls.append("minimize")

    def destroy(self):
        self.calls.append("destroy")


@pytest.fixture
def api():
    a = desktop.Api(custom_chrome=True)
    a._window = FakeWindow()
    return a


def test_js_api_state_is_private():
    """pywebview 會走訪 js_api 所有公開屬性：內部狀態一律用底線開頭（特別是 window）。"""
    assert [n for n in vars(desktop.Api(True)) if not n.startswith("_")] == []


def test_native_titlebar_mode_does_not_touch_the_window():
    a = desktop.Api(custom_chrome=False)
    a._window = FakeWindow()
    a.window_minimize()
    assert a._window.calls == []
    assert a.window_state() == {"custom": False, "maximized": False}


def test_minimize_and_close_delegate_to_the_window(api):
    api.window_minimize()
    api.window_close()
    assert api._window.calls == ["minimize", "destroy"]


def test_resize_flow_ignores_stale_calls_and_bad_edges(api, monkeypatch):
    rects = []
    monkeypatch.setattr(api, "_hwnd", lambda: 1)
    monkeypatch.setattr(api, "_sync_maximized", lambda: None)
    monkeypatch.setattr(winctl, "get_rect", lambda h: (100, 100, 1000, 700))
    monkeypatch.setattr(winctl, "set_rect", lambda h, *r: rects.append(r))
    api.resize_begin("bogus")
    api.resize_to("e", 10, 0, 1)
    assert rects == []                                    # 邊不對就不會開始縮放
    api.resize_begin("e", 1.0)
    api.resize_to("e", 50, 0, 2)
    api.resize_to("e", 10, 0, 1)                          # 晚到（序號較舊）：丟掉
    assert rects == [(100, 100, 1050, 700)]
    api.resize_end()
    api.resize_to("e", 99, 0, 9)                          # end 之後：什麼都不做
    assert len(rects) == 1


def test_resize_minimum_scales_with_dpi(api, monkeypatch):
    rects = []
    monkeypatch.setattr(api, "_hwnd", lambda: 1)
    monkeypatch.setattr(api, "_sync_maximized", lambda: None)
    monkeypatch.setattr(winctl, "get_rect", lambda h: (0, 0, 2000, 1500))
    monkeypatch.setattr(winctl, "set_rect", lambda h, *r: rects.append(r))
    api.resize_begin("se", 2.0)
    api.resize_to("se", -5000, -5000, 1)
    assert rects[-1][2:] == (desktop.MIN_WINDOW_SIZE[0] * 2, desktop.MIN_WINDOW_SIZE[1] * 2)


def test_maximize_uses_the_system_maximize_and_restore_goes_back(api, monkeypatch):
    state = {"zoomed": False}
    monkeypatch.setattr(api, "_hwnd", lambda: 7)
    monkeypatch.setattr(winctl, "is_zoomed", lambda h: state["zoomed"])
    monkeypatch.setattr(winctl, "maximize", lambda h: state.update(zoomed=True))
    monkeypatch.setattr(winctl, "restore", lambda h: state.update(zoomed=False))
    assert api.window_toggle_maximize()["maximized"] is True
    assert api.window_toggle_maximize()["maximized"] is False


def test_no_resize_or_drag_events_while_maximized(api, monkeypatch):
    sent = []
    monkeypatch.setattr(api, "_hwnd", lambda: 7)
    monkeypatch.setattr(winctl, "is_zoomed", lambda h: True)
    monkeypatch.setattr(winctl, "notify_move_size", lambda h, start: sent.append(start))
    api.resize_begin("e", 1.0)
    assert api._resize is None
    api._maximized = True
    api.window_move_begin()
    assert sent == []


def test_drag_broadcasts_move_size_events_once_so_window_managers_can_snap(api, monkeypatch):
    sent = []
    monkeypatch.setattr(api, "_hwnd", lambda: 7)
    monkeypatch.setattr(winctl, "notify_move_size", lambda h, start: sent.append(start))
    api.window_move_begin()
    api.window_move_begin()                               # 重複的 begin 不能廣播兩次
    api.window_move_end()
    api.window_move_end()
    assert sent == [True, False]


def test_max_button_report_is_validated_and_converted_to_physical_pixels(api, monkeypatch):
    placed = []
    monkeypatch.setattr(winctl, "snap_layouts_supported", lambda: True)
    monkeypatch.setattr(api, "_place_max_overlay", lambda: placed.append(api._max_rect) or True)
    assert api.set_max_button(1000, 0, 46.5, 40, 1.5) is True
    assert placed[-1] == (1500, 0, 70, 60)                # CSS 像素 × 縮放比例 = 實體像素
    api.set_max_button(0, 0, 0, 0, 1)                     # 按鈕不在畫面上：收起覆蓋層
    assert placed[-1] is None
    assert api.set_max_button("x", 0, 1, 1, 1) is False   # 離譜的值一律忽略
    assert api.set_max_button(0, 0, 9999, 40, 1) is False
    assert api.set_max_button(0, 0, 46, 40, 0) is False


def test_overlay_not_used_without_snap_layouts(api, monkeypatch):
    monkeypatch.setattr(winctl, "snap_layouts_supported", lambda: False)
    assert api.set_max_button(0, 0, 46, 40, 1) is False   # Windows 10：沒有選單，不需要覆蓋層
