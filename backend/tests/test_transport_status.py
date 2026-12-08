"""Transport page semantics: shared messages survive a 2 s material pause,
already-loaded pages remain viewable, missing pages wait; cancel != leave."""
from app import sim, state


def test_pause_scenario_constants():
    p = sim.pause(2.0, 5.0)
    assert p["shareMessageLatencySeconds"] == 0.0
    assert p["loadedPagesVisibleDuringPause"] is True
    assert p["unloadedPagesMustWait"] is True
    assert p["unloadedReadyAtSeconds"] == 7.75       # 5 + 0.75 + 2
    assert p["cancelDoesNotLeaveMeeting"] is True


def test_cancel_keeps_session_and_visibility(room):
    p = room["participant"]
    p.post("/api/prep/fetch", json={"deckId": room["deck"], "pages": [1, 2, 3]})
    r = p.post("/api/prep/cancel", json={"deckId": room["deck"], "pages": []})
    assert r.status_code == 200
    t = r.json()["data"]
    assert t["cancelled"] is True
    # still a valid, admitted member after cancelling a download
    me = p.get("/api/me").json()["data"]
    assert me["me"]["status"] == "ADMITTED"
    # loaded pages remain accounted
    assert sorted(me["transfers"][room["pid"]][room["deck"]]["loadedPages"]) == [1, 2, 3]


def test_reconnect_snapshot_restores_shared_state(room):
    room["client"].post("/api/share", json={"page": 30, "x": 0.9, "y": 0.9})
    # simulate reconnect: fresh client with the same cookie
    from fastapi.testclient import TestClient
    p2 = TestClient(room["participant"].app)
    p2.cookies = room["participant"].cookies
    snap = p2.get("/api/me").json()["data"]
    assert snap["share"]["page"] == 30
    assert snap["share"]["pointer"]["page"] == 30
    assert snap["share"]["pointer"]["deckId"] == room["deck"]
    assert snap["share"]["controllerId"] == room["host_id"]
