// Runs the LifeGuard server (Python) in this worker. Messages in: {id, method, path, token, body} | {abort: id}.
// Messages out: {ready} | {progress} | {fatal} | {id, status, headers, body}.
import { loadPyodide } from './pyodide.mjs';

const BASE = new URL('./', import.meta.url).href;
const aborted = new Set();
let backend = null, saved = 0, saving = false, py = null;

const syncfs = (fromDisk) => new Promise((res) => { try { py.FS.syncfs(fromDisk, (e) => res(!e)); } catch { res(false); } });

async function save(changes) {
  if (saving || changes === saved) return;
  saving = true;
  if (await syncfs(false)) saved = changes;
  saving = false;
}

async function start() {
  postMessage({ progress: 'טוענים את השרת להדגמה...' });
  py = await loadPyodide({ indexURL: BASE, packageBaseUrl: BASE, stdout: () => {}, stderr: (m) => console.warn(m) });
  postMessage({ progress: 'מכינים את האפליקציה...' });
  await py.loadPackage(['cryptography'], { messageCallback: () => {}, errorCallback: () => {} });
  const zip = await (await fetch(BASE + 'server.zip')).arrayBuffer();
  py.unpackArchive(zip, 'zip', { extractDir: '/srv' });
  py.FS.mkdirTree('/data');
  try { py.FS.mount(py.FS.filesystems.IDBFS, {}, '/data'); await syncfs(true); } catch { /* private mode: memory only */ }
  py.runPython("import sys; sys.path.insert(0, '/srv')");
  backend = py.pyimport('demo_backend');
  try { backend.boot('/data/demo.db'); } catch (e) {        // a damaged saved copy: start clean
    for (const f of py.FS.readdir('/data')) if (f !== '.' && f !== '..') py.FS.unlink('/data/' + f);
    backend.boot('/data/demo.db');
  }
  setInterval(() => { save(backend.tick()); }, 1000);
  postMessage({ ready: true });
}

const call = (m, path = m.path) => JSON.parse(backend.handle(m.method, path, m.token || null, m.body || null));

self.onmessage = async ({ data: m }) => {
  if (m.abort) { aborted.add(m.abort); return; }
  try {
    let r;
    const wait = m.method === 'GET' && /^\/v1\/notifications\?/.test(m.path) && /[?&]wait=(\d+)/.exec(m.path);
    if (wait) {                                             // long poll: ask again until something arrives
      const path = m.path.replace(/([?&])wait=\d+/, '$1wait=0'), end = Date.now() + Math.min(+wait[1], 25) * 1000;
      for (;;) {
        r = call(m, path);
        if (r.status !== 200 || JSON.parse(r.body).notifications.length || Date.now() >= end || aborted.has(m.id)) break;
        await new Promise((res) => setTimeout(res, 600));
      }
    } else r = call(m);
    if (!aborted.delete(m.id)) postMessage({ id: m.id, ...r });
  } catch (e) {
    console.error(e);
    postMessage({ id: m.id, status: 500, headers: [['Content-Type', 'application/json']], body: '{"error":"internal","message":"שגיאה בהדגמה"}' });
  }
};

start().catch((e) => { console.error(e); postMessage({ fatal: String((e && e.message) || e).slice(0, 200) }); });
