"""Breakout-room discussion & convergence state machine.

One return mode is implemented, chosen explicitly by the developer:

  EARLY_RETURN (先回方式)
    On "结束分组" every open room is sealed (new writes refused) and its already
    confirmed part is frozen into a DRAFT deliverable; members return to the
    main hall immediately at t=0. A write that was ACCEPTED before sealing but
    whose receipt is still in flight keeps being verified under its stable op
    id. When it later succeeds the room issues an additional SUPPLEMENT
    deliverable carrying an explicit diff vs the draft (the main hall recovers
    early but pays one extra host review). A write that finally fails keeps its
    failure reason — no replacement content is fabricated, and the draft is
    never labelled complete while anything remains pending.

Guarantees enforced here (all serialized by the single db lock):
  * exactly one room ownership per user at any instant — PENDING invites never
    replace the current MEMBER ownership until the user explicitly confirms;
  * a room board is visible only to current members and the host; leaving stops
    new content, one's own past lines remain readable with their source room,
    and moving room never carries another room's material along;
  * board writes are idempotent per (room, author, client_op_id): a re-posted
    op id returns the same row, never a duplicated line; ACCEPTED is a durable
    server fact, so an unknown-after-close op is looked up, not treated as gone;
  * only a host-appointed LEADER (or a host-appointed DEPUTY while the leader
    is offline) can finalize summaries — peers cannot seize the role;
  * unpublished summary lines stay room-restricted forever; the main hall only
    ever receives approved summaries plus their pending/supplement status;
  * dissolving (revoking) a room retains every accepted fact and its follow-up
    responsibility — deleting the room view never destroys the material.
"""
import json

from . import db
from .state_helpers import Err, meeting, now, uid, user  # noqa: F401

RETURN_MODE = "EARLY_RETURN"

# In-process settlement schedule for simulated in-flight receipts:
# write_id -> {"at": float, "fail": bool, "reason": str|None}.
# The single uvicorn worker (same design as the in-process SSE bus) drives this
# via settle_due() once a second; tests call it directly for determinism.
_settlements: dict[str, dict] = {}


def reset_schedules() -> None:
    """Clear the in-process receipt schedule. Called when the DB is reset so a
    fresh app never settles receipts belonging to a previous (test) database."""
    _settlements.clear()


# --------------------------------------------------------------------- helpers
def _room(room_id: str):
    r = db.q1("SELECT * FROM breakout_rooms WHERE id=?", (room_id,))
    if r is None:
        raise Err(404, "讨论房不存在")
    return r


def _room_in_meeting(mid: str, room_id: str):
    r = _room(room_id)
    if r["meeting_id"] != mid:
        raise Err(404, "讨论房不属于该会议")
    return r


def _require_host(m, uid_: str) -> None:
    if m["host_id"] != uid_:
        raise Err(403, "只有主持人可以执行该操作")


def _require_admitted_participant(mid: str, user_id: str):
    u = user(user_id)
    if u is None or u["meeting_id"] != mid:
        raise Err(404, "成员不存在")
    if u["role"] != "PARTICIPANT":
        raise Err(400, "只能安排参会者")
    if u["status"] != "ADMITTED":
        raise Err(409, "该成员尚未获准入场，不能进入讨论房")
    return u


def _membership(room_id: str, user_id: str, status: str | None = None):
    sql = "SELECT * FROM room_membership WHERE room_id=? AND user_id=?"
    rows = db.q(sql, (room_id, user_id))
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return rows[0] if rows else None


def current_room_id(user_id: str) -> str | None:
    """The ONLY authority on current room ownership: a MEMBER row, or main."""
    r = db.q1("SELECT room_id FROM room_membership WHERE user_id=? AND status='MEMBER' "
              "ORDER BY confirmed_at DESC LIMIT 1", (user_id,))
    return r["room_id"] if r else None


def _emit(mid: str, type_: str, payload: dict) -> None:
    from .events import publish

    db.commit()
    publish(mid, type_, payload)


# --------------------------------------------------------------------- rooms
def create_room(mid: str, host_id: str, name: str, leader_user_id: str | None = None) -> dict:
    m = meeting(mid)
    if m is None:
        raise Err(404, "会议不存在")
    if m["ended"]:
        raise Err(409, "会议已结束")
    _require_host(m, host_id)
    label = (name or "").strip()[:60]
    if not label:
        n = db.q1("SELECT COUNT(*) AS c FROM breakout_rooms WHERE meeting_id=?", (mid,))["c"]
        label = f"第 {n + 1} 讨论房"
    room_id = uid("r")
    t = now()
    db.ex("INSERT INTO breakout_rooms (id,meeting_id,name,status,leader_user_id,created_at) "
          "VALUES (?,?,?,?,?,?)", (room_id, mid, label, "OPEN", None, t))
    if leader_user_id:
        _require_admitted_participant(mid, leader_user_id)
        _grant_leadership(room_id, leader_user_id, "LEADER", host_id, t)
        db.ex("UPDATE breakout_rooms SET leader_user_id=? WHERE id=?", (leader_user_id, room_id))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "room_created"})
    return room_dict(room_id)


def designate(mid: str, host_id: str, room_id: str, user_id: str, kind: str) -> None:
    """Host appoints a leader or deputy. Provenance always traces to the host."""
    m = meeting(mid)
    if m is None:
        raise Err(404, "会议不存在")
    _require_host(m, host_id)
    room = _room_in_meeting(mid, room_id)
    if room["status"] not in ("OPEN", "SEALED"):
        raise Err(409, "讨论房已关闭或撤销，不能再指定负责人")
    if kind not in ("LEADER", "DEPUTY"):
        raise Err(400, "角色必须是 LEADER 或 DEPUTY")
    _require_admitted_participant(mid, user_id)
    if _membership(room_id, user_id, "MEMBER") is None:
        raise Err(409, "只能指定当前在房成员为负责人")
    t = now()
    _grant_leadership(room_id, user_id, kind, host_id, t)
    if kind == "LEADER":
        db.ex("UPDATE breakout_rooms SET leader_user_id=? WHERE id=?", (user_id, room_id))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "leadership", "userId": user_id})


def _grant_leadership(room_id: str, user_id: str, kind: str, granted_by: str, t: float) -> None:
    db.ex("UPDATE room_leadership SET status='SUPERSEDED', ended_at=? WHERE room_id=? "
          "AND kind=? AND status='ACTIVE'", (t, room_id, kind))
    db.ex("INSERT INTO room_leadership (id,room_id,user_id,kind,granted_by,status,created_at) "
          "VALUES (?,?,?,?,?,?,?)", (uid("l"), room_id, user_id, kind, granted_by, "ACTIVE", t))


def revoke_room(mid: str, host_id: str, room_id: str) -> None:
    """Dissolve a room. Membership is released but every accepted fact stays."""
    m = meeting(mid)
    _require_host(m, host_id)
    room = _room_in_meeting(mid, room_id)
    if room["status"] in ("CLOSED", "REVOKED"):
        return
    t = now()
    db.ex("UPDATE breakout_rooms SET status='REVOKED', revoked_at=? WHERE id=?", (t, room_id))
    db.ex("UPDATE room_membership SET status='LEFT', left_at=? WHERE room_id=? AND status IN "
          "('PENDING','MEMBER')", (t, room_id))
    db.ex("UPDATE room_leadership SET status='REVOKED', ended_at=? WHERE room_id=? AND status='ACTIVE'",
          (t, room_id))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "room_revoked"})


# ------------------------------------------------------------------ membership
def invite(mid: str, host_id: str, room_id: str, user_ids: list[str]) -> None:
    """Host invites members. The invite is PENDING: old room ownership holds
    until the invitee explicitly confirms."""
    m = meeting(mid)
    _require_host(m, host_id)
    room = _room_in_meeting(mid, room_id)
    if room["status"] != "OPEN":
        raise Err(409, "讨论房已封存或关闭，不能再邀请成员")
    t = now()
    for user_id in user_ids or []:
        u = _require_admitted_participant(mid, user_id)
        existing = _membership(room_id, user_id)
        if existing and existing["status"] in ("PENDING", "MEMBER"):
            continue
        db.ex("INSERT INTO room_membership (id,room_id,meeting_id,user_id,status,invited_at) "
              "VALUES (?,?,?,?,?,?)", (uid("rm"), room_id, mid, user_id, "PENDING", t))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "invite"})


def respond_invite(mid: str, uid_: str, room_id: str, accept: bool) -> None:
    m = meeting(mid)
    room = _room_in_meeting(mid, room_id)
    row = _membership(room_id, uid_, "PENDING")
    if row is None:
        raise Err(409, "没有指向你的有效邀请（可能已被其他房确认或主持人撤回）")
    t = now()
    if not accept:
        db.ex("UPDATE room_membership SET status='LEFT', left_at=? WHERE id=?", (t, row["id"]))
        _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "invite_declined", "userId": uid_})
        return
    if room["status"] != "OPEN":
        raise Err(409, "讨论房已封存，邀请失效")
    # Atomic room switch: leave the old room and void every competing invite.
    db.ex("UPDATE room_membership SET status='LEFT', left_at=? WHERE user_id=? AND id!=? "
          "AND status IN ('MEMBER','PENDING')", (t, uid_, row["id"]))
    db.ex("UPDATE room_membership SET status='MEMBER', confirmed_at=? WHERE id=?", (t, row["id"]))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "member_confirmed", "userId": uid_})


def cancel_invite(mid: str, host_id: str, room_id: str, user_id: str) -> None:
    m = meeting(mid)
    _require_host(m, host_id)
    _room_in_meeting(mid, room_id)
    row = _membership(room_id, user_id, "PENDING")
    if row is None:
        return
    db.ex("UPDATE room_membership SET status='LEFT', left_at=? WHERE id=?", (now(), row["id"]))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "invite_cancelled", "userId": user_id})


def leave_room(mid: str, uid_: str, room_id: str) -> None:
    """Voluntary return to the main hall."""
    _room_in_meeting(mid, room_id)
    row = _membership(room_id, uid_, "MEMBER")
    if row is None:
        raise Err(409, "你当前不在该讨论房")
    t = now()
    db.ex("UPDATE room_membership SET status='LEFT', left_at=? WHERE id=?", (t, row["id"]))
    # A leader who walks away cannot keep exercising room authority.
    db.ex("UPDATE room_leadership SET status='SUPERSEDED', ended_at=? WHERE room_id=? "
          "AND user_id=? AND status='ACTIVE'", (t, room_id, uid_))
    db.ex("UPDATE breakout_rooms SET leader_user_id=NULL WHERE id=? AND leader_user_id=?",
          (room_id, uid_))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "member_left", "userId": uid_})


# ----------------------------------------------------------------- board writes
def can_see_board(room, u) -> bool:
    if u["role"] == "HOST":
        return True
    return _membership(room["id"], u["id"], "MEMBER") is not None


def board_post(mid: str, uid_: str, room_id: str, client_op_id: str, content: str,
               settle_after: float = 0.0, fail_after: float | None = None) -> dict:
    m = meeting(mid)
    room = _room_in_meeting(mid, room_id)
    op_id = (client_op_id or "").strip()
    if not op_id:
        raise Err(400, "缺少稳定操作号 clientOpId")
    if len(op_id) > 80:
        raise Err(400, "操作号过长")
    text = (content or "").strip()
    if not text:
        raise Err(400, "讨论内容不能为空")
    if len(text) > 2000:
        raise Err(400, "单条讨论不能超过 2000 字")
    # Idempotency first: a re-transmitted op id never writes a second line, and
    # looking up a pre-close accepted op still works after the room is sealed.
    existing = db.q1("SELECT * FROM board_writes WHERE room_id=? AND author_id=? AND client_op_id=?",
                     (room_id, uid_, op_id))
    if existing is not None:
        return write_dict(existing, duplicated=True)
    # Both return modes refuse every NEW write once the room is sealed/closed.
    # Checked before membership so a member already returned to the main hall
    # still gets the explicit "new write refused" 409 rather than a bare 403.
    if room["status"] != "OPEN":
        raise Err(409, "讨论房已封存/关闭，拒绝新写入（关房后新发起写一律拒绝）")
    if _membership(room_id, uid_, "MEMBER") is None:
        raise Err(403, "你当前不是该讨论房成员，不能写板")
    t = now()
    immediate = settle_after <= 0 and fail_after is None
    db.ex("INSERT INTO board_writes (id,room_id,meeting_id,author_id,client_op_id,content,"
          "op_status,created_room_status,created_at,resolved_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
          (uid("w"), room_id, mid, uid_, op_id, text,
           "SUCCEEDED" if immediate else "ACCEPTED", "OPEN", t, t if immediate else None))
    row = db.q1("SELECT * FROM board_writes WHERE room_id=? AND author_id=? AND client_op_id=?",
                (room_id, uid_, op_id))
    if not immediate:
        delay = fail_after if fail_after is not None else settle_after
        _settlements[row["id"]] = {
            "at": t + max(0.0, float(delay)),
            "fail": fail_after is not None,
            "reason": "模拟传输端最终确认失败（操作号 %s 已受理但未获成功回执）" % op_id
                      if fail_after is not None else None,
        }
    _emit(mid, "board_changed", {"roomId": room_id, "writeId": row["id"]})
    return write_dict(row)


def verify_write(mid: str, uid_: str, room_id: str, client_op_id: str) -> dict:
    """Look a write up by its stable op id. An accepted-but-unresolved op is a
    durable fact, never 'missing'. Re-posting its id is handled idempotently."""
    _room_in_meeting(mid, room_id)
    row = db.q1("SELECT * FROM board_writes WHERE room_id=? AND client_op_id=?",
                (room_id, client_op_id))
    if row is None:
        raise Err(404, "该操作号在本房没有受理记录")
    u = user(uid_)
    if row["author_id"] != uid_ and u["role"] != "HOST":
        raise Err(403, "只能核查自己的操作号")
    return write_dict(row)


def board_list(mid: str, uid_: str, room_id: str) -> dict:
    room = _room_in_meeting(mid, room_id)
    u = user(uid_)
    if not can_see_board(room, u):
        raise Err(403, "讨论板仅对当前成员及主持人可见：你已离房，停止取新房内内容")
    rows = db.q("SELECT * FROM board_writes WHERE room_id=? ORDER BY created_at", (room_id,))
    return {
        "roomId": room_id,
        "roomStatus": room["status"],
        "writable": room["status"] == "OPEN" and _membership(room_id, uid_, "MEMBER") is not None,
        "writes": [write_dict(r) for r in rows],
    }


def my_history(uid_: str) -> list[dict]:
    """One's own past lines stay readable with their source room after leaving."""
    rows = db.q(
        "SELECT w.*, r.name AS room_name, r.status AS room_status FROM board_writes w "
        "JOIN breakout_rooms r ON r.id=w.room_id WHERE w.author_id=? ORDER BY w.created_at",
        (uid_,))
    return [{**write_dict(r), "roomName": r["room_name"], "roomStatus": r["room_status"]}
            for r in rows]


def write_dict(r, duplicated: bool = False) -> dict:
    return {
        "id": r["id"], "roomId": r["room_id"], "authorId": r["author_id"],
        "clientOpId": r["client_op_id"], "content": r["content"],
        "opStatus": r["op_status"], "failReason": r["fail_reason"],
        "createdRoomStatus": r["created_room_status"],
        "createdAt": r["created_at"], "resolvedAt": r["resolved_at"],
        "duplicated": duplicated,
    }


# ----------------------------------------------------------------- settlement
def settle_due(current: float | None = None) -> int:
    """Resolve due in-flight receipts. Runs on the 1s ticker; idempotent."""
    t = now() if current is None else current
    due = [(wid, s) for wid, s in _settlements.items() if s["at"] <= t]
    for wid, sched in due:
        _settlements.pop(wid, None)
        row = db.q1("SELECT * FROM board_writes WHERE id=?", (wid,))
        if row is None or row["op_status"] != "ACCEPTED":
            continue
        room = _room(row["room_id"])
        if sched["fail"]:
            db.ex("UPDATE board_writes SET op_status='FAILED', fail_reason=?, resolved_at=? "
                  "WHERE id=?", (sched["reason"], t, wid))
        else:
            db.ex("UPDATE board_writes SET op_status='SUCCEEDED', resolved_at=? WHERE id=?",
                  (t, wid))
            if room["status"] in ("SEALED", "CLOSED"):
                _maybe_supplement(room, t)
        from .events import publish

        db.commit()
        publish(room["meeting_id"], "board_settled",
                {"roomId": room["id"], "writeId": wid, "failed": sched["fail"]})
    return len(due)


def force_settle_all() -> int:
    """Test/demo hook: resolve every scheduled receipt immediately."""
    if not _settlements:
        return 0
    target = max(s["at"] for s in _settlements.values())
    return settle_due(target)


def pending_count(room_id: str) -> int:
    return db.q1("SELECT COUNT(*) AS c FROM board_writes WHERE room_id=? AND op_status='ACCEPTED'",
                 (room_id,))["c"]


# ------------------------------------------------------------------- summaries
def _effective_leader(room, uid_: str) -> bool:
    """Host-appointed LEADER, or host-appointed DEPUTY while leader is absent."""
    lead = db.q1("SELECT * FROM room_leadership WHERE room_id=? AND user_id=? AND status='ACTIVE'",
                 (room["id"], uid_))
    if lead is None:
        return False
    if lead["kind"] == "LEADER":
        return True
    active_leader = db.q1("SELECT * FROM room_leadership WHERE room_id=? AND kind='LEADER' "
                          "AND status='ACTIVE'", (room["id"],))
    if active_leader is None:
        return True
    lu = user(active_leader["user_id"])
    return lu is None or not lu["online"]


def _require_leader(room, uid_: str) -> None:
    if not _effective_leader(room, uid_):
        raise Err(403, "只有主持人指定的组负责人（或负责人掉线时的明确代办）可以定稿，成员不能夺权")


def add_summary_item(mid: str, uid_: str, room_id: str, text: str,
                     write_id: str | None = None) -> dict:
    room = _room_in_meeting(mid, room_id)
    _require_leader(room, uid_)
    if room["status"] != "OPEN":
        raise Err(409, "讨论房已封存，摘要不能再修改")
    label = (text or "").strip()[:500]
    if not label:
        raise Err(400, "摘要内容不能为空")
    if write_id:
        w = db.q1("SELECT * FROM board_writes WHERE id=? AND room_id=?", (write_id, room_id))
        if w is None:
            raise Err(404, "引用的讨论条不存在")
    sid = uid("si")
    db.ex("INSERT INTO summary_items (id,room_id,write_id,text,publish,created_at) "
          "VALUES (?,?,?,?,0,?)", (sid, room_id, write_id, label, now()))
    _emit(mid, "breakout_changed", {"roomId": room_id, "kind": "summary_item"})
    return summary_dict(db.q1("SELECT * FROM summary_items WHERE id=?", (sid,)))


def decide_summary_item(mid: str, uid_: str, item_id: str, publish: bool) -> None:
    row = db.q1("SELECT * FROM summary_items WHERE id=?", (item_id,))
    if row is None:
        raise Err(404, "摘要条不存在")
    room = _room_in_meeting(mid, row["room_id"])
    _require_leader(room, uid_)
    if room["status"] != "OPEN":
        raise Err(409, "讨论房已封存，定稿决定不可更改")
    db.ex("UPDATE summary_items SET publish=?, decided_by=?, decided_at=? WHERE id=?",
          (1 if publish else 0, uid_, now(), item_id))
    _emit(mid, "breakout_changed", {"roomId": room["id"], "kind": "summary_decide",
                                    "publish": publish})


def summary_dict(r) -> dict:
    w = db.q1("SELECT client_op_id, op_status, fail_reason FROM board_writes WHERE id=?",
              (r["write_id"],)) if r["write_id"] else None
    return {
        "id": r["id"], "roomId": r["room_id"], "writeId": r["write_id"],
        "text": r["text"], "publish": bool(r["publish"]),
        "decidedBy": r["decided_by"], "decidedAt": r["decided_at"],
        "citation": ({"clientOpId": w["client_op_id"], "opStatus": w["op_status"],
                      "failReason": w["fail_reason"]} if w else None),
    }


def summary_list(mid: str, uid_: str, room_id: str) -> dict:
    room = _room_in_meeting(mid, room_id)
    u = user(uid_)
    if u["role"] != "HOST" and not _effective_leader(room, uid_) \
            and _membership(room_id, uid_, "MEMBER") is None:
        raise Err(403, "无权查看该房摘要工作区")
    items = db.q("SELECT * FROM summary_items WHERE room_id=? ORDER BY created_at", (room_id,))
    return {"roomId": room_id, "roomStatus": room["status"],
            "canFinalize": _effective_leader(room, uid_) and room["status"] == "OPEN",
            "items": [summary_dict(r) for r in items]}


# ------------------------------------------------------------- seal / close
def end_breakout_early(mid: str, host_id: str, room_id: str | None = None) -> None:
    """EARLY_RETURN: seal + draft + return members, without waiting on slow rooms."""
    m = meeting(mid)
    _require_host(m, host_id)
    rooms = [_room_in_meeting(mid, room_id)] if room_id else \
        db.q("SELECT * FROM breakout_rooms WHERE meeting_id=? AND status='OPEN'", (mid,))
    t = now()
    for room in rooms:
        if room["status"] != "OPEN":
            continue
        db.ex("UPDATE breakout_rooms SET status='SEALED', sealed_at=? WHERE id=?", (t, room["id"]))
        _issue_deliverable(room["id"], "DRAFT", t)
        # Members return to the main hall immediately; the room keeps its records.
        db.ex("UPDATE room_membership SET status='LEFT', left_at=? WHERE room_id=? AND status IN "
              "('PENDING','MEMBER')", (t, room["id"]))
        db.ex("UPDATE breakout_rooms SET status='CLOSED', closed_at=? WHERE id=?",
              (t, room["id"]))
        from .events import publish

        db.commit()
        publish(mid, "breakout_closed", {"roomId": room["id"], "mode": RETURN_MODE})


def _prior_item_ids(room_id: str) -> list[str]:
    ids: list[str] = []
    for d in db.q("SELECT item_ids FROM room_deliverables WHERE room_id=?", (room_id,)):
        ids.extend(json.loads(d["item_ids"]))
    return ids


def _published_eligible_items(room_id: str):
    """Published summary items whose cited write (if any) is durably SUCCEEDED.

    A citation still ACCEPTED (receipt in flight) is excluded — the draft must
    not claim it; a FAILED citation is excluded forever and its reason is kept
    on the write rather than fabricated into content.
    """
    items = db.q("SELECT * FROM summary_items WHERE room_id=? AND publish=1 ORDER BY created_at",
                 (room_id,))
    eligible, pending, failed = [], [], []
    for it in items:
        if not it["write_id"]:
            eligible.append(it)
            continue
        w = db.q1("SELECT * FROM board_writes WHERE id=?", (it["write_id"],))
        if w is None:
            continue
        if w["op_status"] == "SUCCEEDED":
            eligible.append(it)
        elif w["op_status"] == "ACCEPTED":
            pending.append(it)
        else:
            failed.append(it)
    return eligible, pending, failed


def _issue_deliverable(room_id: str, kind: str, t: float) -> dict | None:
    prior_seq = db.q1("SELECT seq FROM room_deliverables WHERE room_id=? ORDER BY seq DESC LIMIT 1",
                      (room_id,))
    seq = (prior_seq["seq"] + 1) if prior_seq else 1
    prior_ids = set(_prior_item_ids(room_id))
    eligible, _pending, _failed = _published_eligible_items(room_id)
    new_items = [it for it in eligible if it["id"] not in prior_ids]
    if kind == "DRAFT":
        chosen = eligible  # everything durable at seal time
        note = "封存时初稿：仅含负责人批准且引用已成功的摘要；在途受理继续按原操作号核查，不预填完成标记"
    else:
        chosen = new_items
        if not chosen:
            return None
        note = "迟到回执核查成功后的补充稿：差异条目标记如下，初稿未被替换，也未被宣称完整"
    item_ids = [it["id"] for it in chosen]
    diff_write_ids = [it["write_id"] for it in chosen if it["write_id"]]
    did = uid("d")
    db.ex("INSERT INTO room_deliverables (id,room_id,meeting_id,kind,seq,status,pending_accepted,"
          "failed_count,diff_added,diff_write_ids,item_ids,note,created_at) "
          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
          (did, room_id, _room(room_id)["meeting_id"], kind, seq, "ISSUED",
           pending_count(room_id), _failed_count(room_id),
           json.dumps(item_ids), json.dumps(diff_write_ids), json.dumps(item_ids), note, t))
    return did


def _maybe_supplement(room, t: float) -> None:
    has_draft = db.q1("SELECT id FROM room_deliverables WHERE room_id=? AND kind='DRAFT'",
                      (room["id"],))
    if has_draft is None:
        return
    prior_ids = set(_prior_item_ids(room["id"]))
    eligible, _pending, _failed = _published_eligible_items(room["id"])
    if not any(it["id"] not in prior_ids for it in eligible):
        return
    _issue_deliverable(room["id"], "SUPPLEMENT", t)


def _failed_count(room_id: str) -> int:
    return db.q1("SELECT COUNT(*) AS c FROM board_writes WHERE room_id=? AND op_status='FAILED'",
                 (room_id,))["c"]


# ------------------------------------------------------------------ serializers
def leadership_view(room_id: str) -> list[dict]:
    return [
        {"id": r["id"], "userId": r["user_id"], "kind": r["kind"],
         "grantedBy": r["granted_by"], "status": r["status"], "createdAt": r["created_at"],
         "endedAt": r["ended_at"]}
        for r in db.q("SELECT * FROM room_leadership WHERE room_id=? ORDER BY created_at",
                      (room_id,))
    ]


def room_dict(room_id: str, viewer_id: str | None = None) -> dict:
    r = _room(room_id)
    members = db.q("SELECT rm.*, u.name AS user_name, u.online AS online FROM room_membership rm "
                   "JOIN users u ON u.id=rm.user_id WHERE rm.room_id=? ORDER BY rm.invited_at",
                   (room_id,))
    deputy = db.q1("SELECT user_id FROM room_leadership WHERE room_id=? AND kind='DEPUTY' "
                   "AND status='ACTIVE'", (room_id,))
    my_status = None
    for ms in members:
        if ms["user_id"] == viewer_id:
            my_status = ms["status"]
    return {
        "id": r["id"], "name": r["name"], "status": r["status"],
        "leaderId": r["leader_user_id"],
        "deputyId": deputy["user_id"] if deputy else None,
        "createdAt": r["created_at"], "sealedAt": r["sealed_at"],
        "closedAt": r["closed_at"], "revokedAt": r["revoked_at"],
        "memberCount": sum(1 for ms in members if ms["status"] == "MEMBER"),
        "pendingCount": sum(1 for ms in members if ms["status"] == "PENDING"),
        "pendingAccepted": pending_count(room_id),
        "myMembership": my_status,
        "members": [
            {"userId": ms["user_id"], "name": ms["user_name"], "status": ms["status"],
             "online": bool(ms["online"]), "invitedAt": ms["invited_at"],
             "confirmedAt": ms["confirmed_at"]}
            for ms in members
        ],
        "leadership": leadership_view(room_id),
    }


def rooms_snapshot(mid: str, viewer_id: str) -> list[dict]:
    rows = db.q("SELECT id FROM breakout_rooms WHERE meeting_id=? ORDER BY created_at", (mid,))
    return [room_dict(r["id"], viewer_id) for r in rows]


def _frozen_item(item_id: str, is_host: bool) -> dict | None:
    it = db.q1("SELECT * FROM summary_items WHERE id=?", (item_id,))
    if it is None:
        return None
    d = summary_dict(it)
    if d["citation"] and d["citation"]["opStatus"] == "FAILED" and not is_host:
        d["citation"]["failReason"] = "该引用条最终失败，原因仅主持人可见"
    return d


def main_hall_view(mid: str, viewer) -> dict:
    is_host = viewer["role"] == "HOST"
    rooms = db.q("SELECT * FROM breakout_rooms WHERE meeting_id=? ORDER BY created_at", (mid,))
    result = []
    for r in rooms:
        deliv_rows = db.q("SELECT * FROM room_deliverables WHERE room_id=? ORDER BY seq", (r["id"],))
        failed = db.q("SELECT * FROM board_writes WHERE room_id=? AND op_status='FAILED'", (r["id"],))
        result.append({
            "roomId": r["id"], "roomName": r["name"], "roomStatus": r["status"],
            "pendingAccepted": pending_count(r["id"]),
            "failedCount": len(failed),
            "failures": (
                [{"clientOpId": f["client_op_id"], "reason": f["fail_reason"],
                  "cited": bool(db.q1("SELECT 1 FROM summary_items WHERE write_id=? AND publish=1",
                                      (f["id"],)))}
                 for f in failed] if is_host else
                [{"clientOpId": f["client_op_id"], "reason": None,
                  "cited": bool(db.q1("SELECT 1 FROM summary_items WHERE write_id=? AND publish=1",
                                      (f["id"],)))} for f in failed]
            ),
            "deliverables": [
                {"id": d["id"], "kind": d["kind"], "seq": d["seq"], "status": d["status"],
                 "createdAt": d["created_at"], "pendingAccepted": d["pending_accepted"],
                 "failedCount": d["failed_count"], "note": d["note"],
                 "diffAdded": json.loads(d["diff_added"]),
                 "diffWriteIds": json.loads(d["diff_write_ids"]),
                 "items": [x for x in (_frozen_item(i, is_host)
                                       for i in json.loads(d["item_ids"])) if x is not None]}
                for d in deliv_rows
            ],
        })
    return {"returnMode": RETURN_MODE, "rooms": result}
