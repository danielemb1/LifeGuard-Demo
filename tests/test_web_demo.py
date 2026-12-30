# -*- coding: utf-8 -*-
"""
הדגמת הברקוד (docs/app, tools/web_demo): שרת LifeGuard שרץ בדפדפן של המבקר/ת. כאן נבדק אותו קוד ב-Python רגיל:
כניסה בלי הרשמה, איש קשר אוטומטי, קריאה לדוגמה, ובלי תעודות זהות. וגם: מה שמוגש ב-docs/app תואם לקוד השרת.
"""
import importlib.util
import io
import json
import os
import subprocess
import sys
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "tools", "web_demo")

SCENARIO = r'''
import json, sys, time
import demo_backend as D
D.ACCEPT_AFTER_S, D.ON_WAY_AFTER_S, D.ARRIVE_AFTER_S = -1, -1, -1      # no waiting in the test
D.boot(sys.argv[1])
def api(method, path, body=None, token=None, status=200):
    r = json.loads(D.handle(method, "/v1" + path, token, json.dumps(body) if body is not None else None))
    assert r["status"] == status, (path, r)
    return json.loads(r["body"])
t = api("POST", "/demo/start", {})["token"]
loc = {"lat": 32.08, "lon": 34.78, "is_precise": True}
api("PUT", "/me/presence", loc, t)
assert len(api("GET", "/community/summary?radius_km=5", token=t)["volunteers"]) == 2
for mode in ("loud", "silent"):
    iid = api("POST", "/incidents", {"client_id": mode, "mode": mode, "location": loc}, t)["id"]
    for _ in range(4):
        D.tick()
    view = api("GET", "/incidents/" + iid, token=t)
    assert view["messages"] and view["recipients"][0]["response"] == "arrived", view
    assert api("PATCH", "/incidents/" + iid, {"status": "resolved"}, t)["status"] == "resolved"
call = api("POST", "/demo/incoming", {}, t)["id"]
assert [i["id"] for i in api("GET", "/incidents/inbox", token=t)["incidents"]] == [call]
api("POST", f"/incidents/{call}/respond", {"action": "accept"}, t)
D.tick()
assert api("GET", "/incidents/" + call, token=t)["messages"]
api("POST", "/me/volunteer/identity", {}, t, status=403)
api("GET", "/push/public-key", token=t, status=503)
api("GET", "/me", status=401)
print("DEMO OK")
'''


def test_demo_flow(tmp_path):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((ROOT, DEMO)), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-c", SCENARIO, str(tmp_path / "demo.db")], cwd=ROOT, env=env, timeout=120,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "DEMO OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]


def test_published_demo_is_complete():
    app = os.path.join(ROOT, "docs", "app")
    if not os.path.isdir(app):
        pytest.skip("docs/app לא נבנה")
    spec = importlib.util.spec_from_file_location("web_demo_build", os.path.join(DEMO, "build.py"))
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    with open(os.path.join(app, "py", "server.zip"), "rb") as fh:
        z = zipfile.ZipFile(io.BytesIO(fh.read()))
    assert {"demo_backend.py", "storage.py", "server/lifeguard_server.py"} <= set(z.namelist())
    with open(os.path.join(app, "py", "pyodide-lock.json"), encoding="utf-8") as fh:
        lock = json.load(fh)["packages"]
    for name in build.WHEELS:
        assert build.sha(os.path.join(app, "py", lock[name]["file_name"])) == lock[name]["sha256"]
    with open(os.path.join(app, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    assert "/LifeGuard-Demo/app/boot.js" in html and '"/app/' not in html
