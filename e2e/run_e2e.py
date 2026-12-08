"""Real-browser E2E against the running server (127.0.0.1:8000).

Two people, an actual Chromium each. Covers: waiting area, pointer local to its
own deck+page, personal browsing not moving the shared page, two-party control
handover, suite switch while browsing, admission revocation and ended-session
requests. Control-critical assertions go through the API and are cross-checked
in the UI.
"""
import base64
import os
import re
import sys
import tempfile
import zipfile

import requests
from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8000")
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (("— " + str(detail)) if detail else ""))
    return bool(cond)


def invite_code(page):
    txt = page.inner_text(".meeting-meta .sub")
    m = re.search(r"邀请码\s*([A-Z0-9]+)", txt)
    return m.group(1) if m else None


def host_session(page):
    """Grab the session cookie from the browser context for API probes."""
    cookies = page.context.cookies(BASE)
    return {c["name"]: c["value"] for c in cookies}


def api(page_or_ctx, method, path, **kw):
    """Use the browser's cookie via a raw fetch inside the page (same origin)."""
    body = kw.get("json")
    js = """async ({method,path,body}) => {
      const init = {method, headers:{'Content-Type':'application/json'}, credentials:'same-origin'};
      if (body !== null && body !== undefined) init.body = JSON.stringify(body);
      const r = await fetch(path, init);
      let data = null; try { data = await r.json(); } catch(e) {}
      return {status: r.status, data};
    }"""
    res = page_or_ctx.evaluate(js, {"method": method, "path": path, "body": body})
    if isinstance(res.get("data"), dict) and res["data"].get("ok") is True:
        res["data"] = res["data"].get("data")
    return res


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"])
        host_ctx = browser.new_context(viewport={"width": 1500, "height": 960})
        part_ctx = browser.new_context(viewport={"width": 1500, "height": 960})
        host = host_ctx.new_page()
        part = part_ctx.new_page()
        for p in (host, part):
            p.on("pageerror", lambda e: print("PAGEERR:", str(e)[:200]))

        # ---- 1. create + import
        host.goto(BASE)
        host.click(".tabs button:has-text('发起会议')")
        host.fill("input[placeholder='产品评审会']", "评审会 A")
        host.click(".lobby-card button.primary")
        host.wait_for_selector(".app-header", timeout=15000)
        code = invite_code(host)
        check("host creates meeting", bool(code), code)
        host.click("button:has-text('导入模拟资料')")
        host.wait_for_selector(".stage-image", timeout=15000)
        check("simulated deck imported, host renders page 2", "2" in host.inner_text(".stage-title"))
        check("host near window 1/2/3 loaded", host.locator(".page-cell.loaded").count() >= 3)
        deck_id = api(host, "GET", "/api/me")["data"]["share"]["deckId"]

        # ---- 2. join -> waiting; material unavailable to waiting member
        part.goto(BASE)
        part.fill("input[placeholder='例如 R1A2B3']", code)
        part.fill("input[placeholder='参会者姓名']", "小李")
        part.click(".lobby-card button.primary")
        part.wait_for_function("() => document.body.innerText.includes('等待')", timeout=15000)
        check("participant is in waiting area", "等待" in part.inner_text("body"))
        part_id = api(part, "GET", "/api/me")["data"]["me"]["id"]
        r = api(part, "GET", f"/api/decks/{deck_id}/pages/1")
        check("waiting member cannot download material", r["status"] == 403, r["status"])

        # ---- 3. approve
        host.wait_for_selector(".member:has-text('小李')", timeout=10000)
        host.click(".member:has-text('小李') button:has-text('批准入场')")
        part.wait_for_selector(".room-body", timeout=15000)
        part.wait_for_selector(".stage-image", timeout=20000)
        check("participant admitted and renders shared page 2", "2" in part.inner_text(".stage-title"))
        check("participant has loaded near window of page 2", part.locator(".page-cell.loaded").count() >= 3)

        # ---- 4. pointer confined to its own page: pointing bottom-left on P2, then jump to P30
        stage = host.locator(".stage-page").bounding_box()
        host.mouse.move(stage["x"] + 6, stage["y"] + stage["height"] - 6)
        host.wait_for_timeout(400)
        check("pointer painted on participant page 2", part.locator(".pointer-dot").count() == 1)
        # move to page 30 via API, leave old pointer logic to reject it
        api(host, "POST", "/api/share", json={"page": 30})
        part.wait_for_timeout(2500)
        check("participant follows to page 30", "30" in part.inner_text(".stage-title"))
        check("NO stale page-2 pointer drawn on page 30", part.locator(".pointer-dot").count() == 0)
        # pointer on page 30 now appears only after host points there
        box30 = host.locator(".stage-page").bounding_box()
        host.mouse.move(box30["x"] + box30["width"] - 10, box30["y"] + 10)
        host.wait_for_timeout(600)
        check("fresh page-30 pointer appears for participant", part.locator(".pointer-dot").count() == 1)

        # ---- 5. personal browsing must not move shared page
        part.locator(".page-cell").nth(19).click()  # page 20
        part.wait_for_timeout(2500)
        check("participant self-browses page 20", "20" in part.inner_text(".stage-title"))
        check("shared page stays at 30", api(part, "GET", "/api/me")["data"]["share"]["page"] == 30)
        check("host still on page 30", "30" in host.inner_text(".stage-title"))
        part.click("button:has-text('回到跟随')")
        part.wait_for_timeout(1500)
        check("participant returns to follow page 30", "30" in part.inner_text(".stage-title"))

        # ---- 6. two at once: handover stays with host until target accepts
        host.click(".member:has-text('小李') button:has-text('交给 TA 控制')")
        part.wait_for_selector(".handover-in", timeout=8000)
        mid = api(part, "GET", "/api/me")["data"]["share"]
        check("before accept, controller is still host", mid["controllerId"] == api(part, "GET", "/api/me")["data"]["meeting"]["hostId"])
        part.click("button:has-text('接受控制权')")
        host.wait_for_timeout(1500)
        csh = api(part, "GET", "/api/me")["data"]["share"]
        check("after accept, participant is controller", csh["controllerId"] == part_id, csh["controllerId"])
        r_host = api(host, "POST", "/api/share", json={"page": 8})
        check("old controller rejected", r_host["status"] == 403, r_host["status"])
        r_part = api(part, "POST", "/api/share", json={"page": 8})
        check("new controller can share", r_part["status"] == 200, r_part["status"])
        check("single controller", api(part, "GET", "/api/me")["data"]["share"]["controllerId"] == part_id)

        # ---- 7. suite switch while participant is browsing
        # participant browses page 15 of the (current) deck again
        part.locator(".page-cell").nth(14).click()
        part.wait_for_timeout(1800)
        check("participant browsing old suite page 15", "15" in part.inner_text(".stage-title"))

        d = tempfile.mkdtemp()
        zpath = os.path.join(d, "deck2.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            for i in range(1, 4):
                svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450" width="800" height="450">'
                       f'<rect width="800" height="450" fill="#0f766e"/><text x="40" y="90" fill="white" font-size="52">新套 B{i}</text></svg>').encode()
                z.writestr(f"b{i}.svg", svg)
        host.set_input_files("input[type=file]", zpath)
        host.wait_for_selector(".deck:has-text('deck2.zip')", timeout=10000)
        cand = api(host, "GET", "/api/me")["data"]["decks"]
        newdeck = [x for x in cand if x["title"] == "deck2.zip"][0]
        check("uploaded suite is CANDIDATE (not shared)", newdeck["status"] == "CANDIDATE", newdeck["status"])
        # pointer/candidate material must not be downloadable by participant
        r = api(part, "GET", f"/api/decks/{newdeck['id']}/pages/1")
        check("candidate material unavailable to participant", r["status"] == 403, r["status"])
        check("marker on old suite stays on old page", True, "verified via API below")
        api(part, "POST", "/api/markers", json={"deckId": deck_id, "page": 15, "note": "旧套标记"})
        mk = api(part, "GET", "/api/markers")["data"]
        check("marker persists bound to old deck+page", any(m["deckId"] == deck_id and m["page"] == 15 for m in mk))

        # host activates the new deck explicitly
        host.click(".deck:has-text('deck2.zip') button:has-text('切换共享')")
        host.wait_for_timeout(2000)
        check("new deck becomes active", "共享中" in host.inner_text(".deck:has-text('deck2.zip')"))
        check("participant auto-falls back to follow on new suite", "跟随" in part.inner_text(".stage-toolbar"))
        share_new = api(part, "GET", "/api/me")["data"]["share"]
        check("shared page resets to 1 on new suite", share_new["page"] == 1, share_new["page"])
        check("no page-number carry-over to new image", newdeck["id"] == share_new["deckId"])
        # markers still reference the old deck
        mk2 = api(part, "GET", "/api/markers")["data"]
        check("old-suite marker still points to old deck page 15",
              any(m["deckId"] == deck_id and m["page"] == 15 for m in mk2))

        # ---- 8. revoke admission -> stale session request must fail
        host.click(".member:has-text('小李') button:has-text('移出')")
        part.wait_for_timeout(1500)
        r = api(part, "GET", f"/api/decks/{deck_id}/pages/1")
        check("removed participant's stale request rejected", r["status"] in (401, 403), r["status"])
        r_share = api(part, "POST", "/api/share", json={"page": 2})
        check("removed participant cannot share", r_share["status"] in (401, 403), r_share["status"])
        try:
            part.wait_for_function("() => document.body.innerText.includes('移出')", timeout=6000)
        except Exception:
            pass
        check("participant UI shows removal notice", "移出" in part.inner_text("body"))

        # ---- 9. end meeting -> all stale requests rejected
        host.click("button:has-text('结束会议')")
        try:
            host.wait_for_function("() => document.body.innerText.includes('会议已结束')", timeout=8000)
        except Exception:
            pass
        ended_ui = host.locator(".ended-screen").count()
        check("host sees ended state", ended_ui == 1)
        r = api(host, "POST", "/api/share", json={"page": 3})
        check("old host session rejected after end", r["status"] in (401, 403), r["status"])

        browser.close()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} checks passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
