"""Opt-in Chromium check against FastAPI with a synthetic authenticated subject."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from jobs import Jobs
from mount import mount
from prepare import canonical, digest

def check_panel(chromium=None):
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        home=Path(tmp)
        cat=canonical(dict(subdomains=[dict(id="A")]))
        (home/"subdomains.json").write_bytes(cat)
        (home/"settings.json").write_bytes(canonical(dict(owner="test",registry=digest(cat))))
        jobs=Jobs(home,"test",lambda:False)
        app=FastAPI()
        mount(app,jobs,lambda:"test")
        client=TestClient(app,client=("127.0.0.1",1))
        browser=pw.chromium.launch(executable_path=chromium,headless=True)
        page=browser.new_page()
        errors=[]
        page.on("pageerror",lambda e:errors.append(str(e)))
        def handle(route):
            req=route.request
            if req.method=="GET":
                route.fulfill(content_type="text/html",body="<body></body>")
                return
            response=client.post(req.url.split("local.test")[1],json=req.post_data_json,
                                 headers={"x-nyx-studio":req.headers["x-nyx-studio"]})
            route.fulfill(status=response.status_code,content_type="application/json",body=response.text)
        page.route("**/*",handle)
        page.goto("https://local.test/")
        source=Path(__file__).with_name("panel.js").read_text(encoding="utf8")
        page.add_script_tag(content=source.replace("export function","function").replace(
            'mode: "closed"','mode: "open"')+"\ntrainingPanel(fetch);")
        page.set_default_timeout(5000)
        page.click("#open")
        page.fill("#name","draft")
        page.fill("#source",'{"prompt":"أهلا","decision":"direct"}')
        page.click("#copy")
        page.get_by_text("Draft saved.").wait_for()
        page.select_option("#draft","draft")
        page.click("#load")
        page.get_by_text("Draft reopened.",exact=False).wait_for()
        page.click("#preview")
        page.get_by_text("Proposed families",exact=False).wait_for()
        page.fill("#why","Greeting")
        page.check("#agree")
        assert page.is_enabled("#start")
        page.fill("#seed","112")
        assert not page.is_enabled("#start")
        page.fill("#source","{}")
        page.click("#preview")
        page.get_by_text("invalid prompt",exact=False).wait_for()
        assert jobs.history()["jobs"]==[] and not errors,errors
        browser.close()
        client.close()

if __name__=="__main__":
    import sys
    check_panel(*sys.argv[1:])
    print("Studio panel fixture passed")
