# Word equation conversion

🌐 [繁體中文](https://github.com/codemee/mathtran/blob/main/docs/zh-TW/word-equations.md) ｜ English ｜ [Back to README](https://github.com/codemee/mathtran/blob/main/README.en.md) ｜ [Architecture and design](https://github.com/codemee/mathtran/blob/main/docs/en/architecture.md)

Converts the **built-in equations** in a Word (.docx) file to LaTeX. Implemented in `src/mathtran/core/docx_math.py`.

## Flow

```mermaid
flowchart LR
    DOCX[".docx (zip)"] --> PARTS["Read the XML under word/<br/>document, header*, footer*,<br/>footnotes, endnotes, comments"]
    PARTS --> WALK["Walk: find m:oMath / m:oMathPara<br/>skip mc:Fallback"]
    WALK --> CONV["_Converter: OMML → LaTeX"]
    CONV --> OUT["Equation(latex, display,<br/>context, part, warnings)"]
    WALK --> OLE["OLEObject ProgID=Equation / MathType<br/>counted only (ole_count)"]
```

## The two kinds of equation in Word

| Kind | In the .docx | Handling |
|---|---|---|
| Built-in equations (OMML, Word 2007 and later) | Plain XML: `<m:oMath>` / `<m:oMathPara>` in `word/document.xml` | **Converted** |
| Legacy Equation 3.0 / MathType | `word/embeddings/*.bin` (OLE binary) plus an EMF / WMF preview picture | **Counted, not converted**; the user is told |

> The intended approach for legacy objects: take the preview picture and feed it to the existing OCR pipeline. PyMuPDF cannot read EMF / WMF, so a separate conversion is needed (Pillow can only read them on Windows), hence not implemented yet.

## OMML element mapping

| OMML | LaTeX |
|---|---|
| `m:f` (`bar` / `noBar` / `lin` / `skw`) | `\frac{}{}` / `\binom{}{}` / `a/b` / `{}^{a}\!/_{b}` |
| `m:sSup`, `m:sSub`, `m:sSubSup`, `m:sPre` | `x^{}`, `x_{}`, `x_{}^{}`, `{}_{}^{} x` |
| `m:rad` (`degHide`) | `\sqrt{}` / `\sqrt[n]{}` |
| `m:nary` | `\sum` `\prod` `\int` `\iint` `\oint` `\bigcup`…, with `\limits` / `\nolimits` according to `limLoc` |
| `m:d` | `\left( … \right)`; the separator defaults to `|` (the OMML spec default, written as `\middle|`); a lone matrix becomes `pmatrix` / `bmatrix` / `Bmatrix` / `vmatrix` / `Vmatrix` by its brackets; `{` plus an `m:eqArr` with an empty closing bracket → `cases` |
| `m:m` | `matrix` |
| `m:eqArr` | `aligned` (`&` is the alignment mark) |
| `m:func` | Known function name → `\sin` etc.; otherwise `\operatorname{}` |
| `m:limLow` | Function name (`lim`, `max`…) → `\lim_{}`; otherwise `\underset{}{}` |
| `m:limUpp` | `\overset{}{}` |
| `m:acc` | `\hat` `\tilde` `\bar` `\dot` `\ddot` `\vec`…; `\widehat` / `\widetilde` / `\overrightarrow` when the content is more than one symbol |
| `m:bar` | `\overline` / `\underline` (`pos` defaults to below) |
| `m:groupChr` | `\overbrace` / `\underbrace`; other characters use `\overset` / `\underset` |
| `m:borderBox`, `m:box`, `m:phant` | `\boxed{}`, the content, the content (`\phantom{}` when `show=0`) |
| `m:r` with `m:sty` / `m:scr` / `m:nor` | `\mathrm` `\mathbf` `\boldsymbol` `\mathbb` `\mathcal` `\mathfrak` `\mathsf` `\mathtt`; `nor` → `\text{}` |

Characters are mapped too: Greek letters (including variants such as `\varepsilon` / `\varphi`), common operators and arrows, Unicode super / subscripts (`²` → `^{2}`), Unicode math alphanumerics (`𝐱` → `\mathbf{x}`) and combining accents.

## Design decisions

| Topic | Decision / reason |
|---|---|
| Write our own converter | OMML has only about 30 elements. pandoc must be installed separately and is large to bundle; Microsoft's `OMML2MML.XSL` ships with Office and cannot be included in our installer |
| No new dependency | Standard library only (`zipfile`, `xml.etree`) |
| `mc:Fallback` must be skipped | Text boxes and the like have both `mc:Choice` and `mc:Fallback` with the same content; without skipping, equations would be counted twice |
| Never drop silently | An unknown element still outputs its content and records `unsupported:m:xxx` in `warnings`; an unmappable character records `unmapped:U+XXXX`. The UI shows a red "Check it" badge |
| Space after a command before a letter | `_join()` inserts a space when a letter follows `\alpha`; otherwise `\alphax` is an undefined command |
| `&` depends on position | Inside `eqArr` / a matrix it is the alignment mark; elsewhere it is text and is escaped as `\&` (`_Converter._arr` counter) |
| Brace the base of a super / subscript | Only when the base is not a single symbol (`{x+1}^{2}`); the `\left…\right` produced by `m:d` is already one group |
| Chinese goes in `\text{}` | The result is passed through `render.wrap_cjk_in_text`, consistent with LaTeX from other sources |
| Size limits | 200 MB for one XML part and for an upload, against zip bombs |
| Not cached | Conversion is instant and free, and there is no image hash to use as a key |

## Known limitations

- Legacy Equation / MathType (OLE) objects are not converted; only their count is reported
- Word equation numbers (`#` inside an eqArr) get no special handling
- `sin x` typed inside an equation without Word turning it into a function becomes an italic `sinx` (spaces are ignored)
- Bold script / fraktur are approximated by `\mathcal` / `\mathfrak`
- The test `.docx` files are OMML built by code (`tests/test_docx_math.py`); real Word files may contain more structures

## Command line

```bash
mathtran docx report.docx                    # print the LaTeX of every equation
mathtran docx report.docx --json             # JSON: latex / display / context / part / warnings
mathtran docx report.docx -o out/ -f svg     # one file per equation: report-1.svg …
mathtran docx report.docx -o out/ -f png --png-dpi 600 --png-bg transparent
```
