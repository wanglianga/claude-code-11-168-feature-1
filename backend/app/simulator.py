"""Synthetic conference material used by the built-in transport simulation.

40 pages x 10 KB each. Every page is a valid 1200x675 SVG document whose
byte-size is padded to exactly 10 KB by invisible metadata, so the totals used
by the timing model (400 KB deck, 30 KB near window) are real and verifiable.
"""
import base64

PAGE_SIZE = 10 * 1024
PAGE_COUNT = 40
WIDTH, HEIGHT = 1200, 675

_HEAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 675" '
    'width="1200" height="675" '
    '>'
)
_FOOT = "</svg>"


def _variant_for(page: int) -> str:
    variants = [
        ("#0f2a44", "#155e75"), ("#3b1d2b", "#7f1d1d"), ("#1e293b", "#334155"),
        ("#052e2b", "#115e59"), ("#312e81", "#1e3a8a"),
    ]
    # Text is drawn inside the SVG so it survives even where the page is
    # rendered in a blob image (system CJK fonts are not guaranteed).
    return variants[(page - 1) % len(variants)]


def build_page(page: int) -> bytes:
    dark, accent = _variant_for(page)
    text = (
        "第%02d页 · 产品路线图" % page
        if page % 4 == 1
        else "第%02d页 · 季度目标拆解" % page
        if page % 4 == 2
        else "第%02d页 · 风险与依赖" % page
        if page % 4 == 3
        else "第%02d页 · 数据回顾" % page
    )
    # A few deterministic bars so each page visibly differs.
    bars = []
    for i in range(6):
        h = 80 + ((page * (i + 3)) % 260)
        bars.append(
            '<rect x="%d" y="%d" width="64" height="%d" rx="8" fill="#f8fafc" opacity="0.18"/>'
            % (140 + i * 120, 470 - h, h)
        )
    body = (
        _HEAD
        + '<rect width="1200" height="675" fill="%s"/>' % dark
        + '<rect x="0" y="0" width="1200" height="118" fill="%s" opacity="0.55"/>' % accent
        + '<text x="64" y="76" fill="#f8fafc" font-family="sans-serif" font-size="40">%s</text>' % text
        + '<text x="64" y="190" fill="#e2e8f0" font-family="sans-serif" font-size="22">'
        '套号 SIM-40 · 稳定页号 %02d / 40 · 每页 10KB</text>' % page
        + "".join(bars)
        + '<circle cx="1040" cy="560" r="%d" fill="#f8fafc" opacity="0.22"/>' % (40 + page * 2)
        + '<rect x="64" y="560" width="420" height="10" rx="5" fill="#94a3b8"/>'
        + '<text x="64" y="620" fill="#94a3b8" font-family="monospace" font-size="16">'
        "slot %02d</text>" % page
    )
    used = len(body) + len(_FOOT)
    pad = PAGE_SIZE - used
    if pad < 40:
        raise ValueError("page boilerplate too large")

    # Padding is composed of well-formed, empty XML elements inside <metadata>
    # so the document stays valid XML while hitting exactly 10 KB. The exact
    # byte budget is then finished with ASCII spaces before </metadata>.
    unit = 6  # '<p1/>' is 5 bytes, average ~5.5; keep a safe estimate.
    count = max(0, (pad - len('<metadata id="pad"></metadata>')) // unit)
    meta = (
        '<metadata id="pad">'
        + "".join("<p%d/>" % (i % 10) for i in range(count))
        + "</metadata>"
    )
    doc = body + meta + _FOOT
    raw = doc.encode("utf-8")
    excess = PAGE_SIZE - len(raw)
    if excess < 0:
        # Remove padding elements until it fits.
        while excess < 0 and count > 0:
            count -= 1
            meta = (
                '<metadata id="pad">'
                + "".join("<p%d/>" % (i % 10) for i in range(count))
                + "</metadata>"
            )
            raw = (body + meta + _FOOT).encode("utf-8")
            excess = PAGE_SIZE - len(raw)
        if excess < 0:
            raise ValueError("cannot fit page into 10KB")
        raw = raw.replace(b"</metadata>", b" " * excess + b"</metadata>", 1)
    elif excess > 0:
        raw = raw.replace(b"</metadata>", b" " * excess + b"</metadata>", 1)
    return raw


def build_thumbnail(page: int) -> bytes:
    """A tiny 64x36 SVG summary used by the independent-browsing page grid."""
    dark, accent = _variant_for(page)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 36" width="64" height="36">'
        '<rect width="64" height="36" fill="%s"/>' % dark
        + '<rect y="0" width="64" height="8" fill="%s" opacity="0.6"/>' % accent
        + '<text x="6" y="25" fill="#f8fafc" font-family="sans-serif" font-size="14">%02d</text>' % page
        + "</svg>"
    ).encode("utf-8")


def pages() -> list[bytes]:
    return [build_page(p) for p in range(1, PAGE_COUNT + 1)]


def point_at(page: int) -> dict:
    """Deterministic pointer landing point for a slide (normalized 0..1)."""
    return {
        "x": round(0.18 + (page % 5) * 0.13 + (page % 3) * 0.05, 4),
        "y": round(0.22 + (page % 4) * 0.14, 4),
    }


def data_uri(svg: bytes) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")


def suite() -> dict:
    return {
        "deckId": "sim-40",
        "title": "远程跟会演示资料（模拟传输，40页×10KB）",
        "pageCount": PAGE_COUNT,
        "pageSize": PAGE_SIZE,
        "totalSize": PAGE_SIZE * PAGE_COUNT,
        "width": WIDTH,
        "height": HEIGHT,
        "kind": "SVG",
        "sha": "sim-40-suite-v1",
        "pages": [
            {
                "page": p,
                "title": "第%02d页" % p,
                "text": "模拟资料第 %d 页 / 共 40 页，稳定页号与套号 SIM-40。" % p,
                "sha": "sim-40-p%02d" % p,
                "size": PAGE_SIZE,
            }
            for p in range(1, PAGE_COUNT + 1)
        ],
    }
