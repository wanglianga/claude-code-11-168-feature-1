"""Deck ingestion from safe files.

Uploads always land as a CANDIDATE deck: nothing is shared until the host
explicitly activates it. The one exception is the built-in simulated suite,
seeded as the meeting's first ACTIVE material.
"""
import io
import zipfile

from . import db, simulator
from .state import Err, uid
from .security import MaterialError, detect_image, sanitize_svg

MAX_UPLOAD = 30 * 1024 * 1024
MAX_PAGES = 300


def _pages_from_zip(raw: bytes) -> list[dict]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise Err(400, "ZIP 文件损坏")
    entries = [n for n in zf.namelist() if not n.endswith("/") and not n.startswith("..")]
    nested = [n for n in entries if "/" in n]
    if nested:
        raise Err(400, "ZIP 中不允许包含子目录，请上传单层成套文件")
    svgs = sorted(n for n in entries if n.lower().endswith(".svg"))
    images = sorted(n for n in entries if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp")))
    if not svgs and not images:
        raise Err(400, "ZIP 中没有可用的资料页（仅接受 SVG/PNG/JPEG/WebP）")
    chosen = svgs + images if svgs else images
    if len(chosen) > MAX_PAGES:
        raise Err(400, f"一套资料不能超过 {MAX_PAGES} 页")
    pages: list[dict] = []
    rejected: list[str] = []
    for name in chosen:
        try:
            data = zf.read(name)
        except Exception:
            raise Err(400, f"无法读取 {name}")
        try:
            if name.lower().endswith(".svg"):
                pages.append(sanitize_svg(data, name))
            else:
                pages.append(detect_image(data, name))
        except MaterialError as e:
            rejected.append(f"{name}: {e.message}")
    if not pages:
        raise Err(400, "ZIP 中没有安全可用的资料页。" + "；".join(rejected[:3]))
    return pages


def pages_from_upload(filename: str, raw: bytes) -> list[dict]:
    if not raw:
        raise Err(400, "上传文件为空")
    if len(raw) > MAX_UPLOAD:
        raise Err(413, "上传文件超过 30MB")
    lower = (filename or "").lower()
    try:
        if lower.endswith(".zip"):
            return _pages_from_zip(raw)
        if lower.endswith(".svg"):
            return [sanitize_svg(raw, filename)]
        if lower.endswith((".png", ".jpg", ".jpeg", ".webp")):
            return [detect_image(raw, filename)]
    except MaterialError as e:
        raise Err(400, e.message)
    raise Err(400, "仅支持安全 SVG、PNG/JPEG/WebP 图片或成套 ZIP；HTML 与脚本不会被执行")


def simulated_pages() -> list[dict]:
    return [
        {"kind": "SVG", "mime": "image/svg+xml",
         "content": svg, "width": simulator.WIDTH, "height": simulator.HEIGHT,
         "title": "第%02d页" % i,
         "text": "模拟资料第 %d 页 / 共 %d 页；套号 SIM-40，稳定页号。" % (i, simulator.PAGE_COUNT)}
        for i, svg in enumerate(simulator.pages(), start=1)
    ]


def ingest_deck(meeting_id: str, title: str, pages: list[dict], source: str,
                from_transport: bool = False, forced_status: str | None = None,
                uploading_user: str | None = None) -> dict:
    if not pages:
        raise Err(400, "没有可用的资料页")
    if len(pages) > MAX_PAGES:
        raise Err(400, f"一套资料不能超过 {MAX_PAGES} 页")
    has_active = db.q1("SELECT id FROM decks WHERE meeting_id=? AND status='ACTIVE'",
                       (meeting_id,)) is not None
    status = forced_status or ("CANDIDATE" if has_active else "ACTIVE")
    deck_id = uid("d")
    t = __import__("time").time()
    db.ex(
        "INSERT INTO decks (id,meeting_id,title,status,from_transport,source,uploading_user,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (deck_id, meeting_id, title[:160], status, 1 if from_transport else 0,
         source, uploading_user, t),
    )
    rows = []
    for idx, pg in enumerate(pages, start=1):
        rows.append((uid("s"), deck_id, idx, pg["kind"], pg["content"], pg["mime"],
                     pg["width"], pg["height"], pg["title"], pg["text"]))
    db.exmany(
        "INSERT INTO slides (id,deck_id,page,kind,content,mime,width,height,title,text) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)", rows,
    )
    if status == "ACTIVE":
        db.ex("UPDATE meetings SET current_deck_id=?, shared_page=?, pinned_deck_id=NULL, "
              "pinned_page=NULL, pinned_x=NULL, pinned_y=NULL WHERE id=?",
              (deck_id, 2 if from_transport else 1, meeting_id))
    db.commit()
    return deck_summary(deck_id)


def deck_summary(deck_id: str) -> dict:
    d = db.q1("SELECT * FROM decks WHERE id=?", (deck_id,))
    n = db.q1("SELECT COUNT(*) AS c FROM slides WHERE deck_id=?", (deck_id,))["c"]
    return {
        "id": deck_id, "title": d["title"], "status": d["status"], "pageCount": n,
        "fromTransport": bool(d["from_transport"]), "source": d["source"],
        "createdAt": d["created_at"],
    }
