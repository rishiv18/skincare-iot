/* Apply camera: the routine's "spread it on" stage for face products.

   A mirror view from the front camera, a soft gold sheen where the product has been spread, and one instruction
   at a time that follows the hands ("Now your forehead"). No numbers on screen: what the tracker measured goes to
   the server when the user taps Done (POST .../coverage), linked to the routine step.

   The tracking is the coverage prototype's (coverage/coverage.js + MediaPipe face and hand landmarkers), served
   from /coverage-lib/. The hand model runs every frame and the face model every second frame. */
(function (root) {
  const LIB = '/coverage-lib/';
  const FACE_EVERY = 2;
  const EVEN_PCT = 60;              // an area counts as done from here (as "missed" in the report)
  const WARN_HOLD_MS = 1600;        // a warning stays up at least this long, so it can be read
  const HOLD_WARN_MS = 1500;        // holding the bottle this long away from the face before asking to put it down
  const PHRASE = { forehead: 'your forehead', eyes: 'around your eyes', nose: 'your nose',
    left_cheek: 'your left cheek', right_cheek: 'your right cheek', chin: 'your chin and around your mouth' };
  const ORDER = ['left_cheek', 'right_cheek', 'forehead', 'nose', 'chin', 'eyes'];
  const FIRST = { eye_cream: 'Pat it gently around your eyes', cleanser: 'Massage it all over your face',
    toner: 'Press it over your face, starting with your cheeks' };

  let models = null;                // Promise of { face, hand, delegate }, loaded once and reused
  let cur = null;                   // the open Apply screen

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
          const [face, hand] = await make('CPU');
          return { face, hand, delegate: 'CPU' };
        }
      })();
      models.catch(() => { models = null; });           // let a later step try again
    }
    return models;
  }

  const el = (tag, cls, text) => Object.assign(document.createElement(tag), cls ? { className: cls } : {}, text ? { textContent: text } : {});

  function setText(text, status = '', kind = '') {
    if (!cur) return;
    if (cur.text.textContent !== text) cur.text.textContent = text;
    const key = `${kind}|${status}`;
    if (cur.status.dataset.key === key) return;
    cur.status.dataset.key = key;
    for (const k of ['busy', 'ok', 'warn']) cur.status.classList.toggle(k, k === kind);
    const parts = [];
    if (kind === 'busy') parts.push(el('span', 'spinner'));
    if (kind === 'ok') parts.push(el('span', 'tick', '✓'));
    if (status) parts.push(document.createTextNode(status));
    cur.status.replaceChildren(...parts);
  }

  /* opts: stepId, productType, productName, stepLabel, onDone(data) -> Promise */
  function open(opts) {
    if (cur && cur.stepId === opts.stepId) return;
    close();
    const box = el('div', 'apply');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', `Apply ${opts.productName}`);
    const video = Object.assign(el('video', 'apply-video'), { muted: true, playsInline: true, autoplay: true });
    video.setAttribute('playsinline', '');
    const glow = el('canvas', 'apply-glow');
    glow.setAttribute('aria-hidden', 'true');
    const top = el('div', 'apply-top');
    top.append(el('span', 'apply-step', opts.stepLabel), el('span', 'apply-name', opts.productName));
    const sheet = el('div', 'apply-sheet');
    const text = el('h2', 'apply-text', 'Getting the camera ready');
    const status = el('p', 'status-line busy');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const done = el('button', 'primary apply-done', 'Done');
    done.type = 'button';
    sheet.append(text, status, done);
    box.append(video, glow, top, sheet);
    document.body.append(box);
    document.body.classList.add('applying');
    cur = { ...opts, box, video, glow, text, status, done, stream: null, tracker: null, raf: 0, frame: 0,
      lastFaceT: -1, lastVideoTime: -1, startedAt: null, aim: null, warnUntil: 0, warnText: null, even: false,
      faceSeenAt: 0, delegate: null, saving: false };
    setText('Getting the camera ready', 'Starting the front camera…', 'busy');
    done.addEventListener('click', finish);
    start(cur);
  }

  async function start(c) {
    try {
      c.stream = await navigator.mediaDevices.getUserMedia({ audio: false,
        video: { facingMode: 'user', width: { ideal: 1280 }, height: { ideal: 720 } } });
      if (cur !== c) { c.stream.getTracks().forEach((t) => t.stop()); return; }
      c.video.srcObject = c.stream;
      await c.video.play();
    } catch (e) {
      if (cur !== c) return;
      c.failed = true;
      setText('The camera is off', 'Allow camera access for this site, or apply as usual and tap Done.', 'warn');
      return;
    }
    setText('Getting the camera ready', 'Loading face tracking (the first time takes a few seconds)…', 'busy');
    let m;
    try { m = await loadModels(); } catch (e) {
      if (cur !== c) return;
      c.failed = true;
      setText('Face tracking isn’t available', 'Apply as usual and tap Done.', 'warn');
      return;
    }
    if (cur !== c) return;
    c.models = m;
    c.delegate = m.delegate;
    c.tracker = new root.CoverageTracker({ product: c.productType, aspect: c.video.videoWidth / c.video.videoHeight });
    setText('Bring your face into view', 'Prop your phone up so both hands are free.');
    c.raf = requestAnimationFrame(() => loop(c));
  }

  function loop(c) {
    if (cur !== c) return;
    c.raf = requestAnimationFrame(() => loop(c));
    const v = c.video;
    if (!v.videoWidth || v.currentTime === c.lastVideoTime) return;
    c.lastVideoTime = v.currentTime;
    const now = performance.now();
    c.frame += 1;
    let f = null;
    if (c.frame % FACE_EVERY === 0 || !c.tracker.lastFace) f = c.models.face.detectForVideo(v, now).faceLandmarks[0] || null;
    const hr = c.models.hand.detectForVideo(v, now);
    const hands = hr.landmarks || [];
    const out = c.tracker.update(f, hands, now / 1000, { world: hr.worldLandmarks || [], counting: true });
    if (out.face_found && !c.startedAt) c.startedAt = new Date().toISOString();
    if (out.face_found) c.faceSeenAt = now;
    instruct(c, out, now);
    drawGlow(c);
  }

  // One instruction at a time, from what the tracker sees. Warnings stay up long enough to read.
  function instruct(c, out, now) {
    if (c.saving) return;
    const t = c.tracker;
    const zones = t.lastZones || [];
    let warn = null;
    if (out.applicator_touch) warn = 'Keep the dropper off your skin';
    else if (out.avoid_touch && zones.includes('eye')) warn = 'Keep it out of your eyes';
    else if (out.avoid_touch && zones.includes('lips')) warn = 'Keep it off your lips';
    else if (out.hands_holding && !out.hands_on_face) {
      c.holdSince = c.holdSince || now;      // a brief grip while dispensing or reaching isn't worth a warning
      if (now - c.holdSince > HOLD_WARN_MS) warn = 'Put the bottle down so both hands are free';
    }
    if (!out.hands_holding || out.hands_on_face) c.holdSince = 0;
    if (warn) { c.warnText = warn; c.warnUntil = now + WARN_HOLD_MS; }
    if (now < c.warnUntil) { setText(c.warnText, '', 'warn'); return; }
    if (!out.face_found && now - c.faceSeenAt > 600) {
      setText('Bring your face into view', 'Prop your phone up so both hands are free.');
      return;
    }
    if (!out.face_found) return;
    const target = [...t.target];
    if (out.total === 0) {
      setText(FIRST[c.productType] || 'Spread it over your face, starting with your cheeks', 'Tap Done when you’ve finished.');
      return;
    }
    if (!c.aim || (out.pct[c.aim] || 0) >= EVEN_PCT) {
      c.aim = ORDER.filter((z) => target.includes(z)).find((z) => (out.pct[z] || 0) < EVEN_PCT) || null;
    }
    if (!c.aim) {
      if (!c.even) { c.even = true; if (navigator.vibrate) navigator.vibrate(30); }
      setText('That looks even', 'Tap Done when you’re ready.', 'ok');
      return;
    }
    setText(target.length === 1 ? `Keep going ${PHRASE[c.aim]}` : `Now ${PHRASE[c.aim]}`, 'Tap Done when you’ve finished.');
  }

  // The sheen: a soft gold disc over each covered bit of target skin, blurred and blended by CSS.
  function drawGlow(c) {
    const cv = c.glow, v = c.video, t = c.tracker;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const cw = cv.clientWidth, ch = cv.clientHeight;
    if (cv.width !== Math.round(cw * dpr)) { cv.width = Math.round(cw * dpr); cv.height = Math.round(ch * dpr); }
    const g = cv.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, cw, ch);
    if (!t.lastFace || !t.points) return;
    const k = Math.max(cw / v.videoWidth, ch / v.videoHeight);
    const dx = (cw - v.videoWidth * k) / 2, dy = (ch - v.videoHeight * k) / 2;
    const at = (p) => [cw - (dx + p.x * v.videoWidth * k), dy + p.y * v.videoHeight * k];   // mirrored
    const r = t.radius * root.faceWidth(t.lastFace, t.aspect) * v.videoHeight * k * 0.9;
    g.fillStyle = 'rgba(240, 206, 148, 0.75)';
    g.beginPath();
    t.points.forEach((p, i) => {
      if (!t.target.has(p.zone) || !t.covered(i)) return;
      const [x, y] = at(p);
      g.moveTo(x + r, y);
      g.arc(x, y, r, 0, Math.PI * 2);
    });
    g.fill();
  }

  async function finish() {
    const c = cur;
    if (!c || c.saving) return;
    c.saving = true;
    c.done.disabled = true;
    setText('Saving', 'Saving how you applied it…', 'busy');
    const tracked = !!(c.tracker && c.startedAt);
    let data = { tracked, started_at: c.startedAt };
    if (tracked) {
      const { touches, ...report } = c.tracker.report();
      data = { ...data, touches, report, method: { ...c.tracker.method(), face_every: FACE_EVERY, delegate: c.delegate } };
    }
    try {
      await c.onDone(data);
      if (cur === c) close();
    } catch (e) {
      if (cur !== c) return;
      c.saving = false;
      c.done.disabled = false;
      setText('Not saved yet', `${e.message || 'No connection'}. Tap Done to try again.`, 'warn');
    }
  }

  function close() {
    if (!cur) return;
    const c = cur;
    cur = null;
    cancelAnimationFrame(c.raf);
    if (c.stream) c.stream.getTracks().forEach((t) => t.stop());
    c.box.remove();
    document.body.classList.remove('applying');
  }

  root.ApplyCamera = { open, close, preload: () => loadModels().catch(() => {}), openFor: () => cur && cur.stepId };
})(window);
