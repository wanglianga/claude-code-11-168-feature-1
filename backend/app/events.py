"""In-process pub/sub for Server-Sent Events.

Events carry a monotonically increasing envelope id and the meeting's share
revision. EventSource does not backfill missed events, so the client treats any
reconnect (or id gap) as "fetch the authoritative snapshot and re-align".
"""
import asyncio
import json
import threading
import time

lock = threading.Lock()
subs: dict[str, list[dict]] = {}
_seq = 0


def subscribe(mid: str) -> dict:
    global _seq
    q = asyncio.Queue(maxsize=256)
    with lock:
        _seq += 1
        sub = {"id": _seq, "queue": q, "since": time.time()}
        subs.setdefault(mid, []).append(sub)
    return sub


def unsubscribe(mid: str, sub: dict) -> None:
    with lock:
        lst = subs.get(mid)
        if lst and sub in lst:
            lst.remove(sub)
        if lst is not None and not lst:
            subs.pop(mid, None)


def publish(mid: str, type_: str, payload: dict) -> None:
    global _seq
    with lock:
        _seq += 1
        eid = _seq
        targets = list(subs.get(mid, []))
        msg = json.dumps({"id": eid, "type": type_, "payload": payload, "ts": time.time()})
    for s in targets:
        try:
            s["queue"].put_nowait(msg)
        except asyncio.QueueFull:
            try:
                s["queue"].get_nowait()
                s["queue"].put_nowait(msg)
            except Exception:
                pass


def count(mid: str) -> int:
    with lock:
        return len(subs.get(mid, []))


async def ticker():
    from . import state
    from . import breakout

    while True:
        await asyncio.sleep(1.0)
        await asyncio.to_thread(state.tick)
        # Drive late in-flight board-write receipts (idempotent no-op when empty).
        await asyncio.to_thread(breakout.settle_due)
