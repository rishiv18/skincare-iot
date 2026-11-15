'use strict';

const KEY_NAME = 'skincare-api-key';
const LED_COUNT = 5;
const CATEGORIES = ['Cleanser', 'Toner', 'Serum', 'Moisturiser', 'Sunscreen', 'Other'];
const DAY_LABELS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];
const DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

const $ = (id) => document.getElementById(id);
let apiKey = '';
let tab = 'today';
let pollTimer = null;
let tickTimer = null;
let lastSession = null;     // last session state seen on the Routine screen
let endedSession = null;    // summary to show after a routine ends
let busy = false;

/* ---------- small helpers ---------- */

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
  return el;
}

function toast(text, ms = 3000) {
  $('toast').textContent = text;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => { $('toast').textContent = ''; }, ms);
}

function uuid() {
  return crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function store(kind) {
  try { return kind === 'local' ? window.localStorage : window.sessionStorage; } catch { return null; }
}
function readKey() {
  for (const kind of ['local', 'session']) {
    try { const v = store(kind)?.getItem(KEY_NAME); if (v) return v; } catch { /* storage blocked */ }
  }
  return '';
}
function saveKey(key, remember) {
  clearKey();
  try { store(remember ? 'local' : 'session')?.setItem(KEY_NAME, key); } catch { /* keep in memory only */ }
}
function clearKey() {
  for (const kind of ['local', 'session']) { try { store(kind)?.removeItem(KEY_NAME); } catch { /* ignore */ } }
}

class ApiError extends Error {
  constructor(status, body) {
    super(typeof body?.detail === 'string' ? body.detail : `Request failed (${status})`);
    this.status = status; this.body = body;
  }
}

async function request(path, { method = 'GET', body, key = apiKey } = {}) {
  let r;
  try {
    r = await fetch(path, {
      method,
      headers: { 'X-API-Key': key, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, { detail: `Can't reach the server at ${location.origin}.` });
  }
  let data = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) throw new ApiError(r.status, data);
  return data;
}

/** API call from inside the app: a rejected key sends the user back to login. */
async function api(path, opts) {
  try {
    return await request(path, opts);
  } catch (e) {
    if (e.status === 401) { signOut("Your key was rejected — sign in again."); }
    throw e;
  }
}

/* ---------- login ---------- */

function loginMessage(e) {
  if (e.status === 401) return "That key doesn't match the server.";
  if (e.status === 503) return 'The server has no key set — start it with SKINCARE_API_KEY.';
  return e.message;
}

async function connect(key, remember, { silent = false } = {}) {
  $('connectBtn').disabled = true;
  $('loginError').textContent = '';
  try {
    await request('/api/health/auth', { key });
    apiKey = key;
    if (remember !== undefined) saveKey(key, remember);
    $('login').hidden = true;
    $('app').hidden = false;
    const current = await api('/api/sessions/current');
    show(current.session ? 'routine' : 'today');
  } catch (e) {
    $('loginError').textContent = silent && e.status === 401 ? 'Your saved key was rejected — sign in again.' : loginMessage(e);
    if (e.status === 401) clearKey();
    showLogin();
  } finally {
    $('connectBtn').disabled = false;
  }
}

function showLogin() {
  stopPolling();
  $('app').hidden = true;
  $('login').hidden = false;
  $('key').focus();
}

function signOut(message = '') {
  apiKey = '';
  clearKey();
  $('key').value = '';
  showLogin();
  $('loginError').textContent = message;
}

$('loginForm').addEventListener('submit', (ev) => {
  ev.preventDefault();
  const key = $('key').value.trim();
  if (!key) { $('loginError').textContent = 'Enter the API key.'; return; }
  connect(key, $('remember').checked);
});
$('logout').addEventListener('click', () => signOut('Signed out.'));

/* ---------- navigation and polling ---------- */

const SCREENS = { today: ['Today', renderToday], routine: ['Routine', renderRoutine],
  products: ['Products', renderProducts], plan: ['Plan', renderPlan] };

function show(name) {
  tab = name;
  stopPolling();
  for (const b of document.querySelectorAll('.tabs button')) {
    if (b.dataset.tab === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  }
  $('screenTitle').textContent = SCREENS[name][0];
  SCREENS[name][1]().catch((e) => { if (e.status !== 401) toast(e.message); });
}

document.querySelector('.tabs').addEventListener('click', (ev) => {
  const b = ev.target.closest('button[data-tab]');
  if (b) show(b.dataset.tab);
});

function startPolling(fn, ms) {
  stopPolling();
  const run = async () => {
    if (document.hidden || busy) return;
    try { await fn(); } catch (e) { if (e.status === 0) setDock(false); }
  };
  pollTimer = setInterval(run, ms);
}
function stopPolling() {
  clearInterval(pollTimer); pollTimer = null;
  clearInterval(tickTimer); tickTimer = null;
}
document.addEventListener('visibilitychange', () => { if (!document.hidden && tab === 'routine') renderRoutine(); });

function setDock(online) { $('dockBadge').hidden = online; }

function view(...children) { $('view').replaceChildren(...children.flat().filter((c) => c != null && c !== false)); }

function bottleLine(b, extra) {
  return h('div', { class: 'row' },
    h('span', { class: 'pos', title: 'LED position' }, b.led_position == null ? '–' : b.led_position + 1),
    h('div', { class: 'grow' }, h('div', { class: 'name' }, b.name),
      h('div', { class: 'sub' }, [b.brand, b.category].filter(Boolean).join(', '))),
    extra || null);
}

/* ---------- Today ---------- */

async function renderToday() {
  const [today, current] = await Promise.all([api('/api/today'), api('/api/sessions/current')]);
  setDock(current.dock_online);
  const running = current.session;
  const block = (routine, label) => {
    const steps = today[routine];
    const isRunning = running && running.routine === routine;
    return h('div', { class: 'block' },
      h('div', { class: 'block-head' }, h('h2', {}, label), h('span', { class: 'muted' },
        steps.length ? `${steps.length} product${steps.length > 1 ? 's' : ''}` : '')),
      steps.length ? steps.map((s) => bottleLine(s.bottle, s.required ? null : h('span', { class: 'badge' }, 'Optional')))
        : h('p', { class: 'empty' }, 'Nothing scheduled. Add products to this routine in Plan.'),
      h('div', { class: 'actions' },
        isRunning ? h('button', { class: 'primary', onclick: () => show('routine') }, 'Resume routine')
          : h('button', { class: 'primary', disabled: !steps.length || !!running, onclick: () => startRoutine(routine) },
            `Start ${label.toLowerCase()}`)));
  };
  const date = new Date(`${today.local_date}T12:00:00`);
  view(h('p', { class: 'muted' }, date.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })),
    block('AM', 'Morning routine'), block('PM', 'Evening routine'));
}

async function startRoutine(routine) {
  try {
    const r = await api('/api/sessions', { method: 'POST', body: { routine, event_id: uuid() } });
    endedSession = null;
    lastSession = r.session;
    show('routine');
  } catch (e) { toast(e.message); }
}

/* ---------- Routine ---------- */

async function renderRoutine() {
  const current = await api('/api/sessions/current');
  setDock(current.dock_online);
  drawRoutine(current.session, current.dock_online);
  startPolling(async () => {
    const c = await api('/api/sessions/current');
    setDock(c.dock_online);
    if (!c.session && lastSession && !endedSession) {
      endedSession = { ...lastSession, outcome: 'ended' };
    }
    if (c.session?.revision !== lastSession?.revision || c.session?.session_id !== lastSession?.session_id
        || !c.session) drawRoutine(c.session, c.dock_online);
  }, 1000);
}

function strip(position, cls) {
  return h('div', { class: 'strip', 'aria-hidden': 'true' },
    Array.from({ length: LED_COUNT }, (_, i) => h('span', { class: `led${i === position ? ` on ${cls}` : ''}` })));
}

function tapBanner(s) {
  const t = s.last_tap;
  if (!t) return null;
  if (t.result === 'match') {
    // only while it still describes this step
    return s.current.selected && t.bottle?.bottle_id === s.current.bottle.bottle_id
      ? h('div', { class: 'banner match' }, `Recognised ${t.bottle.name}.`) : null;
  }
  if (Date.now() - new Date(t.at).getTime() > 15000) return null;
  if (t.result === 'wrong') {
    return h('div', { class: 'banner wrong' }, `That's ${t.bottle.name} — this step is ${s.current.bottle.name}.`);
  }
  return h('div', { class: 'banner unknown' }, 'Unknown tag. Pair it in Products first.');
}

function drawRoutine(s, dockOnline) {
  clearInterval(tickTimer);
  if (!s) {
    lastSession = null;
    if (endedSession) return drawSummary(endedSession);
    return view(h('div', { class: 'block' }, h('h2', {}, 'No routine running'),
      h('p', { class: 'muted' }, 'Start your morning or evening routine from Today.'),
      h('div', { class: 'actions' }, h('button', { class: 'primary', onclick: () => show('today') }, 'Go to Today'))));
  }
  lastSession = s;
  const c = s.current;
  const recentWrong = s.last_tap && s.last_tap.result !== 'match' && Date.now() - new Date(s.last_tap.at).getTime() < 3000;
  const ledClass = recentWrong ? 'wrong' : c.status === 'selected' ? 'selected' : '';
  const timer = c.timer_seconds ? h('div', { class: 'timer', 'aria-live': 'off' }) : null;
  const complete = h('button', { class: 'primary', onclick: () => resolve('complete') }, 'Done');
  const skip = h('button', { onclick: () => resolve('skip') }, 'Skip');
  view(
    strip(c.bottle.led_position, ledClass),
    h('p', { class: 'strip-caption' }, c.bottle.led_position == null
      ? 'This bottle has no dock position yet.' : `Take the bottle at position ${c.bottle.led_position + 1}.`),
    dockOnline ? null : h('div', { class: 'banner offline' }, "The dock isn't responding. You can still mark steps done here."),
    h('p', { class: 'step-count' }, `Step ${s.index + 1} of ${s.total}`),
    h('div', { class: 'product-name' }, c.bottle.name),
    h('p', { class: 'muted' }, [c.bottle.brand, c.bottle.category].filter(Boolean).join(', '), ' ',
      c.required ? null : h('span', { class: 'badge' }, 'Optional')),
    timer,
    tapBanner(s),
    h('div', { class: 'routine-actions' }, complete, skip),
    h('div', { class: 'block' }, h('h2', {}, s.routine === 'AM' ? 'Morning routine' : 'Evening routine'),
      h('ol', { class: 'steps-list' }, s.steps.map((st, i) => h('li', { class: i === s.index ? 'current' : '' },
        h('span', {}, st.name), h('span', { class: `status-${st.status}` }, statusLabel(st.status, i === s.index))))),
      h('div', { class: 'actions' }, h('button', { class: 'link', onclick: abandon }, 'End routine early'))),
  );
  if (timer) {
    const tick = () => {
      const left = Math.max(0, c.timer_seconds - Math.floor((Date.now() - new Date(c.started_at).getTime()) / 1000));
      timer.textContent = left ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` : 'Ready';
      timer.classList.toggle('done', !left);
    };
    tick();
    tickTimer = setInterval(tick, 250);
  }
}

function statusLabel(status, isCurrent) {
  if (status === 'completed') return 'Done';
  if (status === 'skipped') return 'Skipped';
  if (status === 'selected') return 'Picked up';
  return isCurrent ? 'Now' : '';
}

async function resolve(action) {
  const s = lastSession;
  if (!s?.current || busy) return;
  busy = true;
  for (const b of document.querySelectorAll('.routine-actions button')) b.disabled = true;
  try {
    const r = await api(`/api/sessions/${s.session_id}/steps/${s.current.step_id}/${action}`,
      { method: 'POST', body: { event_id: uuid(), revision: s.revision } });
    if (r.session.outcome !== 'in_progress') { endedSession = r.session; lastSession = null; return drawSummary(r.session); }
    drawRoutine(r.session, $('dockBadge').hidden);
  } catch (e) {
    if (e.status === 409 && e.body?.session) {
      toast('Updated from another device.');
      const fresh = e.body.session;
      if (fresh.outcome !== 'in_progress') { endedSession = fresh; drawSummary(fresh); } else drawRoutine(fresh, $('dockBadge').hidden);
    } else if (e.status !== 401) toast(e.message);
  } finally {
    busy = false;
  }
}

async function abandon() {
  const s = lastSession;
  if (!s || !confirm('End this routine now? Steps you have not done will count as not done.')) return;
  try {
    const r = await api(`/api/sessions/${s.session_id}/abandon`, { method: 'POST', body: { event_id: uuid() } });
    endedSession = r.session; lastSession = null; drawSummary(r.session);
  } catch (e) { toast(e.message); }
}

function drawSummary(s) {
  stopPolling();
  const done = s.steps.filter((x) => x.status === 'completed').length;
  const skipped = s.steps.filter((x) => x.status === 'skipped').length;
  const title = { complete: 'Routine complete', partial: 'Routine finished with skips', abandoned: 'Routine ended' }[s.outcome] || 'Routine ended';
  view(strip(null, ''),
    h('div', { class: 'block' }, h('h2', {}, title),
      h('p', {}, `${done} done, ${skipped} skipped, ${s.total - done - skipped} not reached.`),
      h('ol', { class: 'steps-list' }, s.steps.map((st) => h('li', {}, h('span', {}, st.name),
        h('span', { class: `status-${st.status}` }, statusLabel(st.status, false) || 'Not reached')))),
      h('div', { class: 'actions' }, h('button', { class: 'primary', onclick: () => { endedSession = null; show('today'); } }, 'Back to Today'))));
}

/* ---------- Products ---------- */

async function renderProducts() {
  const products = await api('/api/products');
  const bottles = products.flatMap((p) => p.bottles.map((b) => ({ ...b, product: p })));
  const active = bottles.filter((b) => b.status === 'active');
  const used = new Set(active.map((b) => b.led_position).filter((x) => x != null));

  const ledSelect = (b) => {
    const sel = h('select', { 'aria-label': `Dock position for ${b.name}` },
      h('option', { value: '' }, 'No position'),
      Array.from({ length: LED_COUNT }, (_, i) => h('option', { value: i, disabled: used.has(i) && b.led_position !== i,
        selected: b.led_position === i }, `Position ${i + 1}`)));
    sel.addEventListener('change', async () => {
      try {
        await api(`/api/bottles/${b.bottle_id}`, { method: 'PATCH', body: { led_position: sel.value === '' ? null : Number(sel.value) } });
        toast('Dock position saved.'); renderProducts();
      } catch (e) { toast(e.message); renderProducts(); }
    });
    return sel;
  };

  const list = active.length ? active.map((b) => h('div', { class: 'block' },
    bottleLine(b),
    h('p', { class: 'sub muted' }, b.tag_uid ? `Tag ${b.tag_uid}` : 'No tag paired yet.'),
    ledSelect(b),
    h('div', { class: 'actions' },
      h('button', { class: 'small', onclick: () => pairTag(b) }, b.tag_uid ? 'Replace tag' : 'Pair tag'),
      h('button', { class: 'small', onclick: () => retire(b, 'finished') }, 'Finished'),
      h('button', { class: 'small', onclick: () => retire(b, 'discarded') }, 'Discard'))))
    : h('p', { class: 'empty' }, 'No products yet. Add your first one below, then pair its NFC tag.');

  view(h('div', {}, list), addProductForm(used));
}

function addProductForm(used) {
  const free = Array.from({ length: LED_COUNT }, (_, i) => i).filter((i) => !used.has(i));
  const name = h('input', { id: 'pName', required: true, maxlength: 120 });
  const brand = h('input', { id: 'pBrand', maxlength: 120 });
  const category = h('select', { id: 'pCategory' }, CATEGORIES.map((c) => h('option', {}, c)));
  const led = h('select', { id: 'pLed' }, h('option', { value: '' }, 'No position'),
    free.map((i) => h('option', { value: i }, `Position ${i + 1}`)));
  if (free.length) led.value = String(free[0]);
  const form = h('form', { class: 'block' },
    h('h2', {}, 'Add a product'),
    h('label', { for: 'pName' }, 'Name'), name,
    h('label', { for: 'pBrand' }, 'Brand'), brand,
    h('label', { for: 'pCategory' }, 'Category'), category,
    h('label', { for: 'pLed' }, 'Dock position'), led,
    h('div', { class: 'actions' }, h('button', { class: 'primary', type: 'submit' }, 'Add product')));
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!name.value.trim()) { toast('Give the product a name.'); name.focus(); return; }
    try {
      const p = await api('/api/products', { method: 'POST', body: { name: name.value.trim(), brand: brand.value.trim(), category: category.value } });
      const b = await api('/api/bottles', { method: 'POST', body: { product_id: p.id, led_position: led.value === '' ? null : Number(led.value) } });
      toast('Product added. Now pair its tag.');
      pairTag(b);
    } catch (e) { toast(e.message); }
  });
  return form;
}

async function retire(b, status) {
  const verb = status === 'finished' ? 'Mark as finished' : 'Discard';
  if (!confirm(`${verb}: ${b.name}? It will leave your routines and its tag will be freed.`)) return;
  try {
    await api(`/api/bottles/${b.bottle_id}`, { method: 'PATCH', body: { status } });
    toast(status === 'finished' ? 'Marked as finished.' : 'Discarded.');
    renderProducts();
  } catch (e) { toast(e.message); }
}

async function pairTag(b) {
  const before = await api('/api/scans/latest');
  const baseline = before?.at || '';
  let found = null;
  const status = h('p', { class: 'muted', 'aria-live': 'polite' }, 'Waiting for a tap…');
  const confirmBtn = h('button', { class: 'primary', disabled: true }, 'Pair this tag');
  const cancel = h('button', { onclick: () => show('products') }, 'Cancel');
  view(h('div', { class: 'block' }, h('h2', {}, `Pair a tag to ${b.name}`),
    h('p', {}, 'Hold the bottle’s NFC tag on the dock reader.'), status,
    h('div', { class: 'actions' }, confirmBtn, cancel)));
  confirmBtn.addEventListener('click', async () => {
    try {
      await api(`/api/bottles/${b.bottle_id}/tag`, { method: 'PUT', body: { uid: found.tag_uid } });
      toast(`Tag paired to ${b.name}.`);
      show('products');
    } catch (e) { toast(e.message); }
  });
  startPolling(async () => {
    const latest = await api('/api/scans/latest');
    if (!latest || latest.at === baseline || latest.tag_uid === found?.tag_uid) return;
    found = latest;
    status.textContent = latest.bottle && latest.bottle.bottle_id !== b.bottle_id
      ? `Tag ${latest.tag_uid} is paired to ${latest.bottle.name}. Pairing moves it to ${b.name}.`
      : `Tag ${latest.tag_uid} read.`;
    confirmBtn.disabled = false;
  }, 1000);
}

/* ---------- Plan ---------- */

let planRoutine = 'AM';

async function renderPlan() {
  const [plan, products] = await Promise.all([api(`/api/routines/${planRoutine}`), api('/api/products')]);
  const bottles = products.flatMap((p) => p.bottles).filter((b) => b.status === 'active');
  let steps = plan.steps.map((s) => ({ bottle: s.bottle, required: s.required, days: s.days, timer_seconds: s.timer_seconds }));
  const listEl = h('div', {});
  const addSel = h('select', { 'aria-label': 'Add a product to this routine' });

  const draw = () => {
    listEl.replaceChildren(...(steps.length ? steps.map((s, i) => planStep(s, i)) : [h('p', { class: 'empty' }, 'No products in this routine yet. Add one below.')]));
    const inPlan = new Set(steps.map((s) => s.bottle.bottle_id));
    addSel.replaceChildren(h('option', { value: '' }, 'Add a product…'),
      bottles.filter((b) => !inPlan.has(b.bottle_id)).map((b) => h('option', { value: b.bottle_id }, b.name)));
  };

  const move = (i, d) => { const j = i + d; if (j < 0 || j >= steps.length) return; [steps[i], steps[j]] = [steps[j], steps[i]]; draw(); };

  const planStep = (s, i) => {
    const timer = h('input', { type: 'number', min: 1, max: 3600, value: s.timer_seconds ?? '', placeholder: 'No timer',
      'aria-label': `Timer in seconds for ${s.bottle.name}` });
    timer.addEventListener('change', () => { s.timer_seconds = timer.value ? Number(timer.value) : null; });
    const req = h('input', { type: 'checkbox', checked: s.required });
    req.addEventListener('change', () => { s.required = req.checked; });
    return h('div', { class: 'plan-step' },
      h('div', { class: 'row' }, h('span', { class: 'pos' }, i + 1),
        h('div', { class: 'grow' }, h('div', { class: 'name' }, s.bottle.name), h('div', { class: 'sub' }, s.bottle.category)),
        h('button', { class: 'small', 'aria-label': `Move ${s.bottle.name} earlier`, disabled: i === 0, onclick: () => move(i, -1) }, '↑'),
        h('button', { class: 'small', 'aria-label': `Move ${s.bottle.name} later`, disabled: i === steps.length - 1, onclick: () => move(i, 1) }, '↓')),
      h('div', { class: 'days', role: 'group', 'aria-label': 'Days' }, DAY_LABELS.map((d, k) => {
        const btn = h('button', { type: 'button', 'aria-pressed': s.days[k] === '1' ? 'true' : 'false', 'aria-label': DAY_NAMES[k] }, d);
        btn.addEventListener('click', () => {
          s.days = s.days.slice(0, k) + (s.days[k] === '1' ? '0' : '1') + s.days.slice(k + 1);
          btn.setAttribute('aria-pressed', s.days[k] === '1' ? 'true' : 'false');
        });
        return btn;
      })),
      h('div', { class: 'controls' },
        h('label', { class: 'check' }, req, 'Required'), timer,
        h('button', { class: 'small link', onclick: () => { steps.splice(i, 1); draw(); } }, 'Remove')));
  };

  addSel.addEventListener('change', () => {
    const b = bottles.find((x) => x.bottle_id === Number(addSel.value));
    if (b) { steps.push({ bottle: b, required: true, days: '1111111', timer_seconds: null }); draw(); }
  });

  const save = h('button', { class: 'primary' }, 'Save routine');
  save.addEventListener('click', async () => {
    save.disabled = true;
    try {
      await api(`/api/routines/${planRoutine}`, { method: 'PUT', body: { steps: steps.map((s) => ({
        bottle_id: s.bottle.bottle_id, required: s.required, days: s.days, timer_seconds: s.timer_seconds })) } });
      toast('Routine saved. A routine that is already running keeps its original steps.');
    } catch (e) { toast(e.message); } finally { save.disabled = false; }
  });

  const switcher = h('div', { class: 'actions', role: 'group', 'aria-label': 'Routine' }, ['AM', 'PM'].map((r) =>
    h('button', { class: r === planRoutine ? 'primary' : '', 'aria-pressed': r === planRoutine ? 'true' : 'false',
      onclick: () => { planRoutine = r; renderPlan(); } }, r === 'AM' ? 'Morning' : 'Evening')));

  draw();
  view(switcher, h('div', { class: 'block' }, listEl, h('label', {}, addSel)), h('div', { class: 'actions' }, save));
}

/* ---------- boot ---------- */

const stored = readKey();
if (stored) connect(stored, undefined, { silent: true });
else showLogin();
