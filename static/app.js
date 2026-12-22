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
let finishing = null;       // session id while the guide shows the end of a routine (after photo)
let photosOn = true;        // before/after photos (setting on the server)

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

async function request(path, { method = 'GET', body, raw, key = apiKey } = {}) {
  let r;
  try {
    r = await fetch(path, {
      method,
      headers: { 'X-API-Key': key, 'Content-Type': raw ? (raw.type || 'application/octet-stream') : 'application/json' },
      body: raw || (body === undefined ? undefined : JSON.stringify(body)),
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
  products: ['Shelf', renderProducts], plan: ['Plan', renderPlan] };
const LOADING = { today: 'today’s routines', routine: 'your routine', products: 'your shelf', plan: 'your plan' };

/* A status line: what the app is doing right now. kind: busy (spinner), ok (tick), warn, or plain. */
function statusLine(text, kind = '') {
  return h('p', { class: `status-line ${kind}`, role: 'status', 'aria-live': 'polite' },
    kind === 'busy' ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : null,
    kind === 'ok' ? h('span', { class: 'tick', 'aria-hidden': 'true' }, '✓') : null, text);
}
function setStatusLine(el, text, kind = '') {
  const key = `${kind}|${text}`;
  if (el.dataset.key === key) return;                   // polled every second: only touch it on a change
  el.dataset.key = key;
  el.setAttribute('role', 'status');
  el.setAttribute('aria-live', 'polite');
  for (const k of ['busy', 'ok', 'warn']) el.classList.toggle(k, k === kind);
  el.replaceChildren(...statusLine(text, kind).childNodes);   // in place, so screen readers announce it
}

function show(name) {
  tab = name;
  stopPolling();
  for (const b of document.querySelectorAll('.tabs button')) {
    if (b.dataset.tab === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  }
  $('screenTitle').textContent = SCREENS[name][0];
  view(statusLine(`Loading ${LOADING[name]}…`, 'busy'));
  SCREENS[name][1]().catch((e) => {
    if (e.status !== 401) { toast(e.message); view(statusLine(`Couldn’t load: ${e.message}. Pull down or tap the tab to try again.`, 'warn')); }
  });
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

/* Dock badge: hidden when on; "Waking the dock…" while it comes out of standby (opening the app wakes it
   within ~30 s); "Dock offline" when nothing has arrived. */
let dockPower = null;
function setDock(online, power) {
  dockPower = power || null;
  const b = $('dockBadge');
  const waking = online && power && (power.waking || (power.desired === 'on' && power.reported === 'standby'));
  b.hidden = online && !waking;
  b.textContent = waking ? 'Waking the dock…' : 'Dock offline';
}

function view(...children) { $('view').replaceChildren(...children.flat().filter((c) => c != null && c !== false)); }

/* Names and brands as printed on packaging are often in capitals ("ADVANCED GÉNIFIQUE") or spelled several
   ways ("LANCÔME", "Lancome", "The Ordinary."); show them in a calm, consistent form. */
function tidy(text) {
  const t = (text || '').trim().replace(/[.\s]+$/, '');
  if (t.length > 3 && t === t.toUpperCase() && /[A-Z]/.test(t)) {
    return t.toLowerCase().replace(/(^|[\s\-+/(])(\p{L})/gu, (m, a, c) => a + c.toUpperCase());
  }
  return t;
}
const brandKey = (b) => tidy(b).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/^the\s+/, '').replace(/[^a-z0-9]/g, '');
const initials = (b) => {
  const words = tidy(b.brand || b.name).replace(/^the\s+/i, '').split(/\s+/).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || '?').slice(0, 2)).toUpperCase();
};
const brandNames = new Map();     // brandKey -> how to show it ("Lancôme" for LANCÔME / Lancome)
function learnBrands(products) {
  brandNames.clear();
  const accented = (x) => /[^\x00-\x7f]/.test(x);
  for (const p of products) {
    const k = brandKey(p.brand); const label = tidy(p.brand);
    if (!k) continue;
    const cur = brandNames.get(k);
    if (!cur || (accented(label) && !accented(cur))) brandNames.set(k, label);
  }
}
const brandOf = (b) => brandNames.get(brandKey(b.brand)) || tidy(b.brand);
const sentence = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
const typeOf = (b) => (CATEGORIES.includes(b.category) ? b.category : 'Other');

const fmtDay = (iso) => new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
function useByText(u) {
  if (!u || u.status === 'unknown') return 'Add the expiry date or opened date';
  if (u.status === 'expired') return `Expired ${fmtDay(u.date)}`;
  const left = u.days_left === 0 ? 'today' : u.days_left === 1 ? 'tomorrow' : `in ${u.days_left} days`;
  return u.status === 'soon' ? `Use by ${fmtDay(u.date)} (${left})` : `Use by ${fmtDay(u.date)}`;
}
function storageText(st) {
  if (!st) return '';
  const range = `${Math.round(st.min_c)}–${Math.round(st.max_c)} °C`;
  if (st.status === 'unknown') return `Keep at ${range}. No dock readings yet.`;
  if (st.status === 'warm') return `Keep at ${range}. Above that for ${Math.round(st.hours_above)} h this week (up to ${st.peak_c} °C).`;
  if (st.status === 'cold') return `Keep at ${range}. Below that for ${Math.round(st.hours_below)} h this week.`;
  return st.hours_outside ? `Keep at ${range}. Outside it for ${st.hours_outside} h this week.` : `Keep at ${range}. In range all week.`;
}
// the one thing a tile should warn about, most urgent first
function tileFlag(b) {
  const c = b.care || {};
  if (c.use_by?.status === 'expired') return ['Expired', 'bad'];
  if (c.use_by?.status === 'soon') return ['Use soon', 'warn'];
  if (c.storage?.status === 'warm') return ['Too warm', 'warn'];
  if (c.storage?.status === 'cold') return ['Too cold', 'warn'];
  if (!b.tag_uid) return ['No tag', ''];
  return null;
}

function thumb(b, cls = 'thumb') {
  const el = h('span', { class: cls, 'data-type': typeOf(b), 'aria-hidden': 'true' });
  if (b.image_url) {
    const img = h('img', { src: b.image_url, alt: '', loading: 'lazy' });
    img.addEventListener('error', () => el.replaceChildren(initials(b)));
    el.append(img);
  } else el.append(initials(b));
  return el;
}

/* A product in a routine: photo, name, brand, then its wait/optional tags and why it was chosen. */
function stepLine(s) {
  const b = s.bottle;
  const tags = [s.timer_seconds ? `${fmtWait(s.timer_seconds)} wait` : null, s.required ? null : 'Optional'].filter(Boolean);
  return h('div', { class: 'today-step' }, thumb(b),
    h('div', { class: 'grow' }, h('div', { class: 'name' }, tidy(b.name)),
      h('div', { class: 'sub' }, brandOf(b) || b.category),
      tags.length ? h('div', { class: 'step-meta' }, tags.map((t) => h('span', { class: 'badge' }, t))) : null,
      s.reason && s.reason !== 'in your plan' ? h('p', { class: 'why' }, sentence(s.reason)) : null));
}

function bottleLine(b, extra) {
  return h('div', { class: 'row' }, thumb(b),
    h('div', { class: 'grow' }, h('div', { class: 'name' }, tidy(b.name)),
      h('div', { class: 'sub' }, [brandOf(b), b.category].filter(Boolean).join(', '))),
    extra || null);
}

/* ---------- Today ---------- */

const fmtG = (g) => (g == null ? '–' : g < 10 ? `${g.toFixed(2)} g` : `${g.toFixed(1)} g`);
const fmtWait = (sec) => (sec >= 60 ? `${Math.round(sec / 60)} min` : `${sec} s`);

function conditionsLine(c) {
  if (!c) return null;
  const parts = [];
  const where = c.outdoor && c.outdoor.where && c.outdoor.where !== 'home' ? ` (${c.outdoor.where})` : '';
  if (c.outdoor) parts.push(`Outside${where} ${Math.round(c.outdoor.temperature_c)} °C, ${Math.round(c.outdoor.humidity)} %`);
  if (c.indoor) parts.push(`indoors ${Math.round(c.indoor.temperature_c)} °C, ${Math.round(c.indoor.humidity)} %`);
  parts.push(c.uv_index == null ? 'UV unknown' : `UV ${Math.round(c.uv_index)}`);
  const lines = [h('p', { class: 'conditions muted' }, parts.map((t) => h('span', {}, t)))];
  const e = c.exposure;
  if (e && e.hours_out) {
    // what the skin met while out today; the evening routine adapts to it
    const day = [`Out today ${e.hours_out < 1 ? '< 1' : Math.round(e.hours_out)} h, up to ${Math.round(e.max_km)} km`];
    if (e.min_temperature_c != null) day.push(`coldest ${Math.round(e.min_temperature_c)} °C`);
    if (e.min_humidity != null) day.push(`driest ${Math.round(e.min_humidity)} %`);
    if (e.max_uv != null) day.push(`UV up to ${Math.round(e.max_uv)}`);
    lines.push(h('p', { class: 'conditions muted' }, day.map((t) => h('span', {}, t))));
  }
  return lines;
}

async function renderToday() {
  const [today, current, products] = await Promise.all([api('/api/today'), api('/api/sessions/current'), api('/api/products')]);
  learnBrands(products);
  setDock(current.dock_online, current.dock_power);
  const running = current.session;
  // A routine at a glance: product photos, how long it takes, one button. Names (and why some products were
  // left out) are one tap away; the routine itself shows one product at a time.
  // The routine for this time of day is the big card with a big Start button (morning until 3 pm, then
  // evening); a running routine always is. The other one is a single compact row.
  const hour = new Date().getHours();
  const now = running ? running.routine : hour >= 4 && hour < 15 ? 'AM' : 'PM';
  const block = (routine, label) => {
    const steps = today[routine];
    const big = routine === now;
    const out = today[`${routine}_left_out`] || [];
    const isRunning = running && running.routine === routine;
    const done = !isRunning && today.history?.today?.[routine];
    if (done) {
      const at = new Date(done.ended_at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
      if (!big) {
        return h('div', { class: 'block routine-card routine-compact' },
          h('span', { class: 'done-mark small', 'aria-hidden': 'true' }, '✓'),
          h('div', { class: 'grow' }, h('h2', {}, `${label} complete`), h('span', { class: 'muted' }, `Finished at ${at}`)));
      }
      return h('div', { class: 'block routine-card routine-done' },
        h('div', { class: 'done-mark', 'aria-hidden': 'true' }, '✓'),
        h('h2', {}, `${label} complete`),
        h('p', { class: 'muted' }, `Finished at ${at}, ${done.done} of ${done.total} products.`),
        h('div', { class: 'actions' }, h('button', { class: 'link', disabled: !!running || !steps.length,
          onclick: (e) => startRoutine(routine, e.currentTarget) }, 'Do it again')));
    }
    const minutes = Math.max(1, Math.round(steps.reduce((t, st) => t + 45 + (st.timer_seconds || 0), 0) / 60));
    if (!big) {
      return h('div', { class: 'block routine-card routine-compact' },
        h('div', { class: 'grow' }, h('h2', {}, label),
          h('span', { class: 'muted' }, steps.length ? `${steps.length} products, about ${minutes} min` : 'Nothing scheduled')),
        h('button', { class: 'small', disabled: !steps.length || !!running,
          onclick: (e) => startRoutine(routine, e.currentTarget) }, 'Start'));
    }
    return h('div', { class: 'block routine-card routine-hero' },
      h('div', { class: 'block-head' }, h('h2', {}, label),
        steps.length ? h('span', { class: 'muted' }, `${steps.length} products, about ${minutes} min`) : null),
      steps.length ? h('div', { class: 'thumb-row' }, steps.map((st) => thumb(st.bottle)))
        : h('p', { class: 'empty' }, today[`${routine}_mode`] === 'auto'
          ? 'Nothing suits this routine yet. Add products on the Shelf.' : 'Nothing scheduled. Add products to this routine in Plan.'),
      steps.length ? h('details', { class: 'left-out' }, h('summary', {}, 'See products'),
        h('ol', { class: 'mini-list' }, steps.map((st) => h('li', {}, tidy(st.bottle.name)))),
        out.length ? h('p', { class: 'sub' }, `Not today: ${out.map((o) => tidy(o.bottle.name)).join(', ')}`) : null) : null,
      h('div', { class: 'actions' },
        isRunning ? h('button', { class: 'primary big', onclick: () => show('routine') }, 'Continue routine')
          : h('button', { class: 'primary big', disabled: !steps.length || !!running,
            onclick: (e) => startRoutine(routine, e.currentTarget) }, `Start ${label.toLowerCase()}`)));
  };
  const date = new Date(`${today.local_date}T12:00:00`);
  view(h('p', { class: 'muted' }, date.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })),
    conditionsLine(today.conditions),
    ...(now === 'AM' ? [block('AM', 'Morning routine'), block('PM', 'Evening routine')]
      : [block('PM', 'Evening routine'), block('AM', 'Morning routine')]),
    weekGrid(today.history), await skinDiary(), await scaleBlock());
}

/* Face photos are private: fetched with the key (an <img src> can't send it) and shown from a blob URL. */
const photoCache = new Map();
function facePhoto(photo, cls = 'face-photo') {
  const img = h('img', { class: cls, alt: `${photo.kind === 'after' ? 'After' : 'Before'} photo, ${photo.local_date}` });
  const load = photoCache.get(photo.url) || fetch(photo.url, { headers: { 'X-API-Key': apiKey } })
    .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(r.status)))).then((b) => URL.createObjectURL(b));
  photoCache.set(photo.url, load);
  load.then((u) => { img.src = u; }).catch(() => { photoCache.delete(photo.url); img.classList.add('missing'); });
  return img;
}

function photoPair(pair) {
  if (!pair.before && !pair.after) return null;
  return h('div', { class: 'photo-pair' }, ['before', 'after'].map((k) => h('figure', {},
    pair[k] ? facePhoto(pair[k]) : h('div', { class: 'face-photo missing' }, 'Not taken'),
    h('figcaption', { class: 'muted' }, k === 'before' ? 'Before' : 'After'))));
}

/* Skin diary: one photo per day (the morning "before", bare skin, else whatever there is), newest first.
   Tap a day to see that day's before and after. Photos stay on the laptop; this switch turns them off. */
async function skinDiary() {
  let data;
  try { data = await api('/api/photos?days=60'); } catch (e) { return null; }
  photosOn = data.enabled;
  const byDay = new Map();
  for (const p of data.photos) {
    const rank = (p.routine === 'AM' ? 0 : 2) + (p.kind === 'before' ? 0 : 1);
    const cur = byDay.get(p.local_date);
    if (!cur || rank < cur.rank) byDay.set(p.local_date, { ...p, rank });
  }
  const days = [...byDay.values()].slice(0, 30);
  const viewer = h('div', { class: 'diary-viewer' });
  const open = (p) => {
    const same = data.photos.filter((x) => x.session_id === p.session_id);
    const pair = Object.fromEntries(same.map((x) => [x.kind, x]));
    const date = new Date(`${p.local_date}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
    viewer.replaceChildren(h('p', { class: 'sub' }, `${date}, ${p.routine === 'AM' ? 'morning' : 'evening'}`), photoPair(pair),
      h('div', { class: 'actions' }, h('button', { class: 'link', type: 'button', onclick: async () => {
        if (!confirm('Delete this day’s photos?')) return;
        for (const x of same) await api(`/api/photos/${x.id}`, { method: 'DELETE' }).catch(() => {});
        show('today');
      } }, 'Delete these photos')));
  };
  const toggle = h('input', { type: 'checkbox', id: 'photosOn', checked: data.enabled || undefined });
  toggle.addEventListener('change', async () => {
    try { const r = await api('/api/photos/settings', { method: 'PUT', body: { enabled: toggle.checked } }); photosOn = r.enabled; toast(r.enabled ? 'Photos on' : 'Photos off'); }
    catch (e) { toast(e.message); toggle.checked = !toggle.checked; }
  });
  return h('div', { class: 'block' },
    h('div', { class: 'block-head' }, h('h2', {}, 'Skin diary'),
      days.length ? h('span', { class: 'muted' }, `${days.length} day${days.length === 1 ? '' : 's'}`) : null),
    days.length ? h('div', { class: 'diary-strip' }, days.map((p) => h('button', { type: 'button', class: 'diary-day', onclick: () => open(p),
      'aria-label': `Photos from ${p.local_date}` }, facePhoto(p, 'face-thumb'),
      h('span', {}, new Date(`${p.local_date}T12:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })))))
      : h('p', { class: 'empty' }, data.enabled ? 'Your routine takes a before and after photo by itself. They appear here, one a day.' : 'Photos are off.'),
    viewer,
    h('label', { class: 'check-row', for: 'photosOn' }, toggle, ' Take before and after photos (kept on your laptop only)'));
}

/* Routines finished per day, like a contribution graph: one column per week (Mon at the top), darker when
   both routines were done that day. */
function weekGrid(hist) {
  if (!hist?.grid?.length) return null;
  const cells = hist.grid;
  const first = new Date(`${cells[0].date}T12:00:00`);
  const pad = (first.getDay() + 6) % 7;                 // Monday = 0
  const all = [...Array(pad).fill(null), ...cells];
  const weeks = [];
  for (let i = 0; i < all.length; i += 7) weeks.push(all.slice(i, i + 7));
  const label = (c) => {
    const d = new Date(`${c.date}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
    const which = c.AM && c.PM ? 'morning and evening' : c.AM ? 'morning' : c.PM ? 'evening' : 'no routines';
    return `${d}: ${which}`;
  };
  const todayIso = cells[cells.length - 1].date;
  return h('div', { class: 'block' },
    h('div', { class: 'block-head' }, h('h2', {}, 'Your routines'),
      h('span', { class: 'muted' }, `${hist.week_done} of ${hist.week_possible} this week`)),
    h('div', { class: 'streak-grid', role: 'img', 'aria-label': `Routines done over the last ${Math.round(cells.length / 7)} weeks` },
      weeks.map((w) => h('div', { class: 'streak-week' }, w.map((c) => c
        ? h('span', { class: `streak-cell n${c.count}${c.date === todayIso ? ' today' : ''}`, title: label(c) })
        : h('span', { class: 'streak-cell blank' }))))),
    h('p', { class: 'sub streak-key' },
      hist.streak_days > 1 ? `${hist.streak_days}-day streak. ` : '',
      h('span', { class: 'streak-cell n0' }), ' none ', h('span', { class: 'streak-cell n1' }), ' one ',
      h('span', { class: 'streak-cell n2' }), ' both'));
}

/* Load cell: live weight and the grams used each time the bottle on the scale was lifted and put back. */
async function scaleBlock() {
  let latest, uses;
  try {
    [latest, uses] = await Promise.all([api('/api/weights/latest'), api('/api/usage?limit=5')]);
  } catch (e) {
    return null;
  }
  const w = latest.weight;
  let reading = 'No readings yet';
  if (w) {
    const value = w.grams == null ? `${w.raw} counts (not calibrated)` : `${w.grams.toFixed(1)} g`;
    reading = latest.age_s > 30 ? `${value}, ${Math.round(latest.age_s / 60)} min ago` : value;
  }
  const when = (iso) => new Date(iso).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
  return h('div', { class: 'block' },
    h('div', { class: 'block-head' }, h('h2', {}, 'Scale'), h('span', { class: 'muted' }, reading)),
    uses.length ? uses.map((u) => h('div', { class: 'row' },
      h('div', { class: 'grow' }, h('div', { class: 'name' }, u.product ? u.product.name : 'Bottle on the scale'),
        h('div', { class: 'sub' }, when(u.returned_at))),
      h('span', { class: 'badge' }, `${u.used_g.toFixed(1)} g`)))
      : h('p', { class: 'empty' }, 'Lift the bottle on the scale, use it and put it back to log how much you used.'),
    scaleSetup(w));
}

/* Zero and one-time calibration. The dock collects the request within about a second, waits for a steady
   reading, and reports back; the scale also re-zeroes itself when the empty pad drifts. */
function scaleSetup(w) {
  const uncalibrated = !w || w.grams == null;
  const mass = h('input', { id: 'calMass', type: 'number', inputmode: 'decimal', min: '1', max: '5000', step: 'any',
    placeholder: 'e.g. 206' });
  const status = h('p', { class: 'muted', role: 'status', 'aria-live': 'polite' });
  const buttons = [];
  const run = async (path, body, waiting) => {
    buttons.forEach((b) => { b.disabled = true; });
    status.textContent = waiting;
    try {
      const req = await api(path, { method: 'POST', body });
      for (let i = 0; i < 40; i++) {
        await new Promise((r) => setTimeout(r, 1000));
        const r = await api(`/api/scale/requests/${req.id}`);
        if (r.done_at) {
          status.textContent = r.ok ? `${r.message}.` : `Not done: ${r.message}.`;
          if (r.ok) { toast(r.message); setTimeout(() => { if (tab === 'today') show('today'); }, 1500); }
          return;
        }
      }
      status.textContent = 'The dock hasn’t answered. Check it’s on and connected, then try again.';
    } catch (e) {
      status.textContent = e.message;
    } finally {
      buttons.forEach((b) => { b.disabled = false; });
    }
  };
  const zero = h('button', { type: 'button', class: 'small',
    onclick: () => run('/api/scale/zero', undefined, 'Zeroing: keep the pad empty and still…') }, 'Zero');
  const calibrate = h('button', { type: 'button', class: 'small', onclick: () => {
    const g = Number(mass.value);
    if (!(g > 0)) { status.textContent = 'Enter the mass in grams first.'; mass.focus(); return; }
    run('/api/scale/calibrate', { grams: g }, `Calibrating with ${g} g: keep it still on the pad…`);
  } }, 'Calibrate');
  buttons.push(zero, calibrate);
  // Dock power: automatic (awake at routine times and while the app is open, else standby), or fixed
  const POWER_LABELS = { auto: 'Automatic', on: 'Always on', standby: 'Standby' };
  const powerNote = h('p', { class: 'sub', role: 'status' });
  const describe = (p) => {
    const now = p.reported === 'standby' ? 'on standby (temperature only)' : p.reported === 'on' ? 'on' : 'not connected';
    powerNote.textContent = `The dock is ${now}. Automatic keeps it on at routine times (6–11 am, 7 pm–midnight) and while this app is open, and on standby otherwise.`;
  };
  const powerSelect = h('select', { id: 'dockPower', 'aria-label': 'Dock power' },
    Object.entries(POWER_LABELS).map(([v, label]) => h('option', { value: v }, label)));
  powerSelect.addEventListener('change', async () => {
    try { describe(await api('/api/dock/power', { method: 'PUT', body: { setting: powerSelect.value } })); toast('Dock power: ' + POWER_LABELS[powerSelect.value]); }
    catch (e) { toast(e.message); }
  });
  api('/api/dock/power').then((p) => { powerSelect.value = p.setting; describe(p); }).catch(() => {});
  return h('details', { class: 'details', open: uncalibrated || undefined },
    h('summary', {}, uncalibrated ? 'Set up the scale' : 'Zero, recalibrate or power'),
    h('label', { for: 'dockPower' }, 'Dock power'), powerSelect, powerNote,
    h('p', { class: 'sub' }, 'Zero: take everything off the pad, then tap Zero. The scale also re-zeroes itself when the empty pad drifts.'),
    h('div', { class: 'actions' }, zero),
    h('p', { class: 'sub' }, 'Calibrate (once): zero first. Then put something of known mass on the pad, enter its mass and tap Calibrate.'),
    h('label', { for: 'calMass' }, 'Known mass (g)'), mass,
    h('div', { class: 'actions' }, calibrate),
    status);
}

async function startRoutine(routine, button) {
  // The guide opens straight away (this tap also lets the phone start the camera), then the routine starts.
  Guide.open({ onEnd: abandon });
  api('/api/photos?days=1').then((p) => { photosOn = p.enabled; }).catch(() => {});
  Guide.update({ stepId: null, index: 0, total: 1, statuses: ['pending'], name: '', title: 'Starting your routine',
    status: 'Choosing today’s products…', kind: 'busy' });
  if (button) button.disabled = true;
  try {
    const r = await api('/api/sessions', { method: 'POST', body: { routine, event_id: uuid() } });
    endedSession = null;
    lastSession = r.session;
    show('routine');
  } catch (e) {
    Guide.close();
    toast(e.message);
    if (button) button.disabled = false;
  }
}

/* ---------- Routine ---------- */

async function renderRoutine() {
  const current = await api('/api/sessions/current');
  setDock(current.dock_online, current.dock_power);
  drawRoutine(current.session, current.dock_online);
  startPolling(async () => {
    const c = await api('/api/sessions/current');
    setDock(c.dock_online, c.dock_power);
    if (finishing) return;
    if (!c.session && lastSession && !endedSession) {
      // ended on the server (e.g. the last step completed itself): fetch how it ended, then finish
      const ended = await api(`/api/sessions/${lastSession.session_id}`).then((r) => r.session).catch(() => null);
      return finishRoutine(ended || { ...lastSession, outcome: 'ended' });
    }
    if (!c.session) return drawRoutine(null);
    lastSession = c.session;
    const cur = c.session.current;
    if (cur && tagWaived.has(cur.step_id) && cur.live?.returned && !cur.applied_at) applyStep();
    if (Guide.isOpen()) Guide.update(guideDesc(c.session));
  }, 1000);
}

/* What to do with the bottle right now, from the scale pad: one instruction and one status line.
   manual: the scale can't tell, so the user taps Ready. No weights on screen. */
function doseText(c, s) {
  const live = c.live || { state: 'no_data' };
  const name = tidy(c.bottle.name);
  const amount = c.target_g ? `about ${fmtG(c.target_g)}` : 'your usual amount';
  const NOISE_G = 0.1;                // the pad wobbles by a few hundredths: not a dose until it's put back
  const got = live.dispensed_g || 0;
  switch (live.state) {
    case 'no_data':
      // the dock is coming out of standby: the scale is back within ~30 s
      if (dockPower && (dockPower.waking || (dockPower.desired === 'on' && dockPower.reported === 'standby'))) {
        return { todo: `Put the ${name} on the scale`, status: 'Waking the scale…', kind: 'busy' };
      }
      // falls through
    case 'uncalibrated':
      return { todo: `Dispense ${amount} into your hand`, status: 'Then start spreading; the view follows you.', manual: true };
    case 'empty':
      return { todo: `Put the ${name} on the scale`, status: 'Waiting for the bottle…', kind: 'busy' };
    case 'occupied': {
      // something has been on the pad since before this step: the last product, or a pad that has drifted
      const prev = s && s.steps.slice(0, s.index).reverse().find((st) => st.status === 'completed');
      if (prev) {
        return { todo: `Take the ${tidy(prev.name)} off the scale`, status: `Then put the ${name} on.` };
      }
      return { todo: 'Take everything off the scale', status: 'Already empty? Zero the scale.', zero: true };
    }
    case 'lifted':
      return { todo: `Dispense ${amount}, then put the bottle back`, status: 'Bottle lifted…', kind: 'busy' };
    default:
      if (!live.returned && got < NOISE_G) return { todo: `Dispense ${amount}`, status: 'Lift the bottle, or pump it on the scale.' };
      if (!live.returned) return { todo: 'Keep the bottle still on the scale', status: 'Weighing…', kind: 'busy' };
      return { todo: 'Spread it on', status: 'Measured.', kind: 'ok' };
  }
}

/* Before/after photos: the guide takes them (static/guide.js); this sends them to the laptop. */
async function sendPhoto(sessionId, kind, blob, quality) {
  if (!photosOn) return;
  await api(`/api/sessions/${sessionId}/photos/${kind}?quality=${encodeURIComponent(JSON.stringify(quality || {}))}`,
    { method: 'POST', raw: blob });
}
function photoAsk(s, kind, onDone) {
  return photosOn ? { kind, key: `${s.session_id}-${kind}`, oval: true, onDone,
    onPhoto: (b, q) => sendPhoto(s.session_id, kind, b, q) } : null;
}
// The before photo is the routine's first stage; taken or skipped, it is not asked for again in this routine.
function beforeDone(s, set) {
  const key = `skincare-photo-before-${s.session_id}`;
  if (set) { sessionStorage.setItem(key, '1'); refreshGuide(); }
  return sessionStorage.getItem(key) === '1';
}

/* The routine is over: a finished one ends with "… routine complete" and the after photo (the oval stage, as
   long as it takes; Skip photo to leave), then the summary. Ended early: straight to the summary. */
function finishRoutine(session) {
  endedSession = session; lastSession = null;
  const done = ['complete', 'partial'].includes(session.outcome);
  if (!done || !photosOn || !Guide.isOpen()) { Guide.close(); return drawSummary(session); }
  if (finishing === session.session_id) return;
  finishing = session.session_id;
  let over = false;
  const end = () => { if (over) return; over = true; finishing = null; Guide.close(); drawSummary(session); };
  const which = session.routine === 'PM' ? 'Evening' : 'Morning';
  Guide.update({ stepId: `after-${session.session_id}`, index: session.total - 1, total: session.total,
    statuses: session.steps.map((st) => st.status), name: `${which} routine complete`, thumb: null,
    title: 'After photo: line your face up with the oval', status: 'Look straight at the camera; it takes the photo by itself.',
    photo: photoAsk(session, 'after', end), next: 'Then: your summary', phases: onePhase('photo', 'Photo'),
    link: { label: 'Skip photo', run: async () => end() } });
}

/* Before the first product: wash hands (AAD: "wash your hands first", so oil and bacteria aren't moved onto
   the face). A 20-second countdown that moves on by itself; putting the bottle on the scale also moves on. */
const WASH_S = 20;
function washState(s) {
  const key = `skincare-wash-${s.session_id}`;
  let v = sessionStorage.getItem(key);
  if (!v) { v = String(Date.now() + WASH_S * 1000); sessionStorage.setItem(key, v); }
  return { key, end: Number(v) };
}
function washDone(s) {
  sessionStorage.setItem(washState(s).key, '0');
  if (Guide.isOpen() && lastSession) Guide.update(guideDesc(lastSession));
}

/* Stages kept on the phone (they survive a reload). Actions (wash hands, wet the face, rinse, pat dry) take as
   long as they take: no countdown, they end with a thumbs-up (or the link). Only skincare times are counted
   down: the massage of a wash-off product (MASSAGE_S) and the absorb wait. (2026-12-21 test video: the cleanser
   was never rinsed off and had no massage time; the user asked that actions not be time-limited.) */
const RINSE_S = 30, PAT_S = 10, WET_S = 10, MASSAGE_S = 60, TAG_WAIT_MS = 8000;
function stageGet(key) { try { return JSON.parse(sessionStorage.getItem(key)); } catch (e) { return null; } }
function stageSet(key, v) { sessionStorage.setItem(key, JSON.stringify(v)); }
function refreshGuide() { if (Guide.isOpen() && lastSession) Guide.update(guideDesc(lastSession)); }
function rinseState(prev, wetNext) {
  const key = `skincare-rinse-${prev.step_id}`;
  let v = stageGet(key);
  if (!v) { v = { phase: 'rinse', end: Date.now() + RINSE_S * 1000 }; stageSet(key, v); }
  const next = () => {
    const cur = stageGet(key) || v;
    stageSet(key, cur.phase === 'rinse' && !wetNext ? { phase: 'pat', end: Date.now() + PAT_S * 1000 } : { phase: 'done', end: 0 });
    refreshGuide();
  };
  return { ...v, next };
}
function wetState(c) {
  const key = `skincare-wet-${c.step_id}`;
  let v = stageGet(key);
  if (!v) { v = { end: Date.now() + WET_S * 1000 }; stageSet(key, v); }
  return { ...v, done: () => { stageSet(key, { end: 0 }); refreshGuide(); } };
}
function massageEnd(c) {
  const key = `skincare-massage-${c.step_id}`;
  let v = stageGet(key);
  if (!v) { v = { end: Date.now() + MASSAGE_S * 1000 }; stageSet(key, v); }
  return v.end;
}
// NFC: a bottle whose tag wasn't read can still be used ("Use it anyway" / thumbs-up); then the dose counts
// when it's put back, as it would with the tag
const tagWaived = new Set();
const onPadSince = new Map();
function waiveTag(c) {
  tagWaived.add(c.step_id);
  if (c.live?.returned) return applyStep();
  refreshGuide();
}
function zeroScale() {
  return api('/api/scale/zero', { method: 'POST' })
    .then(() => toast('Zeroing: keep the pad empty and still…')).catch((e) => toast(e.message));
}

/* What the skin should be like before this product (one short line, or null). Rinsing and wetting are stages. */
function skinPrep(s) {
  const c = s.current, prev = s.steps[s.index - 1];
  const want = c.skin?.state;
  if (want === 'dry') return { status: prev ? 'This one goes on fully dry skin.' : 'Your face should be clean and completely dry.' };
  if (want === 'damp') return { status: prev ? 'A light mist of water first helps it hold moisture.' : 'Splash a little water on your face first; it goes on slightly damp skin.' };
  return null;
}

/* What kind of moment this is, for the icon strip at the top of the guide's card: a product goes
   scan (NFC tag, when it has one) → weigh (the scale) → apply (spreading) → wait (absorbing, when it has one);
   the moments around products are a single chip (photo, or prep: wash, wet, rinse, pat). */
function phaseStrip(c, now) {
  const keys = [];
  if (c.tag?.paired) keys.push('scan');
  keys.push('weigh', 'apply');
  if (c.timer_seconds > 0 && c.application?.kind !== 'rinse_off') keys.push('wait');
  if (now === 'scan' && !keys.includes('scan')) now = 'weigh';
  const at = keys.indexOf(now);
  return keys.map((key, i) => ({ key, state: i < at ? 'done' : i === at ? 'now' : 'todo' }));
}
const onePhase = (key, label) => [{ key, label, state: 'now' }];

/* One moment of the routine for the guided view (static/guide.js). */
function guideDesc(s) {
  const d = guideDescInner(s);
  if (!d.phases) d.phases = phaseStrip(s.current, d.phase || 'weigh');
  return d;
}
function guideDescInner(s) {
  const c = s.current;
  const productType = c.coverage?.needed ? c.coverage.product_type : null;
  const base = { stepId: c.step_id, index: s.index, total: s.total, statuses: s.steps.map((st) => st.status),
    name: tidy(c.bottle.name), thumb: thumb(c.bottle, 'thumb'), productType };
  const camera = !!c.coverage?.needed;
  const next = s.steps[s.index + 1];
  const live = c.live?.state || 'no_data';
  // hand washing, once, before the first product (skipped as soon as the bottle is lifted or dispensed)
  // before photo: the first stage of a routine (an oval to line the face up with; taken by itself)
  if (s.index === 0 && !c.applied_at && !c.live?.returned && photosOn && !beforeDone(s)) {
    return { ...base, productType: null, stepId: `photo-before-${s.session_id}`, name: 'Before photo', thumb: null,
      title: 'Before photo: line your face up with the oval', status: 'Look straight at the camera; it takes the photo by itself.',
      photo: photoAsk(s, 'before', () => beforeDone(s, true)), next: 'Then: wash your hands', phases: onePhase('photo', 'Photo'),
      link: { label: 'Skip photo', run: async () => beforeDone(s, true) } };
  }
  const wash = washState(s);
  if (s.index === 0 && !c.applied_at && wash.end > 0 && !['lifted', 'on_pad'].includes(live) && !c.live?.returned) {
    const done = async () => washDone(s);
    return { ...base, productType: null, stepId: `wash-${s.session_id}`, name: 'Before you start', thumb: null,
      title: 'Wash your hands with soap and water', status: 'Scrub for at least 20 seconds, then dry them on a clean towel.',
      next: `Next: ${tidy(c.bottle.name)}`, phases: onePhase('prep', 'Wash'),
      link: { label: 'Done washing', run: done }, thumbsUp: { label: 'Done washing', run: done } };
  }
  // after a wash-off product: rinse it off, then pat dry (or leave damp) for this one
  const prev = s.steps[s.index - 1];
  if (prev && prev.rinse_off && prev.status === 'completed' && !c.applied_at && !c.live?.returned) {
    const want = c.skin?.state;
    const r = rinseState(prev, want === 'wet');          // next one goes on wet skin: no patting dry
    const stage = { ...base, productType: null, thumb: null, name: tidy(prev.name),
      phases: onePhase('prep', r.phase === 'rinse' ? 'Rinse' : 'Pat dry'),
      link: { label: r.phase === 'rinse' ? 'Done rinsing' : 'Done', run: async () => r.next() },
      thumbsUp: { label: r.phase === 'rinse' ? 'Done rinsing' : 'Done', run: async () => r.next() } };
    if (r.phase === 'rinse') {
      return { ...stage, stepId: `rinse-${prev.step_id}`, title: 'Rinse it off with lukewarm water',
        status: `Splash your face until all the ${tidy(prev.name)} is gone.`,
        next: want === 'wet' ? `Next: ${tidy(c.bottle.name)}` : want === 'damp' ? 'Then: pat lightly' : 'Then: pat dry' };
    }
    if (r.phase === 'pat') {
      return { ...stage, stepId: `pat-${prev.step_id}`,
        title: want === 'damp' ? 'Pat lightly with a clean towel' : 'Pat your face dry with a clean towel',
        status: want === 'damp' ? `Leave it a little damp: the ${tidy(c.bottle.name)} goes on damp skin.`
          : want === 'dry' ? `Completely dry: the ${tidy(c.bottle.name)} goes on dry skin.` : 'Don’t rub; just press the towel.',
        next: `Next: ${tidy(c.bottle.name)}` };
    }
  }
  // a wash-off product goes on wet skin: wet the face first (its own moment, so it isn't missed)
  const justRinsed = prev && prev.rinse_off && prev.status === 'completed';
  if (c.skin?.state === 'wet' && !justRinsed && !c.applied_at && live !== 'lifted' && !c.live?.returned) {
    const w = wetState(c);
    if (w.end > 0) {
      const done = async () => w.done();
      return { ...base, productType: null, stepId: `wet-${c.step_id}`, title: 'Wet your face with lukewarm water',
        status: `Splash it a few times. The ${tidy(c.bottle.name)} goes on wet skin.`,
        next: `Next: ${tidy(c.bottle.name)}`, phases: onePhase('prep', 'Wet'),
        link: { label: 'Done', run: done }, thumbsUp: { label: 'Done', run: done } };
    }
  }
  if (c.applied_at && camera && !c.coverage.done) {
    const rinse = c.application?.kind === 'rinse_off';
    // wash-off products: massage for a full minute (a countdown); the spreading can't finish by itself before it
    return { ...base, phase: 'apply', spread: { productType: c.coverage.product_type, rinse, massageEnd: rinse ? massageEnd(c) : 0,
      onDone: (data) => sendCoverage(s, c, data) },
      timer: rinse ? { end: massageEnd(c), onEnd: () => {} } : null };
  }
  if (c.applied_at && c.wait_until) {
    const skip = () => resolve('complete');
    return { ...base, phase: 'wait', title: 'Leave it to absorb', status: c.auto_applied && !camera ? 'Spread it on now.' : 'No need to rub it in further.',
      timer: { end: new Date(c.wait_until).getTime(), onEnd: () => resolve('complete') },
      next: next ? `Next: ${tidy(next.name)}` : 'Last step', link: { label: 'Skip wait', run: skip },
      thumbsUp: { label: 'Skip the wait', run: skip } };
  }
  if (c.applied_at) {         // applied, no camera and no wait: the server completes it; show it briefly
    return { ...base, phase: 'apply', title: 'Spread it on', status: 'Moving to the next step…', kind: 'busy' };
  }
  const d = doseText(c, s);
  let title = d.todo, status = d.status, kind = d.kind || '';
  let link = d.zero ? { label: 'Zero the scale', run: zeroScale }
    : { label: c.required ? 'Skip this product' : 'Skip (optional)', run: () => resolve('skip') };
  // thumbs-up moves on (applied by hand); not while the bottle is in the hand, where a grip can look like one
  let thumbsUp = live === 'lifted' ? null : { label: 'Move on', run: applyStep };
  if (['on_pad', 'lifted'].includes(live)) { if (!onPadSince.has(c.step_id)) onPadSince.set(c.step_id, Date.now()); }
  const onPadMs = onPadSince.has(c.step_id) ? Date.now() - onPadSince.get(c.step_id) : 0;
  // before the bottle is touched: what the skin should be like for this product (rinse, pat dry, damp)
  const prep = ['empty', 'no_data', 'uncalibrated'].includes(live) ? skinPrep(s) : null;
  if (prep) { status = prep.status; kind = ''; }
  // NFC: is the bottle on the pad this step's? (wrong one, unread tag, or a tick when it's recognised)
  const tag = c.tag || {};
  if (tag.paired && !tagWaived.has(c.step_id) && !d.manual && live !== 'occupied') {
    const name = tidy(c.bottle.name);
    if (tag.result === 'wrong' && tag.bottle) {
      title = `That’s the ${tidy(tag.bottle.name)}`; status = `Put the ${name} on the scale instead.`; kind = 'warn';
      thumbsUp = null;                     // never "move on" with the wrong bottle
    } else if (tag.result === 'unknown') {
      title = 'That bottle isn’t on your shelf'; status = `Put the ${name} on the scale instead.`; kind = 'warn';
      thumbsUp = null;
    } else if (!tag.result && (c.live?.returned || (live === 'on_pad' && onPadMs > TAG_WAIT_MS))) {
      title = c.live?.returned ? `Was that the ${name}?` : 'Can’t read its tag';
      status = c.live?.returned ? 'Its tag wasn’t read. Use it anyway if it was.'
        : 'Turn the bottle so its sticker sits over the reader, or use it anyway.';
      kind = 'warn';
      link = { label: 'Use it anyway', run: async () => waiveTag(c) };
      thumbsUp = { label: 'Use it anyway', run: async () => waiveTag(c) };
    } else if (tag.result === 'match' && live === 'on_pad' && !c.live?.returned && kind !== 'busy') {
      status = `Recognised. ${status}`; kind = 'ok';
    }
  }
  // scan: the bottle still has to be recognised by its tag (not yet put down, wrong, unknown or unread);
  // weigh: recognised (or waived, or no tag), the scale measures the dose
  const scanning = tag.paired && !tagWaived.has(c.step_id) && tag.result !== 'match' && !d.manual
    && !['occupied', 'lifted'].includes(live) && !c.live?.returned;
  return { ...base, title, status, kind, phase: scanning ? 'scan' : 'weigh',
    // scale offline: the camera sees the fingertips reach the face and moves on; Ready only without tracking
    onTouchFace: d.manual && camera ? applyStep : null,
    action: d.manual ? { label: 'Ready', run: applyStep, withoutTracking: camera } : null,
    link, thumbsUp };
}

function drawRoutine(s, dockOnline) {
  if (!s) {
    lastSession = null;
    Guide.close();
    if (endedSession) return drawSummary(endedSession);
    return view(h('div', { class: 'block' }, h('h2', {}, 'No routine running'),
      h('p', { class: 'muted' }, 'Start your morning or evening routine from Today.'),
      h('div', { class: 'actions' }, h('button', { class: 'primary', onclick: () => show('today') }, 'Go to Today'))));
  }
  lastSession = s;
  const resume = () => { Guide.open({ onEnd: abandon }); Guide.update(guideDesc(lastSession)); };
  // behind the guide (seen only if it is closed): one way back in
  view(h('div', { class: 'block' }, h('h2', {}, `${s.routine === 'AM' ? 'Morning' : 'Evening'} routine in progress`),
    h('p', { class: 'muted' }, `Step ${s.index + 1} of ${s.total}: ${tidy(s.current.bottle.name)}`),
    h('div', { class: 'actions' }, h('button', { class: 'primary', onclick: resume }, 'Continue'),
      h('button', { class: 'link', onclick: abandon }, 'End routine'))));
  resume();
  Guide.preload();
}

// The spreading stage is done: store how it was applied (linked to this step), then on to the absorb wait.
async function sendCoverage(s, c, data) {
  try {
    const r = await api(`/api/sessions/${s.session_id}/steps/${c.step_id}/coverage`,
      { method: 'POST', body: { event_id: uuid(), ...data } });
    after(r.session);
  } catch (e) {
    if (e.status === 409 && e.body?.session) { after(e.body.session); return; }
    throw e;
  }
}

function after(session) {
  if (session.outcome !== 'in_progress') return finishRoutine(session);
  lastSession = session;
  if (Guide.isOpen()) Guide.update(guideDesc(session));
}

async function applyStep() {
  const s = lastSession;
  if (!s?.current || busy) return;
  busy = true;
  try {
    const r = await api(`/api/sessions/${s.session_id}/steps/${s.current.step_id}/apply`, { method: 'POST', body: { event_id: uuid() } });
    after(r.session);
  } catch (e) {
    if (e.status === 409 && e.body?.session) after(e.body.session);
    else if (e.status !== 401) toast(e.message);
  } finally {
    busy = false;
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
  try {
    const r = await api(`/api/sessions/${s.session_id}/steps/${s.current.step_id}/${action}`,
      { method: 'POST', body: { event_id: uuid(), revision: s.revision } });
    after(r.session);
  } catch (e) {
    if (e.status === 409 && e.body?.session) after(e.body.session);
    else if (e.status !== 401) toast(e.message);
  } finally {
    busy = false;
  }
}

async function abandon() {
  const s = lastSession;
  if (!s || !confirm('End this routine now? Steps you have not done will count as not done.')) return;
  try {
    const r = await api(`/api/sessions/${s.session_id}/abandon`, { method: 'POST', body: { event_id: uuid() } });
    finishing = null; endedSession = r.session; lastSession = null; Guide.close(); drawSummary(r.session);
  } catch (e) { toast(e.message); }
}

const FEEL = ['Very dry or tight', 'A bit dry', 'Fine', 'Comfortable', 'Great'];
const CONFIDENCE = ['Not at all', 'A little', 'Somewhat', 'Mostly', 'Completely'];

function scale5(label, labels, value, onPick) {
  const group = h('div', { class: 'scale5', role: 'radiogroup', 'aria-label': label });
  labels.forEach((text, i) => {
    const b = h('button', { type: 'button', role: 'radio', 'aria-checked': value === i + 1 ? 'true' : 'false', title: text }, String(i + 1));
    b.addEventListener('click', () => {
      for (const x of group.children) x.setAttribute('aria-checked', 'false');
      b.setAttribute('aria-checked', 'true');
      onPick(i + 1);
      group.nextSibling.textContent = text;
    });
    group.append(b);
  });
  return [h('p', { class: 'q' }, label), group, h('p', { class: 'muted scale-label' }, value ? labels[value - 1] : '')];
}

function photoSlot(sessionId) {
  const slot = h('div', { class: 'block', hidden: true });
  api(`/api/sessions/${sessionId}/photos`).then((pair) => {
    const p = photoPair(pair);
    if (p) { slot.replaceChildren(h('h2', {}, 'Before and after'), p); slot.hidden = false; }
  }).catch(() => {});
  return slot;
}

function drawSummary(s) {
  stopPolling();
  Guide.close();
  const done = s.steps.filter((x) => x.status === 'completed').length;
  const skipped = s.steps.filter((x) => x.status === 'skipped').length;
  const which = s.routine === 'PM' ? 'Evening' : 'Morning';
  const title = { complete: `${which} routine complete`, partial: `${which} routine complete`, abandoned: 'Routine ended' }[s.outcome] || 'Routine ended';
  const a = s.adherence;
  const PART_NAMES = { completion: 'Steps done', dose: 'Right amount', waits: 'Waits kept', bottle: 'Right bottle' };
  const score = a && a.score != null ? h('div', { class: 'block score-card' },
    h('div', { class: 'score' }, h('span', { class: 'score-value' }, String(a.score)), h('span', { class: 'muted' }, 'adherence')),
    h('div', { class: 'parts' }, Object.entries(a.parts).map(([k, v]) => h('div', { class: 'part' },
      h('span', {}, PART_NAMES[k] || k), h('div', { class: 'gauge small' }, h('span', { class: 'gauge-fill', style: `width:${Math.round(v * 100)}%` })),
      h('span', { class: 'muted' }, `${Math.round(v * 100)}%`))))) : null;

  const answers = { skin_feel: s.feedback?.skin_feel ?? null, confidence: s.feedback?.confidence ?? null };
  const note = h('textarea', { rows: 2, maxlength: 500, placeholder: 'Anything you noticed (optional)', 'aria-label': 'Note' });
  note.value = s.feedback?.note || '';
  const saveBtn = h('button', { class: 'primary', type: 'button' }, s.feedback ? 'Update answers' : 'Save answers');
  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    try {
      await api(`/api/sessions/${s.session_id}/feedback`, { method: 'POST', body: { ...answers, note: note.value.trim() || null } });
      toast('Thanks, saved.');
      saveBtn.textContent = 'Saved';
    } catch (e) { toast(e.message); saveBtn.disabled = false; }
  });
  const questions = s.session_id && s.outcome !== 'ended' ? h('div', { class: 'block' }, h('h2', {}, 'How was it?'),
    scale5('How does your skin feel?', FEEL, answers.skin_feel, (v) => { answers.skin_feel = v; }),
    scale5('How confident are you that you did it well?', CONFIDENCE, answers.confidence, (v) => { answers.confidence = v; }),
    note, h('div', { class: 'actions' }, saveBtn)) : null;

  view(
    h('div', { class: 'block' }, h('h2', {}, title),
      h('p', {}, `${done} done, ${skipped} skipped, ${s.total - done - skipped} not reached.`),
      h('ol', { class: 'steps-list' }, s.steps.map((st) => h('li', {}, h('span', {}, st.name),
        h('span', { class: `status-${st.status}` },
          st.status === 'completed' && st.used_g != null ? `${fmtG(st.used_g)}${st.target_g ? ` / ${fmtG(st.target_g)}` : ''}` : statusLabel(st.status, false) || 'Not reached'))))),
    s.session_id ? photoSlot(s.session_id) : null, score, questions,
    h('div', { class: 'actions' }, h('button', { class: 'primary', onclick: () => { endedSession = null; show('today'); } }, 'Back to Today')));
}

/* ---------- Products ---------- */

const TYPE_PLURAL = { Cleanser: 'Cleansers', Toner: 'Toners', Serum: 'Serums', Moisturiser: 'Moisturisers',
  Sunscreen: 'Sunscreens', Other: 'Other' };
let shelfGroup = localStorage.getItem('skincare-shelf-group') === 'brand' ? 'brand' : 'type';

/* Shelf: every product you own as a photo tile, standing on shelves grouped by type or by brand. */
async function renderProducts() {
  const products = await api('/api/products');
  const all = products.flatMap((p) => p.bottles.map((b) => ({ ...p, ...b, product: p, image_url: p.image_url })));
  const active = all.filter((b) => b.status === 'active');
  const past = all.filter((b) => b.status !== 'active');

  learnBrands(products);
  const brands = new Map();
  for (const b of active) brands.set(brandKey(b.brand) || '~', brandOf(b) || 'No brand');

  let groups;
  if (shelfGroup === 'type') {
    groups = CATEGORIES.map((c) => ({ key: c, title: TYPE_PLURAL[c], type: c, items: active.filter((b) => typeOf(b) === c) }));
  } else {
    groups = [...brands].map(([k, title]) => ({ key: k, title, items: active.filter((b) => (brandKey(b.brand) || '~') === k) }));
    groups.sort((a, b) => b.items.length - a.items.length || a.title.localeCompare(b.title));
  }
  groups = groups.filter((g) => g.items.length);
  const typeOrder = (b) => CATEGORIES.indexOf(typeOf(b));
  for (const g of groups) g.items.sort((a, b) => typeOrder(a) - typeOrder(b) || tidy(a.name).localeCompare(tidy(b.name)));

  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Group products by' }, [['type', 'Type'], ['brand', 'Brand']].map(([k, label]) =>
    h('button', { type: 'button', 'aria-pressed': shelfGroup === k ? 'true' : 'false', onclick: () => {
      shelfGroup = k; localStorage.setItem('skincare-shelf-group', k); renderProducts();
    } }, label)));
  const add = h('button', { class: 'primary small', onclick: addProduct }, 'Add product');

  if (!active.length) {
    view(h('div', { class: 'shelf-empty' }, h('h2', {}, 'Your shelf is empty'),
      h('p', { class: 'muted' }, 'Scan a product’s barcode or label to add it. It then appears here and in your routines.'),
      h('div', { class: 'actions' }, h('button', { class: 'primary', onclick: addProduct }, 'Add your first product'))),
      pastList(past));
    return;
  }

  // the mix bar: how the shelf splits up, one segment per shelf below (tap to jump to it)
  const mix = h('div', { class: `mix${shelfGroup === 'brand' ? ' by-brand' : ''}`, 'aria-hidden': 'true' },
    groups.map((g, i) => {
      const seg = h('span', { 'data-type': g.type || null, style: `flex:${g.items.length}` });
      if (shelfGroup === 'brand') seg.style.setProperty('--tone', `${Math.max(18, 82 - i * 14)}%`);
      seg.addEventListener('click', () => document.getElementById(`shelf-${i}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
      return seg;
    }));
  const brandCount = brands.size;
  const caption = h('p', { class: 'mix-caption' },
    `${active.length} product${active.length === 1 ? '' : 's'} from ${brandCount} brand${brandCount === 1 ? '' : 's'}`);

  const tile = (b) => {
    const bottle = thumb(b, 'bottle');
    if (b.image_url) bottle.firstChild.alt = '';
    else bottle.replaceChildren(h('span', { class: 'mono' }, initials(b)));
    const flag = tileFlag(b);
    if (flag) bottle.append(h('span', { class: `flag ${flag[1]}` }, flag[0]));
    return h('button', { class: 'tile', type: 'button', 'data-type': typeOf(b), onclick: () => productPage(b, past),
      'aria-label': `${tidy(b.name)}, ${brandOf(b) || 'no brand'}, ${b.category}` },
      bottle, h('span', { class: 't-name' }, tidy(b.name)),
      h('span', { class: 't-sub' }, shelfGroup === 'type' ? (brandOf(b) || 'No brand') : b.category));
  };

  view(h('div', { class: 'shelf-bar' }, seg, add), mix, caption,
    groups.map((g, i) => h('section', { class: 'shelf', id: `shelf-${i}`, 'aria-label': g.title },
      h('div', { class: 'shelf-head' }, g.type ? h('span', { class: 'dot', 'data-type': g.type }) : null,
        h('h2', {}, g.title), h('span', { class: 'count' }, String(g.items.length))),
      h('div', { class: 'shelf-row' }, g.items.map(tile)),
      h('div', { class: 'ledge' }))),
    pastList(past));
}

function pastList(past) {
  if (!past.length) return null;
  return h('details', { class: 'past' }, h('summary', {}, `Finished or discarded (${past.length})`),
    past.map((b) => bottleLine(b, h('span', { class: 'badge' }, b.status === 'finished' ? 'Finished' : 'Discarded'))));
}

function addProduct() {
  const free = [];
  api('/api/products').then((products) => {
    const used = new Set(products.flatMap((p) => p.bottles).filter((b) => b.status === 'active')
      .map((b) => b.led_position).filter((x) => x != null));
    free.push(...freePositions(used));
  }).catch(() => {});
  $('screenTitle').textContent = 'Add product';
  view(h('button', { class: 'link back', onclick: () => show('products') }, '‹ Shelf'), finder({}, free));
}

/* One product: big photo, the facts that matter, and everything you can do with it. */
function productPage(b) {
  const p = b.product;
  $('screenTitle').textContent = '';
  const ledSel = h('select', { id: 'ppLed' }, h('option', { value: '' }, 'None'),
    Array.from({ length: LED_COUNT }, (_, i) => h('option', { value: i, selected: b.led_position === i }, `Position ${i + 1}`)));
  ledSel.addEventListener('change', async () => {
    try {
      await api(`/api/bottles/${b.bottle_id}`, { method: 'PATCH', body: { led_position: ledSel.value === '' ? null : Number(ledSel.value) } });
      b.led_position = ledSel.value === '' ? null : Number(ledSel.value);
      toast('Dock position saved.');
    } catch (e) { toast(e.message); ledSel.value = b.led_position ?? ''; }
  });
  const hero = thumb(b, 'hero');
  if (!b.image_url) hero.replaceChildren(h('span', { class: 'mono' }, initials(b)));
  const WHEN = { AM: 'Mornings', PM: 'Evenings', both: 'Morning and evening' };
  const c = b.care || {};
  const facts = [
    ['Use in', WHEN[p.time_of_day] || 'Chosen automatically'],
    ['Amount', p.dose_g != null ? `About ${p.dose_g} g` : 'Typical for its type'],
    p.leave_on_s ? ['Leave on', fmtWait(p.leave_on_s)] : null,
    p.size ? ['Size', p.size] : null,
    p.period_after_opening ? ['Once opened', `Use within ${p.period_after_opening}`] : null,
    ['NFC tag', b.tag_uid ? 'Paired' : 'Not paired'],
  ].filter(Boolean);
  const dateInput = (id, value, field, label) => {
    const el = h('input', { id, type: 'date', value: value || '' });
    el.addEventListener('change', async () => {
      try {
        await api(`/api/bottles/${b.bottle_id}`, { method: 'PATCH', body: { [field]: el.value || null } });
        toast(`${label} saved.`);
        const products = await api('/api/products');
        const fresh = products.flatMap((x) => x.bottles.map((y) => ({ ...x, ...y, product: x, image_url: x.image_url })))
          .find((x) => x.bottle_id === b.bottle_id);
        if (fresh) productPage(fresh);
      } catch (e) { toast(e.message); el.value = value || ''; }
    });
    return el;
  };
  const care = (cls, title, text) => h('div', { class: `care ${cls}` }, h('h3', {}, title), h('p', {}, text));
  const useCls = { expired: 'bad', soon: 'warn' }[c.use_by?.status] || '';
  const stCls = { warm: 'warn', cold: 'warn' }[c.storage?.status] || '';
  view(
    h('button', { class: 'link back', onclick: () => show('products') }, '‹ Shelf'),
    hero,
    h('p', { class: 'pp-brand' }, brandOf(p) || 'No brand'),
    h('h1', { class: 'product-name' }, tidy(p.name)),
    h('span', { class: 'chip', 'data-type': typeOf(b) }, b.category),
    h('div', { class: 'care-list' },
      care(useCls, 'Shelf life', useByText(c.use_by)),
      care(stCls, 'Storage', storageText(c.storage)),
      c.application ? care('', 'How to apply', c.application.text) : null),
    h('dl', { class: 'facts' }, facts.map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', {}, v)))),
    p.dose_note ? h('p', { class: 'muted' }, p.dose_note) : null,
    p.ingredients ? h('details', { class: 'details' }, h('summary', {}, 'Ingredients'), h('p', { class: 'sub' }, p.ingredients)) : null,
    h('div', { class: 'two' },
      h('div', {}, h('label', { for: 'ppOpened' }, 'Opened on'), dateInput('ppOpened', b.opened_on, 'opened_on', 'Opened date')),
      h('div', {}, h('label', { for: 'ppExpiry' }, 'Expiry on the pack'), dateInput('ppExpiry', b.expiry_date, 'expiry_date', 'Expiry date'))),
    h('label', { for: 'ppLed' }, 'Dock position'), ledSel,
    h('div', { class: 'pp-actions' },
      h('button', { class: 'primary', onclick: () => pairTag(b) }, b.tag_uid ? 'Replace tag' : 'Pair tag'),
      h('button', { onclick: () => view(h('button', { class: 'link back', onclick: () => productPage(b) }, '‹ Back'),
        finder({ update: p }, [])) }, 'Edit details'),
      h('button', { onclick: () => retire(b, 'finished') }, 'Finished it'),
      h('button', { class: 'link danger-link', onclick: () => retire(b, 'discarded') }, 'Discard')),
    p.barcode ? h('p', { class: 'sub muted', style: 'margin-top:18px' }, `Barcode ${p.barcode}`) : null);
  window.scrollTo(0, 0);
}

function freePositions(used) {
  return Array.from({ length: LED_COUNT }, (_, i) => i).filter((i) => !used.has(i));
}

/* Ways to find a product's details. target = {} to add a new product, or { update: product } to fill in one
   you already have (its bottle, tag, dock position and routine steps stay as they are). */
function finder(target, free) {
  const updating = target.update;
  const labelPhoto = h('input', { type: 'file', accept: 'image/*', capture: 'environment', hidden: true });
  const digits = h('input', { id: 'bcDigits', inputmode: 'numeric', placeholder: 'e.g. 3337875597180', maxlength: 20 });
  const nameQ = h('input', { id: 'nameQ', placeholder: 'e.g. CeraVe moisturising lotion', maxlength: 80,
    value: updating ? `${updating.brand || ''} ${updating.name}`.trim() : '' });
  const status = h('p', { class: 'muted', 'aria-live': 'polite' });
  const fail = (e) => { status.textContent = e.message; };

  // One photo for everything: a barcode in it is looked up; without one (or an unknown one) the label is read.
  const identify = async (blob, seen = [], code = null) => {
    status.textContent = code ? `Barcode ${code} found. Looking it up…` : 'Reading the photo and searching… (a few seconds)';
    try {
      const q = new URLSearchParams();
      if (seen.length) q.set('hint', seen.join('\n'));
      if (code) q.set('barcode', code);
      const r = await api(`/api/label/identify${q.toString() ? `?${q}` : ''}`, { method: 'POST', raw: blob });
      if (r.barcode) { digits.value = r.barcode; await lookUp(r.barcode, target, free, status); return; }
      showMatches(r.matches, { ...target, photo: blob }, free, r.read, r.suggested, r.confident);
    } catch (e) { fail(e); }
  };
  labelPhoto.addEventListener('change', async () => {
    const file = labelPhoto.files[0]; labelPhoto.value = '';
    if (file) identify(await shrinkPhoto(file));
  });
  const openLabelCamera = () => liveCamera(identify, () => labelPhoto.click());
  const byDigits = async (ev) => {
    ev.preventDefault();
    const code = digits.value.replace(/\D/g, '');
    if (code.length < 6) { status.textContent = 'Type the 8 to 13 digits under the barcode.'; digits.focus(); return; }
    await lookUp(code, target, free, status);
  };
  const byName = async (ev) => {
    ev.preventDefault();
    if (nameQ.value.trim().length < 3) { status.textContent = 'Type the brand and product name.'; nameQ.focus(); return; }
    status.textContent = 'Searching…';
    try {
      const r = await api(`/api/label/search?q=${encodeURIComponent(nameQ.value.trim())}`);
      showMatches(r.matches, target, free, null);
    } catch (e) { fail(e); }
  };

  return h('div', { class: 'block' },
    h('h2', {}, updating ? `Update ${updating.name}` : 'Add a product'),
    h('p', { class: 'muted' }, updating
      ? 'Find this product to fill in its ingredients, size and dose. Its tag, dock position and routine stay as they are.'
      : 'Point the camera at the barcode or the front of the bottle. A barcode is picked up by itself; otherwise the words are read when you take the photo.'),
    h('div', { class: 'actions' },
      h('button', { class: 'primary', type: 'button', onclick: () => openLabelCamera() }, 'Scan product')),
    labelPhoto,
    h('form', { class: 'inline-form', onsubmit: byDigits },
      h('label', { for: 'bcDigits' }, 'Or type the barcode number'), digits, h('button', { type: 'submit' }, 'Look up')),
    h('form', { class: 'inline-form', onsubmit: byName },
      h('label', { for: 'nameQ' }, 'Or search by name'), nameQ, h('button', { type: 'submit' }, 'Search')),
    status,
    h('div', { class: 'actions' },
      updating ? h('button', { type: 'button', onclick: () => show('products') }, 'Cancel')
        : h('button', { type: 'button', class: 'link', onclick: () => view(productForm({}, free, null, target)) }, 'Enter details by hand')));
}

/* Live viewfinder for label photos. About three times a second a small frame goes to the laptop, which
   returns the words it can read and where they are; they are outlined over the camera view (the big text
   used for the search more strongly), so you can see what will be read before taking the photo.
   Needs camera access (a trusted HTTPS page); otherwise falls back to the phone's own camera. */
async function liveCamera(onPhoto, fallback) {
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    toast(`Live camera needs this phone to trust the dock: open ${location.origin}/static/rootCA.crt, install it, then turn it on in Settings › General › About › Certificate Trust Settings. Using the normal camera for now.`, 9000);
    fallback(); return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: false,
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1440 } } });
  } catch (e) {
    toast(`Camera not available (${e.name}). Using the normal camera.`, 4000);
    fallback(); return;
  }
  const video = h('video', { autoplay: true, playsinline: true, muted: true });
  video.srcObject = stream;
  const overlay = h('canvas', { class: 'cam-overlay', 'aria-hidden': 'true' });
  const reading = h('div', { class: 'cam-reading', role: 'status', 'aria-live': 'polite' }, 'Point the camera at the barcode or the product name');
  const shutter = h('button', { class: 'cam-shutter', type: 'button', 'aria-label': 'Take photo' });
  const cancel = h('button', { class: 'cam-cancel', type: 'button' }, 'Cancel');
  const wrap = h('div', { class: 'camera', role: 'dialog', 'aria-label': 'Label camera' }, video, overlay, reading,
    h('div', { class: 'cam-bar' }, cancel, shutter, h('span', { class: 'cam-spacer' })));
  document.body.append(wrap);
  await video.play().catch(() => {});

  let alive = true;
  const tracker = new WordTracker();
  let shown = [];
  const stop = () => {
    alive = false;
    stream.getTracks().forEach((t) => t.stop());
    document.removeEventListener('visibilitychange', onHide);
    wrap.remove();
  };
  const onHide = () => { if (document.hidden) stop(); };
  document.addEventListener('visibilitychange', onHide);

  const frame = (maxSide, quality) => {
    const vw = video.videoWidth, vh = video.videoHeight;
    const k = Math.min(1, maxSide / Math.max(vw, vh));
    const c = document.createElement('canvas');
    c.width = Math.round(vw * k); c.height = Math.round(vh * k);
    c.getContext('2d').drawImage(video, 0, 0, c.width, c.height);
    return new Promise((ok) => c.toBlob(ok, 'image/jpeg', quality));
  };

  const draw = () => {
    const dpr = window.devicePixelRatio || 1;
    const cw = wrap.clientWidth, ch = wrap.clientHeight;
    overlay.width = cw * dpr; overlay.height = ch * dpr;
    const g = overlay.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, cw, ch);
    if (!video.videoWidth) return;
    // the video fills the screen with object-fit: cover, so map frame fractions the same way
    const vw = video.videoWidth, vh = video.videoHeight;
    const k = Math.max(cw / vw, ch / vh);
    const dx = (cw - vw * k) / 2, dy = (ch - vh * k) / 2;
    for (const line of shown) {
      for (const w of line.words) {
        const x = dx + w.x * vw * k, y = dy + w.y * vh * k, ww = w.w * vw * k, hh = w.h * vh * k;
        g.globalAlpha = Math.max(0.15, w.alpha);
        g.fillStyle = line.key ? 'rgba(205, 176, 138, .35)' : 'rgba(255, 255, 255, .18)';
        g.strokeStyle = line.key ? 'rgba(222, 196, 156, .95)' : 'rgba(255, 255, 255, .7)';
        g.lineWidth = line.key ? 2.5 : 1.5;
        g.beginPath();
        g.roundRect ? g.roundRect(x - 2, y - 2, ww + 4, hh + 4, 4) : g.rect(x - 2, y - 2, ww + 4, hh + 4);
        g.fill(); g.stroke();
      }
    }
    g.globalAlpha = 1;
  };

  const keyText = () => shown.filter((l) => l.key).map((l) => l.text);
  const describe = () => {
    if (!shown.length) return 'No words yet: move closer, hold steady, avoid glare';
    const n = shown.reduce((a, l) => a + l.words.length, 0);
    return `Reading: ${keyText().join(' · ')}  (${n} word${n === 1 ? '' : 's'})`;
  };

  const tick = async () => {
    if (!alive) return;
    if (video.readyState >= 2 && video.videoWidth) {
      try {
        const res = await request('/api/label/ocr', { method: 'POST', raw: await frame(1280, 0.8) });
        if (!alive) return;
        if (res.barcode) {                       // a barcode is the surest answer: take it and stop
          alive = false;
          reading.textContent = `Barcode found: ${res.barcode}`;
          reading.classList.add('ok');
          const photo = await frame(1600, 0.9);
          stop();
          onPhoto(photo, [], res.barcode);
          return;
        }
        tracker.update(res.lines);
        shown = tracker.lines();
        const text = describe();
        if (reading.textContent !== text) reading.textContent = text;
        reading.classList.toggle('ok', shown.some((l) => l.key));
        draw();
      } catch (e) { /* skip this frame */ }
    }
    // next frame as soon as this one is back: more frames make the tracking steadier
    if (alive) setTimeout(tick, 40);
  };
  tick();
  window.addEventListener('resize', draw);

  cancel.addEventListener('click', stop);
  shutter.addEventListener('click', async () => {
    shutter.disabled = true;
    const photo = await frame(1600, 0.9);
    const seen = keyText();
    stop();
    onPhoto(photo, seen);
  });
}

/* Results of a label photo or name search. When no match is good enough (the product isn't in Open Beauty
   Facts, which happens for many products), the first offer is to add it from what was read on the label. */
function showMatches(matches, target, free, read, suggested = null, confident = true) {
  const heard = read && (read.brand || read.name || read.lines.length)
    ? h('p', { class: 'sub muted' }, `Read from the label: ${read.lines.slice(0, 3).join(' · ') || `${read.brand} ${read.name}`.trim()}`)
    : null;
  const manual = () => view(productForm(read ? { brand: read.brand, name: read.name || (read.lines[0] || ''),
    category: read.category || 'Other', size: read.size } : {}, free, null, target));
  const fromLabel = () => view(productForm(suggested, free,
    'Filled in from the label (the typical dose is for this product type). Check the details.', target));
  const addCard = suggested ? h('button', { class: 'match suggest', type: 'button', onclick: fromLabel },
    h('span', { class: 'match-blank', 'aria-hidden': 'true' }, '+'),
    h('span', { class: 'grow' },
      h('span', { class: 'name' }, `Add ${[suggested.brand, suggested.name].filter(Boolean).join(' – ')}`),
      h('span', { class: 'sub muted' }, [suggested.category,
        suggested.dose_g != null ? `about ${suggested.dose_g} g per use` : null].filter(Boolean).join(' · ')))) : null;
  const list = matches.map((m) => h('button', { class: 'match', type: 'button', onclick: () => lookUp(m.barcode, target, free, null) },
    m.image_url ? h('img', { src: m.image_url, alt: '' }) : h('span', { class: 'match-blank' }),
    h('span', { class: 'grow' }, h('span', { class: 'name' }, m.name),
      h('span', { class: 'sub muted' }, [m.brand, m.size].filter(Boolean).join(' · '))),
    h('span', { class: 'badge' }, `${Math.round(m.score * 100)}%`)));
  const unsure = !confident || !matches.length;
  view(h('div', { class: 'block' },
    h('h2', {}, unsure ? (addCard ? 'Not in the product database' : 'No match found') : 'Is it one of these?'),
    heard,
    unsure && addCard ? [addCard, matches.length ? h('p', { class: 'sub muted' }, 'Closest products in the database (none is a good match):') : null] : null,
    list,
    !unsure && addCard ? [h('p', { class: 'sub muted' }, 'None of these?'), addCard] : null,
    !matches.length && !addCard ? h('p', {}, 'Try a clearer photo of the front (product name in focus, no glare), scan the barcode, or search by name.') : null,
    h('div', { class: 'actions' },
      h('button', { type: 'button', onclick: () => view(finder(target, free)) }, 'Try again'),
      h('button', { type: 'button', class: 'link', onclick: manual }, 'Enter by hand'))));
}

/* Phone photos are several MB; a 1600 px JPEG is plenty to read a barcode and uploads quickly. */
async function shrinkPhoto(file) {
  try {
    const bmp = await createImageBitmap(file);
    const scale = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bmp.width * scale); canvas.height = Math.round(bmp.height * scale);
    canvas.getContext('2d').drawImage(bmp, 0, 0, canvas.width, canvas.height);
    return await new Promise((ok) => canvas.toBlob((b) => ok(b || file), 'image/jpeg', 0.9));
  } catch (e) {
    return file;
  }
}

async function lookUp(code, target, free, status) {
  const say = (t) => { if (status) status.textContent = t; else toast(t); };
  say('Looking it up…');
  try {
    const r = await api(`/api/barcode/${code}${target.update ? '?fresh=1' : ''}`);
    if (r.existing) {
      const p = r.existing;
      if (status) status.textContent = '';
      if (confirm(`${p.brand ? p.brand + ' ' : ''}${p.name} is already saved. Add another bottle of it?`)) {
        const b = await api('/api/bottles', { method: 'POST', body: { product_id: p.id, led_position: free.length ? free[0] : null } });
        toast('Bottle added. Now pair its tag.');
        pairTag(b);
      }
      return;
    }
    view(productForm(r.product, free, r.found ? null : `Not found in ${r.tried.join(' or ')}. Fill in the details yourself; the barcode is kept.`, target));
  } catch (e) { say(e.message); }
}

function productForm(found, free, notice, target = {}) {
  const updating = target.update;
  // When updating, keep what the user already has unless the lookup found something better.
  const base = updating ? Object.fromEntries(Object.entries(updating).filter(([k]) => !['bottles', 'user_overrides', 'id'].includes(k))) : {};
  const f = { name: '', brand: '', category: 'Other', size: '', dose_g: null, dose_note: '', ingredients: '', ...base,
    ...Object.fromEntries(Object.entries(found).filter(([, v]) => v != null && v !== '')) };
  const field = (id, label, el) => [h('label', { for: id }, label), el];
  const name = h('input', { id: 'pName', required: true, maxlength: 120, value: f.name || '' });
  const brand = h('input', { id: 'pBrand', maxlength: 120, value: f.brand || '' });
  const category = h('select', { id: 'pCategory' }, CATEGORIES.map((c) => h('option', { selected: c === f.category }, c)));
  const size = h('input', { id: 'pSize', maxlength: 60, value: f.size || '' });
  const dose = h('input', { id: 'pDose', type: 'number', step: '0.1', min: '0', max: '50', inputmode: 'decimal',
    value: f.dose_g == null ? '' : f.dose_g });
  const when = h('select', { id: 'pWhen' }, [['', 'Automatic'], ['AM', 'Morning only'], ['PM', 'Evening only'], ['both', 'Morning and evening']]
    .map(([v, t]) => h('option', { value: v, selected: (f.time_of_day || '') === v }, t)));
  const leaveOn = h('input', { id: 'pWait', type: 'number', step: '0.5', min: '0', max: '60', inputmode: 'decimal',
    placeholder: 'Automatic', value: f.leave_on_s == null ? '' : f.leave_on_s / 60 });
  const pick = (id, options, value) => h('select', { id }, options.map(([v, t]) => h('option', { value: v, selected: (value || '') === v }, t)));
  const applic = pick('pApp', [['', 'Automatic'], ['leave_on', 'Leave on'], ['rinse_off', 'Rinse off']], f.application);
  const area = pick('pArea', [['', 'Automatic'], ['face', 'Face'], ['eye', 'Eye area'], ['spot', 'Spots only']], f.area);
  const num = (id, value, ph) => h('input', { id, type: 'number', step: '1', inputmode: 'decimal', placeholder: ph, value: value ?? '' });
  const storeMin = num('pTmin', f.store_min_c, '5');
  const storeMax = num('pTmax', f.store_max_c, 'Automatic');
  const paoIn = h('input', { id: 'pPao', maxlength: 40, placeholder: 'e.g. 12M (the open-jar symbol)', value: f.period_after_opening || '' });
  const opened = h('input', { id: 'pOpened', type: 'date' });
  const expiry = h('input', { id: 'pExpiry', type: 'date' });
  const ingredients = h('textarea', { id: 'pIngr', rows: 4, maxlength: 5000 });
  ingredients.value = f.ingredients || '';
  const led = h('select', { id: 'pLed' }, h('option', { value: '' }, 'No position'),
    free.map((i) => h('option', { value: i }, `Position ${i + 1}`)));
  if (free.length) led.value = String(free[0]);
  // Picture: the database's, else the photo just taken of the bottle (uploaded when saving).
  const ownPhoto = target.photo && (!f.image_url || updating) ? target.photo : null;   // a new photo replaces the old one
  const picture = h('img', { class: 'product-photo', alt: '' });
  const setPicture = (src) => { picture.src = src || ''; picture.hidden = !src; };
  setPicture(f.image_url || (ownPhoto ? URL.createObjectURL(ownPhoto) : ''));
  const doseNote = h('p', { class: 'sub muted' }, f.dose_note || 'A typical amount for this kind of product. The dock’s scale measures what you really use.');

  // Auto-complete: Claude searches the web for what the databases are missing; only empty fields are filled.
  const webStatus = h('p', { class: 'sub muted', role: 'status', 'aria-live': 'polite' });
  const missing = () => [!ingredients.value.trim() && 'ingredients', !f.image_url && 'picture', !size.value.trim() && 'size',
    category.value === 'Other' && 'type'].filter(Boolean);
  const webButton = h('button', { type: 'button' }, 'Auto-complete from the web');
  const webBox = h('div', { class: 'web-fill' }, webButton, webStatus);
  const hint = () => {
    const m = missing();
    webStatus.textContent = m.length ? `Missing: ${m.join(', ')}. Auto-complete searches the brand's site and retailers (about 30 s).` : '';
  };
  webButton.addEventListener('click', async () => {
    if (!name.value.trim()) { toast('Give the product a name first.'); name.focus(); return; }
    webButton.disabled = true;
    webStatus.textContent = 'Searching the web for this product… (about 30 s)';
    try {
      const r = await api('/api/products/enrich', { method: 'POST',
        body: { brand: brand.value.trim(), name: name.value.trim(), barcode: f.barcode || null } });
      if (!r.found) { webStatus.textContent = 'Couldn’t find this exact product on the web. Check the name and brand, or fill in the details yourself.'; return; }
      const filled = [];
      const fill = (el, value, label) => { if (value && !el.value.trim()) { el.value = value; filled.push(label); } };
      fill(size, r.size, 'size');
      fill(ingredients, r.ingredients, 'ingredients');
      if (r.category && category.value === 'Other') { category.value = r.category; category.dispatchEvent(new Event('change')); filled.push('type'); }
      if (r.dose_g != null && dose.value === '') { dose.value = r.dose_g; f.dose_g = r.dose_g; filled.push('amount per use'); }
      if (r.dose_note) { f.dose_note = r.dose_note; doseNote.textContent = r.dose_note; filled.push('directions'); }
      fill(paoIn, r.period_after_opening, 'shelf life once opened');
      if (r.store_max_c != null && storeMax.value === '') { storeMax.value = r.store_max_c; filled.push('storage temperature'); }
      if (r.application && !applic.value) { applic.value = r.application; filled.push('rinse off / leave on'); }
      if (r.area && !area.value) { area.value = r.area; filled.push('where to apply'); }
      if (r.time_of_day && r.time_of_day !== 'both' && !when.value) { when.value = r.time_of_day; filled.push('when to use'); }
      if (r.leave_on_s && leaveOn.value === '') { leaveOn.value = r.leave_on_s / 60; filled.push('leave-on time'); }
      if (r.image_url && !f.image_url) { f.image_url = r.image_url; setPicture(r.image_url); filled.push('picture'); }
      if (filled.length) { f.web_source = r.source_url; }
      webStatus.replaceChildren(
        filled.length ? `Filled in ${filled.join(', ')} from the web. Check before saving. ` : 'Nothing new found; your details are kept. ',
        ...(r.sources || []).slice(0, 3).flatMap((u, i) => [i ? ' · ' : 'Sources: ',
          h('a', { href: u, target: '_blank', rel: 'noopener' }, new URL(u).hostname.replace(/^www\./, ''))]));
    } catch (e) { webStatus.textContent = e.message; }
    finally { webButton.disabled = false; }
  });

  const form = h('form', { class: 'block' },
    h('h2', {}, updating ? `Update ${updating.name}` : found.barcode ? 'Check the details' : 'Add a product'),
    notice ? h('p', { class: 'notice' }, notice) : null,
    picture,
    f.barcode ? h('p', { class: 'sub muted' }, `Barcode ${f.barcode}`,
      f.source === 'openbeautyfacts' ? ' · from Open Beauty Facts' : f.source === 'upcitemdb' ? ' · from UPCitemdb' : '') : null,
    webBox,
    field('pName', 'Name', name), field('pBrand', 'Brand', brand), field('pCategory', 'Category', category),
    field('pSize', 'Size', size),
    field('pDose', 'Amount per use (g)', dose),
    doseNote,
    field('pWhen', 'Use in', when),
    field('pWait', 'Leave on / wait before next step (minutes)', leaveOn),
    field('pApp', 'Rinse off or leave on', applic),
    field('pArea', 'Where', area),
    h('h3', { class: 'form-sub' }, 'Shelf life and storage'),
    field('pPao', 'Once opened, use within', paoIn),
    updating ? null : h('div', { class: 'two' }, h('div', {}, field('pOpened', 'Opened on', opened)),
      h('div', {}, field('pExpiry', 'Expiry on the pack', expiry))),
    h('div', { class: 'two' }, h('div', {}, field('pTmin', 'Store above (°C)', storeMin)),
      h('div', {}, field('pTmax', 'Store below (°C)', storeMax))),
    h('p', { class: 'sub muted' }, 'Leave the temperatures empty to use a safe default (25 °C for vitamin C and retinoids, 30 °C otherwise). The dock’s sensor checks how long each product spends outside its range.'),
    field('pIngr', 'Ingredients', ingredients),
    updating ? null : field('pLed', 'Dock position', led),
    h('div', { class: 'actions' },
      h('button', { class: 'primary', type: 'submit' }, updating ? 'Save changes' : 'Save product'),
      h('button', { type: 'button', onclick: () => show('products') }, 'Cancel')));
  hint();
  category.addEventListener('change', () => {
    const typical = { Cleanser: 1.0, Toner: 1.0, Serum: 0.3, Moisturiser: 0.8, Sunscreen: 1.2 }[category.value];
    if (typical != null && (dose.value === '' || Number(dose.value) === f.dose_g)) { dose.value = typical; f.dose_g = typical; }
  });
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!name.value.trim()) { toast('Give the product a name.'); name.focus(); return; }
    if (ownPhoto) {
      try { f.image_url = (await api('/api/photos', { method: 'POST', raw: ownPhoto })).image_url; } catch (e) { /* save without a picture */ }
    }
    const body = {
      name: name.value.trim(), brand: brand.value.trim(), category: category.value,
      size: size.value.trim() || null, dose_g: dose.value === '' ? null : Number(dose.value),
      dose_note: f.dose_note || null, ingredients: ingredients.value.trim() || null,
      barcode: f.barcode || null, image_url: f.image_url || null,
      period_after_opening: paoIn.value.trim() || null,
      application: applic.value || null, area: area.value || null,
      store_min_c: storeMin.value === '' ? null : Number(storeMin.value),
      store_max_c: storeMax.value === '' ? null : Number(storeMax.value),
      time_of_day: when.value || null, leave_on_s: leaveOn.value === '' ? null : Math.round(Number(leaveOn.value) * 60),
      source: f.source || (f.web_source ? 'web' : 'user'), source_url: f.source_url || f.web_source || null,
    };
    try {
      if (updating) {
        await api(`/api/products/${updating.id}`, { method: 'PATCH', body: { ...body, from_lookup: (!!found.source && found.source !== 'user') || !!f.web_source } });
        toast('Details saved.');
        show('products');
        return;
      }
      const p = await api('/api/products', { method: 'POST', body });
      const b = await api('/api/bottles', { method: 'POST', body: { product_id: p.id, led_position: led.value === '' ? null : Number(led.value),
        opened_on: opened.value || null, expiry_date: expiry.value || null } });
      toast('Product saved. Now pair its tag.');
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

let planEditing = false;      // editing your own plan while the routine is still automatic

async function renderPlan() {
  const [plan, products, today] = await Promise.all([api(`/api/routines/${planRoutine}`), api('/api/products'), api('/api/today')]);
  learnBrands(products);
  const bottles = products.flatMap((p) => p.bottles).filter((b) => b.status === 'active');
  const switcher = h('div', { class: 'actions', role: 'group', 'aria-label': 'Routine' }, ['AM', 'PM'].map((r) =>
    h('button', { class: r === planRoutine ? 'primary' : '', 'aria-pressed': r === planRoutine ? 'true' : 'false',
      onclick: () => { planRoutine = r; planEditing = false; renderPlan(); } }, r === 'AM' ? 'Morning' : 'Evening')));

  if (plan.mode === 'auto' && !planEditing) {
    // Automatic: show today's choice and why; customising copies it into your own plan
    const picks = today[planRoutine];
    const out = today[`${planRoutine}_left_out`] || [];
    view(switcher,
      h('div', { class: 'block' },
        h('div', { class: 'block-head' }, h('h2', {}, 'Automatic'), h('span', { class: 'muted' }, 'chosen fresh each day')),
        h('p', { class: 'muted' }, 'Products are picked and ordered from your shelf: type order, morning/evening suitability, ingredients that shouldn’t be combined, and today’s weather, UV and indoor humidity.'),
        conditionsLine(today.conditions),
        picks.length ? picks.map(stepLine) : h('p', { class: 'empty' }, 'Nothing suits this routine yet.'),
        out.length ? h('details', { class: 'left-out' }, h('summary', {}, `Not today (${out.length})`),
          out.map((o) => h('div', { class: 'row' }, h('div', { class: 'grow' }, h('div', { class: 'name' }, o.bottle.name),
            h('div', { class: 'sub' }, o.reason))))) : null),
      h('div', { class: 'actions' }, h('button', { onclick: () => {
        planEditing = true;
        plan.steps = picks.map((st) => ({ bottle: st.bottle, required: !!st.required, days: '1111111', timer_seconds: st.timer_seconds }));
        renderPlanEditor(plan, bottles, switcher, true);
      } }, 'Customise: make it my own plan')));
    return;
  }
  renderPlanEditor(plan, bottles, switcher, plan.mode === 'auto');
}

function renderPlanEditor(plan, bottles, switcher, fromAuto) {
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
      planEditing = false;
      toast('Your plan is saved and used from now on. A routine that is already running keeps its original steps.');
    } catch (e) { toast(e.message); } finally { save.disabled = false; }
  });

  const toAuto = h('button', { class: 'link', onclick: async () => {
    if (fromAuto) { planEditing = false; renderPlan(); return; }
    try {
      await api(`/api/routines/${planRoutine}/mode`, { method: 'PUT', body: { mode: 'auto' } });
      toast('This routine is chosen automatically again.');
      renderPlan();
    } catch (e) { toast(e.message); }
  } }, fromAuto ? 'Cancel' : 'Use the automatic choice instead');

  draw();
  view(switcher, h('div', { class: 'block' },
    h('div', { class: 'block-head' }, h('h2', {}, 'My own plan'), h('span', { class: 'muted' }, 'same every day you pick')),
    listEl, h('label', {}, addSel)), h('div', { class: 'actions' }, save, toAuto));
}

/* ---------- errors from the phone, to the server's client.log (the phone has no console to read) ---------- */

window.reportClientError = (message) => {
  if (!apiKey) return;
  request('/api/client-log', { method: 'POST', body: { message: String(message).slice(0, 500), page: tab,
    agent: navigator.userAgent.slice(0, 200) } }).catch(() => {});
};
window.addEventListener('error', (e) => window.reportClientError(`${e.message} at ${e.filename}:${e.lineno}`));
window.addEventListener('unhandledrejection', (e) => window.reportClientError(`unhandled: ${e.reason?.message || e.reason}`));

/* ---------- boot ---------- */

const stored = readKey();
if (stored) connect(stored, undefined, { silent: true });
else showLogin();
