/* Guided routine: the whole routine happens in one full-screen mirror view, from Start to the last product.

   Top: progress dots, the product's photo and name, End. Bottom sheet: one instruction and one status line,
   and a button only when nothing else can tell (camera and scale both unavailable). The view moves on by
   itself: wash hands → bottle on the scale → dispense → spread (front camera tracks the hands; soft gold sheen
   where the product has gone; finishes when it looks even and the hands come down) → absorb countdown → next.
   From the start of each product a mask shows where it goes (a soft light area) and where it doesn't (red:
   eyes, lips), so the user knows before touching the face. With the scale offline, fingertips reaching the
   face after dispensing are the signal to move on to spreading (no Ready tap).
   Before/after photos are their own stages (desc.photo): an oval on screen, and one instruction at a time to
   line the face up with it (closer, back, left, right, look straight, lower your hands, hold still). When it is
   inside the oval, facing the camera, still and with no hand near it, a face-cropped frame is taken (mirrored,
   as seen), handed to desc.photo.onPhoto, and the stage ends (desc.photo.onDone). Same framing every day.
   Framing: during product stages the view zooms and centres on the face (digitally, the whole stage: video,
   mask and sheen together), and while spreading it leans towards the area being worked on, so the selfie camera
   does better than a mirror. Tracking always runs on the full camera frame.
   Thumbs-up: holding a thumbs-up to the camera for THUMB_MS does what the stage offers (desc.thumbsUp: done
   washing, done rinsing, move on, use an unrecognised bottle anyway, skip a wait; while spreading: finished), so
   the routine never needs a wet or creamy finger on the screen. A ring fills while it's held. After one fires,
   the hand must come down (no thumbs-up for THUMB_RELEASE_MS) before another counts, so one gesture never
   skips several steps; a brief dropout in detection while it's held doesn't restart the ring.
   Wash-off products (desc.spread.massageEnd): a massage countdown; spreading can't finish by itself before it ends.
   No numbers on screen; what the tracker measured is sent with the step (app.js → POST .../coverage).

   app.js describes each moment with Guide.update(desc) (polled every second); this file draws it, runs the
   camera and tracking (coverage/coverage.js + MediaPipe, served from /coverage-lib/) and the countdown. */
(function (root) {
  const LIB = '/coverage-lib/';
  const FACE_EVERY = 2;              // face model every 2nd frame, hand model every frame
  const EVEN_PCT = 55;               // an area counts as done from here
  const TOUCH_GO_MS = 700;           // scale offline: fingertips on the face this long = dispensed, spreading
  // spreading finishes by itself when the hands come down and: it's even (2 s), or mostly covered (3.5 s),
  // or the user has clearly finished after spreading for a while (8 s)
  // one white line icon per kind of moment (24-unit grid, drawn in currentColor)
  const PHASE_ICONS = {
    photo: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    prep: '<path d="M12 3c3.5 4.5 6 7.8 6 11a6 6 0 0 1-12 0c0-3.2 2.5-6.5 6-11z"/>',
    scan: '<circle cx="5.5" cy="12" r="1.3" fill="currentColor"/><path d="M9 8.5a5 5 0 0 1 0 7"/>'
      + '<path d="M12.5 6a8.5 8.5 0 0 1 0 12"/><path d="M16 3.5a12 12 0 0 1 0 17"/>',
    weigh: '<rect x="3" y="10" width="18" height="10" rx="2"/><path d="M6 6.5h12"/><path d="M12 6.5V10"/>'
      + '<path d="M12 15l2-2"/><circle cx="12" cy="15" r="2.6"/>',
    apply: '<path d="M7 12V6.5a1.5 1.5 0 0 1 3 0V11"/><path d="M10 10.5V5a1.5 1.5 0 0 1 3 0v5.5"/>'
      + '<path d="M13 10.5V6a1.5 1.5 0 0 1 3 0v5"/><path d="M16 11V8.5a1.5 1.5 0 0 1 3 0V14a7 7 0 0 1-7 7h-.5'
      + 'a6 6 0 0 1-4.9-2.6L3.8 14.6a1.5 1.5 0 0 1 2.4-1.8L7 14"/>',
    wait: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5"/><path d="M9.5 2.5h5"/>',
  };
  const PHASE_LABELS = { photo: 'Photo', prep: 'Prep', scan: 'Scan', weigh: 'Weigh', apply: 'Apply', wait: 'Wait' };
  const PHASE_SAY = { scan: 'NFC tag', weigh: 'scale', apply: 'apply', wait: 'wait' };
  const icon = (key) => `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" `
    + `stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${PHASE_ICONS[key] || ''}</svg>`;

  // The strip of kinds at the top of the card: this product's scan → weigh → apply → wait, the current one lit.
  function drawPhases(gg, phases) {
    const list = phases || [];
    const sig = list.map((p) => `${p.key}:${p.label || ''}:${p.state}`).join('|');
    if (gg.phasesSig === sig) return;
    gg.phasesSig = sig;
    gg.phases.hidden = !list.length;
    gg.phases.replaceChildren(...list.map((p) => {
      const chip = el('span', `guide-phase ${p.state}`);
      chip.innerHTML = icon(p.key);
      chip.append(el('span', '', p.label || PHASE_LABELS[p.key]));
      return chip;
    }));
    const now = list.find((p) => p.state === 'now');
    gg.phases.setAttribute('aria-label', now ? `Now: ${(now.label || PHASE_LABELS[now.key])} (${PHASE_SAY[now.key] || 'step'})` : '');
  }

  const PHOTO = { w: 480, h: 600, steadyMs: 700, maxYaw: 0.12, minFace: 0.2, maxMove: 0.012 };
  // digital framing: face height as a share of the screen, the most zoom, easing per frame, where the face sits
  const FIX_HOLD_MS = 500;
  const ZOOM = { faceFill: 0.42, zoneFill: 0.62, max: 2.2, ease: 0.07, centreY: 0.36, holdMs: 1500 };
  const THUMB_MS = 600;              // a thumbs-up held this long counts
  const THUMB_GAP_MS = 250;          // missed frames shorter than this don't restart the ring
  const THUMB_RELEASE_MS = 500;      // after one fires, no thumbs-up for this long before the next can count
  // a plain white thumbs-up (Material icon "thumb_up", Apache 2.0)
  const THUMB_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path fill="currentColor" '
    + 'd="M2 21h4V9H2v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L15.17 1 8.59 7.59C8.22 '
    + '7.95 8 8.45 8 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg>';
  const AWAY_EVEN_MS = 2000, AWAY_MOST_MS = 3500, MOST_PCT = 45, AWAY_STOP_MS = 8000, MIN_CONTACT_MS = 3000;
  const WARN_HOLD_MS = 1600;         // a warning stays up at least this long, so it can be read
  const HOLD_WARN_MS = 1500;         // holding the bottle this long away from the face before asking to put it down
  const PHRASE = { forehead: 'your forehead', eyes: 'around your eyes', nose: 'your nose',
    left_cheek: 'your left cheek', right_cheek: 'your right cheek', chin: 'your chin and around your mouth' };
  const ORDER = ['left_cheek', 'right_cheek', 'forehead', 'nose', 'chin', 'eyes'];
  const FIRST = { eye_cream: 'Pat it gently on the glowing area under your eyes', cleanser: 'Massage it over the glowing area',
    toner: 'Press it over the glowing area, starting with your cheeks' };
  const FIRST_DEFAULT = 'Spread it over the glowing area, starting with your cheeks';
  const KEEP_OFF = 'Keep it off the red areas.';
  const MASSAGE = 'Small gentle circles; keep it off the red areas.';

  const log = (msg) => { try { root.reportClientError?.(`guide: ${msg}`); } catch (e) { /* never break the view */ } };
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  };

  let models = null;                 // Promise of { face, hand, delegate }, loaded once and reused
  function loadModels() {
    if (!models) {
      models = (async () => {
        const { FilesetResolver, FaceLandmarker, HandLandmarker } = await import(`${LIB}vendor/vision_bundle.mjs`);
        const files = await FilesetResolver.forVisionTasks(new URL(`${LIB}vendor/wasm`, location.href).href);
        const make = (delegate) => Promise.all([
          FaceLandmarker.createFromOptions(files, { baseOptions: { modelAssetPath: `${LIB}models/face_landmarker.task`, delegate },
            runningMode: 'VIDEO', numFaces: 1 }),
          HandLandmarker.createFromOptions(files, { baseOptions: { modelAssetPath: `${LIB}models/hand_landmarker.task`, delegate },
            runningMode: 'VIDEO', numHands: 2 }),
        ]);
        try { const [face, hand] = await make('GPU'); return { face, hand, delegate: 'GPU' }; } catch (e) {
          log(`GPU models failed (${e.message}); trying CPU`);
          const [face, hand] = await make('CPU');
          return { face, hand, delegate: 'CPU' };
        }
      })();
      models.catch((e) => { log(`models failed: ${e.message}`); models = null; });
    }
    return models;
  }

  let g = null;                      // the open guide

  function open({ onEnd }) {
    if (g) return;
    const box = el('div', 'guide');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', 'Routine');
    const video = el('video', 'guide-video');
    video.muted = true;
    video.playsInline = true;
    video.autoplay = true;
    for (const a of ['muted', 'playsinline', 'autoplay']) video.setAttribute(a, '');
    const glow = el('canvas', 'guide-glow');
    glow.setAttribute('aria-hidden', 'true');
    const mask = el('canvas', 'guide-mask');
    mask.setAttribute('aria-hidden', 'true');

    const top = el('div', 'guide-top');
    const dots = el('div', 'guide-dots');
    dots.setAttribute('aria-hidden', 'true');
    const end = el('button', 'guide-end', 'End');
    end.type = 'button';
    end.addEventListener('click', () => onEnd && onEnd());
    const product = el('div', 'guide-product');
    const thumb = el('span', 'guide-thumb');
    const names = el('div', 'guide-names');
    const step = el('span', 'guide-step');
    const name = el('span', 'guide-name');
    names.append(step, name);
    product.append(thumb, names);
    const pill = el('p', 'guide-pill');
    pill.setAttribute('role', 'status');
    pill.hidden = true;
    const bar = el('div', 'guide-bar');
    bar.append(dots, end);
    top.append(bar, product, pill);

    const sheet = el('div', 'guide-sheet');
    const text = el('h2', 'guide-text');
    text.setAttribute('aria-live', 'polite');
    const status = el('p', 'status-line');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const timer = el('div', 'guide-timer');
    timer.hidden = true;
    const next = el('p', 'guide-next');
    const action = el('button', 'primary guide-action');
    action.type = 'button';
    action.hidden = true;
    const link = el('button', 'link guide-link');
    link.type = 'button';
    link.hidden = true;
    const hint = el('p', 'guide-hint');
    hint.hidden = true;
    const ring = el('div', 'guide-thumbs');
    ring.innerHTML = THUMB_SVG;
    ring.setAttribute('aria-hidden', 'true');
    ring.hidden = true;
    const phases = el('div', 'guide-phases');
    phases.setAttribute('role', 'img');
    phases.hidden = true;
    sheet.append(phases, text, status, timer, next, action, link, hint);
    const stage = el('div', 'guide-stage');            // what zooms: the camera picture and what's drawn on it
    stage.append(video, mask, glow);
    const oval = el('div', 'guide-oval');
    oval.setAttribute('aria-hidden', 'true');
    oval.hidden = true;
    box.append(stage, oval, top, ring, sheet);
    document.body.append(box);
    document.body.classList.add('guiding');

    g = { box, video, glow, mask, dots, thumb, step, name, pill, text, status, timer, next, action, link, hint, ring,
      stage, oval, phases, phasesSig: null, view: { s: 1, tx: 0, ty: 0 }, lastFaceAt: 0, photoStatus: null,
      thumbSince: 0, thumbSeen: 0, thumbFired: null, thumbArmed: true, thumbOffSince: 0,
      desc: null, stream: null, camera: 'starting', tracking: 'idle', models: null, delegate: null,
      raf: 0, frame: 0, lastVideoTime: -1, wake: null, tick: 0,
      trk: null,               // this product's tracker: { stepId, productType, tracker }, from the step's start
      touchSince: 0, autoFired: null,
      photoTracker: null, photoDone: new Set(), photoSince: 0, photoPrev: null, photoBusy: false,
      spread: null };          // the spreading stage: { stepId, tracker, startedAt, aim, ... }
    action.addEventListener('click', () => run(g.actionRun, action));
    link.addEventListener('click', () => run(g.linkRun, link));
    g.tick = setInterval(tick, 250);
    keepAwake();
    startCamera(g);
  }

  // A button's action: disabled while it runs; the next update() redraws the stage.
  async function run(fn, button) {
    if (!fn || button.disabled) return;
    button.disabled = true;
    try { await fn(); } catch (e) { log(`action failed: ${e.message}`); } finally { if (g) button.disabled = false; }
  }

  async function keepAwake() {
    try { if (navigator.wakeLock) g.wake = await navigator.wakeLock.request('screen'); } catch (e) { /* not allowed: fine */ }
  }
  document.addEventListener('visibilitychange', () => { if (g && !document.hidden) keepAwake(); });

  async function startCamera(gg) {
    pill(gg, 'Starting the camera…', 'busy');
    try {
      gg.stream = await navigator.mediaDevices.getUserMedia({ audio: false,
        video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } } });
    } catch (e) {
      if (g !== gg) return;
      gg.camera = 'off';
      log(`camera refused: ${e.name} ${e.message}`);
      pill(gg, 'Camera off: allow camera access for this site to see where you’ve applied.', 'warn');
      return;
    }
    if (g !== gg) { gg.stream.getTracks().forEach((t) => t.stop()); return; }
    gg.video.srcObject = gg.stream;
    // Don't wait on play(): on iPhone its promise can stay pending although the video plays.
    const p = gg.video.play();
    if (p && p.catch) p.catch((e) => log(`video.play: ${e.message}`));
    await new Promise((r) => {
      if (gg.video.readyState >= 2) return r();
      gg.video.addEventListener('loadeddata', r, { once: true });
      setTimeout(r, 4000);
    });
    if (g !== gg) return;
    gg.camera = 'on';
    pill(gg, 'Loading face tracking…', 'busy');
    try {
      gg.models = await loadModels();
    } catch (e) {
      if (g !== gg) return;
      gg.tracking = 'off';
      pill(gg, 'Face tracking isn’t available on this phone; follow the instructions.', 'warn');
      return;
    }
    if (g !== gg) return;
    gg.delegate = gg.models.delegate;
    gg.tracking = 'ready';
    pill(gg, '');
    if (gg.desc) update(gg.desc);
    startLoop(gg);
    if (gg.spread && !gg.spread.tracker) beginTracking(gg);
  }

  function pill(gg, text, kind = '') {
    gg.pill.hidden = !text;
    gg.pill.className = `guide-pill ${kind}`;
    if (gg.pill.textContent !== text) gg.pill.textContent = text;
  }

  function setText(text, status = '', kind = '') {
    if (!g) return;
    if (g.text.textContent !== text) g.text.textContent = text;
    const key = `${kind}|${status}`;
    if (g.status.dataset.key === key) return;
    g.status.dataset.key = key;
    g.status.className = `status-line ${kind}`;
    const parts = [];
    if (kind === 'busy') parts.push(el('span', 'spinner'));
    if (kind === 'ok') parts.push(el('span', 'tick', '✓'));
    if (status) parts.push(document.createTextNode(status));
    g.status.replaceChildren(...parts);
  }

  /* desc: { stepId, index, total, statuses[], name, sub, thumb (element), title, status, kind,
             action: {label, run}, link: {label, run}, timer: {end, total, onEnd}, next,
             spread: {productType, rinse, onDone(data) -> Promise} } */
  function update(desc) {
    if (!g) return;
    g.desc = desc;
    // progress
    const dotsKey = desc.statuses.map((s, i) => (i === desc.index ? 'now' : s)).join(',');
    if (g.dots.dataset.key !== dotsKey) {
      g.dots.dataset.key = dotsKey;
      g.dots.replaceChildren(...desc.statuses.map((s, i) => el('span', `dot ${i === desc.index ? 'now' : s}`)));
    }
    const stepText = `Step ${desc.index + 1} of ${desc.total}`;
    if (g.step.textContent !== stepText) g.step.textContent = stepText;
    if (g.name.textContent !== desc.name) {
      g.name.textContent = desc.name;
      g.thumb.replaceChildren(...(desc.thumb ? [desc.thumb] : []));
    }
    // a tracker per product from the step's start, so the mask shows before the face is touched
    if (desc.productType && g.tracking === 'ready' && (!g.trk || g.trk.stepId !== desc.stepId)) {
      const v = g.video;
      g.trk = { stepId: desc.stepId, productType: desc.productType,
        tracker: new root.CoverageTracker({ product: desc.productType, aspect: (v.videoWidth / v.videoHeight) || 16 / 9 }) };
      g.touchSince = 0;
      startLoop(g);
    } else if (!desc.productType && g.trk) { g.trk = null; clearCanvas(g.mask); }
    // a face-only tracker for stages without a product (hand washing, rinsing, the end): photos and thumbs-up
    if ((desc.photo || desc.thumbsUp) && g.tracking === 'ready' && !g.photoTracker) {
      const v = g.video;
      g.photoTracker = new root.CoverageTracker({ product: 'serum', aspect: (v.videoWidth / v.videoHeight) || 16 / 9 });
      startLoop(g);
    }
    // spreading is run here (instructions come from the tracker); every other stage is described by app.js
    if (desc.spread) {
      if (!g.spread || g.spread.stepId !== desc.stepId) startSpread(desc);
    } else if (g.spread) stopSpread();
    drawPhases(g, desc.phases);
    const oval = !!(desc.photo && desc.photo.oval);
    g.oval.hidden = !oval;
    if (!oval) g.photoStatus = null;
    if (oval || (!desc.productType && !desc.spread)) resetView(g);
    if (oval && g.photoStatus) setText(desc.title || '', g.photoStatus.text, g.photoStatus.kind);
    else if (!desc.spread) setText(desc.title || '', desc.status || '', desc.kind || '');
    if (g.stageKey !== `${desc.stepId}|${desc.title}`) { g.stageKey = `${desc.stepId}|${desc.title}`; g.stageSince = Date.now(); }
    button(g.action, desc.spread ? null : actionFor(desc), 'actionRun');
    button(g.link, desc.spread ? { label: 'I’m done', run: finishSpread } : desc.link, 'linkRun');
    g.timer.hidden = !desc.timer;
    if (desc.timer && g.timerStep !== desc.stepId) { g.timerStep = desc.stepId; g.timerFired = false; }
    if (g.next.textContent !== (desc.next || '')) g.next.textContent = desc.next || '';
    const tu = thumbsFor(desc);
    const away = desc.spread || desc.productType ? ' (away from your face)' : '';
    const hintText = tu && g.tracking === 'ready' ? `Thumbs-up${away}: ${tu.label}` : '';
    g.hint.hidden = !hintText;
    if (g.hint.textContent !== hintText) g.hint.innerHTML = hintText ? `${THUMB_SVG}<span></span>` : '';
    if (hintText) g.hint.querySelector('span').textContent = hintText;
    tick();
  }

  // What a thumbs-up does now: while spreading, "finished"; otherwise what app.js offers for this stage.
  function thumbsFor(desc) {
    if (desc.spread) return { label: 'Finished', run: finishSpread };
    return desc.thumbsUp || null;
  }

  // A thumbs-up held for THUMB_MS: a ring fills, then the stage's action runs once (per stage). Afterwards the
  // thumb has to come down first (THUMB_RELEASE_MS without one), so a thumb still up as the next step appears
  // doesn't skip that step too.
  function thumbs(gg, out, now) {
    if (out.thumbs_up) { gg.thumbSeen = now; gg.thumbOffSince = 0; }
    else if (!gg.thumbOffSince) gg.thumbOffSince = now;
    if (!gg.thumbArmed && gg.thumbOffSince && now - gg.thumbOffSince >= THUMB_RELEASE_MS) gg.thumbArmed = true;
    const tu = gg.desc && thumbsFor(gg.desc);
    const key = gg.stageKey;
    const holding = tu && gg.thumbArmed && gg.thumbFired !== key && now - gg.thumbSeen < THUMB_GAP_MS;
    if (!holding) {
      gg.thumbSince = 0;
      if (!gg.ring.hidden) gg.ring.hidden = true;
      return;
    }
    gg.thumbSince = gg.thumbSince || now;
    const p = Math.min(1, (now - gg.thumbSince) / THUMB_MS);
    gg.ring.hidden = false;
    gg.ring.style.setProperty('--p', `${Math.round(p * 100)}%`);
    if (p < 1) return;
    gg.thumbFired = key;
    gg.thumbArmed = false;
    gg.thumbSince = 0;
    gg.ring.hidden = true;
    if (navigator.vibrate) navigator.vibrate(40);
    pill(gg, 'Got it', 'ok');
    setTimeout(() => { if (g === gg && gg.pill.textContent === 'Got it') pill(gg, ''); }, 1200);
    log(`thumbs-up: ${tu.label} (${key})`);
    Promise.resolve(tu.run()).catch((e) => { log(`thumbs-up failed: ${e.message}`); gg.thumbFired = null; gg.thumbArmed = true; });
  }

  function button(b, spec, key) {
    b.hidden = !spec;
    g[key] = spec ? spec.run : null;
    if (spec && b.textContent !== spec.label) b.textContent = spec.label;
  }

  // A button only when nothing can tell for the user: with face tracking, "Ready" stays hidden (touching the
  // face moves on) unless nothing has happened for READY_AFTER_MS, e.g. the face is out of view.
  const READY_AFTER_MS = 10000;
  function actionFor(desc) {
    const a = desc.action;
    if (a && a.withoutTracking && g.tracking === 'ready' && Date.now() - g.stageSince < READY_AFTER_MS) return null;
    return a;
  }

  function tick() {
    if (g && g.desc && !g.desc.spread && g.desc.action && g.desc.action.withoutTracking) button(g.action, actionFor(g.desc), 'actionRun');
    const t = g && g.desc && g.desc.timer;
    if (!t) return;
    const leftMs = Math.max(0, t.end - Date.now());
    const left = Math.ceil(leftMs / 1000);
    const text = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
    if (g.timer.textContent !== text) g.timer.textContent = text;
    if (!left && !g.timerFired) { g.timerFired = true; t.onEnd(); }
  }

  /* ---------- spreading: camera tracking for the current product ---------- */

  function startSpread(desc) {
    stopSpread();
    g.spread = { stepId: desc.stepId, productType: desc.spread.productType, rinse: desc.spread.rinse,
      massageEnd: desc.spread.massageEnd || 0, massagedBuzz: false,
      onDone: desc.spread.onDone, tracker: null, startedAt: null, aim: null, warnUntil: 0, warnText: null,
      holdSince: 0, evenSince: 0, faceSeenAt: 0, saving: false };
    if (navigator.vibrate) navigator.vibrate(20);
    if (g.tracking === 'ready') beginTracking(g);
    else if (g.camera === 'off' || g.tracking === 'off') {
      setText(desc.spread.massageEnd ? 'Massage it over your face' : 'Spread it over your face',
        desc.spread.massageEnd ? 'Keep going until the timer ends, then rinse.' : 'Tap I’m done when you’ve finished.');
    }
    else setText(FIRST[desc.spread.productType] || FIRST_DEFAULT, 'Getting face tracking ready…', 'busy');
  }

  function beginTracking(gg) {
    const sp = gg.spread;
    const v = gg.video;
    // the step's tracker carries on (it has been showing the mask); counting starts now
    sp.tracker = gg.trk && gg.trk.stepId === sp.stepId ? gg.trk.tracker
      : new root.CoverageTracker({ product: sp.productType, aspect: (v.videoWidth / v.videoHeight) || 16 / 9 });
    setText(FIRST[sp.productType] || FIRST_DEFAULT, sp.massageEnd ? MASSAGE : KEEP_OFF);
    startLoop(gg);
  }

  function startLoop(gg) {
    if (gg.tracking !== 'ready' || !gg.models) return;
    cancelAnimationFrame(gg.raf);
    gg.raf = requestAnimationFrame(() => loop(gg));
  }

  function clearCanvas(cv) {
    const c = cv.getContext('2d');
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.clearRect(0, 0, cv.width, cv.height);
  }

  function stopSpread() {
    if (!g) return;
    g.spread = null;
    clearCanvas(g.glow);
  }

  function loop(gg) {
    const sp = gg.spread && gg.spread.tracker ? gg.spread : null;
    const tracker = sp ? sp.tracker : (gg.trk && gg.trk.tracker)
      || (gg.desc && (gg.desc.photo || gg.desc.thumbsUp) && gg.photoTracker);
    if (g !== gg || !tracker) return;
    gg.raf = requestAnimationFrame(() => loop(gg));
    const v = gg.video;
    if (!v.videoWidth || v.currentTime === gg.lastVideoTime) return;
    gg.lastVideoTime = v.currentTime;
    const now = performance.now();
    gg.frame += 1;
    let out;
    try {
      let f = null;
      if (gg.frame % FACE_EVERY === 0 || !tracker.lastFace) f = gg.models.face.detectForVideo(v, now).faceLandmarks[0] || null;
      const hr = gg.models.hand.detectForVideo(v, now);
      out = tracker.update(f, hr.landmarks || [], now / 1000, { world: hr.worldLandmarks || [], counting: !!sp });
      out.hands_seen = (hr.landmarks || []).length;
      out.hands = hr.landmarks || [];
      // On product steps a thumbs-up counts only away from the face (a hand spreading product can briefly look
      // like one); on washing, wetting and rinsing steps nothing is being spread, so anywhere counts.
      const productStep = !!(sp || (gg.desc && gg.desc.productType));
      const aspect = v.videoWidth / v.videoHeight;
      out.thumbs_up = out.hands.some((hand) => root.isThumbsUp(hand, aspect)
        && !(productStep && tracker.lastFace && handNearFace(tracker.lastFace, [hand], 0.1)));
    } catch (e) {
      log(`tracking frame failed: ${e.message}`);
      gg.tracking = 'off';
      cancelAnimationFrame(gg.raf);
      clearCanvas(gg.mask);
      if (gg.desc) update(gg.desc);
      if (sp) setText('Spread it over your face', 'Tap I’m done when you’ve finished.');
      return;
    }
    if (gg.desc && gg.desc.photo) photoGuide(gg, tracker, out, now);
    thumbs(gg, out, now);
    frameView(gg, tracker, sp, out, now);
    if (tracker === gg.photoTracker) return;          // face only: no mask, nothing to spread
    drawMask(gg, tracker);
    if (!sp) { touchToGo(gg, out, now); return; }
    if (out.face_found && !sp.startedAt) sp.startedAt = new Date().toISOString();
    if (out.face_found) sp.faceSeenAt = now;
    if (out.hands_on_face && sp.lastT) sp.contactMs = (sp.contactMs || 0) + (now - sp.lastT);
    sp.lastT = now;
    instruct(sp, out, now);
    drawGlow(gg);
  }

  // Where a video point (0..1) is on screen, before any zoom (the picture is mirrored and fills the screen).
  function toScreen(gg) {
    const v = gg.video, cw = gg.box.clientWidth, ch = gg.box.clientHeight;
    const k = Math.max(cw / v.videoWidth, ch / v.videoHeight);
    const dx = (cw - v.videoWidth * k) / 2, dy = (ch - v.videoHeight * k) / 2;
    return (p) => ({ x: cw - (dx + p.x * v.videoWidth * k), y: dy + p.y * v.videoHeight * k });
  }

  // A hand over or beside the face (hands elsewhere in the picture are fine: at a sink they rarely leave it).
  // margin: how far beyond the face's box still counts as near, as a share of its width (half that vertically)
  function handNearFace(f, hands, margin = 0.25) {
    let x0 = 1, y0 = 1, x1 = 0, y1 = 0;
    for (const p of f) { x0 = Math.min(x0, p.x); y0 = Math.min(y0, p.y); x1 = Math.max(x1, p.x); y1 = Math.max(y1, p.y); }
    const mx = (x1 - x0) * margin, my = (y1 - y0) * margin * 0.6;
    return hands.some((h) => h.some((p) => p.x > x0 - mx && p.x < x1 + mx && p.y > y0 - my && p.y < y1 + my));
  }

  // Before/after photo stage: one instruction at a time until the face sits in the oval, faces the camera,
  // is still and has no hand near it for PHOTO.steadyMs; then the photo, a flash, and the stage ends.
  function photoGuide(gg, tracker, out, now) {
    const ph = gg.desc.photo;
    if (gg.photoDone.has(ph.key) || gg.photoBusy) return;
    // a new instruction shows once it has held for FIX_HOLD_MS, so a moving face doesn't make the line flicker
    const say = (text, kind = '') => {
      if (gg.photoStatus && gg.photoStatus.text !== text && kind !== 'ok') {
        if (gg.photoNext !== text) { gg.photoNext = text; gg.photoNextAt = now; return; }
        if (now - gg.photoNextAt < FIX_HOLD_MS) return;
      }
      gg.photoNext = null;
      gg.photoStatus = { text, kind };
      setText(gg.desc.title || '', text, kind);
      gg.oval.classList.toggle('ok', kind === 'ok');
    };
    const f = tracker.lastFace;
    if (!out.face_found || !f) { gg.photoSince = 0; gg.photoPrev = null; say('Bring your face into the oval'); return; }
    const at = toScreen(gg);
    const r = gg.oval.getBoundingClientRect(), b = gg.box.getBoundingClientRect();
    const ow = r.width, oh = r.height, ocx = r.left - b.left + ow / 2, ocy = r.top - b.top + oh / 2;
    const top = at(f[10]), chin = at(f[152]), L = at(f[234]), R = at(f[454]);
    const fh = chin.y - top.y, fcx = (L.x + R.x) / 2, fcy = (top.y + chin.y) / 2;
    const width = Math.abs(f[454].x - f[234].x);
    const yaw = Math.abs((f[1].x - (f[234].x + f[454].x) / 2) / (width || 1));
    const c = { x: (f[234].x + f[454].x) / 2, y: f[1].y };
    const moved = gg.photoPrev ? Math.hypot(c.x - gg.photoPrev.x, c.y - gg.photoPrev.y) : 0;
    gg.photoPrev = c;
    gg.photoQuality = { yaw: Math.round(yaw * 1000) / 1000, face_width: Math.round(width * 1000) / 1000,
      fill: Math.round((fh / oh) * 100) / 100 };
    let fix = null;
    if (handNearFace(f, out.hands || [])) fix = 'Lower your hands';
    else if (fh < 0.6 * oh) fix = 'Move a little closer';            // hairline to chin; the oval leaves room for hair
    else if (fh > 0.95 * oh) fix = 'Move back a little';
    else if (fcx < ocx - 0.12 * ow) fix = 'Move a little to your right';      // mirrored: as in a mirror
    else if (fcx > ocx + 0.12 * ow) fix = 'Move a little to your left';
    else if (fcy < ocy - 0.1 * oh) fix = 'Bring your face down a little';
    else if (fcy > ocy + 0.1 * oh) fix = 'Bring your face up a little';
    else if (yaw > PHOTO.maxYaw) fix = 'Look straight at the camera';
    else if (moved > PHOTO.maxMove) fix = 'Hold still';
    if (fix) { gg.photoSince = 0; say(fix); return; }
    say('Hold still…', 'ok');
    gg.photoSince = gg.photoSince || now;
    if (now - gg.photoSince < PHOTO.steadyMs) return;
    gg.photoBusy = true;
    cropFace(gg.video, f)
      .then((blob) => (blob ? ph.onPhoto(blob, gg.photoQuality) : null))
      .then(() => {
        gg.photoDone.add(ph.key);
        flash(gg);
        if (navigator.vibrate) navigator.vibrate(30);
        say(ph.kind === 'after' ? 'After photo saved' : 'Before photo saved', 'ok');
        setTimeout(() => { if (g === gg && ph.onDone) ph.onDone(); }, 900);
      })
      .catch((e) => { log(`photo failed: ${e.message}`); say('Couldn’t save the photo; trying again', 'warn'); })
      .finally(() => { gg.photoBusy = false; gg.photoSince = 0; });
  }

  // Product stages: zoom and centre on the face; while spreading, lean towards the area being worked on.
  function frameView(gg, tracker, sp, out, now) {
    const product = !!(sp || gg.trk) && !(gg.desc && gg.desc.photo);
    if (out.face_found) gg.lastFaceAt = now;
    const f = tracker.lastFace;
    const cw = gg.box.clientWidth, ch = gg.box.clientHeight;
    let s = 1, tx = 0, ty = 0;
    if (product && f && now - gg.lastFaceAt < ZOOM.holdMs) {
      const at = toScreen(gg);
      const top = at(f[10]), chin = at(f[152]);
      const fh = Math.abs(chin.y - top.y) || 1;
      let px = (top.x + chin.x) / 2, py = (top.y + chin.y) / 2, fill = ZOOM.faceFill;
      if (sp && sp.aim && tracker.points) {
        const pts = tracker.points.filter((p) => p.zone === sp.aim).map(at);
        if (pts.length) {
          const zx = pts.reduce((a, p) => a + p.x, 0) / pts.length, zy = pts.reduce((a, p) => a + p.y, 0) / pts.length;
          px += (zx - px) * 0.6; py += (zy - py) * 0.6; fill = ZOOM.zoneFill;
        }
      }
      s = Math.max(1, Math.min(ZOOM.max, (fill * ch) / fh));
      tx = cw / 2 - cw / 2 - s * (px - cw / 2);
      ty = ch * ZOOM.centreY - ch / 2 - s * (py - ch / 2);
      const mx = ((s - 1) * cw) / 2, my = ((s - 1) * ch) / 2;            // never past the edge of the picture
      tx = Math.max(-mx, Math.min(mx, tx)); ty = Math.max(-my, Math.min(my, ty));
    }
    const v = gg.view, e = ZOOM.ease;
    v.s += (s - v.s) * e; v.tx += (tx - v.tx) * e; v.ty += (ty - v.ty) * e;
    gg.stage.style.transform = `translate(${v.tx.toFixed(1)}px, ${v.ty.toFixed(1)}px) scale(${v.s.toFixed(3)})`;
  }

  function resetView(gg) {
    gg.view = { s: 1, tx: 0, ty: 0 };
    gg.stage.style.transform = '';
  }

  // The face, cropped from the landmarks with room around it (4:5), mirrored as the user sees it, as a JPEG.
  function cropFace(v, f) {
    const W = v.videoWidth, H = v.videoHeight;
    let x0 = 1, y0 = 1, x1 = 0, y1 = 0;
    for (const p of f) { x0 = Math.min(x0, p.x); y0 = Math.min(y0, p.y); x1 = Math.max(x1, p.x); y1 = Math.max(y1, p.y); }
    const cx = ((x0 + x1) / 2) * W, cy = ((y0 + y1) / 2) * H;
    let h = (y1 - y0) * H * 1.85, w = h * (PHOTO.w / PHOTO.h);
    w = Math.max(w, (x1 - x0) * W * 1.4); h = w * (PHOTO.h / PHOTO.w);
    const sx = Math.max(0, Math.min(W - w, cx - w / 2)), sy = Math.max(0, Math.min(H - h, cy - h / 2));
    const cv = document.createElement('canvas');
    cv.width = PHOTO.w; cv.height = PHOTO.h;
    const c = cv.getContext('2d');
    c.translate(PHOTO.w, 0); c.scale(-1, 1);
    c.drawImage(v, sx, sy, Math.min(w, W), Math.min(h, H), 0, 0, PHOTO.w, PHOTO.h);
    return new Promise((r) => cv.toBlob(r, 'image/jpeg', 0.88));
  }

  function flash(gg) {
    const f = el('div', 'guide-flash');
    gg.box.append(f);
    setTimeout(() => f.remove(), 600);
  }

  // Scale offline: after "dispense into your hand", fingertips reaching the face mean the product is in hand.
  function touchToGo(gg, out, now) {
    const go = gg.desc && gg.desc.onTouchFace;
    if (!go || gg.autoFired === gg.desc.stepId) { gg.touchSince = 0; return; }
    if (!out.hands_on_face) { gg.touchSince = 0; return; }
    gg.touchSince = gg.touchSince || now;
    if (now - gg.touchSince < TOUCH_GO_MS) return;
    gg.autoFired = gg.desc.stepId;
    if (navigator.vibrate) navigator.vibrate(20);
    Promise.resolve(go()).catch((e) => { log(`touch-to-go failed: ${e.message}`); gg.autoFired = null; });
  }

  // Where this product goes and where it doesn't: target skin as a soft light wash, keep-off skin (eyes, lips) red.
  function drawMask(gg, t) {
    const cv = gg.mask, v = gg.video;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const cw = cv.clientWidth, ch = cv.clientHeight;
    if (cv.width !== Math.round(cw * dpr)) { cv.width = Math.round(cw * dpr); cv.height = Math.round(ch * dpr); }
    const c = cv.getContext('2d');
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, cw, ch);
    if (!t.lastFace || !t.points) return;
    const k = Math.max(cw / v.videoWidth, ch / v.videoHeight);
    const dx = (cw - v.videoWidth * k) / 2, dy = (ch - v.videoHeight * k) / 2;
    const at = (p) => [cw - (dx + p.x * v.videoWidth * k), dy + p.y * v.videoHeight * k];   // mirrored
    const r = t.radius * root.faceWidth(t.lastFace, t.aspect) * v.videoHeight * k * 0.75;
    const blob = (keep, style) => {
      c.fillStyle = style;
      c.beginPath();
      t.points.forEach((p) => {
        if (!keep(p)) return;
        const [x, y] = at(p);
        c.moveTo(x + r, y);
        c.arc(x, y, r, 0, Math.PI * 2);
      });
      c.fill();
    };
    blob((p) => t.target.has(p.zone), 'rgba(255, 246, 230, 0.30)');
    blob((p) => t.avoid.has(p.zone), 'rgba(235, 70, 70, 0.62)');
  }

  // One instruction at a time, from what the tracker sees. Warnings stay up long enough to read.
  function instruct(sp, out, now) {
    if (sp.saving) return;
    const t = sp.tracker;
    const zones = t.lastZones || [];
    let warn = null;
    if (out.applicator_touch) warn = sp.productType === 'serum' ? 'Keep the dropper off your skin' : 'Keep the bottle off your skin';
    else if (out.avoid_touch && zones.includes('eye')) warn = 'Keep it out of your eyes';
    else if (out.avoid_touch && zones.includes('lips')) warn = 'Keep it off your lips';
    else if (out.hands_holding && !out.hands_on_face) {
      sp.holdSince = sp.holdSince || now;      // a brief grip while reaching isn't worth a warning
      if (now - sp.holdSince > HOLD_WARN_MS) warn = 'Put the bottle down so both hands are free';
    }
    if (!out.hands_holding || out.hands_on_face) sp.holdSince = 0;
    if (warn) { sp.warnText = warn; sp.warnUntil = now + WARN_HOLD_MS; }
    if (now < sp.warnUntil) { setText(sp.warnText, '', 'warn'); return; }
    if (!out.face_found && now - sp.faceSeenAt > 600) {
      setText('Bring your face into view', 'Prop your phone up so both hands are free.');
      return;
    }
    if (!out.face_found) return;
    const target = [...t.target];
    if (out.total === 0) {
      setText(FIRST[sp.productType] || FIRST_DEFAULT, sp.massageEnd ? MASSAGE : KEEP_OFF);
      return;
    }
    // wash-off product: massage until the countdown ends, whatever the coverage
    const massaging = sp.massageEnd && Date.now() < sp.massageEnd;
    if (sp.massageEnd && !massaging && !sp.massagedBuzz) { sp.massagedBuzz = true; if (navigator.vibrate) navigator.vibrate([30, 60, 30]); }
    if (massaging) {
      const target = [...t.target];
      if (!sp.aim || (out.pct[sp.aim] || 0) >= EVEN_PCT) {
        sp.aim = ORDER.filter((z) => target.includes(z)).find((z) => (out.pct[z] || 0) < EVEN_PCT) || null;
      }
      setText(sp.aim ? `Now ${PHRASE[sp.aim]}` : 'Keep massaging gently', MASSAGE);
      return;
    }
    // hands down: finish by itself when it's even, mostly covered, or clearly finished
    if (out.hands_on_face) sp.handsDownSince = 0;
    else sp.handsDownSince = sp.handsDownSince || now;
    const away = sp.handsDownSince ? now - sp.handsDownSince : 0;
    const contact = sp.contactMs || 0;
    if (!sp.aim || (out.pct[sp.aim] || 0) >= EVEN_PCT) {
      sp.aim = ORDER.filter((z) => target.includes(z)).find((z) => (out.pct[z] || 0) < EVEN_PCT) || null;
    }
    if (!sp.aim) {
      if (!sp.evenSince) { sp.evenSince = now; if (navigator.vibrate) navigator.vibrate(30); }
      if (away > AWAY_EVEN_MS) { finishSpread(); return; }
      setText(sp.massageEnd ? 'That’s a full minute' : 'That looks even', sp.rinse ? 'Lower your hands to rinse it off.' : 'Lower your hands to move on.', 'ok');
      return;
    }
    sp.evenSince = 0;
    if ((out.total >= MOST_PCT && contact > MIN_CONTACT_MS && away > AWAY_MOST_MS)
        || (contact > MIN_CONTACT_MS && away > AWAY_STOP_MS)) { finishSpread(); return; }
    setText(target.length === 1 ? `Keep going ${PHRASE[sp.aim]}` : `Now ${PHRASE[sp.aim]}`,
      away > 1500 ? 'Lower your hands when you’re finished.' : KEEP_OFF);
  }

  // The sheen: a soft gold disc over each covered bit of target skin, blurred and blended by CSS.
  function drawGlow(gg) {
    const cv = gg.glow, v = gg.video, t = gg.spread.tracker;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const cw = cv.clientWidth, ch = cv.clientHeight;
    if (cv.width !== Math.round(cw * dpr)) { cv.width = Math.round(cw * dpr); cv.height = Math.round(ch * dpr); }
    const c = cv.getContext('2d');
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, cw, ch);
    if (!t.lastFace || !t.points) return;
    const k = Math.max(cw / v.videoWidth, ch / v.videoHeight);
    const dx = (cw - v.videoWidth * k) / 2, dy = (ch - v.videoHeight * k) / 2;
    const at = (p) => [cw - (dx + p.x * v.videoWidth * k), dy + p.y * v.videoHeight * k];   // mirrored
    const r = t.radius * root.faceWidth(t.lastFace, t.aspect) * v.videoHeight * k * 0.9;
    c.fillStyle = 'rgba(240, 206, 148, 0.75)';
    c.beginPath();
    t.points.forEach((p, i) => {
      if (!t.target.has(p.zone) || !t.covered(i)) return;
      const [x, y] = at(p);
      c.moveTo(x + r, y);
      c.arc(x, y, r, 0, Math.PI * 2);
    });
    c.fill();
  }

  async function finishSpread() {
    const sp = g && g.spread;
    if (!sp || sp.saving) return;
    sp.saving = true;
    setText(sp.rinse ? 'Rinse it off with water' : 'Nice, saving…', sp.rinse ? 'Then pat your face dry.' : '', sp.rinse ? 'ok' : 'busy');
    const tracked = !!(sp.tracker && sp.startedAt);
    let data = { tracked, started_at: sp.startedAt };
    if (tracked) {
      const { touches, ...report } = sp.tracker.report();
      data = { ...data, touches, report, method: { ...sp.tracker.method(), face_every: FACE_EVERY, delegate: g.delegate } };
    }
    try {
      await sp.onDone(data);
    } catch (e) {
      log(`saving coverage failed: ${e.message}`);
      if (g && g.spread === sp) { sp.saving = false; setText('Not saved yet', `${e.message || 'No connection'}. Tap I’m done to try again.`, 'warn'); }
    }
  }

  function close() {
    if (!g) return;
    const gg = g;
    g = null;
    cancelAnimationFrame(gg.raf);
    clearInterval(gg.tick);
    if (gg.stream) gg.stream.getTracks().forEach((t) => t.stop());
    if (gg.wake) gg.wake.release().catch(() => {});
    gg.box.remove();
    document.body.classList.remove('guiding');
  }

  root.Guide = { open, close, update, preload: () => loadModels().catch(() => {}), isOpen: () => !!g };
})(window);
