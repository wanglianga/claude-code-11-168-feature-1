import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from app import db, state, sim  # noqa: E402


@pytest.fixture()
def app_client(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app

    db_path = tmp_path / "test.db"
    app = create_app(str(db_path), reset=True)
    with TestClient(app) as client:
        yield app, client


@pytest.fixture()
def room(app_client):
    """Set up a meeting with host, admitted participant, simulated deck."""
    _, c = app_client
    r = c.post("/api/meetings", json={"title": "T"})
    code = r.json()["data"]["meeting"]["inviteCode"]
    from fastapi.testclient import TestClient
    p = TestClient(app_client[0])
    p.post("/api/join", json={"inviteCode": code, "name": "甲"})
    me = p.get("/api/me").json()["data"]
    pid = me["me"]["id"]
    c.post(f"/api/members/{pid}/approve")
    d = c.post("/api/decks/simulated").json()["data"]
    return {"client": c, "participant": p, "code": code, "deck": d["id"],
            "pid": pid, "host_id": c.get("/api/me").json()["data"]["me"]["id"]}
