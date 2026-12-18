"""下載從網頁拖進來的圖片（有些瀏覽器只給圖片網址，不給檔案）。桌面版與網頁版共用。"""

from __future__ import annotations

import base64
from pathlib import Path

IMAGE_MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
MAX_FETCH_BYTES = 30 * 1024 * 1024    # 單張圖片上限
FETCH_TIMEOUT = 20


def _sniff_image(data: bytes) -> str | None:
    """從檔頭判斷圖片類型（有些網站的 Content-Type 不可靠）。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def fetch_image(url: str) -> dict:
    """下載圖片，回傳 {name, type, b64}；不是支援的圖片就丟出 ValueError。"""
    from urllib.parse import unquote, urlparse
    from urllib.request import Request, urlopen

    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL: {url[:80]}")
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 MathTran", "Accept": "image/*"})
    with urlopen(req, timeout=FETCH_TIMEOUT) as r:   # noqa: S310 - 已限定 http/https
        data = r.read(MAX_FETCH_BYTES + 1)
    if len(data) > MAX_FETCH_BYTES:
        raise ValueError("image too large")
    mime = _sniff_image(data)
    if not mime:
        raise ValueError("not a PNG / JPEG / WebP / GIF image")
    stem = Path(unquote(u.path)).stem or "image"
    return {"name": stem + IMAGE_MIME[mime], "type": mime, "b64": base64.b64encode(data).decode("ascii")}
