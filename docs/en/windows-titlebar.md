# Frameless window and the "…" panel

[繁體中文](../zh-TW/windows-titlebar.md) | **English** | [Back to README](../../README.en.md)

The Windows desktop app has no system title bar: the **top toolbar doubles as the title bar**, and the page draws the minimize, maximize (restore) and close buttons itself. The three buttons that used to sit on the toolbar (language, theme, API key) now live in a panel opened by the "…" button.

The approach is the same as the sibling projects [PDFTran](https://github.com/codemee/pdftran/blob/main/docs/en/windows-titlebar.md) and [TubeTran](https://github.com/codemee/tubetran/blob/main/docs/en/windows-snap-layouts.md). For the Win32 details (why Snap Layouts needs a child window), read PDFTran's write-up.

## Layout

```
┌──────────────────────────────────────────────────────┐
│ [icon] MathTran        (empty: drags the window)  […] ─ ☐ ✕ │  ← toolbar = title bar (40 px)
├──────────────────────────────────────────────────────┤
│  1 Images                │  2 Result / 3 Preview        │
```

| Place | Content |
|---|---|
| Far left | Icon and name (drags the window) |
| Empty middle | Drags the window; double-click toggles maximize / restore |
| "…" button | Opens the panel: language, theme, API key (a dot on the button reminds you while no API key is set) |
| Far right | Minimize, maximize (restore), close; as tall as the toolbar, flush with the top-right corner |

Items in the "…" panel:

| Item | One click |
|---|---|
| Language | follow system → 繁體中文 → English; the panel stays open for repeated clicks |
| Theme | follow system → light → dark; the panel stays open |
| API key | closes the panel and opens the settings dialog |

Clicking outside the panel or pressing Esc closes it. In browser mode (`mathtran serve`) there are no window buttons or icon, only the "…" at the top right.

## Platforms

| Platform | Title bar | Edge resizing |
|---|---|---|
| Windows (default) | drawn by the page (this document) | 8 transparent handles + the native border |
| Windows (`mathtran gui --native-titlebar`) | system | system |
| macOS, Linux | system | system |

## Code

| File | Content |
|---|---|
| [`winctl.py`](../../src/mathtran/winctl.py) | Win32: resize maths, `WM_NCCALCSIZE` keeping the native frame, the transparent overlay on the maximize button (Windows 11 Snap Layouts) |
| [`desktop.py`](../../src/mathtran/desktop.py) | `Api`: bridge for the window buttons, drag notifications and edge resizing; `frameless=True`, `easy_drag=False` |
| [`web/index.html`](../../src/mathtran/web/index.html) | Toolbar, "…" panel, window buttons, resize handles and the desktop script |

## Verification

| What | How |
|---|---|
| Unit tests | `uv run pytest tests/test_winctl.py` |
| Real window | `uv run mathtran gui`: check dragging, resizing, maximizing, Snap Layouts (hover the maximize button for a second) and the "…" panel |

Known limits: only verified on Windows 11; there is no "ask before closing with unsaved work" hook (MathTran has no edit state that needs saving).
