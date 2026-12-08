"""Breakout-room convergence protocol (EARLY_RETURN) business-rule tests.

Covers the whole close-out contract:
  * room creation/invite/confirm and exactly-one-room ownership;
  * two rooms racing for the same member; move-vs-submit at the same instant;
  * private board visibility, leaving, own-history sourcing;
  * idempotent stable op ids, receipt-loss lookup, no duplicate lines;
  * post-close new writes refused on every path; accepted-but-unresolved ops
    survive (20 s late success -> diff-marked supplement; terminal failure keeps
    its reason, never fabricates content);
  * leader-only finalization, host-appointed deputy provenance, no seizure;
  * unpublished summaries stay room-restricted; main hall sees approved items
    plus pending/supplement status only;
  * revoking a room retains accepted facts; stale room links are revisit-safe.
"""
import pytest
from fastapi.testclient import TestClient

from app import breakout


# --------------------------------------------------------------------- helpers
@pytest.fixture()
def bo(app_client):
    _, host = app_client
    code = host.post("/api/meetings", json={"title": "分组会"}).json()["data"]["meeting"]["inviteCode"]

    def join(name):
        c = TestClient(app_client[0])
        c.post("/api/join", json={"inviteCode": code, "name": name})
        uid_ = c.get("/api/me").json()["data"]["me"]["id"]
        host.post(f"/api/members/{uid_}/approve")
        return {"client": c, "id": uid_, "name": name}

    people = [join(n) for n in ("甲", "乙", "丙", "丁", "戊", "己")]
    return {"host": host, "people": people,
            "by_id": {p["id"]: p for p in people}}


def room_id(host, name, leader):
    return host.post("/api/breakout/rooms",
                     json={"name": name, "leaderUserId": leader}).json()["data"]["id"]


def confirm(person, rid):
    return person["client"].post(f"/api/breakout/rooms/{rid}/invite/respond",
                                 json={"accept": True})


def setup_three_rooms(bo):
    host, ppl = bo["host"], bo["people"]
    r1 = room_id(host, "一房", ppl[0]["id"])
    r2 = room_id(host, "二房", ppl[2]["id"])
    r3 = room_id(host, "三房", ppl[4]["id"])
    host.post(f"/api/breakout/rooms/{r1}/invite", json={"userIds": [ppl[0]["id"], ppl[1]["id"]]})
    host.post(f"/api/breakout/rooms/{r2}/invite", json={"userIds": [ppl[2]["id"], ppl[3]["id"]]})
    host.post(f"/api/breakout/rooms/{r3}/invite", json={"userIds": [ppl[4]["id"], ppl[5]["id"]]})
    for p, rid in [(ppl[0], r1), (ppl[1], r1), (ppl[2], r2),
                   (ppl[3], r2), (ppl[4], r3), (ppl[5], r3)]:
        assert confirm(p, rid).status_code == 200
    return r1, r2, r3


def post(person, rid, op, content, **kw):
    body = {"clientOpId": op, "content": content, **kw}
    return person["client"].post(f"/api/breakout/rooms/{rid}/board", json=body)


# ----------------------------------------------------------- room lifecycle
def test_host_creates_room_and_appoints_leader(bo):
    host, p = bo["host"], bo["people"][0]
    rid = room_id(host, "讨论房 A", p["id"])
    snap = host.get("/api/breakout/rooms").json()["data"]
    room = next(r for r in snap["rooms"] if r["id"] == rid)
    assert room["leaderId"] == p["id"]
    lead = room["leadership"][0]
    assert lead["kind"] == "LEADER" and lead["grantedBy"] == host.get("/api/me").json()["data"]["me"]["id"]


def test_non_host_cannot_create_room(bo):
    r = bo["people"][0]["client"].post("/api/breakout/rooms", json={"name": "X"})
    assert r.status_code == 403


def test_unconfirmed_invite_keeps_old_room_ownership(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, _ = setup_three_rooms(bo)
    # 乙 currently belongs to room 1
    assert ppl[1]["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] == r1
    # host invites 乙 to room 2 but 乙 has not confirmed
    host.post(f"/api/breakout/rooms/{r2}/invite", json={"userIds": [ppl[1]["id"]]})
    assert ppl[1]["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] == r1


def test_two_rooms_race_for_same_member_only_one_wins(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, _ = setup_three_rooms(bo)
    b = ppl[1]
    # both rooms invite 乙; room 1 already confirmed, room 2 pending
    host.post(f"/api/breakout/rooms/{r2}/invite", json={"userIds": [b["id"]]})
    # 乙 cannot write room 2's board before confirming
    assert post(b, r2, "noop", "x").status_code == 403
    # confirming room 2 atomically leaves room 1 and voids the old membership
    assert confirm(b, r2).status_code == 200
    assert b["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] == r2
    # exactly one MEMBER row exists for 乙
    from app import db
    members = db.q("SELECT * FROM room_membership WHERE user_id=? AND status='MEMBER'", (b["id"],))
    assert len(members) == 1 and members[0]["room_id"] == r2
    # 乙 can no longer write the old room's board
    assert post(b, r1, "old", "x").status_code == 403


def test_decline_invite_keeps_current_room(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, _ = setup_three_rooms(bo)
    host.post(f"/api/breakout/rooms/{r2}/invite", json={"userIds": [ppl[0]["id"]]})
    r = ppl[0]["client"].post(f"/api/breakout/rooms/{r2}/invite/respond", json={"accept": False})
    assert r.status_code == 200
    assert ppl[0]["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] == r1


def test_voluntary_leave_returns_to_main_and_revokes_leadership(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    leader = ppl[0]
    leader["client"].post(f"/api/breakout/rooms/{r1}/leave")
    assert leader["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] is None
    from app import db
    active = db.q1("SELECT * FROM room_leadership WHERE room_id=? AND status='ACTIVE'", (r1,))
    assert active is None  # walking leader cannot keep authority


# ------------------------------------------------------------- board privacy
def test_board_visible_only_to_members_and_host(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, _ = setup_three_rooms(bo)
    post(ppl[0], r1, "o1", "房内私密")
    # same-room member can read
    assert ppl[1]["client"].get(f"/api/breakout/rooms/{r1}/board").status_code == 200
    # host explicitly has access to every board
    assert host.get(f"/api/breakout/rooms/{r1}/board").status_code == 200
    # a member of room 2 cannot read room 1's board
    assert ppl[2]["client"].get(f"/api/breakout/rooms/{r1}/board").status_code == 403


def test_leaving_stops_new_content_but_keeps_own_history_with_source(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    b = ppl[1]
    w = post(b, r1, "mine", "我的发言").json()["data"]
    b["client"].post(f"/api/breakout/rooms/{r1}/leave")
    # no new board content after leaving
    assert b["client"].get(f"/api/breakout/rooms/{r1}/board").status_code == 403
    # own past line remains, carrying its source room
    hist = b["client"].get("/api/breakout/my-history").json()["data"]
    assert any(h["id"] == w["id"] and h["roomId"] == r1 for h in hist)


def test_moving_room_does_not_carry_other_rooms_material(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, _ = setup_three_rooms(bo)
    b = ppl[1]
    post(b, r1, "secret", "一房材料")
    host.post(f"/api/breakout/rooms/{r2}/invite", json={"userIds": [b["id"]]})
    confirm(b, r2)
    board_r2 = b["client"].get(f"/api/breakout/rooms/{r2}/board").json()["data"]["writes"]
    assert all("一房材料" not in x["content"] for x in board_r2)


# ------------------------------------------------- idempotency / receipt loss
def test_repost_same_op_id_never_duplicates(bo):
    _, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    first = post(ppl[0], r1, "dup", "内容").json()["data"]
    second = post(ppl[0], r1, "dup", "内容").json()["data"]
    assert second["duplicated"] is True and second["id"] == first["id"]
    rows = ppl[0]["client"].get(f"/api/breakout/rooms/{r1}/board").json()["data"]["writes"]
    assert len([x for x in rows if x["clientOpId"] == "dup"]) == 1


def test_accepted_unknown_after_close_is_looked_up_not_dropped(bo):
    _, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    w = post(ppl[0], r1, "inflight", "在途", settleAfter=20).json()["data"]
    assert w["opStatus"] == "ACCEPTED"
    bo["host"].post("/api/breakout/end-all")
    # the receipt was "lost": verify by stable op id -> still a durable fact
    v = ppl[0]["client"].post(f"/api/breakout/rooms/{r1}/board/verify",
                              json={"clientOpId": "inflight"}).json()["data"]
    assert v["opStatus"] == "ACCEPTED" and v["id"] == w["id"]


def test_post_close_new_writes_refused_both_paths(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    # an op accepted before closing
    pre = post(ppl[1], r1, "pre-op", "关房前已受理")
    assert pre.status_code == 200
    host.post("/api/breakout/end-all")
    # a brand-new write after close is refused on every path
    assert post(ppl[0], r1, "late-new", "关房后新写").status_code == 409
    # re-transmitting the pre-close op id stays idempotent (same row, no dup,
    # and NOT rejected as a new write)
    replay = post(ppl[1], r1, "pre-op", "关房前已受理").json()["data"]
    assert replay["duplicated"] is True and replay["id"] == pre.json()["data"]["id"]


# ------------------------------------------------------------- 20s convergence
def test_early_return_three_rooms_four_deliverables_with_diff(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, r3 = setup_three_rooms(bo)
    # rooms 1 & 2 complete normally with approved summaries
    for rid, leader, op in ((r1, ppl[0], "a"), (r2, ppl[2], "c")):
        w = post(leader, rid, op, f"{rid} 意见").json()["data"]
        si = leader["client"].post(f"/api/breakout/rooms/{rid}/summary",
                                   json={"text": f"{rid} 摘要", "writeId": w["id"]}).json()["data"]["id"]
        leader["client"].post(f"/api/breakout/summary/{si}/decide", json={"publish": True})
    # room 3: one write accepted before close, receipt returns 20 s later
    late = post(ppl[5], r3, "late", "三房迟到意见", settleAfter=20).json()["data"]
    si = ppl[4]["client"].post(f"/api/breakout/rooms/{r3}/summary",
                               json={"text": "三房含迟到摘要", "writeId": late["id"]}).json()["data"]["id"]
    ppl[4]["client"].post(f"/api/breakout/summary/{si}/decide", json={"publish": True})

    host.post("/api/breakout/end-all")
    hall = {x["roomId"]: x for x in host.get("/api/breakout/main-hall").json()["data"]["rooms"]}
    # t=0: three drafts, everyone already back in main hall
    assert all(len(hall[r]["deliverables"]) == 1 for r in (r1, r2, r3))
    assert hall[r3]["pendingAccepted"] == 1
    assert all(p["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] is None
               for p in ppl)
    # the pending-cited summary is NOT in room 3's draft (no fake completeness)
    assert all(i["text"] != "三房含迟到摘要" for i in hall[r3]["deliverables"][0]["items"])

    # t=20s: late receipt succeeds -> one extra supplement for room 3 only
    assert breakout.force_settle_all() == 1
    hall = {x["roomId"]: x for x in host.get("/api/breakout/main-hall").json()["data"]["rooms"]}
    total = sum(len(x["deliverables"]) for x in hall.values())
    assert total == 4
    kinds = [d["kind"] for d in hall[r3]["deliverables"]]
    assert kinds == ["DRAFT", "SUPPLEMENT"]
    supp = hall[r3]["deliverables"][1]
    assert supp["diffWriteIds"] == [late["id"]] and supp["diffAdded"] == [si]
    assert any(i["text"] == "三房含迟到摘要" for i in supp["items"])
    assert hall[r3]["pendingAccepted"] == 0


def test_terminal_failure_keeps_reason_and_never_fabricates(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    fw = post(ppl[0], r1, "fail", "最终失败", failAfter=5).json()["data"]
    si = ppl[0]["client"].post(f"/api/breakout/rooms/{r1}/summary",
                               json={"text": "引用失败条", "writeId": fw["id"]}).json()["data"]["id"]
    ppl[0]["client"].post(f"/api/breakout/summary/{si}/decide", json={"publish": True})
    host.post("/api/breakout/end-all")
    breakout.force_settle_all()
    room = next(x for x in host.get("/api/breakout/main-hall").json()["data"]["rooms"]
                if x["roomId"] == r1)
    # no supplement is invented; the failed citation stays out
    assert all(d["kind"] == "DRAFT" for d in room["deliverables"])
    assert all(i["text"] != "引用失败条" for d in room["deliverables"] for i in d["items"])
    assert room["failedCount"] == 1 and room["failures"][0]["reason"] is not None
    # the write itself retains FAILED + reason
    v = ppl[0]["client"].post(f"/api/breakout/rooms/{r1}/board/verify",
                              json={"clientOpId": "fail"}).json()["data"]
    assert v["opStatus"] == "FAILED" and v["failReason"]


# ------------------------------------------------------- leadership & approval
def test_only_leader_can_finalize_and_deputy_needs_host_provenance(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    # ordinary member cannot seize finalization
    assert ppl[1]["client"].post(f"/api/breakout/rooms/{r1}/summary",
                                 json={"text": "夺权"}).status_code == 403
    # host appoints 乙 as deputy
    r = host.post(f"/api/breakout/rooms/{r1}/designate",
                  json={"userId": ppl[1]["id"], "kind": "DEPUTY"})
    assert r.status_code == 200
    # while leader 甲 is online, deputy still cannot finalize
    assert ppl[1]["client"].post(f"/api/breakout/rooms/{r1}/summary",
                                 json={"text": "代办尝试"}).status_code == 403
    # leader goes offline -> host-appointed deputy now acts, with provenance
    from app import state
    state.mark_sse_closed(ppl[0]["id"])
    state.tick()
    resp = ppl[1]["client"].post(f"/api/breakout/rooms/{r1}/summary",
                                 json={"text": "代办定稿"})
    assert resp.status_code == 200 and resp.json()["data"]["text"] == "代办定稿"
    from app import db
    dep = db.q1("SELECT * FROM room_leadership WHERE room_id=? AND kind='DEPUTY' AND status='ACTIVE'",
                (r1,))
    assert dep["granted_by"] == host.get("/api/me").json()["data"]["me"]["id"]


def test_unpublished_summary_never_reaches_main_hall(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    w = post(ppl[0], r1, "pub", "公开依据").json()["data"]
    yes = ppl[0]["client"].post(f"/api/breakout/rooms/{r1}/summary",
                                json={"text": "获准摘要", "writeId": w["id"]}).json()["data"]["id"]
    no = ppl[0]["client"].post(f"/api/breakout/rooms/{r1}/summary",
                               json={"text": "拒绝公开的段"}).json()["data"]["id"]
    ppl[0]["client"].post(f"/api/breakout/summary/{yes}/decide", json={"publish": True})
    ppl[0]["client"].post(f"/api/breakout/summary/{no}/decide", json={"publish": False})
    host.post("/api/breakout/end-all")
    room = next(x for x in host.get("/api/breakout/main-hall").json()["data"]["rooms"]
                if x["roomId"] == r1)
    texts = [i["text"] for d in room["deliverables"] for i in d["items"]]
    assert "获准摘要" in texts and "拒绝公开的段" not in texts
    # the rejected line still exists as a room-restricted record
    ws = ppl[0]["client"].get(f"/api/breakout/rooms/{r1}/summary").json()["data"]["items"]
    assert any(i["text"] == "拒绝公开的段" and i["publish"] is False for i in ws)


# ------------------------------------------------------------ move vs submit
def test_move_and_submit_same_instant_room_switch_is_atomic(bo):
    host, ppl = bo["host"], bo["people"]
    r1, r2, _ = setup_three_rooms(bo)
    b = ppl[1]
    # an invite to room 2 is pending while 乙 still owns room 1 and posts there
    host.post(f"/api/breakout/rooms/{r2}/invite", json={"userIds": [b["id"]]})
    before = post(b, r1, "before-move", "移房前在一房").json()["data"]
    assert before["roomId"] == r1
    # the move commits atomically; an immediate post to room 1 is now rejected
    confirm(b, r2)
    assert post(b, r1, "after-move", "移房后写一房").status_code == 403
    assert post(b, r2, "after-move2", "移房后写二房").status_code == 200


# ------------------------------------------------------------ revoke retention
def test_revoked_room_keeps_accepted_facts(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    w = post(ppl[0], r1, "kept", "撤销房仍保留").json()["data"]
    host.post(f"/api/breakout/rooms/{r1}/revoke")
    from app import db
    room = db.q1("SELECT * FROM breakout_rooms WHERE id=?", (r1,))
    assert room["status"] == "REVOKED"
    # the accepted write fact is retained, not destroyed
    kept = db.q1("SELECT * FROM board_writes WHERE id=?", (w["id"],))
    assert kept is not None and kept["content"] == "撤销房仍保留"
    # members are released back to main
    assert ppl[0]["client"].get("/api/me").json()["data"]["breakout"]["myRoomId"] is None
    # a stale room link is revisit-safe: board reads report the revoked status politely
    r = ppl[0]["client"].get(f"/api/breakout/rooms/{r1}/board")
    assert r.status_code == 403


def test_main_hall_shows_only_approved_summaries_with_pending_status(bo):
    host, ppl = bo["host"], bo["people"]
    r1, _, _ = setup_three_rooms(bo)
    post(ppl[0], r1, "z", "在途", settleAfter=20)
    view = host.get("/api/breakout/main-hall").json()["data"]
    room = next(x for x in view["rooms"] if x["roomId"] == r1)
    assert view["returnMode"] == "EARLY_RETURN"
    assert room["pendingAccepted"] == 1 and room["deliverables"] == []
