# -*- coding: utf-8 -*-
"""
Builds the QR demo for GitHub Pages: docs/app/ (the PWA + the server code running in the browser) and docs/app.html
(the address printed in the QR code). Generated files - change the sources and run again:

    python tools/web_demo/build.py --pyodide <folder with the Pyodide core and wheels>

--pyodide: files from the official release https://github.com/pyodide/pyodide/releases (checked against its own lock file).
Map layers that are not in git (models/*.json.gz) are left out unless --with-layers is given: check their licences first.
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))
CORE = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
WHEELS = ("cryptography", "cffi", "pycparser", "six")
LAYERS = ("street_lights_grid.json.gz", "safety_layers.json.gz", "risk_factors_grid.json.gz")
CLAP = ("clap_audio.onnx", "clap_head.json", "clap_head.bin")
TEXT = (".js", ".mjs", ".html", ".css", ".webmanifest")
SKIP_SERVER = ("admin.py",)

OVERLAY = """
  <div id="demo-load" role="status">
    <img src="/app/icon-192.png" alt="">
    <h1>LifeGuard</h1>
    <p id="demo-status">טוענים את ההדגמה...</p>
    <progress></progress>
    <button type="button" id="demo-retry" hidden>ניסיון נוסף</button>
    <p class="small">הדגמה בלבד. בחירום אמיתי חייגו 100 / 101 / 102.</p>
  </div>
"""
BAR = """
  <div id="demo-bar" hidden><span>הדגמה: הקריאות לא נשלחות באמת</span><button type="button" class="secondary" id="demo-help">מה לנסות?</button></div>
"""
DIALOG = """
  <dialog id="demo-dialog" aria-labelledby="demo-title">
    <h2 id="demo-title">מה לנסות</h2>
    <ul>
      <li><b>SOS:</b> בבית, החזקה או לחיצה ואישור. איש הקשר להדגמה עונה תוך כמה שניות.</li>
      <li><b>מצוקה שקטה:</b> אותה קריאה, בלי צליל ובלי מסך בולט.</li>
      <li><b>ליווי הביתה:</b> טיימר עם יעד, ואישור הגעה.</li>
      <li><b>סביבה:</b> השוואת מסלולי הליכה ליעד שבוחרים. דורש אישור מיקום.</li>
      <li><b>האזנה לסכנה:</b> מפעילים בפרופיל. ההפעלה הראשונה מורידה כ-80MB, אז עדיף Wi-Fi.</li>
      <li><b>קהילה, מעגל ביטחון ופרופיל:</b> מתנדבים, אנשי קשר, הזמנות ומידע רפואי.</li>
    </ul>
    <p class="small">כל טלפון עובד בנפרד, ולכן הזמנה לטלפון אחר לא תעבור בהדגמה. הנתונים נשמרים רק בטלפון הזה.</p>
    <p class="error" id="demo-msg" role="alert" hidden></p>
    <button type="button" id="demo-incoming">לקבל קריאת חירום לדוגמה</button>
    <button type="button" class="secondary" id="demo-reset">איפוס והתחלה מחדש</button>
    <form method="dialog"><button class="secondary">סגירה</button></form>
  </dialog>
"""
ENTRY = """<!doctype html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LifeGuard</title>
<meta http-equiv="refresh" content="0; url=app/">
</head>
<body style="font-family:system-ui,Arial,sans-serif;text-align:center;padding:3rem 1rem">
<!-- The printed QR code points here. Keep this address: https://ariel-vibe-algorithm.github.io/LifeGuard-/app.html -->
<p><a href="app/">כניסה להדגמה של LifeGuard</a></p>
</body>
</html>
"""


def once(text, old, new, where):
    if text.count(old) != 1:
        raise SystemExit(f"{where}: expected exactly one {old[:60]!r}, found {text.count(old)}")
    return text.replace(old, new)


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def server_zip(layers):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def add(src, name):
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))      # same input -> same bytes
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(src, "rb") as fh:
                z.writestr(info, fh.read())
        for f in ("storage.py", "context_risk.py"):
            add(os.path.join(ROOT, f), f)
        for f in sorted(os.listdir(os.path.join(ROOT, "server"))):
            if f.endswith(".py") and f not in SKIP_SERVER:
                add(os.path.join(ROOT, "server", f), "server/" + f)
        add(os.path.join(HERE, "demo_backend.py"), "demo_backend.py")
        for f in LAYERS if layers else ():
            if os.path.isfile(os.path.join(ROOT, "models", f)):
                add(os.path.join(ROOT, "models", f), "models/" + f)
                print("map layer included:", f)
    return buf.getvalue()


def build(pyodide, base, layers):
    docs = os.path.join(ROOT, "docs")
    out, web = os.path.join(docs, "app"), os.path.join(ROOT, "server", "web")
    if os.path.isdir(out):
        shutil.rmtree(out)
    shutil.copytree(web, out)
    for f in CLAP:
        shutil.copy2(os.path.join(ROOT, "models", f), os.path.join(out, "models", f))
    for f in ("boot.js", "demo.css"):
        shutil.copy2(os.path.join(HERE, f), os.path.join(out, f))

    py = os.path.join(out, "py")
    os.makedirs(py)
    with open(os.path.join(pyodide, "pyodide-lock.json"), encoding="utf-8") as fh:
        lock = json.load(fh)
    for f in CORE:
        shutil.copy2(os.path.join(pyodide, f), os.path.join(py, f))
    for name in WHEELS:
        p = lock["packages"][name]
        src = os.path.join(pyodide, p["file_name"])
        if sha(src) != p["sha256"]:
            raise SystemExit(f"{p['file_name']} does not match pyodide-lock.json")
        shutil.copy2(src, os.path.join(py, p["file_name"]))
    shutil.copy2(os.path.join(HERE, "worker.js"), os.path.join(py, "worker.js"))
    with open(os.path.join(py, "server.zip"), "wb") as fh:
        fh.write(server_zip(layers))
    with open(os.path.join(py, "NOTICE.md"), "w", encoding="utf-8") as fh:
        fh.write("Pyodide " + lock["info"].get("version", "") + " (Python " + lock["info"]["python"] + "), MPL-2.0, "
                 "https://github.com/pyodide/pyodide. Unmodified release files.\n"
                 "cryptography (Apache-2.0 / BSD-3-Clause), cffi (MIT), pycparser (BSD-3-Clause), six (MIT): Pyodide builds.\n"
                 "server.zip: this repository's server code.\n")

    def edit(name, *pairs):
        path = os.path.join(out, name)
        with open(path, encoding="utf-8") as fh:
            t = fh.read()
        for old, new in pairs:
            t = once(t, old, new, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(t)

    edit("index.html",
         ('<script type="module" src="/app/app.js"></script>',
          '<link rel="stylesheet" href="/app/demo.css">\n  <script type="module" src="/app/boot.js"></script>'),
         ("<body>\n", "<body>\n" + OVERLAY), ("  </header>\n", "  </header>\n" + BAR), ("</body>", DIALOG + "</body>"))
    # 80MB must not download by itself on a visitor's mobile data: only after "listening" is turned on
    edit("hazard.js", ("      scheduleClapDownload(5);                              // checks",
                       "      // demo: downloaded only when listening is turned on. Was: scheduleClapDownload(5) checks"))
    edit("sw.js", ("  // network first (so updates arrive)",
                   "  if (url.pathname.startsWith('/app/py/')) {   // demo runtime: large and versioned with the cache name\n"
                   "    event.respondWith(caches.open(CACHE).then(async (c) => (await c.match(req)) || fetch(req).then((res) => {\n"
                   "      if (res.ok) c.put(req, res.clone()).catch(() => {});\n      return res;\n    })));\n    return;\n  }\n"
                   "  // network first (so updates arrive)"),
         ("'/app/app.js',", "'/app/app.js', '/app/boot.js', '/app/demo.css',"))

    digest = hashlib.sha256()
    for d, dirs, files in os.walk(out):
        dirs.sort()
        for f in sorted(files):
            digest.update(sha(os.path.join(d, f)).encode())
    edit("sw.js", ("'lg-shell-v10'", f"'lg-demo-{digest.hexdigest()[:12]}'"))
    for d, _, files in os.walk(out):       # the site lives under /<repo>/app/, not /app/
        for f in files:
            if f.endswith(TEXT) and not f.startswith(("pyodide", "ort.")):
                path = os.path.join(d, f)
                with open(path, encoding="utf-8") as fh:
                    t = fh.read()
                with open(path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(t.replace("/app/", base))
    with open(os.path.join(docs, "app.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ENTRY)
    open(os.path.join(docs, ".nojekyll"), "w").close()     # serve every file as it is
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
    print(f"docs/app: {size / 1e6:.0f} MB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyodide", required=True)
    ap.add_argument("--base", default="/LifeGuard-/app/", help="path of the demo on the site")
    ap.add_argument("--with-layers", action="store_true")
    a = ap.parse_args()
    build(a.pyodide, a.base, a.with_layers)
