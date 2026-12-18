import io
import zipfile

from mathtran.desktop import extract_zip


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, d in files.items():
            zf.writestr(n, d)
    return buf.getvalue()


def test_extract_zip_writes_files(tmp_path):
    names = extract_zip(make_zip({"a.svg": "1", "b.svg": "2"}), tmp_path)
    assert names == ["a.svg", "b.svg"]
    assert (tmp_path / "a.svg").read_text() == "1"


def test_extract_zip_never_overwrites(tmp_path):
    (tmp_path / "a.svg").write_text("mine")
    names = extract_zip(make_zip({"a.svg": "new"}), tmp_path)
    assert names == ["a (2).svg"]
    assert (tmp_path / "a.svg").read_text() == "mine"  # 原檔不動


def test_extract_zip_blocks_path_traversal(tmp_path):
    sub = tmp_path / "out"
    sub.mkdir()
    extract_zip(make_zip({"../evil.svg": "x", "d/../../evil2.svg": "y"}), sub)
    assert not (tmp_path / "evil.svg").exists() and not (tmp_path / "evil2.svg").exists()
    assert (sub / "evil.svg").exists() and (sub / "evil2.svg").exists()


# ---- 拖放（Linux 桌面版：頁面只拿到路徑或網址） ----
import base64
import http.server
import threading

import pytest

from mathtran import desktop
from mathtran.desktop import collect_dropped, fetch_image, paths_from_uri_list, read_dropped

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20


def test_paths_from_uri_list_decodes_and_filters(tmp_path):
    text = "# comment\r\nfile:///home/u/%E5%9C%96%20%E7%89%87.png\r\nhttps://example.com/a.png\r\nfile://localhost/tmp/b.jpg\r\n"
    assert paths_from_uri_list(text) == [desktop.Path("/home/u/圖 片.png"), desktop.Path("/tmp/b.jpg")]
    assert paths_from_uri_list("") == []
    assert paths_from_uri_list("file://otherhost/x.png") == []   # 不是本機


def test_collect_dropped_files_and_folders(tmp_path):
    (tmp_path / "a.PNG").write_bytes(PNG)
    (tmp_path / "notes.txt").write_text("x")
    d = tmp_path / "題目"
    (d / "ch1").mkdir(parents=True)
    (d / "ch1" / "q1.jpg").write_bytes(b"j")
    (d / "w.docx").write_bytes(b"d")
    (d / ".hidden.png").write_bytes(PNG)
    got = collect_dropped([tmp_path / "a.PNG", tmp_path / "notes.txt", d, tmp_path / "missing.png"])
    assert [n for n, _ in got] == ["a.PNG", "題目/ch1/q1.jpg", "題目/w.docx"]


def test_read_dropped_returns_base64(tmp_path):
    (tmp_path / "a.png").write_bytes(PNG)
    [r] = read_dropped([tmp_path / "a.png"])
    assert r["name"] == "a.png" and r["type"] == "image/png"
    assert base64.b64decode(r["b64"]) == PNG


def test_read_dropped_stops_at_size_limit(tmp_path, monkeypatch):
    for n in "abc":
        (tmp_path / f"{n}.png").write_bytes(PNG)
    monkeypatch.setattr(desktop, "MAX_DROP_BYTES", len(PNG) * 2)
    assert [r["name"] for r in read_dropped([tmp_path])] == [f"{tmp_path.name}/a.png", f"{tmp_path.name}/b.png"]


@pytest.fixture
def http_server():
    routes = {"/img/%E5%85%AC%E5%BC%8F.png": PNG, "/page.html": b"<html></html>"}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path.split("?")[0])
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "application/octet-stream")   # 故意給錯的類型：要靠檔頭判斷
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_fetch_image_downloads_and_names(http_server):
    r = fetch_image(http_server + "/img/%E5%85%AC%E5%BC%8F.png?size=2")
    assert r["name"] == "公式.png" and r["type"] == "image/png"
    assert base64.b64decode(r["b64"]) == PNG


def test_fetch_image_rejects_non_images_and_bad_urls(http_server):
    with pytest.raises(ValueError):
        fetch_image(http_server + "/page.html")
    with pytest.raises(ValueError):
        fetch_image("file:///etc/passwd")
    with pytest.raises(Exception):
        fetch_image(http_server + "/missing.png")


def test_api_fetch_dropped_image_returns_error_instead_of_raising():
    r = desktop.Api().fetch_dropped_image("ftp://example.com/a.png")
    assert "error" in r


class _FakeSelection:
    def __init__(self, uris=None, text=None):
        self._uris, self._text = uris, text

    def get_uris(self):
        return self._uris

    def get_text(self):
        return self._text


def test_gtk_drop_then_take(tmp_path):
    (tmp_path / "a.png").write_bytes(PNG)
    api = desktop.Api()
    assert api._on_gtk_drag_data(None, None, 0, 0, _FakeSelection(uris=[(tmp_path / "a.png").as_uri()]), 0, 0) is False
    assert [r["name"] for r in api.take_dropped_paths()] == ["a.png"]
    assert api.take_dropped_paths() == []          # 取過就清掉，不會重複加入


def test_gtk_drop_text_fallback_and_web_urls(tmp_path):
    (tmp_path / "b.jpg").write_bytes(b"j")
    api = desktop.Api()
    api._on_gtk_drag_data(None, None, 0, 0, _FakeSelection(text=(tmp_path / "b.jpg").as_uri() + "\r\n"), 0, 0)
    assert [r["name"] for r in api.take_dropped_paths()] == ["b.jpg"]
    api._on_gtk_drag_data(None, None, 0, 0, _FakeSelection(uris=["https://example.com/a.png"]), 0, 0)
    assert api.take_dropped_paths() == []          # 網頁圖片交給 fetch_dropped_image


def test_gtk_drop_expires(tmp_path, monkeypatch):
    (tmp_path / "a.png").write_bytes(PNG)
    api = desktop.Api()
    api._gtk_drop = (desktop.time.monotonic() - 60, (tmp_path / "a.png").as_uri())
    assert api.take_dropped_paths() == []



def test_linux_gui_problem(monkeypatch):
    import importlib.util

    specs = {}
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: specs.get(name))
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    assert desktop.linux_gui_problem() is None          # Windows / macOS 不需要

    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop, "_running_from_source", lambda: True)
    key, cmds = desktop.linux_gui_problem()              # 沒有 gi 也沒有 qtpy
    assert key == "gtk_missing" and cmds == [desktop.APT_GTK_DEV, "uv sync --extra gtk"]
    monkeypatch.setattr(desktop, "_running_from_source", lambda: False)
    assert desktop.linux_gui_problem()[1][1] == 'uv tool install --reinstall "mathtran[gtk]"'

    specs["gi"] = object()
    monkeypatch.setattr(desktop, "_webkit_typelib_ok", lambda: False)
    assert desktop.linux_gui_problem() == ("webkit_missing", [desktop.APT_WEBKIT])
    monkeypatch.setattr(desktop, "_webkit_typelib_ok", lambda: True)
    assert desktop.linux_gui_problem() is None

    specs.clear(); specs["qtpy"] = object()               # 有 Qt 也可以
    assert desktop.linux_gui_problem() is None


def test_setup_message_lists_commands():
    msg = desktop.setup_message("gtk_missing", ["cmd one", "cmd two"])
    assert "  cmd one\n  cmd two" in msg and "mathtran serve" in msg


def test_show_setup_dialog_uses_zenity_and_copies(monkeypatch):
    import shutil
    import subprocess
    from types import SimpleNamespace

    from mathtran.core.i18n import tr

    calls = []
    clicks = iter([(1, tr("setup_copy")), (0, "")])   # 先按「複製指令」，再按「關閉」

    def fake_run(args, **kw):
        calls.append((args, kw.get("input")))
        if args[0] == "zenity":
            code, out = next(clicks)
            return SimpleNamespace(returncode=code, stdout=out + "\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert desktop.show_setup_dialog("gtk_missing", ["cmd one", "cmd two"]) is True
    zen1, copy, zen2 = calls
    assert "<tt>cmd one</tt>" in next(a for a in zen1[0] if a.startswith("--text="))
    assert copy == (["wl-copy"], "cmd one\ncmd two")
    assert f"--extra-button={tr('setup_copied')}" in zen2[0]   # 複製後按鈕改成「已複製」


def test_zenity_without_clipboard_has_no_copy_button(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    calls = []
    monkeypatch.setattr(desktop, "_clipboard_command", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    desktop._zenity_setup_dialog("webkit_missing", [desktop.APT_WEBKIT])
    assert len(calls) == 1 and not any(a.startswith("--extra-button") for a in calls[0])


def test_show_setup_dialog_fallbacks(monkeypatch):
    import shutil

    def boom(*a):
        raise RuntimeError("no display")

    shown = []
    monkeypatch.setattr(shutil, "which", lambda name: None)       # 沒有 zenity → 用 tkinter
    monkeypatch.setattr(desktop, "_tk_setup_dialog", lambda key, cmds: shown.append(key))
    assert desktop.show_setup_dialog("webkit_missing", [desktop.APT_WEBKIT]) is True and shown == ["webkit_missing"]

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/zenity")   # zenity 失敗 → 也退回 tkinter
    monkeypatch.setattr(desktop, "_zenity_setup_dialog", boom)
    assert desktop.show_setup_dialog("webkit_missing", [desktop.APT_WEBKIT]) is True and len(shown) == 2

    monkeypatch.setattr(desktop, "_tk_setup_dialog", boom)          # 都不行：只印在終端機
    assert desktop.show_setup_dialog("webkit_missing", [desktop.APT_WEBKIT]) is False


# ---- 剪貼簿（桌面版右鍵「貼上」） ----
def test_clipboard_macos_uses_pbpaste_and_pbcopy(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "_run_text", lambda cmd, text=None: calls.append((cmd, text)) or "公式")
    api = desktop.Api()
    assert api.clipboard_get() == "公式"
    assert api.clipboard_set("x^2") is True
    assert calls == [(["pbpaste"], None), (["pbcopy"], "x^2")]


def test_clipboard_linux_without_gtk_uses_tools(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.Api, "_gtk_view", lambda self: None)
    monkeypatch.setattr(desktop, "_paste_command", lambda: ["wl-paste", "--no-newline"])
    monkeypatch.setattr(desktop, "_clipboard_command", lambda: ["wl-copy"])
    monkeypatch.setattr(desktop, "_run_text", lambda cmd, text=None: calls.append((cmd, text)) or "a")
    api = desktop.Api()
    assert api.clipboard_get() == "a" and api.clipboard_set("b") is True
    assert calls == [(["wl-paste", "--no-newline"], None), (["wl-copy"], "b")]


def test_clipboard_linux_gtk_runs_on_main_loop(monkeypatch):
    ran = []
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.Api, "_gtk_view", lambda self: object())
    monkeypatch.setattr(desktop, "_gtk_main_call", lambda fn: ran.append(fn) or "from gtk")
    assert desktop.Api().clipboard_get() == "from gtk"
    assert ran == [desktop._gtk_clipboard_get]


def test_clipboard_failures_return_none_or_false(monkeypatch):
    def boom(*a, **kw):
        raise OSError("no clipboard")

    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "_run_text", boom)
    api = desktop.Api()
    assert api.clipboard_get() is None and api.clipboard_set("x") is False

    monkeypatch.setattr(desktop.sys, "platform", "linux")       # 沒有 GTK、也沒有任何剪貼簿工具
    monkeypatch.setattr(desktop.Api, "_gtk_view", lambda self: None)
    monkeypatch.setattr(desktop, "_paste_command", lambda: None)
    monkeypatch.setattr(desktop, "_clipboard_command", lambda: None)
    assert api.clipboard_get() is None and api.clipboard_set("x") is False


def test_run_text_reads_and_writes(tmp_path):
    import sys as _sys

    assert desktop._run_text([_sys.executable, "-c", "print('公式', end='')"]) == "公式"
    out = tmp_path / "o.txt"
    code = f"import sys; open(r'{out}', 'w', encoding='utf-8').write(sys.stdin.read())"
    assert desktop._run_text([_sys.executable, "-c", code], "x^2 + 中文") is not None
    assert out.read_text(encoding="utf-8") == "x^2 + 中文"
    assert desktop._run_text([_sys.executable, "-c", "import sys; sys.exit(3)"]) is None


def test_gtk_main_call_runs_in_glib_loop():
    GLib = pytest.importorskip("gi.repository.GLib")
    loop = GLib.MainLoop()
    t = threading.Thread(target=loop.run, daemon=True)
    t.start()
    try:
        assert desktop._gtk_main_call(lambda: threading.current_thread() is t) is True   # 在主迴圈的執行緒裡跑
        with pytest.raises(ValueError):
            desktop._gtk_main_call(lambda: (_ for _ in ()).throw(ValueError("x")))
    finally:
        loop.quit()
