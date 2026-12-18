from fastapi.testclient import TestClient
from mathtran.server import app

c = TestClient(app)

def test_index_and_health():
    assert c.get("/").status_code == 200
    h = c.get("/api/health").json()
    assert "tectonic" in h and h["model"]
    assert h["platform"] in ("win32", "darwin", "linux")   # 頁面依此顯示對應系統的安裝指令

def test_export_svg():
    r = c.post("/api/export/svg", json={"latex": "x^2+y^2=z^2"})
    assert r.status_code == 200 and b"<svg" in r.content

def test_export_bad_latex():
    assert c.post("/api/export/pdf", json={"latex": "\\bad{"}).status_code == 400


def test_icon():
    r = c.get('/icon.svg')
    assert r.status_code == 200 and b'<svg' in r.content


def test_fetch_image_endpoint(monkeypatch):
    """網頁版：有些瀏覽器（Dia）拖曳網頁圖片時只給網址，由伺服器下載。"""
    from mathtran.core import webimage

    def fake(url):
        if url.endswith("bad"):
            raise ValueError("not a PNG / JPEG / WebP / GIF image")
        return {"name": "a.png", "type": "image/png", "b64": "AA=="}

    monkeypatch.setattr(webimage, "fetch_image", fake)
    r = c.post("/api/fetch-image", json={"url": "https://example.com/a.png"})
    assert r.status_code == 200 and r.json()["name"] == "a.png"
    r = c.post("/api/fetch-image", json={"url": "https://example.com/bad"})
    assert r.status_code == 400 and "not a PNG" in r.json()["detail"]
