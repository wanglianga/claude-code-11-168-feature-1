"""Meeting state machine — all business rules live here.

Design points enforced by this module (and covered by backend/tests):
  * one effective controller at any instant; delegation only via an accepted
    two-party handover initiated by the current controller;
  * pointer coordinates are normalized to [0,1] and are persisted only together
    with the deck+page they were drawn on, so a pointer can never be replayed on
    a different page/deck;
  * each participant owns an independent transfer record (loaded pages, follow
    vs self mode). Personal browsing never mutates the meeting's shared page;
  * removed/ended sessions are revoked at the DB level, so stale clients get
    nothing new; already downloaded material can only remain as an offline copy;
  * a deck upload is a candidate; switching suites is an explicit host action
    and resets the shared page to 1 without remapping page numbers.
"""
import json
import time
import uuid

from . import db, sim
from .state_helpers import Err, clamp_page, meeting, now, uid, user  # noqa: F401

PREP_KIND = "NEAR_PAGE_WINDOW"
ONLINE_TTL = 30.0
HOST_CONNECT_TTL = 20.0
HOST_CLOSE_GRACE = 1.5


def tick() -> None:
    t = now()
    stale = db.q("SELECT * FROM meetings WHERE ended=0 AND host_connected=1 AND host_paused_until<?", (t,))
    for m in stale:
        alert = 1 if m["control_kind"] == "HOST" else m["control_alert"]
        db.ex("UPDATE meetings SET host_connected=0, control_alert=? WHERE id=?", (alert, m["id"]))
        db.ex("UPDATE users SET online=0 WHERE id=?", (m["host_id"],))
    gone = db.q("SELECT id,meeting_id FROM users WHERE role='PARTICIPANT' AND status='ADMITTED' "
                "AND online=1 AND last_seen<?", (t - ONLINE_TTL,))
    for u in gone:
        db.ex("UPDATE users SET online=0 WHERE id=?", (u["id"],))
    if stale or gone:
        db.commit()
        for mid in {m["id"] for m in stale} | {u["meeting_id"] for u in gone}:
            from .events import publish

            publish(mid, "presence", {"ts": t})


def _touch(mid: str) -> None:
    db.commit()
    from .events import publish

    publish(mid, "changed", {"meetingId": mid})


def _emit(mid: str, type_: str, payload: dict) -> None:
    from .events import publish

    publish(mid, type_, payload)


# ------------------------------------------------------------------ lifecycle
def _ip_for(mid: str) -> str:
    import hashlib

    h = hashlib.sha256(("ip:" + mid).encode()).hexdigest()
    return "%d.%d.%d.%d" % (
        40 + int(h[0:4], 16) % 90,
        int(h[4:8], 16) % 256,
        int(h[8:12], 16) % 256,
        int(h[12:16], 16) % 256,
    )


def describe_meeting(m) -> dict:
    return {
        "id": m["id"], "title": m["title"], "inviteCode": m["invite_code"],
        "hostId": m["host_id"], "ip": _ip_for(m["id"]),
        "ended": bool(m["ended"]), "hostConnected": bool(m["host_connected"]),
        "createdAt": m["created_at"],
    }


def _get_meeting(mid: str):
    m = meeting(mid)
    if m is None:
        raise Err(404, "会议不存在")
    return m


def add_session(uid_: str, mid: str) -> str:
    sid = uid("s")
    db.ex("INSERT INTO sessions (id,user_id,meeting_id,created_at) VALUES (?,?,?,?)",
          (sid, uid_, mid, now()))
    return sid


def create_meeting(title: str) -> dict:
    mid = uid("m")
    host_id = uid("u")
    t = now()
    code = "R" + uuid.uuid4().hex[:5].upper()
    db.ex(
        "INSERT INTO meetings (id,title,invite_code,host_id,current_deck_id,shared_page,"
        "control_kind,host_connected,host_paused_until,pinned_deck_id,pinned_page,pinned_x,pinned_y,"
        "ended,created_at) VALUES (?,?,?,?,NULL,2,'HOST',1,?,NULL,NULL,NULL,NULL,0,?)",
        (mid, title.strip()[:120] or "未命名会议", code, host_id, t + HOST_CONNECT_TTL, t),
    )
    db.ex("INSERT INTO users (id,meeting_id,name,role,status,online,last_seen,joined_at,admitted_at) "
          "VALUES (?,?,?,?,?,?,?,?,?)",
          (host_id, mid, "主持人", "HOST", "ADMITTED", 1, t, t, t))
    db.ex("INSERT INTO meta (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
          (f"meeting:{mid}:simulated", "pending"))
    sid = add_session(host_id, mid)
    db.commit()
    return {"meeting": describe_meeting(meeting(mid)), "userId": host_id, "session": sid,
            "role": "HOST", "name": "主持人"}


def join(invite_code: str, name: str) -> dict:
    m = db.q1("SELECT * FROM meetings WHERE invite_code=?", ((invite_code or "").strip().upper(),))
    if m is None:
        raise Err(404, "邀请码无效")
    _require_open(m)
    label = (name or "").strip()[:40] or "参会者"
    uid_ = uid("u")
    t = now()
    db.ex("INSERT INTO users (id,meeting_id,name,role,status,online,last_seen,joined_at) "
          "VALUES (?,?,?,?,?,?,?,?)", (uid_, m["id"], label, "PARTICIPANT", "WAITING", 0, t, t))
    sid = add_session(uid_, m["id"])
    db.commit()
    _emit(m["id"], "member_changed", {"userId": uid_, "status": "WAITING"})
    return {"meeting": describe_meeting(m), "userId": uid_, "session": sid,
            "role": "PARTICIPANT", "name": label}


def _require_open(m) -> None:
    if m["ended"]:
        raise Err(409, "会议已结束")


def _require_host(m, uid_: str) -> None:
    if m["host_id"] != uid_:
        raise Err(403, "只有主持人可以执行该操作")


def _require_admitted(m, uid_: str):
    u = user(uid_)
    if u is None or u["meeting_id"] != m["id"]:
        raise Err(404, "成员不属于该会议")
    if u["status"] == "REMOVED":
        raise Err(403, "你已被移出会议")
    if u["status"] == "WAITING":
        raise Err(403, "你仍在等待区，尚未获准入场")
    return u


def approve(mid: str, uid_: str, user_id: str) -> None:
    m = _get_meeting(mid)
    _require_open(m)
    _require_host(m, uid_)
    u = user(user_id)
    if u is None or u["meeting_id"] != mid:
        raise Err(404, "成员不存在")
    if u["role"] != "PARTICIPANT":
        raise Err(400, "只能批准参会者")
    if u["status"] == "REMOVED":
        raise Err(409, "该成员已被移出，不能重新批准")
    if u["status"] == "ADMITTED":
        return
    db.ex("UPDATE users SET status='ADMITTED', admitted_at=? WHERE id=?", (now(), user_id))
    _touch(mid)
    _emit(mid, "member_changed", {"userId": user_id, "status": "ADMITTED"})


def revoke(mid: str, uid_: str, user_id: str) -> None:
    """Withdraw a waiting request, or revoke an admission already granted."""
    m = _get_meeting(mid)
    _require_open(m)
    _require_host(m, uid_)
    u = user(user_id)
    if u is None or u["meeting_id"] != mid:
        raise Err(404, "成员不存在")
    if u["role"] != "PARTICIPANT":
        raise Err(400, "只能撤回参会者")
    if u["status"] == "REMOVED":
        return
    was = u["status"]
    db.ex("UPDATE users SET status='REMOVED', online=0, removed_at=?, removed_was=? WHERE id=?",
          (now(), was, user_id))
    db.ex("UPDATE sessions SET revoked=1 WHERE user_id=?", (user_id,))
    _touch(mid)
    _emit(mid, "member_changed", {"userId": user_id, "status": "REMOVED", "was": was})


def end_meeting(mid: str, uid_: str) -> None:
    m = _get_meeting(mid)
    if m["ended"]:
        return
    _require_host(m, uid_)
    db.ex("UPDATE meetings SET ended=1, ended_at=?, control_alert=0, handover_from=NULL, "
          "handover_to=NULL WHERE id=?", (now(), mid))
    db.ex("UPDATE sessions SET revoked=1 WHERE meeting_id=?", (mid,))
    db.ex("UPDATE users SET status='REMOVED', online=0, removed_at=? WHERE meeting_id=? "
          "AND role='PARTICIPANT'", (now(), mid))
    db.commit()
    _emit(mid, "meeting_ended", {"meetingId": mid})


# ----------------------------------------------------------------- materials
def ensure_simulated_deck(mid: str) -> dict:
    from .storage import ingest_deck, simulated_pages

    existing = db.q1("SELECT * FROM decks WHERE meeting_id=? AND from_transport=1", (mid,))
    if existing:
        return deck_summary(existing["id"])
    deck = ingest_deck(mid, "模拟资料 · 40页×10KB", simulated_pages(), "SIMULATION",
                       from_transport=True)
    _emit(mid, "deck_changed", {"deckId": deck["id"]})
    return deck


def deck_summary(deck_id: str) -> dict:
    d = db.q1("SELECT * FROM decks WHERE id=?", (deck_id,))
    n = db.q1("SELECT COUNT(*) AS c FROM slides WHERE deck_id=?", (deck_id,))["c"]
    return {"id": deck_id, "title": d["title"], "status": d["status"], "pageCount": n,
            "fromTransport": bool(d["from_transport"]), "source": d["source"],
            "createdAt": d["created_at"], "activatedAt": d["activated_at"]}


def upload_deck(mid: str, uid_: str, filename: str, raw: bytes) -> dict:
    from .storage import ingest_deck, pages_from_upload

    m = _get_meeting(mid)
    _require_open(m)
    _require_host(m, uid_)
    pages = pages_from_upload(filename, raw)
    deck = ingest_deck(mid, filename or "上传资料", pages, "UPLOAD", uploading_user=uid_)
    _touch(mid)
    _emit(mid, "deck_candidate", {"deckId": deck["id"]})
    return deck


def activate_deck(mid: str, uid_: str, deck_id: str) -> None:
    m = _get_meeting(mid)
    _require_open(m)
    _require_host(m, uid_)
    d = db.q1("SELECT * FROM decks WHERE id=? AND meeting_id=?", (deck_id, mid))
    if d is None:
        raise Err(404, "资料套不存在")
    if d["status"] != "CANDIDATE":
        raise Err(409, "只有候选资料需要正式切换")
    db.ex("UPDATE decks SET status='CANDIDATE' WHERE meeting_id=? AND status='ACTIVE'", (mid,))
    db.ex("UPDATE decks SET status='ACTIVE', activated_at=? WHERE id=?", (now(), deck_id))
    # Page numbers are NOT remapped: new suite starts at page 1, pointer cleared.
    db.ex("UPDATE meetings SET current_deck_id=?, shared_page=1, pinned_deck_id=NULL, "
          "pinned_page=NULL, pinned_x=NULL, pinned_y=NULL WHERE id=?", (deck_id, mid))
    for t in db.q("SELECT * FROM transfers WHERE meeting_id=?", (mid,)):
        db.ex("UPDATE transfers SET mode='FOLLOW', queue='[]', cancelled=0, paused_until=0 "
              "WHERE meeting_id=? AND user_id=? AND deck_id=?", (mid, t["user_id"], t["deck_id"]))
    _touch(mid)
    _emit(mid, "deck_changed", {"deckId": deck_id})


def discard_candidate(mid: str, uid_: str, deck_id: str) -> None:
    m = _get_meeting(mid)
    _require_open(m)
    _require_host(m, uid_)
    d = db.q1("SELECT * FROM decks WHERE id=? AND meeting_id=? AND status='CANDIDATE'",
              (deck_id, mid))
    if d is None:
        raise Err(404, "候选资料不存在")
    db.ex("DELETE FROM slides WHERE deck_id=?", (deck_id,))
    db.ex("DELETE FROM decks WHERE id=?", (deck_id,))
    db.ex("DELETE FROM transfers WHERE deck_id=?", (deck_id,))
    _touch(mid)
    _emit(mid, "deck_candidate_discarded", {"deckId": deck_id})


# -------------------------------------------------------- materials retrieval
def _sha(content: bytes) -> str:
    import hashlib

    return hashlib.sha256(content).hexdigest()[:16]


def deck_meta(deck_id: str) -> dict:
    d = db.q1("SELECT * FROM decks WHERE id=?", (deck_id,))
    rows = db.q("SELECT page,kind,mime,width,height,title,text,length(content) AS size,content "
                "FROM slides WHERE deck_id=? ORDER BY page", (deck_id,))
    return {
        "deckId": deck_id, "title": d["title"], "status": d["status"],
        "fromTransport": bool(d["from_transport"]), "source": d["source"],
        "pageCount": len(rows),
        "width": rows[0]["width"] if rows else 0, "height": rows[0]["height"] if rows else 0,
        "byteSize": sum(r["size"] for r in rows),
        "pages": [{"page": r["page"], "kind": r["kind"], "mime": r["mime"],
                   "width": r["width"], "height": r["height"], "title": r["title"],
                   "text": r["text"], "size": r["size"], "sha": _sha(r["content"])}
                  for r in rows],
    }


def slide_blob(deck_id: str, page: int) -> tuple[bytes, dict]:
    s = db.q1("SELECT * FROM slides WHERE deck_id=? AND page=?", (deck_id, int(page)))
    if s is None:
        raise Err(404, "页不存在")
    meta = {"deckId": deck_id, "page": s["page"], "kind": s["kind"], "mime": s["mime"],
            "width": s["width"], "height": s["height"], "title": s["title"], "text": s["text"],
            "sha": _sha(s["content"]), "size": len(s["content"])}
    return s["content"], meta


# ------------------------------------------------------------------ sharing
def controller_id(m) -> str | None:
    return m["host_id"] if m["control_kind"] == "HOST" else m["control_user_id"]


def _require_control(m, uid_: str):
    if controller_id(m) != uid_:
        raise Err(403, "你当前没有演示控制权" + (
            "" if m["control_kind"] != "HOST" or m["host_connected"]
            else "（主持人已掉线，控制待交接）"))
    if m["control_kind"] == "HOST" and not m["host_connected"]:
        raise Err(409, "主持人已掉线，演示控制待交接")
    return _require_admitted(m, uid_)


def norm_point(x, y):
    try:
        x, y = float(x), float(y)
    except (TypeError, ValueError):
        return None
    if not (0 <= x <= 1) or not (0 <= y <= 1):
        return None
    return round(x, 4), round(y, 4)


def share(mid: str, uid_: str, page, x=None, y=None) -> dict:
    """Move the shared page. The pointer (if any) is bound to this deck+page."""
    m = _get_meeting(mid)
    _require_open(m)
    _require_control(m, uid_)
    deck = db.q1("SELECT * FROM decks WHERE meeting_id=? AND status='ACTIVE'", (mid,))
    if deck is None:
        raise Err(409, "当前没有已共享的资料套")
    total = db.q1("SELECT COUNT(*) AS c FROM slides WHERE deck_id=?", (deck["id"],))["c"]
    try:
        page = int(page)
    except (TypeError, ValueError):
        raise Err(400, "页码无效")
    if not 1 <= page <= total:
        raise Err(400, f"页码超出范围（1-{total}）")
    point = None
    if x is not None or y is not None:
        point = norm_point(x, y)
        if point is None:
            raise Err(400, "指针坐标必须位于页面可见区域内（归一化 0-1）")
    db.ex("UPDATE meetings SET shared_page=?, pinned_deck_id=?, pinned_page=?, pinned_x=?, "
          "pinned_y=?, share_rev=share_rev+1 WHERE id=?",
          (page, deck["id"] if point else None, page if point else None,
           point[0] if point else None, point[1] if point else None, mid))
    db.commit()
    _emit(mid, "share_changed", {"deckId": deck["id"], "page": page,
                                 "pointer": bool(point)})
    return {"deckId": deck["id"], "page": page, "pointer": (
        {"deckId": deck["id"], "page": page, "x": point[0], "y": point[1]} if point else None)}


def clear_pointer(mid: str, uid_: str) -> None:
    m = _get_meeting(mid)
    _require_open(m)
    _require_control(m, uid_)
    db.ex("UPDATE meetings SET pinned_deck_id=NULL, pinned_page=NULL, pinned_x=NULL, "
          "pinned_y=NULL, share_rev=share_rev+1 WHERE id=?", (mid,))
    _touch(mid)
    _emit(mid, "share_changed", {"pointerCleared": True})


# ------------------------------------------------------------ control handover
def request_handover(mid: str, uid_: str, to_user_id: str) -> dict:
    m = _get_meeting(mid)
    _require_open(m)
    if controller_id(m) != uid_:
        raise Err(403, "只有当前控制人可以发起交接")
    target = user(to_user_id)
    if target is None or target["meeting_id"] != mid:
        raise Err(404, "交接目标不属于该会议")
    if target["status"] != "ADMITTED":
        raise Err(409, "交接目标必须已获准入场")
    if target["id"] == uid_:
        raise Err(400, "不能交接给自己")
    if m["handover_to"]:
        raise Err(409, "已有待接受的交接，请先等待或撤销")
    db.ex("UPDATE meetings SET handover_from=?, handover_to=? WHERE id=?",
          (uid_, to_user_id, mid))
    db.ex("INSERT INTO handovers (id,meeting_id,from_user_id,to_user_id,status,created_at) "
          "VALUES (?,?,?,?,?,?)", (uid("h"), mid, uid_, to_user_id, "PENDING", now()))
    _touch(mid)
    _emit(mid, "handover_requested", {"fromUserId": uid_, "toUserId": to_user_id})
    return {"fromUserId": uid_, "toUserId": to_user_id}


def respond_handover(mid: str, uid_: str, accept: bool) -> dict:
    m = _get_meeting(mid)
    _require_open(m)
    if not m["handover_to"] or m["handover_to"] != uid_:
        raise Err(409, "没有指向你的待处理交接")
    origin = m["handover_from"]
    if origin and controller_id(m) != origin:
        _close_handover(mid, "CANCELLED")
        raise Err(409, "发起人已失去控制权，交接失效，旧控制人仍然有效")
    if accept:
        _require_admitted(m, uid_)
        _finish_pending(mid)
        db.ex("UPDATE meetings SET control_kind='DELEGATED', control_user_id=?, "
              "handover_from=NULL, handover_to=NULL, pinned_deck_id=NULL, pinned_page=NULL, "
              "pinned_x=NULL, pinned_y=NULL, share_rev=share_rev+1 WHERE id=?", (uid_, mid))
        _touch(mid)
        _emit(mid, "handover_resolved", {"accepted": True, "controllerId": uid_})
        return {"accepted": True, "controllerId": uid_}
    _finish_pending(mid, "DECLINED")
    db.ex("UPDATE meetings SET handover_from=NULL, handover_to=NULL WHERE id=?", (mid,))
    _touch(mid)
    _emit(mid, "handover_resolved", {"accepted": False, "controllerId": controller_id(m)})
    return {"accepted": False, "controllerId": controller_id(m)}


def _finish_pending(mid: str, status: str = "ACCEPTED") -> None:
    h = db.q1("SELECT * FROM handovers WHERE meeting_id=? AND status='PENDING' "
              "ORDER BY created_at DESC", (mid,))
    if h:
        db.ex("UPDATE handovers SET status=?, resolved_at=? WHERE id=?", (status, now(), h["id"]))


def _close_handover(mid: str, status: str) -> None:
    _finish_pending(mid, status)
    db.ex("UPDATE meetings SET handover_from=NULL, handover_to=NULL WHERE id=?", (mid,))
    db.commit()


def cancel_handover(mid: str, uid_: str) -> None:
    m = _get_meeting(mid)
    if not m["handover_to"]:
        raise Err(409, "没有待处理的交接")
    if m["handover_from"] != uid_:
        raise Err(403, "只有发起人可以撤销交接")
    _close_handover(mid, "CANCELLED")
    _emit(mid, "handover_resolved", {"accepted": False})


def hand_back_control(mid: str, uid_: str) -> None:
    """Delegate hands control back to the host; the host must accept."""
    m = _get_meeting(mid)
    if controller_id(m) != uid_ or m["control_kind"] != "DELEGATED":
        raise Err(403, "你不是当前委托控制人")
    request_handover(mid, uid_, m["host_id"])


# --------------------------------------------------------------- personal state
def transfer_get(mid: str, uid_: str, deck_id: str):
    r = db.q1("SELECT * FROM transfers WHERE meeting_id=? AND user_id=? AND deck_id=?",
              (mid, uid_, deck_id))
    if r is None:
        db.ex("INSERT INTO transfers (meeting_id,user_id,deck_id,mode,loaded_pages,queue,"
              "cancelled,paused_until,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
              (mid, uid_, deck_id, "FOLLOW", "[]", "[]", 0, 0, now()))
        db.commit()
        r = db.q1("SELECT * FROM transfers WHERE meeting_id=? AND user_id=? AND deck_id=?",
                  (mid, uid_, deck_id))
    return r


def transfer_dict(r) -> dict:
    return {
        "mode": r["mode"],
        "loadedPages": json.loads(r["loaded_pages"]),
        "queue": json.loads(r["queue"]),
        "ready": bool(r["ready"]),
        "cancelled": bool(r["cancelled"]),
        "pausedUntil": r["paused_until"],
        "strategy": PREP_KIND,
    }


def set_page(mid: str, uid_: str, deck_id: str, page, mode: str) -> dict:
    """Persist the participant's OWN viewing/browsing state.

    This never touches meeting shared state. Switching to FOLLOW clears any
    self-browse page: the client will re-align to the shared page it just fetched
    or is about to fetch.
    """
    m = _get_meeting(mid)
    _require_open(m)
    _require_admitted(m, uid_)
    d = db.q1("SELECT * FROM decks WHERE id=? AND meeting_id=?", (deck_id, mid))
    if d is None:
        raise Err(404, "资料套不存在")
    if mode not in ("FOLLOW", "SELF"):
        raise Err(400, "mode 必须是 FOLLOW 或 SELF")
    t = transfer_get(mid, uid_, deck_id)
    if mode == "SELF":
        if page is None:
            raise Err(400, "自行浏览必须给出页码")
        page = clamp_page(deck_id, int(page))
    else:
        page = None
    db.ex("UPDATE transfers SET mode=?, queue='[]', cancelled=0, ready=?, updated_at=? "
          "WHERE meeting_id=? AND user_id=? AND deck_id=?",
          (mode, 1 if mode == "FOLLOW" else 0, now(), mid, uid_, deck_id))
    db.commit()
    _emit(mid, "member_view", {"userId": uid_, "deckId": deck_id, "mode": mode, "page": page})
    r = db.q1("SELECT * FROM transfers WHERE meeting_id=? AND user_id=? AND deck_id=?",
              (mid, uid_, deck_id))
    out = transfer_dict(r)
    out["deckId"] = deck_id
    return out


def prep_fetch(mid: str, uid_: str, deck_id: str, pages: list[int]) -> dict:
    """Record which pages of a deck this participant already obtained.

    The client only calls this after the bytes actually arrived; the server then
    includes them in the snapshot so a reconnect knows what is locally viewable.
    """
    m = _get_meeting(mid)
    _require_open(m)
    u = _require_admitted(m, uid_)
    d = db.q1("SELECT * FROM decks WHERE id=? AND meeting_id=?", (deck_id, mid))
    if d is None:
        raise Err(404, "资料套不存在")
    if d["status"] == "CANDIDATE" and u["role"] != "HOST":
        raise Err(403, "候选资料尚未正式切换，不可下载")
    total = db.q1("SELECT COUNT(*) AS c FROM slides WHERE deck_id=?", (deck_id,))["c"]
    t = transfer_get(mid, uid_, deck_id)
    have = set(json.loads(t["loaded_pages"]))
    for p in pages or []:
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if 1 <= p <= total:
            have.add(p)
    queue = [q for q in json.loads(t["queue"]) if q not in have]
    db.ex("UPDATE transfers SET loaded_pages=?, queue=?, updated_at=? "
          "WHERE meeting_id=? AND user_id=? AND deck_id=?",
          (json.dumps(sorted(have)), json.dumps(queue), now(), mid, uid_, deck_id))
    db.commit()
    r = db.q1("SELECT * FROM transfers WHERE meeting_id=? AND user_id=? AND deck_id=?",
              (mid, uid_, deck_id))
    out = transfer_dict(r)
    out["deckId"] = deck_id
    return out


def prep_cancel(mid: str, uid_: str, deck_id: str) -> dict:
    """Cancel an in-flight material download. Leaving the room is NOT triggered."""
    m = _get_meeting(mid)
    _require_open(m)
    _require_admitted(m, uid_)
    transfer_get(mid, uid_, deck_id)
    db.ex("UPDATE transfers SET cancelled=1, queue='[]', paused_until=?, updated_at=? "
          "WHERE meeting_id=? AND user_id=? AND deck_id=?",
          (now() + 2.0, now(), mid, uid_, deck_id))
    db.commit()
    r = db.q1("SELECT * FROM transfers WHERE meeting_id=? AND user_id=? AND deck_id=?",
              (mid, uid_, deck_id))
    out = transfer_dict(r)
    out["deckId"] = deck_id
    return out


def add_marker(mid: str, uid_: str, deck_id: str, page, note: str) -> dict:
    m = _get_meeting(mid)
    _require_open(m)
    _require_admitted(m, uid_)
    d = db.q1("SELECT * FROM decks WHERE id=? AND meeting_id=?", (deck_id, mid))
    if d is None:
        raise Err(404, "资料套不存在")
    try:
        page = clamp_page(deck_id, int(page))
    except (TypeError, ValueError):
        raise Err(400, "页码无效")
    label = (note or "").strip()[:200] or "标记"
    kid = uid("k")
    db.ex("INSERT INTO markers (id,meeting_id,user_id,deck_id,page,note,created_at) "
          "VALUES (?,?,?,?,?,?,?)", (kid, mid, uid_, deck_id, page, label, now()))
    db.commit()
    return {"id": kid, "deckId": deck_id, "page": page, "note": label, "createdAt": now()}


def list_markers(mid: str, uid_: str) -> list[dict]:
    return [
        {"id": r["id"], "deckId": r["deck_id"], "page": r["page"], "note": r["note"],
         "createdAt": r["created_at"]}
        for r in db.q("SELECT * FROM markers WHERE meeting_id=? AND user_id=? ORDER BY created_at",
                      (mid, uid_))
    ]


# ----------------------------------------------------------- presence/sessions
def touch_user(uid_: str, online: bool = True) -> None:
    u = user(uid_)
    if u is None or u["status"] == "REMOVED":
        return
    t = now()
    db.ex("UPDATE users SET last_seen=?, online=? WHERE id=?", (t, 1 if online else 0, uid_))
    if u["role"] == "HOST" and online:
        m = meeting(u["meeting_id"])
        if m and not m["ended"]:
            db.ex("UPDATE meetings SET host_connected=1, host_paused_until=?, control_alert=0 "
                  "WHERE id=?", (max(t, m["host_paused_until"]) + HOST_CONNECT_TTL, u["meeting_id"]))
    db.commit()


def mark_sse_closed(uid_: str) -> None:
    """SSE closed. Host gets a short grace window to reconnect before tick()
    declares it does down; participants simply go offline (their loaded pages
    remain valid for the grace period, then get pruned from snapshot view)."""
    u = user(uid_)
    if u is None:
        return
    db.ex("UPDATE users SET online=0 WHERE id=?", (uid_,))
    if u["role"] == "HOST":
        m = meeting(u["meeting_id"])
        if m and not m["ended"]:
            db.ex("UPDATE meetings SET host_paused_until=? WHERE id=?",
                  (min(m["host_paused_until"], now() + HOST_CLOSE_GRACE), u["meeting_id"]))
    db.commit()


def session_valid(session_id: str):
    s = db.q1("SELECT * FROM sessions WHERE id=?", (session_id,))
    if s is None or s["revoked"]:
        return None
    m = db.q1("SELECT * FROM meetings WHERE id=?", (s["meeting_id"],))
    if m is None or m["ended"]:
        return None
    u = db.q1("SELECT * FROM users WHERE id=?", (s["user_id"],))
    if u is None or u["status"] == "REMOVED":
        return None
    return s, u, m


# ------------------------------------------------------------------ snapshot
def snapshot(mid: str) -> dict:
    tick()
    m = _get_meeting(mid)
    users = db.q("SELECT * FROM users WHERE meeting_id=? ORDER BY joined_at", (mid,))
    decks = db.q("SELECT * FROM decks WHERE meeting_id=? ORDER BY created_at", (mid,))
    active = db.q1("SELECT * FROM decks WHERE meeting_id=? AND status='ACTIVE'", (mid,))
    pointer = None
    if m["pinned_deck_id"] is not None and m["pinned_page"] is not None:
        pointer = {"deckId": m["pinned_deck_id"], "page": m["pinned_page"],
                   "x": m["pinned_x"], "y": m["pinned_y"]}
    transfers = {}
    for t in db.q("SELECT * FROM transfers WHERE meeting_id=?", (mid,)):
        transfers.setdefault(t["user_id"], {})[t["deck_id"]] = transfer_dict(t)
    snap = {
        "meeting": describe_meeting(m),
        "members": [
            {"id": u["id"], "name": u["name"], "role": u["role"], "status": u["status"],
             "online": bool(u["online"]), "joinedAt": u["joined_at"],
             "admitted": u["admitted_at"] is not None}
            for u in users
        ],
        "decks": [deck_summary(d["id"]) for d in decks],
        "share": {
            "deckId": active["id"] if active else None,
            "page": int(m["shared_page"]),
            "rev": int(m["share_rev"]),
            "pointer": pointer,
            "controlKind": m["control_kind"],
            "controllerId": controller_id(m),
            "hostConnected": bool(m["host_connected"]),
            "controlAlert": bool(m["control_alert"]),
            "handover": (
                {"fromUserId": m["handover_from"], "toUserId": m["handover_to"]}
                if m["handover_to"] else None
            ),
        },
        "transfers": transfers,
        "prep": {
            "strategy": PREP_KIND,
            "windowOffsets": [-1, 0, 1],
            **sim.params(),
        },
        "serverTime": now(),
    }
    # Breakout rooms are attached per request via snapshot_for(); the base
    # snapshot keeps its historical shape for the SSE broadcast path.
    return snap


def snapshot_for(mid: str, viewer_id: str) -> dict:
    """Full snapshot for one viewer, including the breakout section scoped to
    their visibility (board content is never bulk-exported here)."""
    from . import breakout

    snap = snapshot(mid)
    viewer = user(viewer_id)
    snap["breakout"] = {
        "returnMode": breakout.RETURN_MODE,
        "myRoomId": breakout.current_room_id(viewer_id),
        "rooms": breakout.rooms_snapshot(mid, viewer_id),
        "mainHall": breakout.main_hall_view(mid, viewer),
        "myHistory": breakout.my_history(viewer_id),
    }
    return snap
