/* Hand-on-face coverage demo. Webcam frames go to MediaPipe's face and hand landmarkers in this browser (nothing
   leaves the laptop); coverage.js turns the landmarks into coverage of the chosen product's target areas. While
   recording, a row is kept about 15 times a second; Stop shows the application report and sends the session to
   serve.py, which saves it in dataset/coverage/.

   Speed: the hand model is the slow one (~30 ms a frame on CPU) and hands move fastest, so it runs every frame;
   the face model runs every other frame (faces move less). The frame rate and GPU/CPU are shown in the panel. */
import { FilesetResolver, FaceLandmarker, HandLandmarker } from './vendor/vision_bundle.mjs';

const { CoverageTracker, PRODUCTS, ZONES, LABELS, NAMES, FACE_MAP, handMetrics, faceWidth } = window;
const DEBUG = new URLSearchParams(location.search).has('debug');
window.__dbg = [];
const ROW_EVERY_MS = 66;          // ~15 rows a second
const FACE_EVERY = 2;             // run the face model every 2nd frame
const CHART_S = 60;

const $ = (id) => document.getElementById(id);
const video = $('video'), overlay = $('overlay'), chart = $('chart');
const hint = $('hint'), totalEl = $('total'), saved = $('saved');
const recordBtn = $('record'), resetBtn = $('reset');

let face, hands, tracker, delegate = '';
let product = 'serum';
let recording = null;              // { started, t0, rows, lastRowAt, frames }
let history = [];                  // { t, total, hands } for the chart
let last = null;                   // latest tracker output
let lastLandmarks = { face: null, hands: [], world: [] };
let frameNo = 0, fps = 0, lastLoopT = 0;

// product picker
const productBtns = {};
const PICKER = ['serum', 'moisturiser', 'sunscreen', 'eye_cream'];   // the prototype's choices
for (const [key, p] of Object.entries(PRODUCTS).filter(([k]) => PICKER.includes(k))) {
  const b = Object.assign(document.createElement('button'), { type: 'button', textContent: p.label });
  b.setAttribute('aria-pressed', String(key === product));
  b.addEventListener('click', () => chooseProduct(key));
  $('products').append(b);
  productBtns[key] = b;
}

// target-area list in the side panel, rebuilt when the product changes
let areaEls = {};
function buildAreas() {
  $('areas').replaceChildren();
  areaEls = {};
  for (const a of PRODUCTS[product].target) {
    const fill = Object.assign(document.createElement('span'), { className: 'fill' });
    const val = Object.assign(document.createElement('span'), { className: 'val', textContent: '0%' });
    const li = document.createElement('li');
    li.append(Object.assign(document.createElement('span'), { className: 'name', textContent: LABELS[a] }), val,
      Object.assign(document.createElement('span'), { className: 'bar' }));
    li.lastChild.append(fill);
    $('areas').append(li);
    areaEls[a] = { li, fill, val };
  }
  $('totalLabel').textContent = `of the ${PRODUCTS[product].label.toLowerCase()} areas covered`;
}

function chooseProduct(key) {
  if (recording) return;
  product = key;
  for (const [k, b] of Object.entries(productBtns)) b.setAttribute('aria-pressed', String(k === key));
  if (tracker) { tracker.setProduct(key); resetAll(); }
  buildAreas();
  $('report').hidden = true;
  saved.textContent = '';
  loadHistory();
  if (step === 'choose') goStep('choose');
}
buildAreas();

function stamp(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

async function makeLandmarkers() {
  const files = await FilesetResolver.forVisionTasks(new URL('vendor/wasm', location.href).href);
  const make = (d) => Promise.all([
    FaceLandmarker.createFromOptions(files, { baseOptions: { modelAssetPath: 'models/face_landmarker.task', delegate: d },
      runningMode: 'VIDEO', numFaces: 1 }),
    HandLandmarker.createFromOptions(files, { baseOptions: { modelAssetPath: 'models/hand_landmarker.task', delegate: d },
      runningMode: 'VIDEO', numHands: 2 }),
  ]);
  try { const r = await make('GPU'); delegate = 'GPU'; return r; } catch (e) {
    console.warn('GPU unavailable, using CPU', e);
    delegate = 'CPU';
    return make('CPU');
  }
}

async function start() {
  try {
    video.srcObject = await navigator.mediaDevices.getUserMedia({ audio: false,
      video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } } });
    await video.play();
  } catch (e) {
    guide('The camera is not available', `${e.name}: allow camera access in the address bar, then reload the page.`,
      { warn: true });
    return;
  }
  setStatus('Loading the face and hand trackers (a few seconds)…', { busy: true });
  try {
    [face, hands] = await makeLandmarkers();
  } catch (e) {
    guide('The trackers are missing', 'Run python coverage/setup.py once, then reload the page.', { warn: true });
    console.error(e);
    return;
  }
  setStatus(`Starting tracking on the ${delegate === 'GPU' ? 'graphics card' : 'processor'}…`, { busy: true });
  tracker = new CoverageTracker({ product, aspect: video.videoWidth / video.videoHeight });
  recordBtn.disabled = resetBtn.disabled = false;
  requestAnimationFrame(loop);
  goStep('choose');
}

let lastVideoTime = -1;
let lastFaceResult = null;
function loop() {
  requestAnimationFrame(loop);
  if (video.currentTime === lastVideoTime || !video.videoWidth) return;
  lastVideoTime = video.currentTime;
  const now = performance.now();
  if (lastLoopT) fps = fps ? 0.9 * fps + 0.1 * (1000 / (now - lastLoopT)) : 1000 / (now - lastLoopT);
  lastLoopT = now;
  frameNo += 1;

  const tf0 = performance.now();
  // face every other frame: a fresh result, or null on the frames in between (the tracker keeps the last face)
  const fresh = frameNo % FACE_EVERY === 0 || !lastFaceResult;
  if (fresh) lastFaceResult = face.detectForVideo(video, now).faceLandmarks[0] || null;
  const f = fresh ? lastFaceResult : null;
  const tf1 = performance.now();
  const hr = hands.detectForVideo(video, now);
  const tf2 = performance.now();
  const hs = hr.landmarks || [];
  const world = hr.worldLandmarks || [];
  lastLandmarks = { hands: hs, world };
  const t = now / 1000;
  last = tracker.update(f, hs, t, { world, counting: !!recording });
  if (DEBUG && tracker.lastFace) debugFrame(t, hs, world, tf1 - tf0, tf2 - tf1, fresh);

  history.push({ t, total: last.total, hands: last.hands_on_face });
  while (history.length && history[0].t < t - CHART_S) history.shift();

  if (recording) {
    recording.frames += 1;
    if (now - recording.lastRowAt >= ROW_EVERY_MS) {
      recording.lastRowAt = now;
      const row = { t_s: +(t - recording.t0).toFixed(3), face_found: last.face_found, hands_on_face: last.hands_on_face,
        palm_on_face: last.palm_on_face, hands_holding: last.hands_holding, active: last.active,
        total: +last.total.toFixed(2) };
      for (const a of PRODUCTS[product].target) row[a] = +last.pct[a].toFixed(2);
      Object.assign(row, { speed: last.speed == null ? '' : +last.speed.toFixed(3), avoid_touch: last.avoid_touch,
        applicator_touch: last.applicator_touch, fps: Math.round(fps) });
      recording.rows.push(row);
      const s = Math.floor(t - recording.t0);
      $('recTime').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    }
  }

  const avoid = PRODUCTS[product].avoid.map((z) => LABELS[z]).join(' and ');
  // the pill at the bottom is for warnings only; the instruction is in the step card at the top
  let warn = '';
  if (step === 'spread' || step === 'recording') {
    if (!last.face_found) warn = 'Face the camera';
    else if (last.applicator_touch) warn = 'The applicator is touching your skin';
    else if (last.avoid_touch) warn = `Keep it off your ${avoid}`;
    else if (last.hands_holding) warn = 'Holding something: not counted';
  }
  if (hint.textContent !== warn) hint.textContent = warn;
  liveStatus();
  drawOverlay();
  drawPanel();
  drawChart();
}

function debugFrame(t, hs, world, faceMs, handMs, fresh) {
  const lf = tracker.lastFace, ax = tracker.aspect, fw = faceWidth(lf, ax);
  window.__dbg.push({ t: +t.toFixed(3), on: last.hands_on_face, hold: last.hands_holding, total: +last.total.toFixed(1),
    ms: [Math.round(faceMs), Math.round(handMs)], fresh: fresh ? 1 : 0, fps: Math.round(fps), avoid: last.avoid_touch,
    // distance between the two hands' palm centres (face widths): hands rubbed together in front of the face
    pp: hs.length === 2 ? +(Math.hypot((hs[0][9].x - hs[1][9].x) * ax, hs[0][9].y - hs[1][9].y) / fw).toFixed(2) : null,
    hands: hs.map((h, i) => { const m = handMetrics(h, world[i], fw, ax);
      return { s: +m.scale.toFixed(2), c: Object.values(m.curl).map((v) => Math.round(v)),
        ti: +(Math.hypot((h[4].x - h[8].x) * ax, h[4].y - h[8].y) / fw).toFixed(2) }; }) });
}

// The video fills its box (object-fit: cover) and is mirrored, so map frame fractions the same way.
function mapper() {
  const dpr = window.devicePixelRatio || 1;
  const cw = overlay.clientWidth, ch = overlay.clientHeight;
  if (overlay.width !== Math.round(cw * dpr)) { overlay.width = Math.round(cw * dpr); overlay.height = Math.round(ch * dpr); }
  const vw = video.videoWidth, vh = video.videoHeight;
  const k = Math.max(cw / vw, ch / vh);
  const dx = (cw - vw * k) / 2, dy = (ch - vh * k) / 2;
  // unit: screen pixels per frame-height unit (the unit faceWidth() uses)
  return { dpr, cw, ch, unit: vh * k, at: (p) => ({ x: cw - (dx + p.x * vw * k), y: dy + p.y * vh * k }) };
}

function drawOverlay() {
  const { dpr, cw, ch, unit, at } = mapper();
  const g = overlay.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, cw, ch);
  const f = tracker.lastFace;
  const fw = f ? faceWidth(f, tracker.aspect) : 0;
  if (f && tracker.points) {
    const target = tracker.target, avoid = tracker.avoid;
    const pts = tracker.points.map(at);
    // covered skin: a soft gold disc the size of a fingertip's touch round each covered point, like cream
    const r = tracker.radius * fw * unit * 1.1;
    g.fillStyle = 'rgba(214, 186, 145, .12)';
    tracker.points.forEach((p, i) => {
      if (target.has(p.zone) && tracker.covered(i)) { g.beginPath(); g.arc(pts[i].x, pts[i].y, r, 0, Math.PI * 2); g.fill(); }
    });
    // dots: target skin (white, brighter where the hand is), covered (gold), zones to keep off (red)
    tracker.points.forEach((p, i) => {
      let fill;
      if (target.has(p.zone)) {
        if (tracker.covered(i)) fill = 'rgba(240, 214, 172, .95)';
        else fill = last.active === p.zone ? 'rgba(255, 255, 255, .8)' : 'rgba(255, 255, 255, .42)';
      } else if (avoid.has(p.zone)) fill = 'rgba(229, 103, 91, .55)';
      else return;
      g.fillStyle = fill;
      g.fillRect(pts[i].x - 1.4, pts[i].y - 1.4, 2.8, 2.8);
    });
  }
  lastLandmarks.hands.forEach((hand, h) => {
    const held = f && tracker.holding(hand, lastLandmarks.world[h], fw);
    g.fillStyle = 'rgba(255, 255, 255, .35)';
    for (const p of hand) { const q = at(p); g.fillRect(q.x - 1.5, q.y - 1.5, 3, 3); }
    // fingertip rings; dimmed when pinched against the thumb or the hand is holding something (not counted)
    const thumb = at(hand[4]);
    for (const i of [8, 12, 16]) {
      const q = at(hand[i]);
      const pinched = fw && Math.hypot(q.x - thumb.x, q.y - thumb.y) < tracker.pinch * fw * unit;
      g.beginPath();
      g.arc(q.x, q.y, 9, 0, Math.PI * 2);
      g.lineWidth = 2.5;
      g.strokeStyle = pinched || held ? 'rgba(255, 255, 255, .3)' : '#fff';
      g.stroke();
    }
  });
}

function drawPanel() {
  totalEl.textContent = Math.round(last.total);
  for (const [a, el] of Object.entries(areaEls)) {
    const pct = last.pct[a] || 0;
    el.fill.style.width = `${pct}%`;
    el.val.textContent = `${Math.round(pct)}%  ·  ${tracker.dwell[a].toFixed(1)} s`;
    el.li.classList.toggle('active', last.active === a);
  }
  $('perf').textContent = `Tracking ${Math.round(fps)} frames/s · ${delegate}`;
}

function drawChart() {
  const dpr = window.devicePixelRatio || 1;
  const w = chart.clientWidth, hgt = chart.clientHeight;
  if (!w) return;
  if (chart.width !== Math.round(w * dpr)) { chart.width = Math.round(w * dpr); chart.height = Math.round(hgt * dpr); }
  const g = chart.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, hgt);
  if (!history.length) return;
  const tEnd = history[history.length - 1].t;
  const x = (t) => w - ((tEnd - t) / CHART_S) * w;
  const y = (v) => hgt - 4 - (v / 100) * (hgt - 8);
  g.strokeStyle = 'rgba(255, 255, 255, .08)';
  g.lineWidth = 1;
  for (const v of [0, 50, 100]) { g.beginPath(); g.moveTo(0, y(v)); g.lineTo(w, y(v)); g.stroke(); }
  g.fillStyle = 'rgba(242, 241, 237, .14)';       // hands on the face: a shaded band
  for (let i = 1; i < history.length; i++) {
    if (history[i - 1].hands) g.fillRect(x(history[i - 1].t), 0, x(history[i].t) - x(history[i - 1].t) + 0.5, hgt);
  }
  g.beginPath();
  history.forEach((p, i) => (i ? g.lineTo(x(p.t), y(p.total)) : g.moveTo(x(p.t), y(p.total))));
  g.strokeStyle = '#cdb08a';
  g.lineWidth = 2;
  g.stroke();
}

// The application report shown after Stop (the same numbers are saved in the session's .json).
function showReport(rep) {
  const p = PRODUCTS[rep.product];
  const lines = [];
  const add = (label, value) => lines.push([label, value]);
  add('Covered', `${Math.round(rep.total)}% of the ${p.label.toLowerCase()} areas`);
  add('Missed', rep.missed.length ? rep.missed.join(', ') : 'Nothing: every area over 60%');
  add('Evenness', `${Math.round(rep.evenness)}% of covered skin got an even amount of contact`);
  if (rep.left_minus_right != null) {
    const d = Math.round(rep.left_minus_right);
    add('Left and right', Math.abs(d) < 10 ? 'Balanced' : `${Math.abs(d)} points more on the ${d > 0 ? 'left' : 'right'} cheek`);
  }
  add('Spreading time', `${Math.round(rep.contact_s)} s with a hand on the face`);
  if (rep.speed_median != null) add('Hand speed', `${rep.speed_median} face widths/s (typical), ${rep.speed_p90} (fast moments)`);
  add('Kept off', rep.avoid_s > 0.3 ? `Touched the ${p.avoid.map((z) => LABELS[z]).join(' or ')} for ${rep.avoid_s.toFixed(1)} s`
    : `${p.avoid.map((z) => LABELS[z]).join(' and ')}: yes`);
  add('Applicator', rep.applicator_touches ? `Touched the skin ${rep.applicator_touches} time${rep.applicator_touches > 1 ? 's' : ''}` : 'Never touched the skin');
  const d = rep.dose;
  if (d) {
    add('Amount', `${d.grams} g over ${Math.round(d.covered_cm2)} of ${Math.round(d.target_cm2)} cm² of target skin`);
    add('Per area', `${d.mg_per_cm2_covered} mg/cm² where it went, ${d.mg_per_cm2_target} mg/cm² over all the target skin`
      + (rep.product === 'sunscreen' ? ` (sunscreen needs 2)` : ''));
  } else add('Amount', 'Not weighed: type the grams below');
  const dl = $('reportList');
  dl.replaceChildren(...lines.flatMap(([k, v]) => [Object.assign(document.createElement('dt'), { textContent: k }),
    Object.assign(document.createElement('dd'), { textContent: v })]));
  $('report').hidden = false;
  $('report').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
}

function resetAll() {
  tracker.reset();
  history = [];
}

async function toggleRecord() {
  if (!recording) {
    resetAll();
    recording = { started: stamp(), startedUtc: new Date().toISOString(), t0: performance.now() / 1000, rows: [],
      lastRowAt: 0, frames: 0 };
    lastSaved = null;
    goStep('recording');
    recordBtn.classList.add('on');
    $('recordText').textContent = 'Stop';
    $('rec').hidden = false;
    $('report').hidden = true;
    resetBtn.disabled = true;
    for (const b of Object.values(productBtns)) b.disabled = true;
    saved.textContent = 'Recording: coverage starts from zero and counts until you stop.';
    return;
  }
  const rec = recording;
  recording = null;
  recordBtn.classList.remove('on');
  $('recordText').textContent = 'Record';
  $('rec').hidden = true;
  resetBtn.disabled = false;
  for (const b of Object.values(productBtns)) b.disabled = false;
  if (!rec.rows.length) { saved.textContent = 'Nothing was recorded.'; goStep('spread'); return; }
  goStep('processing');
  setStatus('Working out your report…', { busy: true });
  const rep = tracker.report();
  const stoppedUtc = new Date().toISOString();
  setStatus('Checking the scale for the grams you used…', { busy: true });
  // grams: what the dock's load cell logged as used around the recording; else what was typed in
  let grams = null, gramsSource = null, dockEvents = [];
  try {
    // guided: only lifts since step 2 began; otherwise anything from 5 min before Record
    const guided = weighStartUtc && Date.parse(rec.startedUtc) - Date.parse(weighStartUtc) < 15 * 60 * 1000;
    const q = guided ? `from=${encodeURIComponent(weighStartUtc)}&lookback=0` : `from=${encodeURIComponent(rec.startedUtc)}`;
    const u = await (await fetch(`/dock-usage?${q}&to=${encodeURIComponent(stoppedUtc)}`)).json();
    dockEvents = u.events || [];
    if (u.grams) { grams = u.grams; gramsSource = 'dock'; }
  } catch (e) { console.warn('dock usage unavailable', e); }
  const typed = parseFloat($('gramsIn').value);
  if (grams == null && scaleGrams) { grams = scaleGrams; gramsSource = 'scale'; }
  else if (grams == null && typed > 0) { grams = typed; gramsSource = 'typed'; }
  const dose = tracker.dose(grams);
  const { per_point: _, ...doseSummary } = dose || {};
  rep.dose = dose ? doseSummary : null;
  showReport(rep);
  $('gramsIn').value = grams ?? '';
  $('gramsSrc').textContent = gramsSource === 'dock'
    ? `from the dock${dockEvents.find((e) => e.counted && e.product) ? ` (${dockEvents.find((e) => e.counted && e.product).product})` : ''}`
    : gramsSource === 'scale' ? 'from the scale readings' : gramsSource === 'typed' ? 'typed in' : 'none logged by the dock';
  const duration = rec.rows[rec.rows.length - 1].t_s;
  const summary = { ...rep, grams, grams_source: gramsSource, dock_events: dockEvents, started_utc: rec.startedUtc,
    stopped_utc: stoppedUtc, duration_s: duration, frames: rec.frames, method: { ...tracker.method(), face_every: FACE_EVERY },
    fps_mean: +(rec.frames / Math.max(duration, 0.001)).toFixed(1), delegate, face_every: FACE_EVERY };
  saved.textContent = 'Saving…';
  setStatus('Saving the session…', { busy: true });
  let ok = false;
  try {
    const r = await fetch('/save', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ started: rec.started, rows: rec.rows, summary }) });
    const body = await r.json();
    ok = r.ok;
    if (r.ok) { lastSaved = { name: body.name, rep }; saved.textContent = `Saved ${rec.rows.length} rows to ${body.csv}`; }
    else saved.textContent = `Not saved: ${body.detail}`;
  } catch (e) {
    saved.textContent = `Not saved: ${e.message}. Is serve.py running?`;
  }
  setStatus('Updating your history…', { busy: true });
  await loadHistory();
  weighStartUtc = null;               // the next session weighs its own dose
  goStep('done', { saved: ok, grams });
}

// Correct the grams of the session just saved (e.g. the dock wasn't running); the server recomputes its dose.
let lastSaved = null;
$('gramsIn').addEventListener('change', async () => {
  if (!lastSaved || recording) return;
  const g = parseFloat($('gramsIn').value);
  saved.textContent = 'Saving the grams…';
  try {
    const r = await fetch('/grams', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: lastSaved.name, grams: g > 0 ? g : null }) });
    const body = await r.json();
    if (!r.ok) { saved.textContent = `Grams not saved: ${body.detail}`; return; }
    lastSaved.rep.dose = body.dose;
    showReport(lastSaved.rep);
    $('gramsSrc').textContent = 'typed in';
    saved.textContent = 'Grams saved.';
    loadHistory();
  } catch (e) { saved.textContent = `Grams not saved: ${e.message}`; }
});

// History: every saved session of this product, averaged per skin point. Drawn on a front view of the
// canonical face (mirrored like the camera): how often each point was missed, or the mg/cm² it usually gets.
const CANON_XY = FACE_MAP.samples.map(([a, b, c, wa, wb]) => {
  const C = FACE_MAP.canon, wc = 1 - wa - wb;
  return [wa * C[a][0] + wb * C[b][0] + wc * C[c][0], wa * C[a][1] + wb * C[b][1] + wc * C[c][1]];
});
let hist = null, histMode = 'missed';
async function loadHistory() {
  $('histText').textContent = 'Loading past sessions…';
  try {
    hist = await (await fetch(`/history?product=${product}`)).json();
  } catch (e) { hist = null; }
  drawHistory();
}
for (const b of document.querySelectorAll('#histModes button')) {
  b.addEventListener('click', () => {
    histMode = b.dataset.mode;
    for (const o of document.querySelectorAll('#histModes button')) o.setAttribute('aria-pressed', String(o === b));
    drawHistory();
  });
}
function drawHistory() {
  const cv = $('histFace'), g = cv.getContext('2d');
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const p = PRODUCTS[product];
  if (!hist || !hist.n) {
    $('histText').textContent = `No ${p.label.toLowerCase()} sessions saved yet. Record one to start the history.`;
    $('histKey').textContent = '';
    return;
  }
  const target = new Set(hist.target.length ? hist.target : p.target);
  const doseMode = histMode === 'dose' && hist.n_with_grams;
  const maxDose = doseMode ? Math.max(...hist.mg_per_cm2.filter((v, i) => target.has(NAMES[FACE_MAP.samples[i][5]]))) || 1 : 1;
  const k = Math.min(w / 17, h / 20), cx = w / 2, cy = h * 0.47;
  CANON_XY.forEach(([x, y], i) => {
    const zone = NAMES[FACE_MAP.samples[i][5]];
    let fill;
    if (!target.has(zone)) fill = 'rgba(255, 255, 255, .08)';
    else if (doseMode) fill = `rgba(205, 176, 138, ${0.12 + 0.88 * Math.min(1, hist.mg_per_cm2[i] / maxDose)})`;
    else {
      const missed = 1 - hist.covered_frac[i];
      fill = missed > 0 ? `rgba(229, 103, 91, ${0.15 + 0.85 * missed})` : 'rgba(240, 214, 172, .9)';
    }
    g.fillStyle = fill;
    g.fillRect(cx - x * k - k * 0.22, cy - y * k - k * 0.22, k * 0.44, k * 0.44);   // x = their left: mirrored, as on camera
  });
  const zones = Object.entries(hist.zones);
  const missed = zones.filter(([, z]) => z.usually_missed_pct >= 25).sort((a, b) => b[1].usually_missed_pct - a[1].usually_missed_pct)
    .map(([z, v]) => `${LABELS[z]} (${Math.round(v.usually_missed_pct)}% of it)`);
  const lines = [`${hist.n} ${p.label.toLowerCase()} session${hist.n > 1 ? 's' : ''}, ${hist.n_with_grams} weighed.`];
  lines.push(missed.length ? `Usually missed: ${missed.join(', ')}.` : 'No area is usually missed.');
  if (hist.n_with_grams) {
    const doses = zones.filter(([, z]) => z.mg_per_cm2 != null).map(([z, v]) => `${LABELS[z]} ${v.mg_per_cm2}`);
    lines.push(`Average mg/cm²: ${doses.join(', ')}.`);
  }
  $('histText').textContent = lines.join(' ');
  $('histKey').textContent = doseMode ? `Brighter = more product per cm² (up to ${maxDose.toFixed(1)} mg/cm²)`
    : histMode === 'dose' ? 'No weighed sessions yet: showing how often each spot was missed'
    : 'Red = missed in more sessions; gold = covered every time';
}

// ---- On-screen steps ------------------------------------------------------------------------------------------
// One instruction at a time, in order, with a status line saying what the system is doing right now. The scale
// steps follow the dock's live readings (serve.py /dock-live) and move on by themselves when the bottle is on the
// scale, lifted, and back. Record (or Space) works from any step.
const STEPS = ['choose', 'weigh', 'dispense', 'spread'];
const LIFT_G = 15;            // the dock's own lift threshold (firmware/scale.py)
const BAND_G = 1.5;           // readings within this are steady
let step = 'loading';
let scaleGrams = null, scaleProduct = null, scaleSkipped = false, pollToken = 0, statusKey = '';
let weighStartUtc = null, dispenseStartMs = 0;
const gEl = { step: $('guideStep'), text: $('guideText'), status: $('guideStatus'), actions: $('guideActions') };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const g1 = (v) => (Math.abs(v) < 0.05 ? 0 : v).toFixed(1);

function setStatus(text, { busy = false, ok = false, warn = false } = {}) {
  const key = `${text}|${busy}|${ok}|${warn}`;
  if (key === statusKey) return;            // called every frame: only touch the page when it changes
  statusKey = key;
  const parts = [];
  if (busy) parts.push(Object.assign(document.createElement('span'), { className: 'spinner', ariaHidden: 'true' }));
  if (ok) parts.push(Object.assign(document.createElement('span'), { className: 'tick', textContent: '✓' }));
  if (text) parts.push(document.createTextNode(text));
  gEl.status.replaceChildren(...(text ? parts : []));
  gEl.status.classList.toggle('ok', ok);
  gEl.status.classList.toggle('warn', warn);
}

function guide(text, status = '', opts = {}) {
  const n = STEPS.indexOf(step);
  gEl.step.textContent = n >= 0 ? `Step ${n + 1} of ${STEPS.length}` : '';
  gEl.text.textContent = text;
  setStatus(status, opts);
  gEl.actions.replaceChildren(...(opts.actions || []).map(([label, fn, primary]) => {
    const b = Object.assign(document.createElement('button'), { type: 'button', textContent: label });
    if (primary) b.className = 'primary';
    b.addEventListener('click', fn);
    return b;
  }));
}

function goStep(name, info = {}) {
  step = name;
  const label = PRODUCTS[product].label.toLowerCase();
  recordBtn.classList.toggle('nudge', name === 'spread');
  if (name !== 'weigh' && name !== 'dispense') pollToken += 1;      // stop watching the scale
  if (name === 'choose') {
    guide('Choose what you are applying', `${PRODUCTS[product].label} is selected. Pick another on the right if that's wrong.`,
      { actions: [['Next', () => goStep('weigh'), true]] });
  } else if (name === 'weigh') {
    scaleGrams = null; scaleProduct = null; scaleSkipped = false;
    weighStartUtc = new Date(Date.now() - 3000).toISOString();
    guide(`Put the ${label} bottle on the scale`, 'Connecting to the scale…',
      { busy: true, actions: [['Skip the scale', skipScale]] });
    watchScale();
  } else if (name === 'dispense') {
    guide('Lift the bottle, put one dose on your fingers, then put the bottle back on the scale',
      `Bottle on the scale: ${g1(info.grams)} g. Lift it when you're ready.`, { actions: [['Skip the scale', skipScale]] });
  } else if (name === 'spread') {
    const s = scaleGrams ? `${scaleGrams} g measured${scaleProduct ? ` (${scaleProduct})` : ''}.`
      : scaleSkipped ? 'No weight: you can type the grams after you stop.' : '';
    guide('Press Record, then spread it over the lit dots', s, { ok: !!scaleGrams,
      actions: [['Record', () => { if (!recording) toggleRecord(); }, true]] });
  } else if (name === 'recording') {
    guide('Spread it over the lit dots. Press Stop when they have all turned gold', 'Recording…',
      { actions: [['Stop', () => { if (recording) toggleRecord(); }, true]] });
  } else if (name === 'processing') {
    guide('Processing your session', 'Working out your report…', { busy: true });
  } else if (name === 'done') {
    guide('Done. Your report is on the right',
      info.saved ? `Saved${info.grams ? ` with ${info.grams} g` : ''}. Wash or wipe your fingers before the next product.`
        : 'Not saved: see the message on the right.',
      { ok: !!info.saved, warn: !info.saved,
        actions: [['Next product', () => goStep('choose'), true], ['Same product again', () => goStep('weigh')]] });
  }
}

function skipScale() {
  scaleSkipped = true;
  weighStartUtc = null;
  goStep('spread');
}

// Live status for the camera steps (called every frame by the loop)
function liveStatus() {
  if (step === 'spread') {
    if (!last.face_found) setStatus('Looking for your face…', { busy: true });
    else if (scaleGrams) setStatus(`${scaleGrams} g measured${scaleProduct ? ` (${scaleProduct})` : ''}. Face found: ready when you are.`, { ok: true });
    else setStatus('Face found: ready when you are.', { ok: true });
  } else if (step === 'recording') {
    if (!last.face_found) { setStatus('Looking for your face…', { busy: true }); return; }
    const todo = PRODUCTS[product].target.filter((z) => (last.pct[z] || 0) < 60)
      .sort((a, b) => (last.pct[a] || 0) - (last.pct[b] || 0)).map((z) => LABELS[z]);
    setStatus(`${Math.round(last.total)}% covered. ${todo.length ? `Still to do: ${todo.slice(0, 2).join(', ')}` : 'Every area done: press Stop'}`,
      { ok: !todo.length });
  }
}

// Follow the scale through "on the scale" -> "lifted" -> "back on" (the dock then logs the grams used).
async function watchScale() {
  const token = ++pollToken;
  const since = new Date(Date.now() - 2000).toISOString();
  const t0 = performance.now();
  const recent = [];
  let seen = null, baseline = null, lifted = false, low = null, backAt = null;
  while (token === pollToken) {
    let live = null;
    try { live = await (await fetch(`/dock-live?since=${encodeURIComponent(since)}`)).json(); } catch (e) { live = null; }
    if (token !== pollToken) return;
    if (!live || !live.connected) {
      if (performance.now() - t0 > 4000) {
        setStatus(live ? 'The scale is not sending readings. Check the dock is plugged in and the collector is running, or skip the scale.'
          : 'Cannot reach serve.py. Is it still running?', { warn: true });
      }
      await sleep(800);
      continue;
    }
    const g = live.grams;
    recent.push(g);
    if (recent.length > 3) recent.shift();
    const steady = recent.length === 3 && Math.max(...recent) - Math.min(...recent) <= BAND_G;
    const mid = recent.slice().sort((a, b) => a - b)[Math.floor(recent.length / 2)];
    if (seen == null) seen = new Set(live.events.map((e) => e.event_id));
    const fresh = live.events.filter((e) => !seen.has(e.event_id));

    if (step === 'weigh') {
      if (steady && mid >= LIFT_G) {
        baseline = mid;
        setStatus(`Bottle on the scale: ${g1(mid)} g`, { ok: true });
        await sleep(900);
        if (token !== pollToken) return;
        dispenseStartMs = Date.now() - 5000;
        goStep('dispense', { grams: mid });
        for (const e of live.events) seen.add(e.event_id);
      } else {
        setStatus(g < LIFT_G ? `Scale reads ${g1(g)} g. Waiting for the bottle…` : `Scale reads ${g1(g)} g. Hold still…`,
          { busy: true });
      }
    } else if (step === 'dispense') {
      // only a lift that began during this step is this dose (not one that began hours ago)
      const mine = fresh.filter((e) => Date.parse(e.lifted_at) >= dispenseStartMs);
      for (const e of fresh) if (!mine.includes(e)) seen.add(e.event_id);
      const done = mine.find((e) => e.counted);
      const odd = mine.find((e) => !e.counted);
      if (done) {
        scaleGrams = +done.used_g.toFixed(2);
        scaleProduct = done.product;
        $('gramsIn').value = scaleGrams;
        setStatus(`Used ${scaleGrams} g${scaleProduct ? ` of ${scaleProduct}` : ''}`, { ok: true });
        await sleep(1500);
        if (token === pollToken) goStep('spread');
        return;
      }
      if (odd) {
        for (const e of fresh) seen.add(e.event_id);
        setStatus(odd.off_s > 300 ? 'The bottle was off the scale too long to count as a dose. Lift it again.'
          : odd.used_g > 0 ? `That was ${g1(odd.used_g)} g, more than one dose. If the bottle was moved, lift it again.`
          : 'No product came out. Lift the bottle and try again.', { warn: true });
        lifted = false; backAt = null; baseline = steady ? mid : baseline;
        await sleep(2500);
        continue;
      }
      if (!lifted) {
        if (baseline != null && g < baseline - LIFT_G) {
          lifted = true; low = g;
          setStatus('Bottle lifted. Put it back on the scale when you have your dose.', { busy: true });
        } else {
          if (steady && mid >= LIFT_G) baseline = mid;
          setStatus(`Bottle on the scale: ${g1(baseline)} g. Lift it when you're ready.`);
        }
      } else {
        low = Math.min(low, g);
        if (steady && mid > low + LIFT_G) {
          backAt = backAt || performance.now();
          setStatus('Weighing what you used…', { busy: true });
          if (performance.now() - backAt > 12000) {          // the dock didn't log it: use the readings
            const d = baseline - mid;
            if (d > 0 && d <= 10) {
              scaleGrams = +d.toFixed(2);
              $('gramsIn').value = scaleGrams;
              setStatus(`Used about ${scaleGrams} g`, { ok: true });
              await sleep(1500);
              if (token === pollToken) goStep('spread');
              return;
            }
            setStatus('Could not measure the product used. Lift the bottle and try again, or skip the scale.', { warn: true });
            lifted = false; backAt = null; baseline = mid;
          }
        } else {
          backAt = null;
          setStatus('Bottle lifted. Put it back on the scale when you have your dose.', { busy: true });
        }
      }
    }
    await sleep(700);
  }
}

recordBtn.addEventListener('click', toggleRecord);
resetBtn.addEventListener('click', () => { resetAll(); $('report').hidden = true; saved.textContent = ''; });
document.addEventListener('keydown', (e) => {
  if (e.code === 'Space' && !recordBtn.disabled && e.target === document.body) { e.preventDefault(); toggleRecord(); }
});
loadHistory();
start();
