"""Capture README screenshots with CJK fonts (FONTCONFIG_FILE points at /tmp/fonts)."""
import os, re, sys
from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8000")
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "screenshots")


def api(pg, method, path, body=None):
    js = """async ({method,path,body}) => {const init={method,headers:{'Content-Type':'application/json'},credentials:'same-origin'}; if(body!==null)init.body=JSON.stringify(body); const r=await fetch(path,init); let d=null; try{d=await r.json()}catch(e){} return {status:r.status,data:d};}"""
    res = pg.evaluate(js, {"method": method, "path": path, "body": body})
    if isinstance(res.get("data"), dict) and res["data"].get("ok") is True:
        res["data"] = res["data"]["data"]
    return res


def main():
    os.makedirs(OUT, exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"])
        host = b.new_context(viewport={"width": 1560, "height": 1000}).new_page()
        part = b.new_context(viewport={"width": 1560, "height": 1000}).new_page()

        host.goto(BASE); host.wait_for_timeout(1200)
        host.screenshot(path=f"{OUT}/01-lobby.png")

        host.click(".tabs button:has-text('发起会议')")
        host.fill("input[placeholder='产品评审会']", "季度产品评审 · 远程跟会")
        host.click(".lobby-card button.primary")
        host.wait_for_selector(".app-header")
        code = re.search(r"邀请码\s*([A-Z0-9]+)", host.inner_text(".meeting-meta .sub")).group(1)
        host.click("button:has-text('导入模拟资料')")
        host.wait_for_selector(".stage-image", timeout=15000)
        host.wait_for_timeout(1200)
        host.screenshot(path=f"{OUT}/02-host-room.png")

        part.goto(BASE)
        part.fill("input[placeholder='例如 R1A2B3']", code)
        part.fill("input[placeholder='参会者姓名']", "李工")
        part.click(".lobby-card button.primary")
        part.wait_for_selector(".waiting-card", timeout=15000)
        part.wait_for_timeout(700)
        part.screenshot(path=f"{OUT}/03-waiting.png")

        pid = api(part, "GET", "/api/me")["data"]["me"]["id"]
        host.wait_for_selector(".member:has-text('李工')")
        host.click(".member:has-text('李工') button:has-text('批准入场')")
        part.wait_for_selector(".stage-image", timeout=20000)
        part.wait_for_timeout(1000)
        api(host, "POST", "/api/share", body={"page": 30})
        part.wait_for_timeout(2600)
        bb = host.locator(".stage-page").bounding_box()
        host.mouse.move(bb["x"] + bb["width"] * 0.65, bb["y"] + bb["height"] * 0.42)
        host.wait_for_timeout(800)
        host.screenshot(path=f"{OUT}/04-host-follow.png")
        part.screenshot(path=f"{OUT}/05-participant-follow.png")

        part.locator(".page-cell").nth(7).click()
        part.wait_for_timeout(2400)
        part.screenshot(path=f"{OUT}/06-independent-browse.png")

        host.click(".member:has-text('李工') button:has-text('交给 TA 控制')")
        part.wait_for_selector(".handover-in", timeout=8000)
        part.wait_for_timeout(600)
        part.screenshot(path=f"{OUT}/07-handover-pending.png")

        part.click("button:has-text('接受控制权')")
        host.wait_for_timeout(1600)
        host.screenshot(path=f"{OUT}/08-delegated.png")

        # transport busy page: jump far while unloaded, screenshot during fetch
        api(part, "POST", "/api/share", body={"page": 12})
        part.wait_for_timeout(350)
        part.screenshot(path=f"{OUT}/09-transport-fetching.png")

        # revoke
        host.click(".member:has-text('李工') button:has-text('移出')")
        part.wait_for_selector(".ended-screen", timeout=8000)
        part.wait_for_timeout(400)
        part.screenshot(path=f"{OUT}/10-removed.png")

        host.click("button:has-text('结束会议')")
        host.wait_for_selector(".ended-screen", timeout=8000)
        host.wait_for_timeout(400)
        host.screenshot(path=f"{OUT}/11-ended.png")
        b.close()
    print("captured", len(os.listdir(OUT), ), "files")


if __name__ == "__main__":
    main()
