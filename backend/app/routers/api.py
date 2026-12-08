"""HTTP API: cookie sessions, JSON state, raw page blobs, SSE live events."""
import json

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .. import events, state, db, sim
from .. import breakout
from ..state import Err
from ..state_helpers import now

COOKIE = "ms_session"
router = APIRouter(prefix="/api")


def ok(data=None):
    return {"ok": True, "data": data}


def run(fn, *args):
    try:
        return fn(*args)
    except Err as e:
        raise HTTPException(status_code=e.status, detail=e.message)


def auth(request: Request):
    sid = request.cookies.get(COOKIE)
    got = state.session_valid(sid) if sid else None
    if got is None:
        raise HTTPException(status_code=401, detail="会话无效：请重新加入，或该成员已被移出/会议已结束")
    return got


def set_cookie(resp: Response, sid: str):
    resp.set_cookie(COOKIE, sid, httponly=True, samesite="lax", max_age=12 * 3600, path="/")


def _deck(mid: str, deck_id: str, u, host_ok: bool = False):
    if u["status"] != "ADMITTED":
        raise HTTPException(status_code=403, detail="你仍在等待区，尚未获准入场")
    d = db.q1("SELECT * FROM decks WHERE id=? AND meeting_id=?", (deck_id, mid))
    if d is None:
        raise HTTPException(status_code=404, detail="资料套不存在")
    if d["status"] == "CANDIDATE" and not host_ok:
        raise HTTPException(status_code=403, detail="候选资料尚未正式切换，不可下载")
    return d


class CreateIn(BaseModel):
    title: str = Field(default="", max_length=120)


class JoinIn(BaseModel):
    inviteCode: str = Field(min_length=1, max_length=12)
    name: str = Field(default="", max_length=40)


class ShareIn(BaseModel):
    page: int
    x: float | None = None
    y: float | None = None


class TargetIn(BaseModel):
    userId: str


class AcceptIn(BaseModel):
    accept: bool


class ViewIn(BaseModel):
    deckId: str
    mode: str
    page: int | None = None


class FetchIn(BaseModel):
    deckId: str
    pages: list[int] = Field(default_factory=list)


class MarkerIn(BaseModel):
    deckId: str
    page: int
    note: str = ""


# ------------------------------------------------------------- breakout rooms
class RoomCreateIn(BaseModel):
    name: str = ""
    leaderUserId: str | None = None


class RoomInviteIn(BaseModel):
    userIds: list[str] = Field(default_factory=list)


class RoomUserIn(BaseModel):
    userId: str


class InviteRespondIn(BaseModel):
    accept: bool


class DesignateIn(BaseModel):
    userId: str
    kind: str  # LEADER / DEPUTY


class BoardPostIn(BaseModel):
    clientOpId: str = Field(min_length=1, max_length=80)
    content: str = Field(min_length=1, max_length=2000)
    settleAfter: float = 0.0          # simulated receipt delay (seconds)
    failAfter: float | None = None    # if set, the receipt finally fails


class BoardVerifyIn(BaseModel):
    clientOpId: str = Field(min_length=1, max_length=80)


class SummaryAddIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    writeId: str | None = None


class SummaryDecideIn(BaseModel):
    publish: bool


# ------------------------------------------------------------------ lifecycle
@router.post("/meetings")
def create(body: CreateIn):
    res = run(state.create_meeting, body.title)
    resp = JSONResponse(ok(res))
    set_cookie(resp, res["session"])
    return resp


@router.post("/join")
def join(body: JoinIn):
    res = run(state.join, body.inviteCode, body.name)
    resp = JSONResponse(ok(res))
    set_cookie(resp, res["session"])
    return resp


@router.get("/me")
def me(request: Request):
    s, u, m = auth(request)
    state.touch_user(u["id"])
    snap = run(state.snapshot_for, m["id"], u["id"])
    snap["me"] = {"id": u["id"], "name": u["name"], "role": u["role"], "status": u["status"]}
    snap["inviteCode"] = m["invite_code"]
    return ok(snap)


@router.post("/members/{user_id}/approve")
def approve(user_id: str, request: Request):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以批准入场")
    run(state.approve, m["id"], u["id"], user_id)
    return ok()


@router.post("/members/{user_id}/revoke")
def revoke(user_id: str, request: Request):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以撤回/移出成员")
    run(state.revoke, m["id"], u["id"], user_id)
    return ok()


@router.post("/meeting/end")
def end_meeting(request: Request):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以结束会议")
    run(state.end_meeting, m["id"], u["id"])
    return ok()


@router.post("/leave")
def leave(request: Request):
    s, u, m = auth(request)
    state.mark_sse_closed(u["id"]) if u["role"] == "HOST" else state.touch_user(u["id"], online=False)
    return ok({"left": True})


# ----------------------------------------------------------------- materials
@router.get("/decks/{deck_id}")
def deck_meta(deck_id: str, request: Request):
    s, u, m = auth(request)
    _deck(m["id"], deck_id, u, host_ok=u["role"] == "HOST")
    return ok(run(state.deck_meta, deck_id))


@router.get("/decks/{deck_id}/pages/{page}")
def page_blob(deck_id: str, page: int, request: Request):
    s, u, m = auth(request)
    _deck(m["id"], deck_id, u, host_ok=u["role"] == "HOST")
    content, meta = run(state.slide_blob, deck_id, page)
    return Response(content=content, media_type=meta["mime"], headers={
        "Cache-Control": "no-store", "X-Page-Sha": meta["sha"],
        "X-Page-Size": str(meta["size"]), "X-Deck-Id": deck_id,
    })


@router.post("/decks/simulated")
def simulated(request: Request):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以导入资料")
    return ok(run(state.ensure_simulated_deck, m["id"]))


@router.post("/decks/upload")
async def upload(request: Request, file: UploadFile = File(...)):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以导入资料")
    raw = await file.read()
    return ok(run(state.upload_deck, m["id"], u["id"], file.filename or "资料", raw))


class ActivateIn(BaseModel):
    deckId: str


@router.post("/decks/activate")
def activate(body: ActivateIn, request: Request):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以切换资料")
    run(state.activate_deck, m["id"], u["id"], body.deckId)
    return ok()


@router.post("/decks/{deck_id}/discard")
def discard(deck_id: str, request: Request):
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以丢弃候选资料")
    run(state.discard_candidate, m["id"], u["id"], deck_id)
    return ok()


# ----------------------------------------------------------------- sharing
@router.post("/share")
def share(body: ShareIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.share, m["id"], u["id"], body.page, body.x, body.y))


@router.post("/share/pointer/clear")
def clear_pointer(request: Request):
    s, u, m = auth(request)
    run(state.clear_pointer, m["id"], u["id"])
    return ok()


# --------------------------------------------------------------- handover
@router.post("/control/request")
def control_request(body: TargetIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.request_handover, m["id"], u["id"], body.userId))


@router.post("/control/respond")
def control_respond(body: AcceptIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.respond_handover, m["id"], u["id"], body.accept))


@router.post("/control/cancel")
def control_cancel(request: Request):
    s, u, m = auth(request)
    run(state.cancel_handover, m["id"], u["id"])
    return ok()


@router.post("/control/return")
def control_return(request: Request):
    s, u, m = auth(request)
    run(state.hand_back_control, m["id"], u["id"])
    return ok()


# -------------------------------------------------------------- personal state
@router.post("/view")
def view(body: ViewIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.set_page, m["id"], u["id"], body.deckId, body.page, body.mode))


@router.post("/prep/fetch")
def prep_fetch(body: FetchIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.prep_fetch, m["id"], u["id"], body.deckId, body.pages))


@router.post("/prep/cancel")
def prep_cancel(body: FetchIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.prep_cancel, m["id"], u["id"], body.deckId))


@router.post("/markers")
def marker(body: MarkerIn, request: Request):
    s, u, m = auth(request)
    return ok(run(state.add_marker, m["id"], u["id"], body.deckId, body.page, body.note))


@router.get("/markers")
def markers(request: Request):
    s, u, m = auth(request)
    return ok(run(state.list_markers, m["id"], u["id"]))


# ------------------------------------------------------------- breakout rooms
@router.post("/breakout/rooms")
def create_room(body: RoomCreateIn, request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.create_room, m["id"], u["id"], body.name, body.leaderUserId))


@router.get("/breakout/rooms")
def list_rooms(request: Request):
    s, u, m = auth(request)
    return ok({"rooms": breakout.rooms_snapshot(m["id"], u["id"]),
               "myRoomId": breakout.current_room_id(u["id"]),
               "returnMode": breakout.RETURN_MODE})


@router.post("/breakout/rooms/{room_id}/invite")
def invite_members(room_id: str, body: RoomInviteIn, request: Request):
    s, u, m = auth(request)
    run(breakout.invite, m["id"], u["id"], room_id, body.userIds)
    return ok()


@router.post("/breakout/rooms/{room_id}/invite/respond")
def respond_invite(room_id: str, body: InviteRespondIn, request: Request):
    s, u, m = auth(request)
    run(breakout.respond_invite, m["id"], u["id"], room_id, body.accept)
    return ok()


@router.post("/breakout/rooms/{room_id}/invite/cancel")
def cancel_invite(room_id: str, body: RoomUserIn, request: Request):
    s, u, m = auth(request)
    run(breakout.cancel_invite, m["id"], u["id"], room_id, body.userId)
    return ok()


@router.post("/breakout/rooms/{room_id}/leave")
def leave_room(room_id: str, request: Request):
    s, u, m = auth(request)
    run(breakout.leave_room, m["id"], u["id"], room_id)
    return ok()


@router.post("/breakout/rooms/{room_id}/designate")
def designate(room_id: str, body: DesignateIn, request: Request):
    s, u, m = auth(request)
    run(breakout.designate, m["id"], u["id"], room_id, body.userId, body.kind)
    return ok()


@router.post("/breakout/rooms/{room_id}/seal")
def seal_room(room_id: str, request: Request):
    s, u, m = auth(request)
    run(breakout.end_breakout_early, m["id"], u["id"], room_id)
    return ok({"mode": breakout.RETURN_MODE})


@router.post("/breakout/end-all")
def end_all_rooms(request: Request):
    s, u, m = auth(request)
    run(breakout.end_breakout_early, m["id"], u["id"], None)
    return ok({"mode": breakout.RETURN_MODE})


@router.post("/breakout/rooms/{room_id}/revoke")
def revoke_room(room_id: str, request: Request):
    s, u, m = auth(request)
    run(breakout.revoke_room, m["id"], u["id"], room_id)
    return ok()


@router.get("/breakout/rooms/{room_id}/board")
def board_list(room_id: str, request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.board_list, m["id"], u["id"], room_id))


@router.post("/breakout/rooms/{room_id}/board")
def board_post(room_id: str, body: BoardPostIn, request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.board_post, m["id"], u["id"], room_id,
                  body.clientOpId, body.content, body.settleAfter, body.failAfter))


@router.post("/breakout/rooms/{room_id}/board/verify")
def board_verify(room_id: str, body: BoardVerifyIn, request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.verify_write, m["id"], u["id"], room_id, body.clientOpId))


@router.get("/breakout/rooms/{room_id}/summary")
def summary_list(room_id: str, request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.summary_list, m["id"], u["id"], room_id))


@router.post("/breakout/rooms/{room_id}/summary")
def summary_add(room_id: str, body: SummaryAddIn, request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.add_summary_item, m["id"], u["id"], room_id,
                  body.text, body.writeId))


@router.post("/breakout/summary/{item_id}/decide")
def summary_decide(item_id: str, body: SummaryDecideIn, request: Request):
    s, u, m = auth(request)
    run(breakout.decide_summary_item, m["id"], u["id"], item_id, body.publish)
    return ok()


@router.get("/breakout/main-hall")
def main_hall(request: Request):
    s, u, m = auth(request)
    return ok(run(breakout.main_hall_view, m["id"], u))


@router.get("/breakout/my-history")
def my_history(request: Request):
    s, u, m = auth(request)
    return ok(breakout.my_history(u["id"]))


@router.post("/breakout/settle")
def settle_now(request: Request):
    """Demo/test hook: resolve all scheduled in-flight receipts immediately.

    Host-only. In normal operation the 1 s server ticker settles each receipt
    at its scheduled time; this just fast-forwards the clock for the 20 s demo.
    """
    s, u, m = auth(request)
    if u["role"] != "HOST":
        raise HTTPException(403, "只有主持人可以推进模拟回执结算")
    n = breakout.force_settle_all()
    return ok({"resolved": n})


# ----------------------------------------------------------------- simulation
@router.get("/transport/plan")
def transport_plan():
    return ok(sim.compare())


@router.get("/transport/pause-scenario")
def pause_scenario():
    return ok(sim.pause())


# ----------------------------------------------------------------------- SSE
@router.get("/events")
async def sse(request: Request):
    import asyncio

    s, u, m = auth(request)
    mid = m["id"]
    uid_ = u["id"]
    state.touch_user(uid_)
    sub = events.subscribe(mid)

    async def gen():
        try:
            snap = await asyncio.to_thread(state.snapshot_for, mid, uid_)
            yield "event: snapshot\ndata: " + json.dumps(
                {"type": "snapshot", "payload": snap, "id": 0}) + "\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(sub["queue"].get(), timeout=15)
                    yield "event: message\ndata: " + ev + "\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    await asyncio.to_thread(state.touch_user, uid_)
        finally:
            events.unsubscribe(mid, sub)
            await asyncio.to_thread(state.mark_sse_closed, uid_)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
    })


@router.get("/health")
def health():
    return {"ok": True}


__all__ = ["router", "COOKIE", "now"]
