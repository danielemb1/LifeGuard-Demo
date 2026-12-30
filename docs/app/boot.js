// Entrance of the QR demo: starts the in-browser server, opens a guest account, then loads the unchanged app.
const $ = (id) => document.getElementById(id);
const worker = new Worker('/LifeGuard-Demo/app/py/worker.js', { type: 'module' });
const waiting = new Map();
let seq = 0, ready;
const serverReady = new Promise((resolve, reject) => { ready = { resolve, reject }; });

worker.onmessage = ({ data: m }) => {
  if (m.progress) $('demo-status').textContent = m.progress;
  else if (m.ready) ready.resolve();
  else if (m.fatal) ready.reject(new Error(m.fatal));
  else { const w = waiting.get(m.id); waiting.delete(m.id); if (w) w(m); }
};
worker.onerror = () => ready.reject(new Error('worker'));

// /v1 requests go to the worker; everything else goes to the network as usual
const netFetch = window.fetch.bind(window);
window.fetch = (input, init = {}) => {
  const url = new URL(typeof input === 'string' ? input : input.url || input, location.href);
  if (url.origin !== location.origin || !url.pathname.startsWith('/v1/')) return netFetch(input, init);
  return serverReady.then(() => new Promise((resolve, reject) => {
    const id = ++seq, signal = init.signal;
    const stop = () => { waiting.delete(id); worker.postMessage({ abort: id }); reject(new DOMException('aborted', 'AbortError')); };
    if (signal && signal.aborted) { stop(); return; }
    if (signal) signal.addEventListener('abort', stop, { once: true });
    waiting.set(id, (m) => {
      if (signal) signal.removeEventListener('abort', stop);
      resolve(new Response(m.status === 204 || m.status === 304 ? null : m.body, { status: m.status, headers: m.headers }));
    });
    const h = new Headers(init.headers || {});
    worker.postMessage({ id, method: init.method || 'GET', path: url.pathname + url.search, body: init.body || null,
      token: (h.get('Authorization') || '').replace(/^Bearer /, '') });
  }));
};

// app.js passes null children to append / replaceChildren in a few places, and the DOM prints them as "null"
for (const name of ['append', 'replaceChildren']) {
  const dom = Element.prototype[name];
  Element.prototype[name] = function (...kids) { return dom.apply(this, kids.filter((k) => k != null)); };
}

const { getToken, setSession, clearSession } = await import('/LifeGuard-Demo/app/api.js');
const post = async (path) => {
  const r = await fetch('/v1' + path, { method: 'POST', body: '{}', headers: { Authorization: 'Bearer ' + (getToken() || '') } });
  const b = await r.json();
  if (!r.ok) throw new Error(b.message);
  return b;
};
const say = (text) => { const el = $('demo-msg'); el.textContent = text; el.hidden = !text; };

async function reset() {
  localStorage.clear();
  const r = await post('/demo/start');
  setSession(r.token, { username: r.username, display_name: r.display_name });
}

$('demo-retry').addEventListener('click', () => location.reload());
$('demo-help').addEventListener('click', () => $('demo-dialog').showModal());
$('demo-incoming').addEventListener('click', async () => {
  try { await post('/demo/incoming'); say(''); $('demo-dialog').close(); location.hash = '#home'; scrollTo(0, 0); } catch (e) { say(e.message); }
});
$('demo-reset').addEventListener('click', async () => { try { await reset(); location.replace(location.pathname); } catch (e) { say(e.message); } });

try {
  const slow = setTimeout(() => { $('demo-status').textContent = 'עוד רגע... הטעינה הראשונה ארוכה יותר ברשת איטית.'; }, 15000);
  await serverReady;
  clearTimeout(slow);
  const me = getToken() ? await fetch('/v1/me', { headers: { Authorization: 'Bearer ' + getToken() } }) : null;
  if (!me || !me.ok) { clearSession(); await reset(); }
  if (!location.hash) history.replaceState(null, '', '#home');
  await import('/LifeGuard-Demo/app/app.js');
  $('demo-load').remove();
  $('demo-bar').hidden = false;
} catch (e) {
  console.error(e);
  $('demo-status').textContent = 'ההדגמה לא נטענה. בדקו את החיבור ונסו שוב, או עדכנו את הדפדפן (Chrome או Safari).';
  $('demo-retry').hidden = false;
}
