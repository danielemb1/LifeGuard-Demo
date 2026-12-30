# -*- coding: utf-8 -*-
"""
The real LifeGuard server code, running inside the visitor's browser (Pyodide) for the QR demo on GitHub Pages.

- No network server: worker.js passes each /v1 request here and gets the response back.
- Every phone has its own private database. Nothing reaches real people, SMS, push services or emergency services.
- An automatic demo contact accepts calls and answers, so a single visitor can try the whole flow.
- Identity documents are refused, and the only outside requests are walking routes and weather.
Also runs in ordinary Python for the tests (tests/test_web_demo.py).
"""
import email.message
import io
import json
import re
import secrets
import sys
import threading
import time
import types
import urllib.error
import urllib.request

IN_BROWSER = sys.platform == "emscripten"
ALLOWED_HOSTS = ("https://routing.openstreetmap.de/", "https://api.open-meteo.com/")
NET_TIMEOUT_S = 8


class _Response(io.BytesIO):
    def __init__(self, status, body, headers):
        super().__init__(body)
        self.status = self.code = status
        self.headers = headers

    def getcode(self):
        return self.status


def _urlopen(req, data=None, timeout=None, **_):
    """urllib over the worker's synchronous XMLHttpRequest, only to the two services the demo needs."""
    url, method = (req, "GET") if isinstance(req, str) else (req.full_url, req.get_method())
    if method != "GET" or not url.startswith(ALLOWED_HOSTS):
        raise urllib.error.URLError("not available in the demo")
    from js import XMLHttpRequest
    xhr = XMLHttpRequest.new()
    try:
        xhr.open("GET", url, False)
        xhr.timeout = int(min(timeout or NET_TIMEOUT_S, NET_TIMEOUT_S) * 1000)
        xhr.send(None)
    except Exception as e:  # noqa: BLE001 - JsException: offline, CORS or timeout
        raise urllib.error.URLError(str(e)[:120]) from None
    body, headers = str(xhr.responseText or "").encode("utf-8"), email.message.Message()
    if not 200 <= xhr.status < 300:
        raise urllib.error.HTTPError(url, xhr.status, str(xhr.statusText), headers, io.BytesIO(body))
    return _Response(xhr.status, body, headers)


def _single_thread():
    """Pyodide has no threads: the server's loops are driven by tick(), short helper threads run in place."""
    threading.Lock = threading.RLock          # a helper started under a lock now runs on the same thread

    def start(self):
        if not self.name.startswith("LG-"):
            self.run()
    threading.Thread.start = start
    threading.Thread.join = lambda self, timeout=None: None
    threading.Thread.is_alive = lambda self: False
    urllib.request.urlopen = _urlopen
    import hashlib
    if not hasattr(hashlib, "pbkdf2_hmac"):   # Pyodide's hashlib has no OpenSSL
        def pbkdf2_hmac(name, password, salt, iterations, dklen=None):
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            return PBKDF2HMAC(hashes.SHA256(), dklen or 32, salt, iterations).derive(password)
        hashlib.pbkdf2_hmac = pbkdf2_hmac


if IN_BROWSER:
    _single_thread()

from server import lifeguard_server as L  # noqa: E402

FRIEND, GUEST, VOL = "demo-f-", "demo-g-", "demo-v-"
VOLUNTEERS = (("1", "מאיה (מתנדבת להדגמה)"), ("2", "רון (מתנדב להדגמה)"))
ACCEPT_AFTER_S, ON_WAY_AFTER_S, ARRIVE_AFTER_S, INCOMING_MAX_S = 4, 8, 35, 180
_server = None


# ---------------------------------------------------------------- demo-only endpoints
def _start(h, query):
    svc, sid = h.svc, secrets.token_hex(3)
    guest, friend, pw = GUEST + sid, FRIEND + sid, secrets.token_urlsafe(18)
    svc.register(guest, pw, "אורח/ת", ip="127.0.0.1")
    svc.register(friend, secrets.token_urlsafe(18), "דנה (איש קשר להדגמה)", ip="127.0.0.1")
    svc.invite(guest, friend)
    svc.respond_invite(friend, guest, True)
    svc.invite(friend, guest)
    svc.respond_invite(guest, friend, True)
    for n in svc._q("SELECT id FROM notifications WHERE username=? AND received_at IS NULL", (guest,)):
        svc.mark_received(guest, n["id"])     # the set-up notices must not cover the home screen
    return svc.login(guest, pw, device="LifeGuard demo", ip="127.0.0.1")


def _incoming(h, query):
    """The demo contact calls the visitor, to show the receiving side."""
    svc, user = h.svc, h._user()[0]
    if not user.startswith(GUEST):
        raise L.ApiError(403, "demo_only", "קריאה לדוגמה זמינה רק לחשבון האורח. אפשר ללחוץ על איפוס")
    friend = FRIEND + user[len(GUEST):]
    for r in svc._q("SELECT id FROM incidents WHERE owner=? AND status='active'", (friend,)):
        svc.update_incident(friend, r["id"], {"status": "resolved"})
    p = svc._q("SELECT lat, lon FROM presence WHERE username=?", (user,), one=True)
    lat, lon = (p["lat"], p["lon"]) if p else (32.0853, 34.7818)
    inc = svc.create_incident(friend, "demo-" + secrets.token_hex(8), "loud", trigger="manual", location={
        "lat": lat + .0031, "lon": lon + .0022, "accuracy_m": 12, "is_precise": True},
        profile={"display_name": "דנה (הדגמה)", "notes": "קריאה לדוגמה בלבד"})
    return {"ok": True, "id": inc["id"]}


def _no_identity(h, query):
    raise L.ApiError(403, "demo_no_identity", "אימות זהות כבוי בהדגמה. אין לשלוח צילום של תעודה")


def _no_push(h, query):
    raise L.ApiError(503, "demo_no_push", "התראות כשהאפליקציה סגורה לא זמינות בהדגמה")


_DEMO_ROUTES = [("POST", re.compile("^/v1/demo/start$"), _start),
                ("POST", re.compile("^/v1/demo/incoming$"), _incoming),
                ("POST", re.compile("^/v1/me/volunteer/identity$"), _no_identity),
                ("GET", re.compile("^/v1/push/public-key$"), _no_push)]


# ---------------------------------------------------------------- the automatic contact
def _safely(fn, *a, **k):
    try:
        return fn(*a, **k)
    except L.ApiError:                        # the visitor closed or cancelled in the meantime
        return None


def _contact(svc, now):
    """All state is read from the database, so a page reload continues from the same place."""
    for n in svc._q("SELECT id, username FROM notifications WHERE received_at IS NULL AND "
                    "(username LIKE 'demo-f-%' OR username LIKE 'demo-v-%') LIMIT 200"):
        _safely(svc.mark_received, n["username"], n["id"])
    for r in svc._q("SELECT r.incident_id AS iid, r.username AS bot, r.response, i.created_at FROM recipients r "
                    "JOIN incidents i ON i.id=r.incident_id WHERE i.status='active' AND i.owner NOT LIKE 'demo-f-%' "
                    "AND r.username LIKE 'demo-f-%' AND r.state IN ('notified','delivered','accepted')"):
        age = now - r["created_at"]
        if not r["response"] and age > ACCEPT_AFTER_S:
            _safely(svc.respond, r["bot"], r["iid"], "accept")
        elif r["response"] == "accept" and age > ON_WAY_AFTER_S:
            _safely(svc.respond, r["bot"], r["iid"], "on_my_way")
            _safely(svc.add_message, r["bot"], r["iid"], quick="on_my_way")
        elif r["response"] == "on_my_way" and age > ARRIVE_AFTER_S:
            _safely(svc.respond, r["bot"], r["iid"], "arrived")
    for i in svc._q("SELECT id, owner, created_at FROM incidents WHERE status='active' AND owner LIKE 'demo-f-%'"):
        if now - i["created_at"] > INCOMING_MAX_S:
            _safely(svc.update_incident, i["owner"], i["id"], {"status": "resolved"})
        elif (svc._q("SELECT 1 FROM recipients WHERE incident_id=? AND state='accepted'", (i["id"],), one=True)
              and not svc._q("SELECT 1 FROM messages WHERE incident_id=? AND sender=?", (i["id"], i["owner"]), one=True)):
            _safely(svc.add_message, i["owner"], i["id"], "תודה! ראיתי שקיבלת את הקריאה. (הודעה אוטומטית)")
    _place_volunteers(svc)


def _place_volunteers(svc):
    """The demo volunteers are always near the visitor."""
    p = svc._q("SELECT lat, lon FROM presence WHERE username NOT LIKE 'demo-f-%' AND username NOT LIKE 'demo-v-%' "
               "ORDER BY updated_at DESC LIMIT 1", one=True)
    if p and (p["lat"], p["lon"]) != _server.near:
        _server.near = (p["lat"], p["lon"])
        for k, (n, _) in enumerate(VOLUNTEERS, 1):
            svc.update_presence(VOL + n, p["lat"] + .004 * k, p["lon"] - .003 * k, True, 15, "demo")


# ---------------------------------------------------------------- called by worker.js
def boot(db_path):
    global _server
    L.ROUTES[:] = _DEMO_ROUTES + [r for r in L.ROUTES if r not in _DEMO_ROUTES]
    svc = L.LifeGuardService(db_path, 30.0, public_url="")
    svc._con.execute("PRAGMA journal_mode=DELETE")     # one file, so the browser can save it as it is
    svc._after_notify = lambda *a, **k: None           # no push services in the demo
    svc.identity_verified_set = lambda: {VOL + n for n, _ in VOLUNTEERS}
    svc.identity_ok = lambda user: user.startswith(VOL)
    _server = types.SimpleNamespace(service=svc, stopping=threading.Event(), admin_token=None, near=None)
    for n, name in VOLUNTEERS:
        if not svc._q("SELECT 1 FROM users WHERE username=?", (VOL + n,), one=True):
            svc.register(VOL + n, secrets.token_urlsafe(18), name, ip="127.0.0.1")
            svc.set_volunteer(VOL + n, True, 5, ["first_aid"])
            svc.admin_verify(VOL + n, True, "demo")
    return svc


class _Request(L.Handler):
    """One HTTP request from memory through the server's own Handler."""

    def __init__(self, raw):  # noqa: super().__init__ would read from a socket
        self.server, self.client_address = _server, ("127.0.0.1", 0)
        self.rfile, self.wfile = io.BytesIO(raw), io.BytesIO()
        self.connection = self.request = None
        self.close_connection = True
        self.handle_one_request()


def handle(method, path, token=None, body=None):
    """-> JSON string: {"status", "headers", "body"}."""
    data = (body or "").encode("utf-8")
    head = [f"{method} {path} HTTP/1.1", "Host: demo", f"Content-Length: {len(data)}", "Content-Type: application/json"]
    if token:
        head.append("Authorization: Bearer " + re.sub(r"[^A-Za-z0-9_\-]", "", token))
    raw = _Request("\r\n".join(head).encode("latin-1", "ignore") + b"\r\n\r\n" + data).wfile.getvalue()
    if path == "/v1/me/presence" and method == "PUT":
        _place_volunteers(_server.service)        # before the app asks who is nearby
    top, _, payload = raw.partition(b"\r\n\r\n")
    lines = top.decode("latin-1").split("\r\n")
    return json.dumps({"status": int(lines[0].split(" ")[1]), "body": payload.decode("utf-8", "replace"),
                       "headers": [ln.split(": ", 1) for ln in lines[1:] if ln.startswith(("Date: ", "Content-Type: "))]})


def tick():
    """What the server's background loops do, once a second. -> total changes (worker.js saves when it grows)."""
    svc = _server.service
    for fn in (svc.run_dispatch_queue, lambda: svc.run_escalation_tick(dispatch_queue=False), lambda: _contact(svc, time.time())):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - like the server's loops: log and go on
            sys.stderr.write(f"[demo tick] {type(e).__name__}: {e}\n")
    return svc._con.total_changes
