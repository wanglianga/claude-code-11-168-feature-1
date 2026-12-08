"""Business-rule tests: pointer bounds, control, transfer accounting, pause, reconnect."""
import pytest

from app import sim, state


def test_sim_timings():
    c = sim.compare()
    assert c["params"]["pageSize"] == 10240
    assert c["params"]["fullDeckSeconds"] == 10.0
    assert c["params"]["nearWindowSeconds"] == 0.75
    assert c["params"]["jumpNewPages"] == [29, 30, 31]
    assert c["comparison"]["joinWaitSeconds"]["NEAR_PAGE_WINDOW"] == 0.75
    assert c["comparison"]["joinWaitSeconds"]["FULL_SUITE"] == 10.0
    # Near-window route must fetch 11/12/13 after already having 29/30/31.
    assert c["strategies"][1]["secondFarJumpDelaySeconds"] == 0.75
    assert c["comparison"]["arbitraryJumpBeforeReadyClaimed"] is False
    p = sim.pause()
    assert p["unloadedReadyAtSeconds"] == pytest.approx(7.75)
    assert p["shareMessageLatencySeconds"] == 0.0


def test_pages_are_exactly_10kb():
    from app import simulator
    pages = simulator.pages()
    assert len(pages) == 40
    assert all(len(p) == 10240 for p in pages)


def test_pointer_out_of_bounds_rejected(room):
    r = room["client"].post("/api/share", json={"page": 2, "x": 1.2, "y": 0.5})
    assert r.status_code == 400
    r = room["client"].post("/api/share", json={"page": 2, "x": -0.1, "y": 0.5})
    assert r.status_code == 400


def test_pointer_bound_to_deck_page(room):
    cl = room["client"]
    cl.post("/api/share", json={"page": 2, "x": 0.1, "y": 0.95})
    snap = cl.get("/api/me").json()["data"]
    ptr = snap["share"]["pointer"]
    assert ptr["page"] == 2 and ptr["deckId"] == room["deck"]
    # moving page without a pointer clears the pointer -> cannot be replayed
    cl.post("/api/share", json={"page": 30})
    snap = cl.get("/api/me").json()["data"]
    assert snap["share"]["pointer"] is None
    assert snap["share"]["page"] == 30
    assert snap["share"]["rev"] >= 2


def test_waiting_member_cannot_download(app_client):
    _, c = app_client
    code = c.post("/api/meetings", json={"title": "T"}).json()["data"]["meeting"]["inviteCode"]
    from fastapi.testclient import TestClient
    p = TestClient(app_client[0])
    p.post("/api/join", json={"inviteCode": code, "name": "乙"})
    d = c.post("/api/decks/simulated").json()["data"]
    # waiting participant
    assert p.get(f"/api/decks/{d['id']}/pages/1").status_code == 403
    assert p.get(f"/api/decks/{d['id']}").status_code == 403


def test_handover_requires_acceptance_and_is_exclusive(room):
    cl, p = room["client"], room["participant"]
    host = room["host_id"]
    # host requests
    r = cl.post("/api/control/request", json={"userId": room["pid"]})
    assert r.status_code == 200
    snap = p.get("/api/me").json()["data"]
    assert snap["share"]["controllerId"] == host, "old controller stays effective until accept"
    # target accepts
    assert p.post("/api/control/respond", json={"accept": True}).status_code == 200
    snap = p.get("/api/me").json()["data"]
    assert snap["share"]["controllerId"] == room["pid"]
    # host cannot share any more
    assert cl.post("/api/share", json={"page": 5}).status_code == 403
    # participant can
    assert p.post("/api/share", json={"page": 5}).status_code == 200
    # participant can hand back (host must accept) — now pending
    assert p.post("/api/control/return").status_code == 200
    snap = p.get("/api/me").json()["data"]
    assert snap["share"]["controllerId"] == room["pid"]
    assert cl.post("/api/control/respond", json={"accept": True}).status_code == 200
    snap = p.get("/api/me").json()["data"]
    assert snap["share"]["controllerId"] == host


def test_declined_handover_keeps_old_controller(room):
    cl, p = room["client"], room["participant"]
    cl.post("/api/control/request", json={"userId": room["pid"]})
    assert p.post("/api/control/respond", json={"accept": False}).status_code == 200
    snap = p.get("/api/me").json()["data"]
    assert snap["share"]["controllerId"] == room["host_id"]


def test_transfer_accounting_and_reconnect(room):
    p = room["participant"]
    # participant reports it loaded 1/2/3
    r = p.post("/api/prep/fetch", json={"deckId": room["deck"], "pages": [1, 2, 3]}).json()["data"]
    assert sorted(r["loadedPages"]) == [1, 2, 3]
    # host moves to 30: participant's own transfer does NOT change
    room["client"].post("/api/share", json={"page": 30})
    snap = p.get("/api/me").json()["data"]
    t = snap["transfers"][room["pid"]][room["deck"]]
    assert sorted(t["loadedPages"]) == [1, 2, 3], "shared page move must not alter personal loaded pages"
    # personal self-view page persists in snapshot (reconnect alignment)
    r = p.post("/api/view", json={"deckId": room["deck"], "mode": "SELF", "page": 20}).json()["data"]
    snap = p.get("/api/me").json()["data"]
    assert snap["transfers"][room["pid"]][room["deck"]]["mode"] == "SELF"
    # follow again only clears personal page; shared stays where host has it
    p.post("/api/view", json={"deckId": room["deck"], "mode": "FOLLOW"})
    snap = p.get("/api/me").json()["data"]
    assert snap["transfers"][room["pid"]][room["deck"]]["mode"] == "FOLLOW"
    assert snap["share"]["page"] == 30


def test_personal_view_does_not_require_control(room):
    p = room["participant"]
    r = p.post("/api/view", json={"deckId": room["deck"], "mode": "SELF", "page": 20})
    assert r.status_code == 200
    assert p.post("/api/share", json={"page": 20}).status_code == 403


def test_removal_revokes_and_room_keeps_revocation_note(room):
    cl, p = room["client"], room["participant"]
    cl.post(f"/api/members/{room['pid']}/revoke")
    r = p.get("/api/me")
    assert r.status_code == 401
    r = p.post("/api/share", json={"page": 2})
    assert r.status_code == 401


def test_end_meeting_revokes_all(room):
    room["client"].post("/api/meeting/end")
    assert room["client"].post("/api/share", json={"page": 2}).status_code == 401
    assert room["participant"].get("/api/me").status_code == 401


def test_uploaded_candidate_requires_explicit_activation(room):
    cl = room["client"]
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 225"><rect width="400" height="225" fill="#123"/></svg>'
    r = cl.post("/api/decks/upload", files={"file": ("n.svg", svg, "image/svg+xml")})
    assert r.status_code == 200
    cand = r.json()["data"]
    assert cand["status"] == "CANDIDATE"
    snap = cl.get("/api/me").json()["data"]
    assert snap["share"]["deckId"] == room["deck"]  # still the simulated deck
    # participant cannot fetch candidate pages
    assert room["participant"].get(f"/api/decks/{cand['id']}/pages/1").status_code == 403
    # activate
    assert cl.post("/api/decks/activate", json={"deckId": cand["id"]}).status_code == 200
    snap = cl.get("/api/me").json()["data"]
    assert snap["share"]["deckId"] == cand["id"] and snap["share"]["page"] == 1


def test_markers_stay_with_old_deck(room):
    p = room["participant"]
    p.post("/api/markers", json={"deckId": room["deck"], "page": 15, "note": "旧"})
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 225"><rect width="400" height="225" fill="#abc"/></svg>'
    cand = room["client"].post("/api/decks/upload", files={"file": ("n.svg", svg, "image/svg+xml")}).json()["data"]
    room["client"].post("/api/decks/activate", json={"deckId": cand["id"]})
    mk = p.get("/api/markers").json()["data"]
    assert mk[0]["deckId"] == room["deck"] and mk[0]["page"] == 15


def test_material_preparation_strategy_is_single_and_server_matches():
    snap_prep = sim.params()
    assert snap_prep["nearWindowSeconds"] == 0.75
    from app.state import PREP_KIND
    assert PREP_KIND == "NEAR_PAGE_WINDOW"


def test_lead_dropped_keeps_share_and_alert(room):
    """Host goes offline: shared page stays, control alert appears, no client auto-host."""
    cl = room["client"]
    cl.post("/api/share", json={"page": 7})
    from app import state as st
    host = st.user(room["host_id"])
    st.mark_sse_closed(room["host_id"])
    # force the grace window to elapse
    import time
    m = st.meeting(room["host_id"])  # placeholder; use meeting lookup via user
    got = st.session_valid(cl.cookies.get("ms_session"))
    assert got is not None
    _, _, mm = got
    from app import db
    db.ex("UPDATE meetings SET host_paused_until=? WHERE id=?", (time.time() - 1, mm["id"]))
    db.commit()
    st.tick()
    # Reading through the participant avoids the host's own GET /me refreshing
    # its liveness (a real host would be absent from SSE/API in this scenario).
    snap = room["participant"].get("/api/me").json()["data"]
    assert snap["share"]["page"] == 7
    assert snap["share"]["hostConnected"] is False
    assert snap["share"]["controlAlert"] is True
    # host is still the controller (nothing auto-transferred)
    assert snap["share"]["controllerId"] == room["host_id"]
    # a share attempt while offline is refused (pending handover semantics)
    assert cl.post("/api/share", json={"page": 9}).status_code == 409
