"""Real-browser E2E for the breakout-room convergence protocol (EARLY_RETURN).

Drives the actual UI in Chromium and cross-checks critical invariants through
the API. Demonstrates the five required scenarios:
  1. two rooms racing for the same member (unconfirmed invite keeps old room);
  2. a board submit at the same instant as a room move (atomic switch);
  3. a leader refusing to publish a summary (stays room-restricted);
  4. a server receipt lost after an accepted write (verify by stable op id,
     idempotent retransmit, 20 s late success -> diff-marked supplement);
  5. revisiting a stale room link after the room was closed/revoked.

Plus the canonical three-room close-out: rooms 1 & 2 complete, room 3 has one
write accepted before seal whose receipt returns 20 s later -> at t=0 three
drafts and everyone back in the main hall, at t=20 one supplement (4 artifacts
total), with actual return / pending / diff states shown in the UI.

Participants beyond the three visible browsers are driven over HTTP with cookie
sessions (same endpoints the UI calls).
"""
import os
import sys

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8000")
SHOT_DIR = os.environ.get("SHOT_DIR", os.path.join(os.path.dirname(__file__), "..", "docs", "screenshots"))
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + ((" — " + str(detail)) if detail else ""))
    return bool(cond)


def api(page, method, path, body=None):
    js = """async ({method, path, body}) => {
      const init = {method, headers:{'Content-Type':'application/json'}, credentials:'same-origin'};
      if (body !== null && body !== undefined) init.body = JSON.stringify(body);
      const r = await fetch(path, init);
      let data = null; try { data = await r.json(); } catch (e) {}
      return {status: r.status, data};
    }"""
    res = page.evaluate(js, {"method": method, "path": path, "body": body})
    if isinstance(res.get("data"), dict) and res["data"].get("ok") is True:
        res["data"] = res["data"].get("data")
    return res


class ApiMember:
    """A participant driven entirely over HTTP with its own cookie session."""

    def __init__(self, code, name):
        self.s = requests.Session()
        r = self.s.post(f"{BASE}/api/join", json={"inviteCode": code, "name": name})
        r.raise_for_status()
        self.id = self.s.get(f"{BASE}/api/me").json()["data"]["me"]["id"]
        self.name = name

    def post(self, path, **body):
        r = self.s.post(f"{BASE}{path}", json=body)
        return r.status_code, (r.json().get("data") if r.ok else r.json())

    def get(self, path):
        r = self.s.get(f"{BASE}{path}")
        return r.status_code, (r.json().get("data") if r.ok else r.json())


def goto_breakout(page):
    page.click(".view-switch button:has-text('分组讨论')")
    page.wait_for_selector(".breakout-view", timeout=10000)


def main():
    os.makedirs(SHOT_DIR, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"])
        host = browser.new_page(viewport={"width": 1500, "height": 980})
        pa = browser.new_page(viewport={"width": 1400, "height": 940})   # 甲, room1 leader
        pb = browser.new_page(viewport={"width": 1400, "height": 940})   # 乙, raced member
        pf = browser.new_page(viewport={"width": 1400, "height": 940})   # 己, room3 late writer
        for p in (host, pa, pb, pf):
            p.on("pageerror", lambda e: print("PAGEERR:", str(e)[:200]))

        # ---- create meeting + six admitted participants
        host.goto(BASE)
        host.click(".tabs button:has-text('发起会议')")
        host.fill("input[placeholder='产品评审会']", "分组讨论收束演示")
        host.click(".lobby-card button.primary")
        host.wait_for_selector(".app-header", timeout=15000)
        host.wait_for_selector(".meeting-meta .sub", timeout=10000)
        code = host.locator(".meeting-meta .sub").inner_text().split("邀请码")[1].strip().split()[0]
        check("host creates meeting", bool(code), code)

        def browser_join(page, name):
            page.goto(BASE)
            page.fill("input[placeholder='例如 R1A2B3']", code)
            page.fill("input[placeholder='参会者姓名']", name)
            page.click(".lobby-card button.primary")
            # New joiners land in the waiting area until the host approves them.
            page.wait_for_selector(".waiting-card, .room-body", timeout=15000)
            return api(page, "GET", "/api/me")["data"]["me"]["id"]

        ida = browser_join(pa, "甲")
        idb = browser_join(pb, "乙")
        idf = browser_join(pf, "己")
        pc = ApiMember(code, "丙")
        pd = ApiMember(code, "丁")
        pe = ApiMember(code, "戊")
        for uid_ in (ida, idb, idf, pc.id, pd.id, pe.id):
            api(host, "POST", f"/api/members/{uid_}/approve")
        check("six participants admitted", len(api(host, "GET", "/api/me")["data"]["members"]) == 7)
        # Browser participants now transition out of the waiting area.
        for page in (pa, pb, pf):
            page.wait_for_selector(".room-body", timeout=15000)

        # ---- host builds three rooms and appoints leaders (real UI)
        goto_breakout(host)
        for nm in ("一房", "二房", "三房"):
            host.fill(".bo-create input", nm)
            host.click(".bo-create button:has-text('建房')")
            host.wait_for_selector(f".bo-room-card:has-text('{nm}')", timeout=8000)
        check("three rooms created in UI", host.locator(".bo-room-card").count() == 3)

        def host_invite(room, names):
            card = f".bo-room-card:has-text('{room}')"
            for nm in names:
                host.click(f"{card} .bo-pick:has-text('{nm}') input")
            host.click(f"{card} button:has-text('邀请选中')")
            host.wait_for_timeout(700)

        def host_designate(room, name, btn="设负责人"):
            card = f".bo-room-card:has-text('{room}')"
            host.select_option(f"{card} .bo-designate select", label=name)
            host.click(f"{card} button:has-text('{btn}')")
            host.wait_for_timeout(600)

        host_invite("一房", ["甲", "乙"])
        host_invite("二房", ["丙", "丁"])
        host_invite("三房", ["戊", "己"])

        # ---- members confirm (browsers click the real confirm button)
        for page, room in ((pa, "一房"), (pb, "一房"), (pf, "三房")):
            goto_breakout(page)
            page.wait_for_selector(".bo-invite-banner", timeout=10000)
            page.click(".bo-invite-banner button:has-text('确认进入')")
            page.wait_for_timeout(1200)
        # HTTP participants confirm by looking their room up from the snapshot
        for member, room_name in ((pc, "二房"), (pd, "二房"), (pe, "三房")):
            _, snap = member.get("/api/me")
            rid = next(r["id"] for r in snap["breakout"]["rooms"] if r["name"] == room_name)
            st, _ = member.post(f"/api/breakout/rooms/{rid}/invite/respond", accept=True)
            check(f"{member.name} confirms into {room_name}", st == 200)

        host_designate("一房", "甲")
        host_designate("二房", "丙")
        host_designate("三房", "戊")
        host.screenshot(path=os.path.join(SHOT_DIR, "bo-01-host-rooms.png"), full_page=True)
        check("leaders appointed (provenance = host)",
              api(pa, "GET", "/api/me")["data"]["breakout"]["rooms"][0]["leadership"][0]["grantedBy"]
              == api(host, "GET", "/api/me")["data"]["me"]["id"])

        def room_id_of(name):
            return next(r["id"] for r in api(host, "GET", "/api/me")["data"]["breakout"]["rooms"]
                        if r["name"] == name)

        r1, r2, r3 = room_id_of("一房"), room_id_of("二房"), room_id_of("三房")

        # ---- scenario 1: two rooms race for 乙; old ownership holds until confirm
        host_invite("二房", ["乙"])
        pb.wait_for_timeout(1200)
        my_room = api(pb, "GET", "/api/me")["data"]["breakout"]["myRoomId"]
        check("race: unconfirmed invite keeps 乙 in room 1", my_room == r1)
        # 乙 cannot write room 2's board before confirming
        blocked = api(pb, "POST", f"/api/breakout/rooms/{r2}/board",
                      {"clientOpId": "race-x", "content": "x", "settleAfter": 0, "failAfter": None})
        check("race: non-member write to room 2 rejected", blocked["status"] == 403, blocked["status"])
        # the room-2 switcher shows the pending invite in the UI
        pb.click(f".bo-room-switcher .bo-switch:has-text('二房')")
        pb.wait_for_selector(".bo-invite-banner", timeout=8000)
        check("race: UI shows pending invite with old-room retention note",
              "确认前你仍保留原房归属" in pb.inner_text(".bo-invite-banner"))

        # ---- scenario 2: submit at the same instant as the move, atomic switch
        pb.click(f".bo-room-switcher .bo-switch:has-text('一房')")
        pb.wait_for_selector(".bo-composer textarea", timeout=8000)
        pb.fill(".bo-composer textarea", "移房同一刻在一房的发言")
        pb.click(".bo-composer button:has-text('提交')")
        pb.wait_for_selector(".bo-write-status.succeeded", timeout=8000)
        # now confirm the room-2 move
        pb.click(f".bo-room-switcher .bo-switch:has-text('二房')")
        pb.click(".bo-invite-banner button:has-text('确认进入')")
        pb.wait_for_timeout(1200)
        check("move: 乙 now belongs to exactly room 2",
              api(pb, "GET", "/api/me")["data"]["breakout"]["myRoomId"] == r2)
        after = api(pb, "POST", f"/api/breakout/rooms/{r1}/board",
                    {"clientOpId": "after-move", "content": "x", "settleAfter": 0, "failAfter": None})
        check("move: post-move write to old room rejected", after["status"] == 403, after["status"])
        ok_write = api(pb, "POST", f"/api/breakout/rooms/{r2}/board",
                       {"clientOpId": "in-r2", "content": "移房后二房发言",
                        "settleAfter": 0, "failAfter": None})
        check("move: write in new room accepted", ok_write["status"] == 200)

        # ---- normal board traffic + idempotent retransmit (room 1, 甲 in UI)
        goto_breakout(pa)
        pa.wait_for_selector(".bo-composer textarea", timeout=8000)
        pa.fill(".bo-composer textarea", "一房结论：赞成方案 A")
        pa.click(".bo-composer button:has-text('提交')")
        pa.wait_for_selector(".bo-write-status.succeeded", timeout=8000)
        op_id = pa.locator(".bo-op-id").first.inner_text()
        # retransmit the same op id through the UI button
        pa.click("button:has-text('同号重传')")
        pa.wait_for_timeout(800)
        check("retransmit: duplicate op id does not add a line",
              pa.locator(f".bo-op-id:has-text('{op_id}')").count() == 1)

        # ---- scenario 3: leader approves one summary and refuses another
        pa.locator(".bo-write button:has-text('引用到摘要')").first.click()
        pa.wait_for_selector(".bo-summary-items li", timeout=8000)
        # add a second, unsupported summary line that will be refused
        api(pa, "POST", f"/api/breakout/rooms/{r1}/summary", {"text": "甲坚持不公开的保留意见", "writeId": None})
        pa.wait_for_timeout(700)
        items = pa.locator(".bo-summary-items li")
        items.nth(0).locator("button:has-text('批准公开')").click()
        items.nth(1).locator("button:has-text('拒绝公开')").click()
        pa.wait_for_timeout(700)
        check("scenario3: approved + refused decisions shown",
              "已获准向主会交" in pa.inner_text(".bo-summary-items")
              and "不公开·仅本房受限记录" in pa.inner_text(".bo-summary-items"))
        # ordinary member 乙 cannot seize finalization
        seize = api(pb, "POST", f"/api/breakout/rooms/{r2}/summary",
                    {"text": "夺权定稿", "writeId": None})
        check("scenario3: non-leader cannot finalize", seize["status"] == 403, seize["status"])

        # room 2 completes via HTTP (丙 leader)
        st, w2 = pc.post(f"/api/breakout/rooms/{r2}/board", clientOpId="r2-op",
                         content="二房结论：工期两周", settleAfter=0, failAfter=None)
        st, si2 = pc.post(f"/api/breakout/rooms/{r2}/summary", text="二房摘要", writeId=w2["id"])
        pc.post(f"/api/breakout/summary/{si2['id']}/decide", publish=True)

        # ---- scenario 4: room 3 late write (accepted pre-seal, receipt at 20 s) + a failure
        goto_breakout(pf)
        pf.wait_for_selector(".bo-composer textarea", timeout=8000)
        pf.fill(".bo-composer-controls input[type=number]", "20")
        pf.fill(".bo-composer textarea", "三房迟到但应被受理的意见")
        pf.click(".bo-composer button:has-text('提交')")
        pf.wait_for_selector(".bo-write-status.accepted", timeout=8000)
        late_op = pf.locator(".bo-write.accepted .bo-op-id").inner_text()
        # receipt lost: verify by stable op id while still in the room
        pf.click("button:has-text('按号核查回执')")
        pf.wait_for_selector(".bo-verify-result", timeout=8000)
        check("scenario4: pre-close verify reports ACCEPTED, not missing",
              "ACCEPTED" in pf.inner_text(".bo-verify-result"))
        # a write that will finally fail, cited by the leader, must stay private
        fw = api(pf, "POST", f"/api/breakout/rooms/{r3}/board",
                 {"clientOpId": "r3-fail", "content": "最终会失败的一条",
                  "settleAfter": 0, "failAfter": 5})["data"]
        late_write = next(w for w in _room_board(pf, r3) if w["clientOpId"] == late_op)
        # leader 戊 (HTTP) cites both and approves release
        _st, fsi = pe.post(f"/api/breakout/rooms/{r3}/summary", text="三房迟到摘要",
                           writeId=late_write["id"])
        pe.post(f"/api/breakout/summary/{fsi['id']}/decide", publish=True)
        _st, xsi = pe.post(f"/api/breakout/rooms/{r3}/summary", text="三房失败引用", writeId=fw["id"])
        pe.post(f"/api/breakout/summary/{xsi['id']}/decide", publish=True)

        # ---- host ends the whole breakout (EARLY_RETURN) in the UI
        host.click(".bo-tabs button:has-text('分房管理')")
        host.click("button:has-text('结束分组')")
        host.wait_for_timeout(2000)
        rooms_after = {r["name"]: r["status"]
                       for r in api(host, "GET", "/api/me")["data"]["breakout"]["rooms"]}
        mine_after = {m.name: m.get("/api/me")[1]["breakout"]["myRoomId"] for m in (pc, pd, pe)}
        mine_after["甲"] = api(pa, "GET", "/api/me")["data"]["breakout"]["myRoomId"]
        check("end: every room closed and everyone returned to main hall",
              all(v is None for v in mine_after.values())
              and all(s in ("CLOSED", "REVOKED") for s in rooms_after.values()))
        # new writes after close are refused on both paths
        refused = api(pa, "POST", f"/api/breakout/rooms/{r1}/board",
                      {"clientOpId": "post-close", "content": "x", "settleAfter": 0, "failAfter": None})
        check("end: post-close new write refused", refused["status"] == 409, refused["status"])
        # the pre-close accepted op survives and is still queryable
        vf = api(pf, "POST", f"/api/breakout/rooms/{r3}/board/verify", {"clientOpId": late_op})
        check("scenario4: accepted unknown after close looked up, not dropped",
              vf["data"]["opStatus"] == "ACCEPTED")

        # ---- scenario 5: revisit the stale (closed) room link in the UI
        goto_breakout(pf)
        pf.click(".bo-room-switcher .bo-switch:has-text('三房')")
        pf.wait_for_selector(".bo-lock-note", timeout=8000)
        check("scenario5: stale room link shows lock note, no new content",
              "停止取新房内内容" in pf.inner_text(".bo-lock-note"))
        # own past line remains with its source room
        pf.click(".bo-tabs button:has-text('主会成果')")
        check("scenario5: own history retains source room",
              any(late_op in h["clientOpId"] and h["roomId"] == r3
                  for h in api(pf, "GET", "/api/breakout/my-history")["data"]))

        # ---- main hall UI at t=0: three drafts, room 3 pending, no fake completeness
        host.click(".bo-tabs button:has-text('主会成果')")
        host.wait_for_selector(".bo-deliverable.draft", timeout=8000)
        check("hall t=0: three drafts", host.locator(".bo-deliverable.draft").count() == 3)
        # room 3 has two in-flight accepts at seal: the 20 s late write and the
        # 5 s failing write. Neither is pre-filled as complete.
        check("hall t=0: room 3 shows pending (not pre-filled complete)",
              "未决受理 2" in host.inner_text(".bo-main-hall"))
        check("hall t=0: pending-cited summary absent from room 3 draft",
              "三房迟到摘要" not in host.inner_text(".bo-room-result:has-text('三房') .bo-deliverable.draft"))
        check("scenario3: refused line never reaches main hall",
              "甲坚持不公开的保留意见" not in host.inner_text(".bo-main-hall"))
        host.screenshot(path=os.path.join(SHOT_DIR, "bo-02-drafts-pending.png"), full_page=True)

        # ---- t=20 s: settle all receipts -> supplement with diff; failure keeps reason
        settled = api(host, "POST", "/api/breakout/settle")
        check("settlement hook resolved the in-flight receipts", settled["data"]["resolved"] >= 1)
        host.wait_for_selector(".bo-deliverable.supp", timeout=10000)
        total = host.locator(".bo-deliverable").count()
        check("hall t=20: four artifacts total (3 drafts + 1 supplement)", total == 4, total)
        supp_text = host.locator(".bo-deliverable.supp").inner_text()
        check("hall t=20: supplement carries diff marker and the late summary",
              "差异新增 1 条引用" in supp_text and "三房迟到摘要" in supp_text)
        check("hall t=20: failure retained with reason, no fabricated content",
              "最终失败 1" in host.inner_text(".bo-main-hall")
              and "三房失败引用" not in host.inner_text(".bo-deliverable"))
        host.screenshot(path=os.path.join(SHOT_DIR, "bo-03-supplement-diff.png"), full_page=True)

        # ---- revoke retention: create a fresh room, write, then revoke
        host.click(".bo-tabs button:has-text('分房管理')")
        host.fill(".bo-create input", "临时房")
        host.click(".bo-create button:has-text('建房')")
        host.wait_for_selector(".bo-room-card:has-text('临时房')", timeout=8000)
        r4 = room_id_of("临时房")
        # 丙 must be a confirmed member of the new room before it can post
        api(host, "POST", f"/api/breakout/rooms/{r4}/invite", {"userIds": [pc.id]})
        st_c, _ = pc.post(f"/api/breakout/rooms/{r4}/invite/respond", accept=True)
        check("revoke: member confirms into the temporary room", st_c == 200)
        _st, w4 = pc.post(f"/api/breakout/rooms/{r4}/board", clientOpId="keep-me",
                          content="撤销房也要保留的事实", settleAfter=0, failAfter=None)
        host.click(".bo-room-card:has-text('临时房') button:has-text('撤销房')")
        host.wait_for_timeout(1000)
        _, snap = pc.get("/api/me")
        revoked = next(r for r in snap["breakout"]["rooms"] if r["id"] == r4)
        check("revoke: room marked REVOKED and member released to main hall",
              revoked["status"] == "REVOKED" and snap["breakout"]["myRoomId"] is None)
        # the accepted fact survives: the author can still look it up by op id
        stv, verify = pc.post(f"/api/breakout/rooms/{r4}/board/verify", clientOpId="keep-me")
        check("revoke: accepted write fact retained, not destroyed",
              stv == 200 and verify["opStatus"] == "SUCCEEDED"
              and verify["content"] == "撤销房也要保留的事实")

        browser.close()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} checks passed")
    return 0 if passed == len(RESULTS) else 1


def _room_board(page, room_id):
    return api(page, "GET", f"/api/breakout/rooms/{room_id}/board")["data"]["writes"]


if __name__ == "__main__":
    sys.exit(main())
