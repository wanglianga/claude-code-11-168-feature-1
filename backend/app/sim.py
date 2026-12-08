"""Canonical transport-simulation math.

Fixed parameters from the brief:
  * 40 pages x 10 KB = 400 KB; per-participant serial throughput 40 KB/s,
    i.e. 0.25 s per page and 10.0 s for the whole suite.
  * Sharing starts at page 2; the host jumps to page 30 at t=5 s.
  * The product adopts exactly ONE preparation strategy: NEAR_PAGE_WINDOW,
    current page plus one page on each side (clamped). Joining on page 2
    therefore needs pages 1/2/3 (30 KB, 0.75 s).

The FULL_SUITE alternative is modelled with the SAME bandwidth so the two
routes can be compared honestly: no route gets a faster network, and no route
is allowed to skip pages it displayed.
"""
import json

PAGE_SIZE = 10 * 1024
PAGE_COUNT = 40
THROUGHPUT = 40 * 1024
PER_PAGE = PAGE_SIZE / THROUGHPUT      # 0.25 s
FULL_DECK_SECONDS = PAGE_COUNT * PER_PAGE  # 10.0 s
NEAR_WINDOW_SECONDS = 3 * PER_PAGE         # 0.75 s
START_PAGE = 2
JUMP_PAGE = 30
JUMP_AT = 5.0


def window(page: int) -> list[int]:
    return [p for p in (page - 1, page, page + 1) if 1 <= p <= PAGE_COUNT]


def params() -> dict:
    return {
        "pageSize": PAGE_SIZE,
        "pageCount": PAGE_COUNT,
        "throughputBps": THROUGHPUT,
        "perPageSeconds": PER_PAGE,
        "fullDeckBytes": PAGE_SIZE * PAGE_COUNT,
        "fullDeckSeconds": FULL_DECK_SECONDS,
        "nearWindowBytes": 3 * PAGE_SIZE,
        "nearWindowSeconds": NEAR_WINDOW_SECONDS,
        "startPage": START_PAGE,
        "jumpPage": JUMP_PAGE,
        "jumpAtSeconds": JUMP_AT,
        "joinWindowPages": window(START_PAGE),
        "jumpWindowPages": window(JUMP_PAGE),
        "jumpNewPages": [p for p in window(JUMP_PAGE) if p not in window(START_PAGE)],
    }


def compare() -> dict:
    join = window(START_PAGE)
    jump = window(JUMP_PAGE)
    new_pages = [p for p in jump if p not in join]
    p = params()

    # Strategy A — acquire the full suite before following.
    full_ready = FULL_DECK_SECONDS
    a = {
        "key": "FULL_SUITE",
        "label": "先取齐整套再进入跟随",
        "joinWaitMinutes": round(full_ready / 60, 3),
        "joinReadyAtSeconds": full_ready,
        "pagesAtJoinReady": PAGE_COUNT,
        "pagesAt5s": int(JUMP_AT // PER_PAGE),          # 20 pages, never displayed yet
        "viewsBeforeReady": 0,
        "jumpAt5sReady": False,
        "jumpNotReadySeconds": full_ready - JUMP_AT,     # 5.0 s
        "firstFarJumpRenderAt": full_ready,
        "pagesAfterFirstJump": PAGE_COUNT,
        "secondFarJumpPage": 12,
        # Whole suite is resident: a later far jump renders immediately.
        "secondFarJumpDelaySeconds": 0.0,
        "secondFarJumpRenderAt": full_ready,
        "renderedPagesAtEnd": [JUMP_PAGE, 12],
    }
    # Strategy B — near page window (the strategy actually implemented).
    jump_not_ready = len(new_pages) * PER_PAGE
    jump_render = JUMP_AT + jump_not_ready
    second_window = window(12)
    second_new = [x for x in second_window if x not in jump]
    b = {
        "key": "NEAR_PAGE_WINDOW",
        "label": "当前页±1 近页窗口（已采用）",
        "joinWaitMinutes": round(NEAR_WINDOW_SECONDS / 60, 3),
        "joinReadyAtSeconds": NEAR_WINDOW_SECONDS,
        "pagesAtJoinReady": len(join),
        "pagesAt5s": len(join),
        "viewsBeforeReady": 0,
        "jumpAt5sReady": False,
        "jumpNotReadySeconds": jump_not_ready,
        "firstFarJumpRenderAt": jump_render,
        "pagesAfterFirstJump": len(join) + len(new_pages),
        "secondFarJumpPage": 12,
        "secondFarJumpDelaySeconds": len(second_new) * PER_PAGE,
        "secondFarJumpRenderAt": jump_render + len(second_new) * PER_PAGE,
        "renderedPagesAtEnd": [JUMP_PAGE, 12],
    }
    return {
        "params": p,
        "strategies": [a, b],
        "adopted": "NEAR_PAGE_WINDOW",
        "comparison": {
            "joinWaitSeconds": {"FULL_SUITE": full_ready, "NEAR_PAGE_WINDOW": NEAR_WINDOW_SECONDS},
            "pagesFetched": {"FULL_SUITE": PAGE_COUNT, "NEAR_PAGE_WINDOW": len(join) + len(new_pages)},
            "jumpNotReadySeconds": {"FULL_SUITE": full_ready - JUMP_AT, "NEAR_PAGE_WINDOW": jump_not_ready},
            "finalRenderedPage": {"FULL_SUITE": JUMP_PAGE, "NEAR_PAGE_WINDOW": JUMP_PAGE},
            "sameThroughput": THROUGHPUT,
            "arbitraryJumpBeforeReadyClaimed": False,
        },
        "flagship": {
            "joinPage": START_PAGE,
            "joinWindow": join,
            "joinWindowSeconds": NEAR_WINDOW_SECONDS,
            "jumpPage": JUMP_PAGE,
            "jumpWindow": jump,
            "jumpNewPages": new_pages,
            "secondJumpPage": 12,
            "secondJumpWindow": second_window,
            "secondJumpNewPages": [x for x in second_window if x not in jump],
            "timeline": [
                {"t": 0.0, "event": "主持共享第2页，参会者入场，开始取页 1/2/3"},
                {"t": 0.75, "event": "近页窗口就绪，进入跟随，看到第2页"},
                {"t": 5.0, "event": "主持跳到第30页，需补取 29/30/31"},
                {"t": 5.75, "event": "补页完成，呈现第30页"},
                {"t": 6.0, "event": "主持远跳第12页，需补取 11/12/13"},
                {"t": 6.75, "event": "呈现第12页"},
            ],
        },
    }


def pause(pause_seconds: float = 2.0, pause_at: float = 5.0) -> dict:
    """Material endpoint pauses, share messages keep flowing."""
    return {
        "pauseAtSeconds": pause_at,
        "pauseSeconds": pause_seconds,
        "shareMessageLatencySeconds": 0.0,
        "loadedPagesVisibleDuringPause": True,
        "unloadedPagesMustWait": True,
        "unloadedReadyAtSeconds": pause_at + NEAR_WINDOW_SECONDS + pause_seconds,
        "cancelDoesNotLeaveMeeting": True,
    }
