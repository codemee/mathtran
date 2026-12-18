# 架構與設計

🌐 繁體中文 ｜ [English](https://github.com/codemee/mathtran/blob/main/docs/en/architecture.md) ｜ [回到 README](https://github.com/codemee/mathtran/blob/main/README.md)

## 整體架構

三種入口共用同一套 `core`：

```mermaid
flowchart LR
    CLI["CLI (typer)<br/>cli.py"] --> CORE
    WEB["Web UI (FastAPI)<br/>server.py + web/"] --> CORE
    GUI["桌面 (pywebview)<br/>desktop.py"] --> WEB
    subgraph CORE["core/"]
        OCR["ocr.py<br/>圖片 → LaTeX"]
        REN["render.py<br/>LaTeX → PDF → SVG"]
        CFG["config.py<br/>API key / 模型"]
    end
    OCR --> API[("Claude API")]
    REN --> TEC[["tectonic"]]
    REN --> MUPDF[["PyMuPDF"]]
```

桌面 App 只是「pywebview 視窗 + 本機 FastAPI」，與網頁版共用同一份前端。

## 模組

| 檔案 | 職責 |
|---|---|
| `core/ocr.py` | `recognize()`：先查快取、沒有才呼叫 Claude 視覺 API；`clean_latex` 去除程式碼圍欄與 `$$`、`\[ \]` |
| `core/cache.py` | 辨識快取：以圖片 SHA-256 為鍵存於 `~/.mathtran/cache.json`（執行緒鎖 + 原子寫入，檔案損毀時視為空） |
| `core/batch.py` | 批次匯出：檔名清理與去重（不分大小寫）、`render_formats()`（每個公式最多編譯一次，svg、png 與 pdf 共用；`png_dpi` / `png_transparent` 只影響 png）、`export_zip()`（網頁 / 桌面版，個別失敗不中斷、錯誤寫入 `errors.txt`）、`collect_images()`（命令列：展開資料夾、去重） |
| `core/render.py` | 把公式包成 `standalone` 文件 → tectonic 編譯成 PDF → PyMuPDF 轉 SVG / PNG（`pdf_to_png(pdf, dpi, transparent)`：300 / 600 DPI、白底或透明，寫入 DPI 中繼資料） |
| `core/docx_math.py` | Word（.docx）內建方程式 OMML → LaTeX：`extract_equations()` 讀 zip、依文件順序取出方程式；`omml_to_latex()` 轉換單一方程式。細節見 [Word 方程式轉換](https://github.com/codemee/mathtran/blob/main/docs/zh-TW/word-equations.md) |
| `core/config.py` | API key（環境變數優先，其次 `~/.mathtran/config.json`）、模型名稱，以及介面偏好（語言、配色、縮圖、匯出格式）的驗證與保存 |
| `core/i18n.py` | 後端訊息的多語系：`tr()`、語言解析、contextvar |
| `cli.py` | `--version` 與子指令 `ocr` / `render` / `convert` / `cache` / `config` / `serve` / `gui`；多張圖片用 `ThreadPoolExecutor` 並行辨識（預設 3 張），編譯依序進行；沒有 API key 時第一個失敗就中止；輸出到資料夾與輸出成檔案由 `-o` 是否為 `.svg` / `.pdf` / `.tex` 判斷 |
| `server.py` | FastAPI：API 與靜態前端 |
| `desktop.py` | pywebview 視窗、另存新檔 / 選資料夾匯出 API、視窗圖示 |
| `web/index.html` | 單檔前端（圖片清單、批次辨識與匯出）；`web/vendor/` 內建 KaTeX（即時預覽）與 MathLive（圖形編輯器），都可離線使用 |

## HTTP API

| 方法與路徑 | 說明 |
|---|---|
| `GET /api/health` | 回報 API key、tectonic 是否可用 |
| `POST /api/config` | 儲存 API key |
| `GET /api/settings` | 回傳 `{lang, theme, thumb, formats, png_dpi, png_bg}` |
| `PUT /api/settings` | 部分更新介面偏好；任何一項不合法就整批拒絕（400） |
| `POST /api/ocr[?force=true]` | 上傳圖片（multipart `file`），回傳 `{latex, hash, cached}`；`force=true` 忽略快取 |
| `POST /api/cache/lookup` | 傳入 `{hashes: [...]}`，回傳命中的 `{hash: {latex, edited}}` |
| `PUT /api/cache/{sha256}` | 傳入 `{latex}`，存回使用者手動修改的結果（標記 `edited`） |
| `GET /api/cache` | 回傳 `{count, edited, bytes, path}`（筆數、其中手動修改的筆數、檔案大小、位置） |
| `DELETE /api/cache` | 清除全部快取，回傳 `{removed}` |
| `POST /api/cache/remove` | 傳入 `{hashes: [...]}`，只清除指定圖片的快取，回傳 `{removed}` |
| `POST /api/export/svg`、`/png`、`/pdf`、`/tex` | 傳入 `{latex, png_dpi?, png_bg?}`，回傳單一檔案內容（`tex` 是完整可編譯文件，不需要 tectonic；`png_dpi` 為 300 或 600、`png_bg` 為 `white` 或 `transparent`，只對 png 有意義，不合法回 400） |
| `POST /api/docx` | 上傳 `.docx`（multipart `file`），回傳 `{equations: [{latex, display, context, part, warnings}], ole_count}`；本機轉換，不用快取、不呼叫 Claude；不是有效的 docx 回 400 |
| `POST /api/export/batch` | 傳入 `{formats: ["svg","png","pdf","tex"], png_dpi?, png_bg?, items: [{name, latex}]}`，回傳 zip；標頭 `X-Ok-Count`（成功寫入的檔案數）/ `X-Fail-Count`（失敗或略過的項目數） |

服務只綁定 `127.0.0.1`。

## 多圖處理與快取

```mermaid
flowchart TD
    ADD[加入圖片] --> H["瀏覽器算 SHA-256<br/>(crypto.subtle)"]
    H --> DUP{清單中已有<br/>相同雜湊?}
    DUP -- 是 --> SKIP[略過，提示重複]
    DUP -- 否 --> LK["POST /api/cache/lookup"]
    LK --> HIT{命中?}
    HIT -- 是 --> C1["直接帶出結果<br/>標籤：已快取 / 已修改"]
    HIT -- 否 --> C2["標籤：未辨識"]
    C2 --> OCR["辨識（3 張並行）<br/>POST /api/ocr"]
    OCR --> RC{"伺服器端再查快取"}
    RC -- 命中 --> R1[cached: true，不呼叫 API]
    RC -- 未命中 --> R2["呼叫 Claude → 寫入快取"]
```

- **快取鍵是圖片內容的 SHA-256**：改檔名、換資料夾都能命中。瀏覽器與伺服器各自計算，位元組相同則雜湊相同。
- **兩層保護**：前端遇到「已有結果」的項目直接略過（不送請求）；即使送出，伺服器 `recognize()` 也會先查快取。所以 CLI、網頁、桌面共用同一份快取。
- **手動修改會存回快取**（`PUT /api/cache/{hash}`，500 ms 防抖，切換圖片 / 辨識 / 匯出前會立即 flush），標記 `edited`。重新辨識（`force`）會覆蓋它，前端會先 `confirm()`。
- **清除快取**：介面的「快取」對話框可清除全部，或只清除清單內圖片（以雜湊）。清除後前端也把清單內項目的結果歸零（`resetResults`），並取消尚未送出的「手動修改存回」計時器，否則待存的修改會把剛清掉的快取又寫回去。辨識 / 匯出進行中不允許清除（`S.busy`），避免辨識完成又寫回。
- **辨識範圍**（目前檢視 / 勾選 / 全部）只是「對哪些項目執行同一個流程」：沒有結果的才辨識，除非勾了「忽略快取」。
- **失敗處理**：個別失敗只標記該張；錯誤訊息含「API key」時視為致命，整批中止（避免每張都失敗一次）。
- **提示詞版本（`ocr.PROMPT_VERSION`）**：快取每筆記錄 `prompt` 版本。提示詞改版時 +1，舊版本辨識且未被手動修改的結果視為過期（`cache.get/lookup(min_prompt=…)` 不回傳），會重新辨識；`edited=True` 的永遠有效；手動修改不會把 `prompt` 偷偷升級。v1 只轉錄公式、會漏掉圖上的中文，v2 要求連同所有文字以 `\text{…}` 轉錄。
- **Word 方程式不進這套流程**：`kind: "docx"` 的項目沒有圖片、沒有雜湊，所以不查快取、不存回快取（`persistNow` 遇到沒有 `hash` 就略過）、不參與辨識（`runOcr` 先濾掉）、清除快取只處理有圖片的項目（`imageItems()`）。匯出檔名用 `stem`（`文件名-01`）。
- **批次匯出**：格式可複選（`formats`）。每個項目最多編譯一次（svg、png 與 pdf 共用同一份 PDF）；`.tex` 不需編譯，所以即使編譯失敗仍會輸出。前端把所有有結果的項目送到 `/api/export/batch`，伺服器依序編譯、打包成 zip。桌面版再由 `js_api.save_zip_to_folder` 讓使用者選資料夾並解壓（`extract_zip`：只取檔名防路徑穿越、不覆蓋既有檔案）；瀏覽器版直接下載 zip。

## 多語系、配色與設定

**語言（繁體中文 / English / 跟隨系統）**

```mermaid
flowchart LR
    BTN["工具列：語言按鈕<br/>system → zh-TW → en"] --> SET["儲存設定<br/>PUT /api/settings"]
    BTN --> FE["前端：LANG 解析 → t(key, vars)"]
    FE -- "每個請求帶 X-Lang" --> MW["LangMiddleware<br/>(純 ASGI)"]
    MW --> CV["contextvar：目前語言"]
    CV --> TR["core 的 tr(message_id)<br/>ocr / render / batch / server"]
```

- **前端**：所有文字都在 `I18N` 字典，用 `t(key, vars)` 取；`vars.n === 1` 且有 `key_one` 時用單數說法（英文需要）。靜態 HTML 以 `data-i18n` / `data-i18n-title` / `data-i18n-html` 標記，`applyStatic()` 統一套用；動態內容（徽章、按鈕計數、佔位文字）在 `renderList` / `updateCounts` / `syncRight` 時取詞。
- **狀態列的訊息會隨語言重新翻譯**：`status(key, vars, kind)` 會記住 key；`setStatus(text)` 則是原樣顯示（後端回傳的錯誤、拼接好的訊息）。切換語言時 `applyLanguage()` 重畫全部。
- **「跟隨系統」**：前端用 `navigator.language`（`zh*` → 繁體中文，其餘 → English）；後端（命令列）用 `GetUserDefaultUILanguage()`（Windows）或 `LANG`。
- **後端訊息跟著語言**：前端的每個請求都帶 `X-Lang`（已解析成 `zh-TW` 或 `en`）。`LangMiddleware` 把它存進 contextvar，`core` 裡丟錯誤時用 `tr()` 取當下語言的訊息，所以辨識失敗、編譯失敗、批次的 `errors.txt`、`.tex` 檔頭的註解都是同一種語言。
- **語言的解析順序**（`i18n.current_lang()`）：請求標頭 → 環境變數 `MATHTRAN_LANG` → 介面偏好（設定檔）→ 系統語言。
- 前端靠訊息裡含有「API key」來判斷「沒設定金鑰＝致命錯誤，整批中止」，所以兩種語言的這則訊息都必須包含這個字串（有測試守住）。

**配色（跟隨系統 / 淺色 / 深色）**

- 淺色是**鋼彈 RX-78-2**（白、藍、紅、黃），深色是**新世紀福音戰士**（深紫黑、紫、螢光綠、橘）。只借用配色，沒有使用標誌或圖案；全部是純色，**不使用漸層**（有測試掃描整個畫面的計算後樣式與原始 CSS）。
- 實作：`:root` 定義淺色變數；`@media (prefers-color-scheme: dark)` 在 `:root:not([data-theme="light"])` 下套深色；手動選擇時設定 `<html data-theme="light|dark">` 覆寫系統，`color-scheme` 也一起切換，表單元件與捲軸才會跟著變。
- **文字用的強調色與實心按鈕底色分開**：`--accent`（文字 / 外框）與 `--accent-solid`（實心按鈕、勾選框）。深色配色的淺紫色當文字很清楚，但當實心底色配白字對比不夠，所以另外用較深的紫。
- **對比度有測試**：兩組配色的一般文字、次要文字、強調色、按鈕、各種狀態標籤（含標籤自己的 14% 淡底）都檢查 WCAG 4.5:1。這個檢查抓到過淺色配色的綠 / 青 / 琥珀標籤不足（4.34 / 4.42 / 3.72），已加深。
- 精準預覽是黑字透明底的 SVG，深色配色下會墊白底，否則看不見。

**設定的保存**

- 語言、配色、縮圖大小、匯出格式存在 `~/.mathtran/config.json` 的 `settings`（`GET/PUT /api/settings`；欄位有驗證、不合法整批拒絕、設定檔損毀時退回預設值）。
- **不用 `localStorage`**：桌面版每次啟動的本機埠號都不同，`localStorage` 以「來源（含埠號）」區分，所以重開就會遺失；先前「縮圖大小 / 匯出格式會被記住」在桌面版其實是做不到的。
- 還沒送出的變更會累積（`pendingPatch`）：縮圖滑桿有 400 ms 防抖，若這時又改了別的設定，不能把先前那筆吃掉（有測試抓到過這個 bug）。

## 渲染流程
```mermaid
flowchart LR
    A[LaTeX 原文] --> B{含中日韓字元?}
    B -- 是 --> C[包 \text{} + 載入 xeCJK]
    B -- 否 --> D
    C --> D[wrap_latex：自動補 \[ \]]
    D --> E[tectonic compile]
    E --> F[PDF]
    F --> G[PyMuPDF get_svg_image<br/>text_as_path=True]
    G --> H[SVG]
```

- **自動包數學模式**：以 `\[ \]` 包住公式；`align`、`equation` 等自帶數學模式的環境則原樣使用（見 `_STANDALONE_ENV`）。`pmatrix`、`aligned` **不是**獨立環境，需要外層包裹。
- **SVG 文字轉外框**：`text_as_path=True`，避免對方電腦缺字型。

## 設計決策與踩過的坑

| 主題 | 決定 / 原因 |
|---|---|
| 中文字型要用「名稱」 | tectonic 以檔案路徑指定字型（如 `C:/Windows/Fonts/msjh.ttc`）會失敗；改用系統字型名稱（`Microsoft JhengHei`）可行。可用 `MATHTRAN_CJK_FONT` 覆寫 |
| 裸中文要包 `\text{}` | 數學模式不會畫出中文；`wrap_cjk_in_text` 會把不在 `\text{}` 內的 CJK 連續字元包起來（KaTeX 預覽端有對應的 JS 版本） |
| 只在需要時載入 xeCJK | 內容不含 CJK 就不載入，避免無謂的字型相依與編譯時間 |
| 整頁捲動 vs. 窗格捲動 | 寬螢幕（>800px）時 `html, body` 固定為視窗高度並 `overflow:hidden`，`main` 填滿剩餘高度（`min-height:0`），左右 `section` 各自 `overflow-y:auto`；子元素要 `flex-shrink:0`，否則內容會被壓縮而不是出現捲軸。窄螢幕上下堆疊時才恢復整頁捲動 |
| 辨識模型的選擇 | 設定檔 `~/.mathtran/config.json` 的 `model`（不是 `settings` 底下，因為 `get_model()` 早就讀這裡）；優先順序：環境變數 `MATHTRAN_MODEL` > 設定檔 > `DEFAULT_MODEL`。`GET /api/models` 回傳目前值 / 預設 / 建議清單 / `locked`（被環境變數鎖定），`POST /api/config` 的 `model` 可存可清（空字串 = 預設，會把 `model` 從設定檔移除）。格式只檢查字元（`[A-Za-z0-9._:/-]`，最長 100），不檢查模型是否存在，所以可輸入未來的新模型；不存在時辨識會得到 API 錯誤訊息。快取以圖片 hash 為鍵、不分模型，換模型不會讓舊結果失效（介面有提示） |
| 圖形編輯器寫回的 LaTeX | MathLive 的 `getValue("latex")` 會把空儲存格輸出成 `\placeholder{}`（它自己的指令，KaTeX 與 LaTeX 都不認得），並把整條公式輸出成一行（原本的換行全部消失）。所以圖形編輯器的 `placeholderSymbol` 設成不可見的空白（不畫 ▢，否則剛新增的列有方框、切換模式重載後卻沒有），寫回前一律經過 `gfxNormalize()`：拿掉 `\placeholder`、在 `\\`（含 `\\[1em]`）與 `\begin` / `\end` 前後補回換行。已知限制：在環境中間新增列時，MathLive 不會把原有的行距參數（`\\[1em]`）跟著原來的列移動，行距會落在新增列之後 |
| 圖形編輯器無法用滑鼠點選 | pywebview 預設 `text_select=False`，把整頁設成 `user-select:none`；MathLive 在連接元素時讀取計算後的 `user-select`，是 `none` 就不註冊 `pointerdown`、也不設 `contenteditable`，所以只有鍵盤能用。解法：`#gfxBox` 與 `math-field` 以 CSS 明確設成 `user-select:text !important`（要在元素建立前就生效）。瀏覽器版沒有這個問題，只有桌面視窗才會碰到，測試要用真實視窗與真實滑鼠點擊 |
| 圖形編輯器（MathLive） | 第一次按「圖形編輯」才用 `<script>` 載入 `vendor/mathlive/`（約 1.1MB，含字型），平常不增加啟動時間。兩種編輯方式共用 `applyEdit(value)`：圖形編輯器只在使用者輸入時（`input` 事件）以 `getValue("latex")` 寫回；換圖或切換模式時用 `setValue(…, {silenceNotifications:true})` 推入，所以單純「看」不會改到內容。中文用 `CJK_RUN` 包成 `\text{}` 後才推入；長公式不折行、改水平捲動：MathLive 把整條公式排成一行，超出欄位的部分只隨游標捲動；一開始試過在它的 shadow DOM 裡加樣式強迫折行，但折行後的公式很難辨識，分數 / 根號 / 巢狀分數還會疊在一起（行距加大到 3.4 倍後可以不疊，但折行後的公式仍然難以辨識），所以放棄。現在只加一段樣式（`GFX_SCROLL_CSS`：`.ML__content` 的 `overflow-x:auto`）讓捲軸顯示出來，依賴它內部的 class 名稱，升級 MathLive 時要重新確認；選單與虛擬鍵盤的語言：`gfxLocale()` 依介面語言設定 `MathfieldElement.locale`（`zh-tw` / `en`，切換語言時在 `gfxPush()` 重設）；內建 zh-tw 缺的 19 個字串（「插入」子選單、幾個提示）在 `GFX_ZHTW` 補上，升級 MathLive 時可檢查是否已內建；虛擬鍵盤用 `manual` 政策（只在按鍵盤圖示時出現），並關閉按鍵音效 |
| LaTeX 編輯區的語法標色 | 不引入編輯器套件：透明的 `<textarea>` 疊在同尺寸的 `<pre id="hl">` 上，`hlTokens()` 把內容切成指令 / 括號 / 數字 / 文字 / 註解並上色，`hlRender()` 重畫。兩層的字型、邊框、內距、換行、`scrollbar-gutter` 必須完全一致，字才會對齊（`tests/test_highlight.py` 以 node 測標記器與配色對比）；`textarea::selection` 要半透明，否則選取底色會蓋住下層的字；游標旁的括號配對在 `keyup` / `mouseup` / `focus` 時更新 |
| 桌面版匯出走另存新檔對話框 | pywebview 預設擋下載（`ALLOW_DOWNLOADS`），所以前端偵測 `window.pywebview.api.save_file`，改以 `js_api` 儲存 |
| **`js_api` 物件不要放公開屬性參照 window** | pywebview 會遞迴走訪 `js_api` 的**所有不以底線開頭的屬性**；若把 `Window` 物件放在公開屬性，會走進 WinForms 原生控制項，造成約每 6 次啟動 1 次的間歇性整個程式卡死。因此一律用 `_window` |
| 右鍵功能表自己做 | pywebview 在非除錯模式會關掉系統的右鍵選單（WebView2 `AreDefaultContextMenusEnabled`、WebKitGTK 的 `context-menu` 訊號、macOS 清空選單），桌面版連文字框都沒有剪下 / 貼上。所以頁面自己畫選單（`openMenu()`）：清單與預覽區兩種版本都用；文字框只在桌面版接手，瀏覽器版保留原生選單。剪下 / 復原 / 貼上用 `document.execCommand`，才會留在文字框的復原紀錄裡 |
| 桌面版的「貼上」由 Python 讀剪貼簿 | 網頁讀剪貼簿（`navigator.clipboard.readText`）在 WebView2 會跳權限詢問、macOS 多一個「貼上」泡泡、WebKitGTK 預設不允許，所以改呼叫 `js_api.clipboard_get`：Windows 用 Win32 API、macOS 用 `pbpaste`、Linux GTK 後端用 `Gtk.Clipboard`（GTK 只能在主執行緒操作，`_gtk_main_call` 排進主迴圈並等結果）。寫入仍先用 `navigator.clipboard.writeText`，失敗才改用 `clipboard_set` |
| Linux 桌面版的拖放 | WebKitGTK 不讓網頁讀到本機路徑：從檔案總管拖進來時 `dataTransfer.files` 是空的、`text/uri-list` 也讀不到。所以 `desktop.py` 直接監聽 GTK 的 `drag-data-received` 訊號記下路徑（10 秒內有效、取一次就清掉），頁面拿不到檔案時呼叫 `js_api.take_dropped_paths` 由 Python 讀檔；從網頁拖進來的圖片只有網址，交給 `js_api.fetch_dropped_image` 下載（只接受 http/https、以檔頭判斷圖片格式） |
| 網頁版拖進來的只有圖片網址 | 有些瀏覽器（例如 Dia）從網頁拖圖片時只給網址：頁面把網址送到 `/api/fetch-image`，由伺服器下載，和桌面版共用 `core/webimage.py` |
| 用區域網路 IP 連 `mathtran serve` | `http://<IP>` 不是安全連線，瀏覽器不提供 `crypto.subtle` 與 `navigator.clipboard`：頁面改用純 JS 的 SHA-256（結果與 `hashlib.sha256` 相同，快取照樣對得上），複製改用 `document.execCommand("copy")` |
| 視窗圖示 | pywebview 在 Windows 沒有圖示參數，改以 `LoadImageW` + `WM_SETICON` 設定 |
| 狀態列 | 所有進度、結果、錯誤集中顯示在底部；`setErr("")` 只清除「錯誤」，不會蓋掉「已儲存：路徑」 |
| OCR 只用雲端 | 本機 pix2tex 會帶入 PyTorch（打包 1–2 GB），故捨棄 |
| 阻塞的 API 不能用 `async def` | `/api/ocr` 一開始是 `async def` 卻做阻塞的網路呼叫，會卡住整個事件迴圈，批次並行辨識時連快取查詢都被拖住。改為同步 `def`，由 FastAPI 的執行緒池並行處理 |
| 路由順序 | `POST /api/export/batch` 必須註冊在 `/api/export/{fmt}` **之前**，否則 `batch` 會被當成格式而回 404 |
| PNG 的解析度與背景 | `pdf_to_png` 以 `get_pixmap(dpi=…, alpha=transparent)` 輸出；解析度只允許 300 / 600（伺服器與設定檔都驗證，`png_dpi` / `png_bg` 不合法就 400）。必須呼叫 `pix.set_dpi()`，PNG 才有 DPI 中繼資料，貼進 Word 時大小才是實際尺寸。透明背景下黑字在深色看圖軟體看不清楚，所以預設白底。選項由前端每次請求帶上（`pngOpts()`），而不是由伺服器讀設定檔，命令列才能各自指定（`--png-dpi` / `--png-bg`） |
| 圖片清單用「指定高度」而非 `aspect-ratio` | 在 CSS Grid 裡，`aspect-ratio` 不會被列高計算採用，卡片會互相重疊（下一列蓋住上一列的圖）。改用 `height: calc(var(--thumb) * .75)` |
| 縮圖用 `object-fit: contain` | 完整顯示整張圖，不裁切；勾選框與標籤以絕對定位疊在圖片區上，檔名是圖片下方獨立的說明列（不蓋住圖，過長時用 JS 做「中間省略」以保留結尾差異） |
| 預覽不能用 flex 置中 | `display:flex; justify-content:center` 在內容比容器寬時，左側會超出可捲動範圍而被切掉、捲不到。預覽區改用一般區塊 + `text-align:center` |
| 判斷「公式有沒有太寬」不能量 `.katex` | 顯示模式下 `.katex` 寬度永遠等於容器寬度（內容是溢出去的），量不到真實寬度；也不能把 `scrollWidth` 當內容寬度（沒溢出時它等於 `clientWidth`，會誤判成溢出）。`fitPreview()` 只在 `scrollWidth > clientWidth` 時縮小，並重複檢查直到不再溢出（有下限 `PV_MIN_SCALE`） |
| 即時 / 精準預覽的狀態 | `S.pv` 為 `live` 或 `acc`；精準結果存在 `item.acc = {latex, url}`，只有 `latex` 仍相同才有效，所以切換不重新編譯，修改內容後自動回到即時 |
| 測試與快取隔離 | `tests/conftest.py` 自動把 `config.CONFIG_PATH` 指到暫存資料夾，避免測試污染你真正的快取；`cache_path()` 每次呼叫才計算路徑 |
| PyMuPDF 要限定 1.x（`pymupdf>=1.28,<2`） | 2.x 把 `pymupdf-layout`、`pymupdf4llm`、`onnxruntime`、`numpy` 等一整串東西列為必要相依。後果：安裝包大幅變大（ZIP 117 MB → 65 MB）、`onnxruntime` 沒有 macOS Intel 的安裝檔（雲端的 Intel 打包因此失敗）、`pymupdf-layout` / `pymupdf4llm` 在 PyPI 上沒有宣告授權。我們只用最基本的功能（開 PDF、轉 SVG、畫圖示），1.x 完全夠用 |
| `print` 中文在 CI 的 Windows 會當掉 | CI 的 Windows 主控台預設編碼是 cp1252，印中文會 `UnicodeEncodeError`（打包其實成功了，卻在最後一行失敗）。建置腳本一開始就把 stdout / stderr 改成 UTF-8 |
| 標題列的版本號（`mathtran.__version__`） | 版本號只有 `pyproject.toml` 一個來源，執行時用 `importlib.metadata` 從「已安裝套件的資訊」讀。**PyInstaller 不會自動帶這份資訊**，要在 `mathtran.spec` 用 `copy_metadata("mathtran")`，否則打包版讀不到、標題會少版本號；自我檢查（`version` / `window_title_has_version`）與煙霧測試（標題必須是 `MathTran <版本>`）都會抓這件事。視窗標題同時是「找視窗」用的字串（設定圖示、截圖），所以統一用 `APP_TITLE` 一個常數 |
| 瀏覽器下載的 ZIP 解壓縮後 .NET 拒絕載入元件 | 檔案帶「來自網際網路」標記（Mark of the Web）時，.NET Framework 預設拒絕載入，pywebview 的 pythonnet 因此失敗。解法：附 `MathTran.exe.config`（`loadFromRemoteSources`）。**測試時用 `gh` 下載、PowerShell 解壓縮都不會帶標記，所以一開始完全沒發現**；現在有 `packaging/smoke_window.ps1` 專門模擬這個情境 |
| 帶標記的 exe 不能用 `Start-Process` 啟動 | 經過 shell 啟動會跳出「無法驗證發行者」對話框並卡住；測試改用 `CreateProcess`（`UseShellExecute = false`） |
| `tr()` 的第一個參數要 positional-only | 訊息的佔位符可能叫 `key` / `name`，若 `tr(key, **kw)` 的參數也叫 `key` 就會撞名（`got multiple values for argument`）。改成 `tr(message_id, /, **kw)` |
| 純 ASGI middleware | 用 `BaseHTTPMiddleware` 時 contextvar 在 FastAPI 於執行緒池跑的同步端點裡不一定可靠；寫成純 ASGI（`__call__(scope, receive, send)`）才穩，並有「24 個中英文請求同時送出，訊息不互相混到」的測試 |
| 螢幕擷取工具要防「拍到別的視窗」 | `packaging/screenshots.py` 抓的是螢幕畫面：視窗被蓋住就會拍到其他內容（可能含隱私）。因此擷取前會設為最上層並確認為前景視窗，做不到就報錯、不寫檔 |

## 開發

```bash
uv sync                                  # 安裝相依（含 dev）
uv run pytest -q                         # 測試（含實際呼叫 tectonic，首次較慢）
uv run mathtran gui                      # 啟動桌面版
uv run python packaging/make_icon.py     # 重新產生圖示（svg / ico / icns / png）
uv run python packaging/screenshots.py   # 重新產生 README 截圖（需 Windows 桌面環境）
TECTONIC_BIN=<路徑> uv run python packaging/build_dist.py   # 在本機打包安裝包（Windows → ZIP、macOS → DMG）
```

測試分兩類：OCR 以 mock client 測試（不花 API 費用）；渲染與匯出使用真的 tectonic。

## 發布與打包

發布流程（打標籤 → 雲端測試、打包、發布到 GitHub Release 與 PyPI）見 [發布流程](https://github.com/codemee/mathtran/blob/main/docs/zh-TW/releasing.md)。

## 尚未完成

- macOS / Linux 的實機驗證（macOS 安裝包目前只由雲端打包並做自動檢查）
- 程式碼簽章與公證（Windows Authenticode、Apple Developer ID）：需要付費憑證，安裝包目前沒有簽章
