# Word 方程式轉換

🌐 繁體中文 ｜ [English](https://github.com/codemee/mathtran/blob/main/docs/en/word-equations.md) ｜ [回到 README](https://github.com/codemee/mathtran/blob/main/README.md) ｜ [架構與設計](https://github.com/codemee/mathtran/blob/main/docs/zh-TW/architecture.md)

把 Word（.docx）裡的**內建方程式**轉成 LaTeX。實作在 `src/mathtran/core/docx_math.py`。

## 流程

```mermaid
flowchart LR
    DOCX[".docx（zip）"] --> PARTS["讀 word/ 底下的 XML<br/>document、header*、footer*、<br/>footnotes、endnotes、comments"]
    PARTS --> WALK["走訪：找 m:oMath / m:oMathPara<br/>略過 mc:Fallback"]
    WALK --> CONV["_Converter：OMML → LaTeX"]
    CONV --> OUT["Equation(latex, display,<br/>context, part, warnings)"]
    WALK --> OLE["OLEObject ProgID=Equation / MathType<br/>只計數（ole_count）"]
```

## Word 裡的兩種方程式

| 類型 | 在 .docx 裡 | 處理 |
|---|---|---|
| 內建方程式（OMML，Word 2007 以後） | `word/document.xml` 裡的 `<m:oMath>`、`<m:oMathPara>` 純 XML | **轉換** |
| 舊版 Equation 3.0 / MathType | `word/embeddings/*.bin`（OLE 二進位）加一張 EMF / WMF 預覽圖 | **只計數、不轉換**，提示使用者 |

> 舊版物件預計的做法：取出預覽圖交給既有的 OCR 流程。PyMuPDF 不支援 EMF / WMF，需要另外轉檔（Pillow 只有 Windows 讀得了），所以暫不實作。

## OMML 元素對照

| OMML | LaTeX |
|---|---|
| `m:f`（`bar` / `noBar` / `lin` / `skw`） | `\frac{}{}` / `\binom{}{}` / `a/b` / `{}^{a}\!/_{b}` |
| `m:sSup`、`m:sSub`、`m:sSubSup`、`m:sPre` | `x^{}`、`x_{}`、`x_{}^{}`、`{}_{}^{} x` |
| `m:rad`（`degHide`） | `\sqrt{}` / `\sqrt[n]{}` |
| `m:nary` | `\sum` `\prod` `\int` `\iint` `\oint` `\bigcup`…，依 `limLoc` 加 `\limits` / `\nolimits` |
| `m:d` | `\left( … \right)`；分隔符預設為 `|`（OMML 規格的預設值，輸出 `\middle|`）；單一矩陣依括號換成 `pmatrix` / `bmatrix` / `Bmatrix` / `vmatrix` / `Vmatrix`；`{` 加空結尾的 `m:eqArr` → `cases` |
| `m:m` | `matrix` |
| `m:eqArr` | `aligned`（`&` 是對齊符號） |
| `m:func` | 已知函數名 → `\sin` 等；其他 → `\operatorname{}` |
| `m:limLow` | 函數名（`lim`、`max`…）→ `\lim_{}`；其他 → `\underset{}{}` |
| `m:limUpp` | `\overset{}{}` |
| `m:acc` | `\hat` `\tilde` `\bar` `\dot` `\ddot` `\vec`…；內容不只一個符號時用 `\widehat` / `\widetilde` / `\overrightarrow` |
| `m:bar` | `\overline` / `\underline`（`pos` 預設為下方） |
| `m:groupChr` | `\overbrace` / `\underbrace`，其他字元用 `\overset` / `\underset` |
| `m:borderBox`、`m:box`、`m:phant` | `\boxed{}`、內容、內容（`show=0` 時 `\phantom{}`） |
| `m:r` 與 `m:sty` / `m:scr` / `m:nor` | `\mathrm` `\mathbf` `\boldsymbol` `\mathbb` `\mathcal` `\mathfrak` `\mathsf` `\mathtt`；`nor` → `\text{}` |

字元也會對應：希臘字母（含 `\varepsilon` / `\varphi` 等變體）、常見運算符號與箭頭、上下標 Unicode 字元（`²` → `^{2}`）、Unicode 數學字母（`𝐱` → `\mathbf{x}`）、組合重音符號。

## 設計決策

| 主題 | 決定 / 原因 |
|---|---|
| 自己寫轉換器 | OMML 只有約 30 種元素。pandoc 要另外安裝、打包很大；Microsoft 的 `OMML2MML.XSL` 隨 Office 提供，不能附在安裝包裡 |
| 不新增相依套件 | 只用標準函式庫（`zipfile`、`xml.etree`） |
| 掃描 `mc:Fallback` 要略過 | 文字方塊等會同時有 `mc:Choice` 與 `mc:Fallback`，內容重複，不略過會算兩次 |
| 轉不了不能靜默丟 | 未知元素仍輸出其內容，並在 `warnings` 記 `unsupported:m:xxx`；對應不到的字元記 `unmapped:U+XXXX`。介面顯示紅色「請檢查」 |
| 指令後接字母要補空白 | `_join()` 在 `\alpha` 後面緊接字母時補空白，否則 `\alphax` 會變成未定義指令 |
| `&` 的意義看位置 | 在 `eqArr` / 矩陣內是對齊符號，其餘位置是文字、要跳脫成 `\&`（`_Converter._arr` 計數） |
| 上下標的底要加大括號 | 底不是單一符號時（`{x+1}^{2}`）才加；`m:d` 產生的 `\left…\right` 本身已是一組 |
| 中文要包 `\text{}` | 結果最後交給 `render.wrap_cjk_in_text`，與其他來源的 LaTeX 一致 |
| 上傳大小限制 | 單一 XML 檔 200 MB、上傳 200 MB 上限，防 zip 炸彈 |
| 內容不進快取 | 轉換是即時又免費的，也沒有圖片雜湊可當鍵 |

## 已知限制

- 舊版 Equation / MathType（OLE）不轉換，只提示個數
- Word 的方程式編號（eqArr 裡的 `#`）沒有特別處理
- 直接打在方程式裡、沒被 Word 轉成函數的 `sin x` 會變成斜體的 `sinx`（空白被忽略）
- 粗體的 script / fraktur 以 `\mathcal` / `\mathfrak` 近似
- 測試用的 `.docx` 是程式組出來的 OMML（`tests/test_docx_math.py`）；真實 Word 檔可能有更多結構

## 命令列

```bash
mathtran docx 報告.docx                    # 印出所有方程式的 LaTeX
mathtran docx 報告.docx --json             # JSON：latex / display / context / part / warnings
mathtran docx 報告.docx -o out/ -f svg     # 每條方程式一個檔案：報告-1.svg …
mathtran docx 報告.docx -o out/ -f png --png-dpi 600 --png-bg transparent
```
