"""Material sanitisation.

Only SVG documents are accepted as vector material. HTML is never served for
material; SVG is parsed as XML, all `<script>`, event-handler attributes,
`javascript:` URLs, external `href`/`xlink:href`, entity declarations, XSLT
processing instructions and `foreignObject` are rejected. Rendered SVG is shown
in a sandboxed blob-URL image context by the client, never as a live document.

Raster images are validated by their actual magic bytes and expected structure.
"""
import xml.etree.ElementTree as ET

MAX_SVG_BYTES = 8 * 1024 * 1024
MAX_IMAGE_BYTES = 12 * 1024 * 1024

_BANNED_ELEMENTS = {"script", "foreignobject", "iframe", "object", "embed", "handler"}
_BANNED_DECLARATIONS = (b"<!entity", b"<!doctype", b"<?xml-stylesheet", b"<script", b"javascript:")


class MaterialError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def sanitize_svg(raw: bytes, label: str) -> dict:
    if not raw or len(raw) > MAX_SVG_BYTES:
        raise MaterialError("SVG 文件为空或超过 8MB")
    low = raw.lower()
    for token in _BANNED_DECLARATIONS:
        if token in low:
            raise MaterialError("SVG 包含脚本、外部实体或样式声明，已拒绝")
    try:
        root = ET.fromstring(raw)
    except Exception:
        raise MaterialError("SVG 不是有效的 XML 文档")
    if root.tag.split("}")[-1].lower() != "svg":
        raise MaterialError("SVG 根元素必须是 <svg>")
    for el in root.iter():
        local = el.tag.split("}")[-1].lower()
        if local in _BANNED_ELEMENTS:
            raise MaterialError(f"SVG 包含不允许的 <{local}> 元素")
        for name, value in el.attrib.items():
            aname = name.split("}")[-1].lower()
            if aname.startswith("on"):
                raise MaterialError("SVG 包含事件处理器属性，已拒绝")
            v = (value or "").strip().lower()
            if "javascript:" in v or "vbscript:" in v or "data:" in v:
                raise MaterialError("SVG 包含可执行或内联数据链接")
            if aname in ("href", "src", "action") and v and not v.startswith("#"):
                raise MaterialError("SVG 仅允许文档内引用，不允许外部链接")
    vb = root.attrib.get("viewBox", "").replace(",", " ").split()
    width = height = 0.0
    if len(vb) == 4:
        try:
            width, height = float(vb[2]), float(vb[3])
        except ValueError:
            pass
    if width <= 0 or height <= 0:
        try:
            width = float((root.attrib.get("width") or "0").replace("px", ""))
            height = float((root.attrib.get("height") or "0").replace("px", ""))
        except ValueError:
            width = height = 0.0
    if width <= 0 or height <= 0:
        raise MaterialError("SVG 必须声明有效的 viewBox 或 width/height")
    text = " ".join(t.strip() for t in root.itertext() if t and t.strip())[:800]
    if not text:
        text = label
    return {"kind": "SVG", "mime": "image/svg+xml", "content": raw,
            "width": round(width), "height": round(height), "title": label[:120],
            "text": text}


def detect_image(raw: bytes, filename: str) -> dict:
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise MaterialError("图片为空或超过 12MB")
    low = raw[:4096].lower()
    if b"<script" in low or b"javascript:" in low:
        raise MaterialError("文件中包含可执行内容，已拒绝")
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        if len(raw) < 24:
            raise MaterialError("PNG 文件不完整")
        w = int.from_bytes(raw[16:20], "big")
        h = int.from_bytes(raw[20:24], "big")
        return _img(raw, "image/png", "PNG", w, h, filename)
    if raw[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(raw):
            if raw[i] != 0xFF:
                i += 1
                continue
            marker = raw[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB):
                h = int.from_bytes(raw[i + 5:i + 7], "big")
                w = int.from_bytes(raw[i + 7:i + 9], "big")
                return _img(raw, "image/jpeg", "JPEG", w, h, filename)
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seglen = int.from_bytes(raw[i + 2:i + 4], "big")
            if seglen < 2:
                break
            i += 2 + seglen
        raise MaterialError("JPEG 文件无效或缺少尺寸信息")
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        if raw[12:16] == b"VP8X" and len(raw) >= 30:
            w = int.from_bytes(raw[24:27], "little") + 1
            h = int.from_bytes(raw[27:30], "little") + 1
        else:
            w, h = 1024, 1024
        return _img(raw, "image/webp", "WebP", w, h, filename)
    raise MaterialError("仅支持安全 SVG、PNG、JPEG、WebP 或成套 ZIP；HTML/脚本不会被接受")


def _img(raw, mime, kind, w, h, filename):
    if w <= 0 or h <= 0 or w > 12000 or h > 12000:
        raise MaterialError("图片尺寸超出允许范围")
    return {"kind": "IMAGE", "mime": mime, "content": raw, "width": w, "height": h,
            "title": (filename or kind)[:120], "text": ""}
