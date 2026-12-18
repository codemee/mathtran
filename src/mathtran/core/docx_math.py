"""Word（.docx）內建方程式（OMML）→ LaTeX。

.docx 是 zip；方程式在 `word/document.xml`（以及頁首、頁尾、註腳…）裡是 `<m:oMath>` /
`<m:oMathPara>` 純 XML，所以不需要 OCR、也不花 API 費用。

舊版 Equation 3.0 / MathType 是 OLE 二進位物件，這裡不轉換，只計數（`DocxMath.ole_count`）。

轉不了的結構不會被靜默丟掉：內容盡量保留，並把原因記在 `Equation.warnings`。
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO
from xml.etree import ElementTree as ET

from .i18n import tr
from .render import wrap_cjk_in_text

M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"

MAX_PART_BYTES = 200 * 1024 * 1024   # 單一 XML 檔的大小上限（防 zip 炸彈）
_PART_RE = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml$")
_OLE_PROGID_RE = re.compile(r"^(Equation|MathType)", re.I)


class DocxError(RuntimeError):
    pass


@dataclass
class Equation:
    latex: str
    display: bool                 # True = 獨立一行（oMathPara），False = 行內
    context: str = ""             # 所在段落的文字（不含方程式），方便辨認是哪一條
    part: str = "word/document.xml"
    warnings: list[str] = field(default_factory=list)


@dataclass
class DocxMath:
    equations: list[Equation]
    ole_count: int = 0            # 舊版 Equation / MathType（OLE 物件）的數量，這裡不轉換


def _q(ns: str, name: str) -> str:
    return f"{{{ns}}}{name}"


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


# ───────────────────────── 字元對應 ─────────────────────────

_GREEK_LOWER = dict(zip(
    "αβγδζηθικλμνξπρστυχψω",
    "alpha beta gamma delta zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon chi psi omega".split(),
))
_GREEK_LOWER.update({"ε": "varepsilon", "ϵ": "epsilon", "φ": "varphi", "ϕ": "phi", "ϑ": "vartheta",
                     "ϖ": "varpi", "ϱ": "varrho", "ς": "varsigma", "ϰ": "varkappa", "ο": "o"})
_GREEK_UPPER = dict(zip(
    "ΓΔΘΛΞΠΣΥΦΨΩ",
    "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega".split(),
))
# 與拉丁字母長得一樣的大寫希臘字母
_GREEK_LOOKALIKE = dict(zip("ΑΒΕΖΗΙΚΜΝΟΡΤΧ", "ABEZHIKMNOPTX"))

_SYMBOLS = {
    "±": r"\pm", "∓": r"\mp", "×": r"\times", "÷": r"\div", "·": r"\cdot", "⋅": r"\cdot", "∙": r"\cdot",
    "∗": r"\ast", "∘": r"\circ", "∞": r"\infty", "≤": r"\leq", "≥": r"\geq", "⩽": r"\leqslant", "⩾": r"\geqslant",
    "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv", "∼": r"\sim", "≃": r"\simeq", "≅": r"\cong", "∝": r"\propto",
    "≪": r"\ll", "≫": r"\gg", "≺": r"\prec", "≻": r"\succ", "⊂": r"\subset", "⊃": r"\supset",
    "⊆": r"\subseteq", "⊇": r"\supseteq", "⊄": r"\not\subset", "⊊": r"\subsetneq", "∈": r"\in", "∉": r"\notin",
    "∋": r"\ni", "∪": r"\cup", "∩": r"\cap", "∅": r"\emptyset", "∀": r"\forall", "∃": r"\exists",
    "∄": r"\nexists", "¬": r"\neg", "∧": r"\wedge", "∨": r"\vee", "⊕": r"\oplus", "⊗": r"\otimes",
    "⊙": r"\odot", "⊖": r"\ominus", "→": r"\to", "←": r"\leftarrow", "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow", "⇐": r"\Leftarrow", "⇔": r"\Leftrightarrow", "↦": r"\mapsto", "↑": r"\uparrow",
    "↓": r"\downarrow", "⟶": r"\longrightarrow", "⟵": r"\longleftarrow", "⟹": r"\Longrightarrow",
    "⟸": r"\Longleftarrow", "⟺": r"\Longleftrightarrow", "↗": r"\nearrow", "↘": r"\searrow",
    "∂": r"\partial", "∇": r"\nabla", "′": "'", "″": "''", "‴": "'''", "°": r"^{\circ}",
    "…": r"\ldots", "⋯": r"\cdots", "⋮": r"\vdots", "⋱": r"\ddots", "∠": r"\angle", "⊥": r"\perp",
    "∥": r"\parallel", "∴": r"\therefore", "∵": r"\because", "ℏ": r"\hbar", "ℓ": r"\ell", "ℵ": r"\aleph",
    "ℜ": r"\Re", "ℑ": r"\Im", "℘": r"\wp", "−": "-", "–": "-", "—": "-", "∑": r"\sum", "∏": r"\prod",
    "∐": r"\coprod", "∫": r"\int", "∬": r"\iint", "∭": r"\iiint", "∮": r"\oint", "⌈": r"\lceil",
    "⌉": r"\rceil", "⌊": r"\lfloor", "⌋": r"\rfloor", "⟨": r"\langle", "⟩": r"\rangle", "〈": r"\langle",
    "〉": r"\rangle", "‖": r"\|", "∣": r"\mid", "{": r"\{", "}": r"\}", "#": r"\#", "$": r"\$", "%": r"\%",
    "_": r"\_", "~": r"\sim", "\\": r"\backslash", "^": r"\^{}", "△": r"\triangle", "□": r"\square",
    "∎": r"\blacksquare", "⊢": r"\vdash", "⊨": r"\models", "∖": r"\setminus", "†": r"\dagger",
    "‡": r"\ddagger", "§": r"\S", "¶": r"\P", "⋂": r"\bigcap", "⋃": r"\bigcup", "⋀": r"\bigwedge",
    "⋁": r"\bigvee", "⨁": r"\bigoplus", "⨂": r"\bigotimes", "∆": r"\Delta", "√": r"\surd",
    "★": r"\star", "⋆": r"\star", "⊤": r"\top", "∁": r"\complement", "⊎": r"\uplus", "⊓": r"\sqcap",
    "⊔": r"\sqcup", "≜": r"\triangleq", "≔": r":=", "⇌": r"\rightleftharpoons", "↪": r"\hookrightarrow",
    "↠": r"\twoheadrightarrow", "ℶ": r"\beth",
}
_SUPERSCRIPT = dict(zip("⁰¹²³⁴⁵⁶⁷⁸⁹ⁿⁱ⁺⁻", "0123456789ni+-"))
_SUBSCRIPT = dict(zip("₀₁₂₃₄₅₆₇₈₉₊₋", "0123456789+-"))
_BLACKBOARD = {"ℝ": "R", "ℂ": "C", "ℕ": "N", "ℤ": "Z", "ℚ": "Q", "ℍ": "H", "ℙ": "P"}
_INVISIBLE = {"\u2061", "\u2062", "\u2063", "\u2064", "\u200b", "\u200c", "\u200d", "\ufeff", "\u00a0",
              "\u2009", "\u200a", "\u2002", "\u2003", "\u2004", "\u2005", "\u2006", " ", "\t", "\n", "\r"}
_COMBINING = {
    "\u0300": r"\grave", "\u0301": r"\acute", "\u0302": r"\hat", "\u0303": r"\tilde", "\u0304": r"\bar",
    "\u0306": r"\breve", "\u0307": r"\dot", "\u0308": r"\ddot", "\u030c": r"\check", "\u20d7": r"\vec",
    "\u20db": r"\dddot",
}
_ACCENTS = {**_COMBINING, "^": r"\hat", "~": r"\tilde", "¯": r"\bar", "˙": r"\dot", "¨": r"\ddot",
            "→": r"\vec", "ˇ": r"\check", "´": r"\acute", "`": r"\grave", "˘": r"\breve", "‾": r"\bar",
            "ˆ": r"\hat", "˜": r"\tilde"}
_WIDE_ACCENT = {r"\hat": r"\widehat", r"\tilde": r"\widetilde", r"\vec": r"\overrightarrow", r"\bar": r"\overline"}

# 樣式 → LaTeX 指令（以 m:sty / m:scr 與 Unicode 數學字母決定）
_STYLE_CMD = {"p": "mathrm", "b": "mathbf", "bi": "boldsymbol", "script": "mathcal", "bscript": "mathcal",
              "fraktur": "mathfrak", "bfraktur": "mathfrak", "double": "mathbb", "sans": "mathsf",
              "bsans": "mathsf", "isans": "mathsf", "bisans": "mathsf", "mono": "mathtt"}

_FUNCS = {
    "arccos", "arcsin", "arctan", "arg", "cos", "cosh", "cot", "coth", "csc", "deg", "det", "dim", "exp",
    "gcd", "hom", "inf", "ker", "lg", "lim", "liminf", "limsup", "ln", "log", "max", "min", "Pr", "sec",
    "sin", "sinh", "sup", "tan", "tanh",
}
_NARY_DEFAULT = "∫"
_NARY_CMD = {"∑": r"\sum", "∏": r"\prod", "∐": r"\coprod", "∫": r"\int", "∬": r"\iint", "∭": r"\iiint",
             "∮": r"\oint", "∯": r"\oint", "∰": r"\oint", "⋃": r"\bigcup", "⋂": r"\bigcap", "⋁": r"\bigvee",
             "⋀": r"\bigwedge", "⨁": r"\bigoplus", "⨂": r"\bigotimes", "⨀": r"\bigodot", "⨆": r"\bigsqcup"}
_NARY_LIMITS = {"∑", "∏", "∐", "⋃", "⋂", "⋁", "⋀", "⨁", "⨂", "⨀", "⨆"}   # 預設上下標在正上 / 正下方

_DELIM = {"(": "(", ")": ")", "[": "[", "]": "]", "{": r"\{", "}": r"\}", "|": "|", "‖": r"\|",
          "⟨": r"\langle", "⟩": r"\rangle", "〈": r"\langle", "〉": r"\rangle", "⌈": r"\lceil", "⌉": r"\rceil",
          "⌊": r"\lfloor", "⌋": r"\rfloor", "/": "/", "\\": r"\backslash", "": "."}
_MATRIX_ENV = {("(", ")"): "pmatrix", ("[", "]"): "bmatrix", ("{", "}"): "Bmatrix",
               ("|", "|"): "vmatrix", ("‖", "‖"): "Vmatrix"}

_MATH_ALNUM = re.compile(
    r"^MATHEMATICAL (BOLD ITALIC|BOLD SCRIPT|BOLD FRAKTUR|BOLD|ITALIC|SCRIPT|FRAKTUR|DOUBLE-STRUCK|"
    r"SANS-SERIF BOLD ITALIC|SANS-SERIF ITALIC|SANS-SERIF BOLD|SANS-SERIF|MONOSPACE) (.+)$"
)
_MATH_ALNUM_STYLE = {
    "BOLD ITALIC": "bi", "BOLD SCRIPT": "script", "BOLD FRAKTUR": "fraktur", "BOLD": "b", "ITALIC": "i",
    "SCRIPT": "script", "FRAKTUR": "fraktur", "DOUBLE-STRUCK": "double", "SANS-SERIF BOLD ITALIC": "sans",
    "SANS-SERIF ITALIC": "sans", "SANS-SERIF BOLD": "sans", "SANS-SERIF": "sans", "MONOSPACE": "mono",
}

_ATOM_TOKEN = re.compile(r"^(?:.|\\[A-Za-z]+|\\.)$")
_ENDS_CMD = re.compile(r"\\[A-Za-z]+$")


def _normalize_char(ch: str) -> tuple[str, str | None]:
    """Unicode 數學字母（𝐱、𝔸、𝒜…）→ (一般字元, 樣式)；不是的話原樣回傳。"""
    if ord(ch) < 0x1D400 or ord(ch) > 0x1D7FF:
        return ch, None
    m = _MATH_ALNUM.match(unicodedata.name(ch, ""))
    if not m:
        return ch, None
    style, rest = _MATH_ALNUM_STYLE[m.group(1)], m.group(2)
    if rest.startswith(("CAPITAL ", "SMALL ")) and len(rest.split()[-1]) == 1:
        letter = rest.split()[-1]
        return (letter.lower() if rest.startswith("SMALL") else letter), style
    if rest.startswith("DIGIT "):
        try:
            return str(unicodedata.lookup("DIGIT " + rest[6:])), style
        except KeyError:
            return ch, None
    try:   # 希臘字母：MATHEMATICAL BOLD SMALL ALPHA → GREEK SMALL LETTER ALPHA
        kind, name = rest.split(" ", 1)
        if name.endswith(" SYMBOL"):
            name = name[:-7]
        return unicodedata.lookup(f"GREEK {kind} LETTER {name}"), style
    except (KeyError, ValueError):
        return ch, None


def _join(parts: list[str]) -> str:
    """串接 LaTeX 片段；指令（\\alpha）後面緊接字母時補一個空白，避免變成 \\alphax。"""
    out = ""
    for p in parts:
        if not p:
            continue
        if out and _ENDS_CMD.search(out) and (p[0].isalpha()):
            out += " "
        out += p
    return out


def _is_atom(s: str) -> bool:
    return bool(_ATOM_TOKEN.match(s))


def _brace(s: str) -> str:
    return "{" + s + "}"


_TEXT_ESC = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "%": r"\%", "&": r"\&",
             "#": r"\#", "_": r"\_", "^": r"\^{}", "~": r"\~{}"}


def _text_cmd(s: str) -> str:
    return r"\text{" + "".join(_TEXT_ESC.get(c, c) for c in s) + "}"


# ───────────────────────── OMML 轉換 ─────────────────────────

class _Converter:
    def __init__(self):
        self.warnings: list[str] = []
        self._arr = 0   # 目前是否在 eqArr / 矩陣內（& 是對齊符號，不是文字）

    def warn(self, msg: str):
        if msg not in self.warnings:
            self.warnings.append(msg)

    # ── 通用 ──
    def children(self, el, skip: tuple[str, ...] = ()) -> str:
        """依序轉換 el 的子元素（略過 *Pr 與指定名稱）。"""
        parts = []
        for c in el:
            name = _local(c.tag)
            if name.endswith("Pr") or name in skip:
                continue
            parts.append(self.node(c))
        return _join(parts)

    def sub(self, el, name: str) -> str:
        """el 底下名為 m:name 的子元素內容；不存在則為空字串。"""
        c = el.find(_q(M, name))
        return self.children(c) if c is not None else ""

    def prop(self, el, pr: str, name: str, default: str | None = None) -> str | None:
        p = el.find(_q(M, pr))
        if p is None:
            return default
        c = p.find(_q(M, name))
        if c is None:
            return default
        val = c.get(_q(M, "val"))
        return default if val is None else val

    def flag(self, el, pr: str, name: str) -> bool:
        v = self.prop(el, pr, name, None)
        return v is not None and v.lower() in ("1", "true", "on")

    def base(self, e_el) -> str:
        """上下標的底：不是單一符號就加大括號。"""
        s = self.children(e_el) if e_el is not None else ""
        if not s:
            return "{}"
        kids = [c for c in e_el if not _local(c.tag).endswith("Pr")]
        if _is_atom(s) or (len(kids) == 1 and _local(kids[0].tag) == "d"):
            return s
        return _brace(s)

    def node(self, el) -> str:
        name = _local(el.tag)
        fn = getattr(self, "n_" + name, None)
        if fn is not None:
            return fn(el)
        if name in ("e", "num", "den", "sub", "sup", "deg", "lim", "fName", "oMath", "oMathPara"):
            return self.children(el)
        if el.tag.startswith("{" + M + "}"):
            self.warn(f"unsupported:m:{name}")
        return self.children(el)

    # ── 文字 ──
    def n_r(self, el) -> str:
        texts = "".join(t.text or "" for t in el.findall(_q(M, "t")))
        if not texts:   # 夾在方程式裡的 Word 一般文字（w:r / w:t）
            plain = "".join(t.text or "" for t in el.findall(_q(W, "t")))
            return _text_cmd(plain) if plain.strip() else ""
        rpr = el.find(_q(M, "rPr"))

        def rp(n):
            if rpr is None:
                return None
            c = rpr.find(_q(M, n))
            return None if c is None else c.get(_q(M, "val"))

        if rp("nor") in ("1", "true", "on"):   # 一般文字（\text）
            return _text_cmd(texts)
        sty, scr = rp("sty"), rp("scr")
        # 粗體 script / fraktur 以 \mathcal / \mathfrak 近似
        run_style = {"double-struck": "double", "script": "script", "fraktur": "fraktur",
                     "sans-serif": "sans", "monospace": "mono"}.get(scr or "")
        if run_style is None and sty in ("p", "b", "bi"):
            run_style = sty
        return self.text(texts, run_style)

    def text(self, s: str, run_style: str | None) -> str:
        """一段數學文字 → LaTeX：逐字對應，連續同樣式的字母 / 數字合併成一個 \\mathXX{}。"""
        atoms: list[list] = []   # [種類, 內容, 樣式]；種類：letter / digit / sym / raw
        for ch in s:
            ch, uni_style = _normalize_char(ch)
            style = uni_style or run_style
            if ch in _INVISIBLE:
                continue
            if ch in _COMBINING and atoms:
                last = atoms[-1]
                if last[0] in ("letter", "digit") or last[0] == "sym":
                    last[1] = f"{_COMBINING[ch]}{{{last[1]}}}"
                    last[0] = "sym"
                    continue
            if ch.isascii() and ch.isalpha():
                atoms.append(["letter", ch, style])
            elif ch.isascii() and ch.isdigit():
                atoms.append(["digit", ch, style])
            elif ch in _BLACKBOARD:
                atoms.append(["letter", _BLACKBOARD[ch], "double"])
            elif ch in _GREEK_LOWER and _GREEK_LOWER[ch] == "o":
                atoms.append(["letter", "o", style])
            elif ch in _GREEK_LOWER:
                atoms.append(["greek", "\\" + _GREEK_LOWER[ch], style])
            elif ch in _GREEK_UPPER:
                atoms.append(["greek", "\\" + _GREEK_UPPER[ch], style])
            elif ch in _GREEK_LOOKALIKE:
                atoms.append(["letter", _GREEK_LOOKALIKE[ch], style or "p"])
            elif ch in _SUPERSCRIPT:
                atoms.append(["sym", "^{" + _SUPERSCRIPT[ch] + "}", None])
            elif ch in _SUBSCRIPT:
                atoms.append(["sym", "_{" + _SUBSCRIPT[ch] + "}", None])
            elif ch == "&":
                atoms.append(["sym", "&" if self._arr else r"\&", None])
            elif ch in _SYMBOLS:
                atoms.append(["sym", _SYMBOLS[ch], None])
            elif ch.isascii():
                atoms.append(["sym", ch, None])
            else:
                if not re.match(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]", ch):
                    self.warn(f"unmapped:U+{ord(ch):04X}")
                atoms.append(["raw", ch, None])

        parts: list[str] = []
        i = 0
        while i < len(atoms):
            kind, txt, style = atoms[i]
            if kind in ("letter", "digit", "greek") and style in _STYLE_CMD:
                cmd = _STYLE_CMD[style]
                if kind == "greek":
                    cmd = "boldsymbol" if style in ("b", "bi") else None
                elif kind == "digit" and style not in ("b", "bi", "double", "sans", "mono"):
                    cmd = None
                if cmd is None:
                    parts.append(txt)
                    i += 1
                    continue
                j, group = i, ""
                while j < len(atoms) and atoms[j][2] == style and (
                    atoms[j][0] in ("letter", "digit") if kind != "greek" else atoms[j][0] == "greek"
                ):
                    group += atoms[j][1] if kind != "greek" else atoms[j][1] + " "
                    j += 1
                parts.append(f"\\{cmd}{{{group.strip()}}}")
                i = j
            else:
                parts.append(txt)
                i += 1
        return _join(parts)

    # ── 結構 ──
    def n_f(self, el) -> str:
        num, den = self.sub(el, "num"), self.sub(el, "den")
        ftype = self.prop(el, "fPr", "type", "bar")
        if ftype == "noBar":
            return rf"\binom{{{num}}}{{{den}}}"
        if ftype == "lin":
            return _join([self.base(el.find(_q(M, "num"))), "/", self.base(el.find(_q(M, "den")))])
        if ftype == "skw":
            return rf"{{}}^{{{num}}}\!/_{{{den}}}"
        return rf"\frac{{{num}}}{{{den}}}"

    def n_sSup(self, el) -> str:
        return f"{self.base(el.find(_q(M, 'e')))}^{{{self.sub(el, 'sup')}}}"

    def n_sSub(self, el) -> str:
        return f"{self.base(el.find(_q(M, 'e')))}_{{{self.sub(el, 'sub')}}}"

    def n_sSubSup(self, el) -> str:
        return f"{self.base(el.find(_q(M, 'e')))}_{{{self.sub(el, 'sub')}}}^{{{self.sub(el, 'sup')}}}"

    def n_sPre(self, el) -> str:
        return _join([f"{{}}_{{{self.sub(el, 'sub')}}}^{{{self.sub(el, 'sup')}}}", self.base(el.find(_q(M, "e")))])

    def n_rad(self, el) -> str:
        e = self.sub(el, "e")
        if self.flag(el, "radPr", "degHide") or not self.sub(el, "deg"):
            return rf"\sqrt{{{e}}}"
        return rf"\sqrt[{self.sub(el, 'deg')}]{{{e}}}"

    def n_nary(self, el) -> str:
        chr_ = self.prop(el, "naryPr", "chr", _NARY_DEFAULT)
        if chr_ == "":
            cmd = ""
        else:
            cmd = _NARY_CMD.get(chr_)
            if cmd is None:
                cmd = _SYMBOLS.get(chr_) or chr_
                self.warn(f"unmapped-nary:{chr_}")
        loc = self.prop(el, "naryPr", "limLoc", "undOvr" if chr_ in _NARY_LIMITS else "subSup")
        out = cmd
        if chr_ in _NARY_LIMITS and loc == "subSup":
            out += r"\nolimits"
        elif chr_ not in _NARY_LIMITS and loc == "undOvr":
            out += r"\limits"
        sub = "" if self.flag(el, "naryPr", "subHide") else self.sub(el, "sub")
        sup = "" if self.flag(el, "naryPr", "supHide") else self.sub(el, "sup")
        if sub:
            out += f"_{{{sub}}}"
        if sup:
            out += f"^{{{sup}}}"
        return _join([out, " " if self.sub(el, "e") else "", self.sub(el, "e")])

    def n_d(self, el) -> str:
        beg = self.prop(el, "dPr", "begChr", "(")
        end = self.prop(el, "dPr", "endChr", ")")
        sep = self.prop(el, "dPr", "sepChr", "|")
        es = [c for c in el if _local(c.tag) == "e"]
        if len(es) == 1:   # 單一內容是矩陣 / 方程式陣列時，用對應的環境
            inner = [c for c in es[0] if not _local(c.tag).endswith("Pr")]
            if len(inner) == 1 and _local(inner[0].tag) == "m" and (beg, end) in _MATRIX_ENV:
                return self.matrix(inner[0], _MATRIX_ENV[(beg, end)])
            if len(inner) == 1 and _local(inner[0].tag) == "eqArr" and beg == "{" and end == "":
                return self.eqarr(inner[0], "cases")
        sep_tex = r"\middle|" if sep == "|" else _DELIM.get(sep, sep)
        body = _join([self.children(e) if i == 0 else _join([sep_tex, self.children(e)]) for i, e in enumerate(es)])
        return rf"\left{_DELIM.get(beg, beg)}{body}\right{_DELIM.get(end, end)}"

    def n_func(self, el) -> str:
        fname_el = el.find(_q(M, "fName"))
        e = self.sub(el, "e")
        name_txt = "".join(t.text or "" for t in fname_el.iter(_q(M, "t"))).strip() if fname_el is not None else ""
        if fname_el is not None and all(_local(c.tag) in ("r", "fNamePr") for c in fname_el):
            if name_txt in _FUNCS:
                head = "\\" + name_txt
            elif name_txt:
                head = r"\operatorname{" + name_txt + "}"
            else:
                head = ""
        else:
            head = self.children(fname_el) if fname_el is not None else ""
        return _join([head, " " if head and e else "", e])

    def n_limLow(self, el) -> str:
        e_el = el.find(_q(M, "e"))
        e, lim = self.children(e_el) if e_el is not None else "", self.sub(el, "lim")
        txt = "".join(t.text or "" for t in e_el.iter(_q(M, "t"))).strip() if e_el is not None else ""
        if txt in _FUNCS and all(_local(c.tag) == "r" for c in e_el):
            return f"\\{txt}_{{{lim}}}"
        return rf"\underset{{{lim}}}{{{e}}}"

    def n_limUpp(self, el) -> str:
        return rf"\overset{{{self.sub(el, 'lim')}}}{{{self.sub(el, 'e')}}}"

    def n_acc(self, el) -> str:
        chr_ = self.prop(el, "accPr", "chr", "\u0302")
        cmd = _ACCENTS.get(chr_)
        e_el = el.find(_q(M, "e"))
        e = self.children(e_el) if e_el is not None else ""
        if cmd is None:
            self.warn(f"unmapped-accent:{chr_}")
            return rf"\overset{{{_SYMBOLS.get(chr_, chr_)}}}{{{e}}}"
        if not _is_atom(e) and cmd in _WIDE_ACCENT:
            cmd = _WIDE_ACCENT[cmd]
        return f"{cmd}{{{e}}}"

    def n_bar(self, el) -> str:
        pos = self.prop(el, "barPr", "pos", "bot")
        return rf"\{'overline' if pos == 'top' else 'underline'}{{{self.sub(el, 'e')}}}"

    def n_groupChr(self, el) -> str:
        chr_ = self.prop(el, "groupChrPr", "chr", "\u23df")
        pos = self.prop(el, "groupChrPr", "pos", "bot")
        e = self.sub(el, "e")
        if chr_ == "\u23de":
            return rf"\overbrace{{{e}}}"
        if chr_ == "\u23df":
            return rf"\underbrace{{{e}}}"
        sym = _SYMBOLS.get(chr_, chr_)
        return rf"\{'overset' if pos == 'top' else 'underset'}{{{sym}}}{{{e}}}"

    def n_box(self, el) -> str:
        return self.sub(el, "e")

    def n_borderBox(self, el) -> str:
        return rf"\boxed{{{self.sub(el, 'e')}}}"

    def n_phant(self, el) -> str:
        e = self.sub(el, "e")
        if self.prop(el, "phantPr", "show", "1") in ("0", "false", "off"):
            return rf"\phantom{{{e}}}"
        return e

    def matrix(self, el, env: str = "matrix") -> str:
        self._arr += 1
        try:
            rows = [" & ".join(self.children(e) for e in mr if _local(e.tag) == "e") for mr in el if _local(mr.tag) == "mr"]
        finally:
            self._arr -= 1
        return rf"\begin{{{env}}} " + r" \\ ".join(rows) + rf" \end{{{env}}}"

    def n_m(self, el) -> str:
        return self.matrix(el)

    def eqarr(self, el, env: str) -> str:
        self._arr += 1
        try:
            rows = [self.children(e) for e in el if _local(e.tag) == "e"]
        finally:
            self._arr -= 1
        return rf"\begin{{{env}}} " + r" \\ ".join(rows) + rf" \end{{{env}}}"

    def n_eqArr(self, el) -> str:
        return self.eqarr(el, "aligned")

    def n_ctrlPr(self, el) -> str:
        return ""

    # Word 把方程式裡的一般 Word 文字（w:r）也可能放在 m:oMath 內
    def n_oMathParaPr(self, el) -> str:
        return ""


def omml_to_latex(el: ET.Element) -> tuple[str, list[str]]:
    """把一個 `m:oMath`（或任何 OMML 元素）轉成 LaTeX，回傳 (latex, 警告清單)。"""
    conv = _Converter()
    latex = conv.node(el)
    latex = re.sub(r"[ \t]{2,}", " ", latex).strip()
    return wrap_cjk_in_text(latex), conv.warnings


# ───────────────────────── 讀取 .docx ─────────────────────────

def _para_text(p: ET.Element) -> str:
    """段落的文字（只取 Word 一般文字，不含方程式；略過 mc:Fallback 避免重複）。"""
    out: list[str] = []

    def walk(el):
        for c in el:
            name = _local(c.tag)
            if name in ("Fallback", "oMath", "oMathPara"):
                continue
            if name == "t" and c.tag == _q(W, "t"):
                out.append(c.text or "")
            else:
                walk(c)

    walk(p)
    s = re.sub(r"\s+", " ", "".join(out)).strip()
    return s if len(s) <= 80 else s[:79] + "…"


def _scan_part(root: ET.Element, part: str, eqs: list[Equation]) -> int:
    """掃描一個 XML 部分；回傳舊版 OLE 公式的數量。"""
    ole = 0

    def emit(om: ET.Element, display: bool, para: ET.Element | None):
        latex, warns = omml_to_latex(om)
        eqs.append(Equation(latex, display, _para_text(para) if para is not None else "", part, warns))

    def walk(el: ET.Element, para: ET.Element | None):
        nonlocal ole
        for c in el:
            name = _local(c.tag)
            if c.tag == _q(MC, "Fallback"):
                continue   # 與 mc:Choice 內容重複
            if c.tag == _q(M, "oMathPara"):
                for om in c.findall(_q(M, "oMath")):
                    emit(om, True, para)
            elif c.tag == _q(M, "oMath"):
                emit(c, False, para)
            else:
                if name == "OLEObject" and _OLE_PROGID_RE.match(c.get("ProgID", "")):
                    ole += 1
                walk(c, c if c.tag == _q(W, "p") else para)

    walk(root, None)
    return ole


def extract_equations(path: str | Path | BinaryIO) -> DocxMath:
    """讀取 .docx（路徑或檔案物件），依文件順序取出所有 Word 內建方程式並轉成 LaTeX。"""
    eqs: list[Equation] = []
    ole = 0
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "word/document.xml" not in names:
                raise DocxError(tr("bad_docx"))
            # document 先，其餘（頁首 / 頁尾 / 註腳…）依名稱排序，結果才穩定
            parts = sorted((n for n in names if _PART_RE.match(n)), key=lambda n: (n != "word/document.xml", n))
            for n in parts:
                if z.getinfo(n).file_size > MAX_PART_BYTES:
                    raise DocxError(tr("docx_too_big", part=n))
                try:
                    root = ET.fromstring(z.read(n))
                except ET.ParseError:
                    raise DocxError(tr("bad_docx"))
                ole += _scan_part(root, n, eqs)
    except (zipfile.BadZipFile, OSError) as e:
        if isinstance(e, FileNotFoundError):
            raise
        raise DocxError(tr("bad_docx"))
    return DocxMath(eqs, ole)
