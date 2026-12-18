"""Word 內建方程式（OMML）→ LaTeX。測試用的 .docx 都是現場組出來的小檔，不附二進位檔。"""

import json
import zipfile
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from mathtran.cli import app
from mathtran.core import docx_math

NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:o="urn:schemas-microsoft-com:office:office"'
)
runner = CliRunner()


def r(text, sty=None, scr=None, nor=False):
    pr = ""
    if sty:
        pr += f'<m:sty m:val="{sty}"/>'
    if scr:
        pr += f'<m:scr m:val="{scr}"/>'
    if nor:
        pr += '<m:nor m:val="1"/>'
    return f"<m:r>{'<m:rPr>' + pr + '</m:rPr>' if pr else ''}<m:t>{text}</m:t></m:r>"


def e(inner, tag="m:e"):
    return f"<{tag}>{inner}</{tag}>"


def conv(xml: str) -> str:
    el = ET.fromstring(f"<m:oMath {NS}>{xml}</m:oMath>")
    return docx_math.omml_to_latex(el)[0]


def make_docx(path, body: str, extra: dict[str, str] | None = None):
    parts = {"word/document.xml": f'<w:document {NS}><w:body>{body}</w:body></w:document>', **(extra or {})}
    with zipfile.ZipFile(path, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


@pytest.mark.parametrize("xml, expected", [
    (r("x"), "x"),
    (r("α+β"), r"\alpha+\beta"),
    (r("αx"), r"\alpha x"),                                                  # 指令後接字母要補空白
    ("<m:f>" + e(r("a"), "m:num") + e(r("b"), "m:den") + "</m:f>", r"\frac{a}{b}"),
    ('<m:f><m:fPr><m:type m:val="noBar"/></m:fPr>' + e(r("n"), "m:num") + e(r("k"), "m:den") + "</m:f>", r"\binom{n}{k}"),
    ("<m:sSup>" + e(r("x")) + e(r("2"), "m:sup") + "</m:sSup>", "x^{2}"),
    ("<m:sSub>" + e(r("a")) + e(r("n"), "m:sub") + "</m:sSub>", "a_{n}"),
    ("<m:sSubSup>" + e(r("x")) + e(r("i"), "m:sub") + e(r("2"), "m:sup") + "</m:sSubSup>", "x_{i}^{2}"),
    ("<m:rad><m:radPr><m:degHide m:val=\"1\"/></m:radPr>" + e("", "m:deg") + e(r("x")) + "</m:rad>", r"\sqrt{x}"),
    ("<m:rad>" + e(r("3"), "m:deg") + e(r("x")) + "</m:rad>", r"\sqrt[3]{x}"),
    (r("x", sty="p"), r"\mathrm{x}"),
    (r("R", scr="double-struck"), r"\mathbb{R}"),
    (r("v", sty="b"), r"\mathbf{v}"),
    (r("ℝ"), r"\mathbb{R}"),
    (r("𝐱"), r"\mathbf{x}"),                                                 # Unicode 數學粗體
    (r("a≤b"), r"a\leq b"),
    (r("a&amp;b"), r"a\&b"),                                                    # 一般位置的 & 要跳脫
    (r("中文", nor=True), r"\text{中文}"),
    (r("a_b", nor=True), r"\text{a\_b}"),
])
def test_basic(xml, expected):
    assert conv(xml) == expected


def test_nary_sum_and_integral():
    s = ('<m:nary><m:naryPr><m:chr m:val="∑"/></m:naryPr>' + e(r("i=1"), "m:sub") + e(r("n"), "m:sup") + e(r("i")) + "</m:nary>")
    assert conv(s) == r"\sum_{i=1}^{n} i"
    i = ("<m:nary>" + e(r("0"), "m:sub") + e(r("1"), "m:sup") + e(r("f")) + "</m:nary>")   # 預設是 ∫
    assert conv(i) == r"\int_{0}^{1} f"
    i2 = ('<m:nary><m:naryPr><m:supHide m:val="1"/></m:naryPr>' + e(r("S"), "m:sub") + e("", "m:sup") + e(r("f")) + "</m:nary>")
    assert conv(i2) == r"\int_{S} f"


def test_delimiters_and_matrix():
    d = "<m:d>" + e(r("x+1")) + "</m:d>"
    assert conv(d) == r"\left(x+1\right)"
    d2 = '<m:d><m:dPr><m:begChr m:val="["/><m:endChr m:val="]"/><m:sepChr m:val=","/></m:dPr>' + e(r("a")) + e(r("b")) + "</m:d>"
    assert conv(d2) == r"\left[a,b\right]"
    mat = "<m:m><m:mr>" + e(r("1")) + e(r("0")) + "</m:mr><m:mr>" + e(r("0")) + e(r("1")) + "</m:mr></m:m>"
    assert conv("<m:d>" + e(mat) + "</m:d>") == r"\begin{pmatrix} 1 & 0 \\ 0 & 1 \end{pmatrix}"
    assert conv(mat) == r"\begin{matrix} 1 & 0 \\ 0 & 1 \end{matrix}"


def test_cases_and_eqarr():
    arr = "<m:eqArr>" + e(r("x&gt;0")) + e(r("x&lt;0")) + "</m:eqArr>"
    cases = '<m:d><m:dPr><m:begChr m:val="{"/><m:endChr m:val=""/></m:dPr>' + e(arr) + "</m:d>"
    assert conv(cases) == r"\begin{cases} x>0 \\ x<0 \end{cases}"
    al = "<m:eqArr>" + e(r("a&amp;=b")) + e(r("c&amp;=d")) + "</m:eqArr>"
    assert conv(al) == r"\begin{aligned} a&=b \\ c&=d \end{aligned}"          # eqArr 裡的 & 是對齊符號


def test_func_limit_and_accent():
    f = "<m:func><m:fName>" + r("sin", sty="p") + "</m:fName>" + e(r("x")) + "</m:func>"
    assert conv(f) == r"\sin x"
    f2 = "<m:func><m:fName>" + r("foo", sty="p") + "</m:fName>" + e(r("x")) + "</m:func>"
    assert conv(f2) == r"\operatorname{foo} x"
    lim = ("<m:func><m:fName><m:limLow>" + e(r("lim", sty="p")) + e(r("x→0"), "m:lim") + "</m:limLow></m:fName>" + e(r("f")) + "</m:func>")
    assert conv(lim) == r"\lim_{x\to0} f"
    hat = "<m:acc>" + e(r("x")) + "</m:acc>"                                   # 預設重音是 ^
    assert conv(hat) == r"\hat{x}"
    vec = '<m:acc><m:accPr><m:chr m:val="⃗"/></m:accPr>' + e(r("AB")) + "</m:acc>"
    assert conv(vec) == r"\overrightarrow{AB}"
    assert conv('<m:bar><m:barPr><m:pos m:val="top"/></m:barPr>' + e(r("x")) + "</m:bar>") == r"\overline{x}"


def test_unsupported_keeps_content_and_warns():
    el = ET.fromstring(f"<m:oMath {NS}><m:weird>{r('x')}</m:weird></m:oMath>")
    latex, warns = docx_math.omml_to_latex(el)
    assert latex == "x"
    assert warns == ["unsupported:m:weird"]


def test_extract_from_docx(tmp_path):
    body = (
        "<w:p><w:r><w:t>質能公式：</w:t></w:r><m:oMath>" + r("E=m") + "<m:sSup>" + e(r("c")) + e(r("2"), "m:sup") + "</m:sSup></m:oMath></w:p>"
        "<w:p><m:oMathPara><m:oMath>" + r("a+b") + "</m:oMath></m:oMathPara></w:p>"
        # mc:Fallback 的內容與 Choice 重複，不能算兩次
        "<w:p><mc:AlternateContent><mc:Choice><m:oMath>" + r("z") + "</m:oMath></mc:Choice>"
        "<mc:Fallback><m:oMath>" + r("z") + "</m:oMath></mc:Fallback></mc:AlternateContent></w:p>"
    )
    footer = f'<w:ftr {NS}><w:p><m:oMath>' + r("f") + "</m:oMath></w:p></w:ftr>"
    path = make_docx(tmp_path / "a.docx", body, {"word/footer1.xml": footer})
    res = docx_math.extract_equations(path)
    assert [(q.latex, q.display) for q in res.equations] == [
        ("E=mc^{2}", False), ("a+b", True), ("z", False), ("f", False),
    ]
    assert res.equations[0].context == "質能公式："
    assert res.equations[3].part == "word/footer1.xml"
    assert res.ole_count == 0


def test_ole_equations_are_counted_not_converted(tmp_path):
    body = '<w:p><w:r><w:object><o:OLEObject ProgID="Equation.3"/></w:object></w:r></w:p><w:p><w:object><o:OLEObject ProgID="Excel.Sheet.12"/></w:object></w:p>'
    res = docx_math.extract_equations(make_docx(tmp_path / "o.docx", body))
    assert res.equations == [] and res.ole_count == 1


def test_bad_files(tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_text("not a zip")
    with pytest.raises(docx_math.DocxError):
        docx_math.extract_equations(bad)
    notdocx = tmp_path / "y.docx"
    with zipfile.ZipFile(notdocx, "w") as z:
        z.writestr("hello.txt", "x")
    with pytest.raises(docx_math.DocxError):
        docx_math.extract_equations(notdocx)
    with pytest.raises(FileNotFoundError):
        docx_math.extract_equations(tmp_path / "nope.docx")


def test_cli_docx_prints_and_json(tmp_path):
    path = make_docx(tmp_path / "a.docx", "<w:p><m:oMath>" + r("x") + "</m:oMath></w:p>")
    out = runner.invoke(app, ["docx", str(path)])
    assert out.exit_code == 0 and "x" in out.output
    js = runner.invoke(app, ["docx", str(path), "--json"])
    data = json.loads(js.stdout)
    assert data[0]["latex"] == "x" and data[0]["display"] is False


def test_cli_docx_to_folder_tex(tmp_path):
    path = make_docx(tmp_path / "doc.docx", "<w:p><m:oMath>" + r("x") + "</m:oMath><m:oMath>" + r("y") + "</m:oMath></w:p>")
    res = runner.invoke(app, ["docx", str(path), "-o", str(tmp_path / "out")])
    assert res.exit_code == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["doc-1.tex", "doc-2.tex"]


def test_cli_docx_bad_file(tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_text("nope")
    res = runner.invoke(app, ["docx", str(bad)])
    assert res.exit_code == 1


def test_api_docx(tmp_path):
    from fastapi.testclient import TestClient

    from mathtran.server import app

    c = TestClient(app)
    path = make_docx(tmp_path / "a.docx", "<w:p><w:r><w:t>前文</w:t></w:r><m:oMath>" + r("x") + "</m:oMath></w:p>")
    res = c.post("/api/docx", files={"file": ("a.docx", path.read_bytes())})
    assert res.status_code == 200
    j = res.json()
    assert j["ole_count"] == 0 and j["equations"][0]["latex"] == "x" and j["equations"][0]["context"] == "前文"
    bad = c.post("/api/docx", files={"file": ("a.docx", b"not a zip")})
    assert bad.status_code == 400 and "docx" in bad.json()["detail"]


def test_unicode_super_and_subscripts():
    assert conv(r("x²")) == "x^{2}"
    assert conv(r("a₁")) == "a_{1}"
