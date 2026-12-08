"""Browser check for the transport pause card + already-loaded visibility."""
import os
import re
import sys
from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8000")
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (("— " + str(detail)) if detail else ""))


def api(pg, method, path, body=None):
    js = """async ({method,path,body}) => {
      const init = {method, headers:{'Content-Type':'application/json'}, credentials:'same-origin'};
      if (body !== null) init.body = JSON.stringify(body);
      const r = await fetch(path, init);
      let d=null; try{d=await r.json()}catch(e){}
      return {status:r.status, data:d};
    }"""
    res = pg.evaluate(js, {"method": method, "path": path, "body": body})
    if isinstance(res.get("data"), dict) and res["data"].get("ok") is True:
        res["data"] = res["data"]["data"]
    return res


def main():
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"])
        host = b.new_context(viewport={"width": 1500, "height": 960}).new_page()
        part = b.new_context(viewport={"width": 1500, "height": 960}).new_page()
        host.goto(BASE); host.click(".tabs button:has-text('发起会议')")
        host.fill("input[placeholder='产品评审会']", "P"); host.click(".lobby-card button.primary")
        host.wait_for_selector(".app-header")
        code = re.search(r"邀请码\s*([A-Z0-9]+)", host.inner_text(".meeting-meta .sub")).group(1)
        host.click("button:has-text('导入模拟资料')")
        host.wait_for_selector(".stage-image", timeout=15000)
        deck = api(host, "GET", "/api/me")["data"]["share"]["deckId"]

        part.goto(BASE); part.fill("input[placeholder='例如 R1A2B3']", code)
        part.fill("input[placeholder='参会者姓名']", "停")
        part.click(".lobby-card button.primary")
        part.wait_for_function("() => document.body.innerText.includes('等待')", timeout=15000)
        pid = api(part, "GET", "/api/me")["data"]["me"]["id"]
        host.wait_for_selector(".member:has-text('停')")
        host.click(".member:has-text('停') button:has-text('批准入场')")
        part.wait_for_selector(".stage-image", timeout=20000)
        check("participant sees page 2 with loaded window", part.locator(".page-cell.loaded").count() >= 3)

        # Pause material endpoint for 2s on the participant side.
        part.click("button:has-text('暂停资料端 2s')")
        # while paused, host jumps to 30 — the share message must still arrive
        api(host, "POST", "/api/share", body={"page": 30})
        part.wait_for_timeout(600)
        # shared page indicator should have moved even while material is paused
        share_page = api(part, "GET", "/api/me")["data"]["share"]["page"]
        check("share message reaches client during pause", share_page == 30, share_page)
        check("transport shows waiting for missing pages", "补取" in part.inner_text(".transport-live") or
              "补取" in part.inner_text(".stage-status-row") or part.locator(".live-chip").count() == 1)
        # already-loaded page 2 can still be viewed via the page grid while paused
        part.locator(".page-cell").nth(1).click()
        part.wait_for_timeout(300)
        check("already-loaded page remains viewable during pause",
              part.locator(".page-cell.loaded").count() >= 3)
        # after the pause ends, missing near-window pages arrive and page 30 renders
        if part.locator("button:has-text('回到跟随')").count():
            part.click("button:has-text('回到跟随')")
        try:
            part.wait_for_function(
                "() => document.querySelectorAll('.page-cell.loaded').length >= 6", timeout=8000
            )
        except Exception:
            pass
        check("page 30 eventually renders after pause", "30" in part.inner_text(".stage-title"))
        check("near window of 30 fully loaded (1/2/3 + 29/30/31)", part.locator(".page-cell.loaded").count() >= 6,
              part.locator(".page-cell.loaded").count())

        # cancel download while following
        api(host, "POST", "/api/share", body={"page": 12})
        part.wait_for_timeout(300)
        part.click("button:has-text('取消下载')")
        part.wait_for_timeout(800)
        check("cancel shows you are still in the meeting", api(part, "GET", "/api/me")["status"] == 200)
        check("cancel does not leave meeting", api(part, "GET", "/api/me")["data"]["me"]["status"] == "ADMITTED")

        b.close()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} checks passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
