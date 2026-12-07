# 無標題列視窗與「…」面板

**繁體中文** | [English](../en/windows-titlebar.md) | [回到 README](../../README.md)

Windows 版桌面程式把系統標題列拿掉，改由**頂端工具列兼任標題列**；最小化、最大化（還原）、關閉三顆按鈕由網頁自己畫。原本工具列上的三顆按鈕（語言、配色、API key）收進「…」按鈕展開的面板。

做法與姊妹專案 [PDFTran](https://github.com/codemee/pdftran/blob/main/docs/zh-TW/windows-titlebar.md)、[TubeTran](https://github.com/codemee/tubetran/blob/main/docs/zh-TW/windows-snap-layouts.md) 相同；Win32 的細節（為什麼貼齊版面要用子視窗）請看 PDFTran 的文件。

## 版面

```
┌──────────────────────────────────────────────────────┐
│ [圖示] MathTran             （空白：可拖曳）   […] ─ ☐ ✕ │  ← 工具列兼標題列（40 點高）
├──────────────────────────────────────────────────────┤
│  1 圖片清單              │  2 辨識結果／3 預覽          │
```

| 位置 | 內容 |
|---|---|
| 最左 | 圖示與名稱（可拖曳視窗） |
| 中間空白 | 拖曳視窗；雙擊切換最大化與還原 |
| 「…」按鈕 | 展開面板：語言、配色、API key（尚未設定 API key 時按鈕右上角有提醒點） |
| 最右 | 最小化、最大化（還原）、關閉；與工具列同高、緊貼右上角 |

「…」面板裡的項目：

| 項目 | 點一下 |
|---|---|
| 語言 | 跟隨系統 → 繁體中文 → English，面板維持開著方便連續點 |
| 配色 | 跟隨系統 → 淺色 → 深色，面板維持開著 |
| API key | 收起面板並開啟設定對話框 |

點面板外面或按 Esc 會收起面板。瀏覽器模式（`mathtran serve`）沒有視窗按鈕與圖示，只剩右上角的「…」。

## 平台

| 平台 | 標題列 | 邊緣縮放 |
|---|---|---|
| Windows（預設） | 自繪（本文件） | 網頁的 8 個透明把手＋系統的原生邊框 |
| Windows（`mathtran gui --native-titlebar`） | 系統原生 | 系統處理 |
| macOS（預設） | 透明標題列，工具列延伸到最上緣、保留紅黃綠按鈕（見下方） | 系統處理 |
| macOS（`--native-titlebar`）、Linux | 系統原生 | 系統處理 |

## macOS：透明標題列

macOS 不自繪視窗按鈕，而是保留系統的紅黃綠按鈕，讓標題列透明、網頁內容延伸到視窗最上緣，工具列就是標題列。做法與 [TubeTran](https://github.com/codemee/tubetran/blob/main/docs/zh-TW/macos-titlebar.md) 相同：

- `desktop.py` 在視窗顯示後（主執行緒）設定 `NSWindowStyleMaskFullSizeContentView`、透明標題列、隱藏標題文字，把 pywebview 塗的標題列底色改成透明，並裝一個空的 `NSToolbar`（`toolbarStyle = 3` unified，標題列高 52）。紅黃綠按鈕的位置完全交給 AppKit，不要手動改。
- 網頁加上 `mac-unified` class：工具列高 52px、左側留 102px 給紅黃綠按鈕；空白處是拖曳區域，雙擊呼叫 `window_mac_zoom`（系統的「縮放」）。進出原生全螢幕時 `mac-fs` class 收掉左側讓位，並隱藏空工具列。
- 紅黃綠按鈕要是新版大按鈕，執行檔必須以 SDK ≥ 26 建置。PyInstaller 會把 SDK 改成 Python 的版本（uv 的 Python 是 15.0），所以 `packaging/mathtran.spec` 會把它恢復並重新簽章；**從原始碼執行（`uv run mathtran gui`）一定是舊版小按鈕，是預期結果。**

## 程式碼

| 檔案 | 內容 |
|---|---|
| [`winctl.py`](../../src/mathtran/winctl.py) | Win32：縮放計算、保留原生邊框的 `WM_NCCALCSIZE`、最大化鈕上的透明覆蓋層（Windows 11 貼齊版面） |
| [`desktop.py`](../../src/mathtran/desktop.py) | `Api`：視窗按鈕、拖曳通知、邊緣縮放的橋接；`frameless=True`、`easy_drag=False` |
| [`web/index.html`](../../src/mathtran/web/index.html) | 工具列、「…」面板、視窗按鈕、縮放把手與桌面腳本 |

## 驗證

| 項目 | 方式 |
|---|---|
| 單元測試 | `uv run pytest tests/test_winctl.py` |
| 實際視窗 | `uv run mathtran gui`，確認拖曳、縮放、最大化、貼齊版面（游標停在最大化鈕約一秒）與「…」面板 |

已知限制：目前只在 Windows 11 實測；沒有「關閉前詢問未儲存內容」的攔截（MathTran 沒有需要存檔的編輯狀態）。
