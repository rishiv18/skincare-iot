/* Hand-on-face coverage: which parts of the face the hands have spread a product over, and how.
   Pure logic (no camera, no drawing) so it can be tested with node: tests/js/coverage.test.js.

   Inputs per frame, from MediaPipe, in frame fractions (z on the same scale as x):
   - face: the 478 face-mesh landmarks, or null when no face was found
   - hands: 21-point hand landmark lists; opts.world: the same hands' 3-D landmarks (for finger bend)

   Skin = the ~900 evenly spaced points in face_map.js (each stands for the same area). A point is covered once a
   contact point (index, middle or ring fingertip; the palm too while those fingertips are on the face) has been
   within `radius` face widths of it in `minFrames` frames. Each product type has target zones and zones to keep
   off; coverage % = covered target points / target points. With the grams used (from the dock's load cell)
   dose() gives mg/cm² on the skin; each point's skin area comes from the face map.

   Not counted: fingertips pinched against the thumb (holding a dropper or bottle: their contact with the skin is
   logged as an applicator touch, a hygiene fault) and hands that look big and grip (holding a glass in front of
   the face). Face width is measured in 3-D (cheek edge to cheek edge), so it doesn't shrink when the head turns. */
(function (root) {
  const MAP = root.FACE_MAP || (typeof require !== 'undefined' ? require('./face_map.js') : null);
  const ZONES = MAP.zones;                     // forehead, eyes, nose, left_cheek, right_cheek, chin
  const NAMES = MAP.zones.concat(MAP.avoid);   // + eye, lips
  const LABELS = { forehead: 'Forehead', eyes: 'Around the eyes', nose: 'Nose', left_cheek: 'Left cheek',
    right_cheek: 'Right cheek', chin: 'Chin and mouth', eye: 'eyelids', lips: 'lips' };
  const ALL_FACE = ['forehead', 'nose', 'left_cheek', 'right_cheek', 'chin'];
  // Where each kind of product goes. Serums: the face, not round the eyes (eye products are for that skin);
  // moisturiser and sunscreen: include the eye area, the part most often missed (Pratt 2017, Lourenco 2019).
  const PRODUCTS = {
    serum: { label: 'Serum', target: ALL_FACE, avoid: ['eye', 'lips'] },
    moisturiser: { label: 'Moisturiser', target: [...ALL_FACE, 'eyes'], avoid: ['eye', 'lips'] },
    sunscreen: { label: 'Sunscreen', target: [...ALL_FACE, 'eyes'], avoid: ['eye', 'lips'] },
    eye_cream: { label: 'Eye cream', target: ['eyes'], avoid: ['eye'] },
    // used by the phone routine (every face product gets the Apply camera)
    cleanser: { label: 'Cleanser', target: ALL_FACE, avoid: ['eye'] },
    toner: { label: 'Toner', target: ALL_FACE, avoid: ['eye', 'lips'] },
  };
  // Changes whenever a rule or threshold that affects the stored numbers changes; stored with every result.
  const VERSION = 'coverage-2026-12-20.4';
  const FINGERTIPS = [8, 12, 16];        // index, middle, ring
  const PALM = [5, 9, 13, 17];           // knuckles: the palm when it presses flat
  const THUMB = 4;
  const EDGES = [234, 454];
  const AVOID_NEAR = 0.5;                // keep-off zones: fraction of the touch radius
  const MAX_SPEED = 6;                   // face widths / s; faster = a tracking jump

  // Positions of the skin points on this face.
  function samplePoints(face) {
    return MAP.samples.map(([a, b, c, wa, wb, z]) => {
      const wc = 1 - wa - wb, A = face[a], B = face[b], C = face[c];
      return { x: A.x * wa + B.x * wb + C.x * wc, y: A.y * wa + B.y * wb + C.y * wc,
        z: (A.z || 0) * wa + (B.z || 0) * wb + (C.z || 0) * wc, zone: NAMES[z] };
    });
  }

  // How a hand is held. scale: wrist-to-middle-knuckle length / face width (a hand in front of the face is nearer
  // the camera, so it looks bigger). curl: bend of the index, middle and ring fingers in degrees, from the 3-D
  // landmarks (~0 straight, 90+ gripping).
  const FINGERS = { 8: [5, 6, 7, 8], 12: [9, 10, 11, 12], 16: [13, 14, 15, 16] };
  function bend(a, b, c) {
    const u = [b.x - a.x, b.y - a.y, (b.z || 0) - (a.z || 0)], v = [c.x - b.x, c.y - b.y, (c.z || 0) - (b.z || 0)];
    const dot = u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
    const n = Math.hypot(...u) * Math.hypot(...v);
    return n ? (Math.acos(Math.max(-1, Math.min(1, dot / n))) * 180) / Math.PI : 0;
  }
  function handMetrics(hand, world, faceW, aspect = 1) {
    const scale = faceW ? Math.hypot((hand[9].x - hand[0].x) * aspect, hand[9].y - hand[0].y) / faceW : 0;
    const w = world || hand;
    const curl = {};
    for (const [tip, [m, p, d, t]] of Object.entries(FINGERS)) curl[tip] = bend(w[m], w[p], w[d]) + bend(w[p], w[d], w[t]);
    return { scale, curl };
  }
  // 3-D face width in frame-height units: doesn't shrink when the head turns
  function faceWidth(f, aspect) {
    const a = f[EDGES[0]], b = f[EDGES[1]];
    return Math.hypot((a.x - b.x) * aspect, a.y - b.y, ((a.z || 0) - (b.z || 0)) * aspect);
  }

  class CoverageTracker {
    constructor({ product = 'serum', radius = 0.05, minFrames = 3, pinch = 0.07, gripScale = 0.5, gripCurl = 50,
      aspect = 1, holdS = 0.5 } = {}) {
      this.radius = radius;        // in face widths
      this.minFrames = minFrames;  // frames a point must be touched in
      this.pinch = pinch;          // fingertip this close to the thumb tip (face widths) = holding something
      this.gripScale = gripScale;  // hand this big (face widths) and gripping (index or middle bent > gripCurl
      this.gripCurl = gripCurl;    //   degrees) = holding something in front of the face
      this.aspect = aspect;        // frame width / height
      this.holdS = holdS;          // keep the last face this long when the hand hides it
      this.setProduct(product);
      this.reset();
    }

    setProduct(product) {
      this.product = PRODUCTS[product] ? product : 'serum';
      this.target = new Set(PRODUCTS[this.product].target);
      this.avoid = new Set(PRODUCTS[this.product].avoid);
      this.targetCount = MAP.samples.filter((s) => this.target.has(NAMES[s[5]])).length;
    }

    reset() {
      this.touches = new Uint16Array(MAP.samples.length);   // frames each point was touched in (counting only)
      this.dwell = Object.fromEntries(NAMES.map((n) => [n, 0]));
      this.lastFace = null;
      this.lastFaceT = -Infinity;
      this.lastT = null;
      this.lastZones = [];
      this.lastCounting = false;
      this.prevTips = [];            // last frame's fingertip positions (face-relative), for speed
      this.speeds = [];              // fingertip speeds while on the face (face widths / s)
      this.contactS = 0;             // time with a hand on the face
      this.avoidS = 0;               // time touching a zone to keep off
      this.applicatorTouches = 0;    // separate times a pinched hand reached the skin
      this.applicatorOn = false;
      this.points = null;
    }

    covered(i) { return this.touches[i] >= this.minFrames; }

    holding(hand, world, fw) {
      if (!hand[0] || !hand[9]) return false;
      const m = handMetrics(hand, world, fw, this.aspect);
      return m.scale > this.gripScale && Math.max(m.curl[8], m.curl[12]) > this.gripCurl;
    }

    update(face, hands, t, { world = [], counting = true } = {}) {
      const dt = this.lastT == null ? 0 : t - this.lastT;
      if (this.lastCounting && dt > 0) {
        for (const z of this.lastZones) this.dwell[z] += dt;
        if (this.lastZones.length) this.contactS += dt;
        if (this.lastZones.some((z) => this.avoid.has(z))) this.avoidS += dt;
      }
      this.lastT = t;
      this.lastCounting = counting;
      this.lastZones = [];

      if (face) { this.lastFace = face; this.lastFaceT = t; this.points = null; }
      else if (t - this.lastFaceT > this.holdS) { this.lastFace = null; this.points = null; }
      const f = this.lastFace;
      const out = { face_found: f ? 1 : 0, hands_on_face: 0, hands_holding: 0, palm_on_face: 0, active: '',
        speed: null, avoid_touch: 0, applicator_touch: 0, pct: {}, total: 0 };
      if (f) {
        const ax = this.aspect;
        const pts = this.points || (this.points = samplePoints(f));
        const fw = faceWidth(f, ax);
        const r = this.radius * fw;
        const near = (p, q) => Math.hypot((p.x - q.x) * ax, p.y - q.y) <= r;
        const nearAvoid = (p, q) => Math.hypot((p.x - q.x) * ax, p.y - q.y) <= r * AVOID_NEAR;
        const hits = {};
        const touched = new Set();
        const nowTips = [];
        let applicator = false;
        (hands || []).forEach((hand, h) => {
          if (this.holding(hand, world[h], fw)) { out.hands_holding += 1; return; }
          const thumb = hand[THUMB];
          const pinched = (tip) => thumb && Math.hypot((tip.x - thumb.x) * ax, tip.y - thumb.y) < this.pinch * fw;
          const tips = FINGERTIPS.map((i) => hand[i]).filter(Boolean);
          const free = tips.filter((tip) => !pinched(tip));
          if (tips.some((tip) => pinched(tip) && pts.some((p) => near(tip, p)))) applicator = true;
          // fingertips count everywhere; the palm (knuckles) only on target skin: a cupped palm over the eye is
          // not product on the eyelid
          const hitBy = (q, tip) => {
            let any = false;
            pts.forEach((p, i) => {
              // keep-off zones need the fingertip right on them (half the radius): pressing the skin just under
              // the eye is near the eyelid, not on it (that set off the warning ~10% of the time, 2026-12-20)
              if (this.avoid.has(p.zone) ? !tip || !nearAvoid(q, p) : !near(q, p)) return;
              any = true;
              hits[p.zone] = (hits[p.zone] || 0) + 1;
              if (counting && !touched.has(i)) { touched.add(i); if (this.touches[i] < 65535) this.touches[i] += 1; }
            });
            return any;
          };
          let on = false;
          for (const tip of free) on = hitBy(tip, true) || on;
          if (on) {
            out.hands_on_face += 1;
            if (PALM.map((i) => hand[i]).filter(Boolean).map((q) => hitBy(q, false)).some(Boolean)) out.palm_on_face += 1;
            // fingertip speed relative to the face (head movement cancels), face widths per second. MediaPipe's
            // hand order can swap between frames, so match to the nearest fingertip from the last frame, and
            // drop jumps faster than MAX_SPEED (a tracking glitch, not a stroke).
            const nose = f[1], tip = free[0];
            const rel = { x: ((tip.x - nose.x) * ax) / fw, y: (tip.y - nose.y) / fw };
            nowTips.push(rel);
            if (dt > 0 && dt < 0.25 && this.prevTips.length) {
              const d = Math.min(...this.prevTips.map((p) => Math.hypot(rel.x - p.x, rel.y - p.y)));
              const v = d / dt;
              if (v <= MAX_SPEED) out.speed = out.speed == null ? v : Math.max(out.speed, v);
            }
          }
        });
        this.prevTips = nowTips;
        this.lastZones = Object.keys(hits);
        out.active = this.lastZones.filter((z) => ZONES.includes(z)).sort((a, b) => hits[b] - hits[a])[0] || '';
        out.avoid_touch = this.lastZones.some((z) => this.avoid.has(z)) ? 1 : 0;
        out.applicator_touch = applicator ? 1 : 0;
        if (counting && out.speed != null) this.speeds.push(out.speed);
        if (counting && applicator && !this.applicatorOn) this.applicatorTouches += 1;
        this.applicatorOn = applicator;
      }
      Object.assign(out, this.coverage());
      return out;
    }

    // % covered per target zone, and overall (over all target points, so each bit of skin counts the same)
    coverage() {
      const got = {}, all = {};
      MAP.samples.forEach((s, i) => {
        const z = NAMES[s[5]];
        if (!this.target.has(z)) return;
        all[z] = (all[z] || 0) + 1;
        if (this.covered(i)) got[z] = (got[z] || 0) + 1;
      });
      const pct = {};
      let g = 0;
      for (const z of ZONES) if (all[z]) { pct[z] = (100 * (got[z] || 0)) / all[z]; g += got[z] || 0; }
      return { pct, total: this.targetCount ? (100 * g) / this.targetCount : 0 };
    }

    // The method that produced this tracker's numbers, stored with every result (so they can be recomputed
    // or compared after a rule changes).
    method() {
      return { name: 'hand-coverage', version: VERSION, radius: this.radius, min_frames: this.minFrames,
        pinch: this.pinch, grip_scale: this.gripScale, grip_curl: this.gripCurl, avoid_near: AVOID_NEAR,
        max_speed: MAX_SPEED, face_map_points: MAP.samples.length, face_map_spacing: MAP.spacing };
    }

    // Grams per area. The load cell gives how much was used; the tracker gives where it went. Each covered point
    // gets a share of the product in proportion to how much contact it got, divided by the skin it stands for.
    // Product left on the fingers counts as applied, so these are upper estimates.
    dose(grams) {
      if (!(grams > 0)) return null;
      const area = MAP.area;
      let contact = 0, targetCm2 = 0, coveredCm2 = 0, coveredTargetCm2 = 0;
      MAP.samples.forEach((s, i) => {
        const t = this.target.has(NAMES[s[5]]);
        if (t) targetCm2 += area[i];
        if (!this.covered(i)) return;
        contact += this.touches[i];
        coveredCm2 += area[i];
        if (t) coveredTargetCm2 += area[i];
      });
      const mg = grams * 1000;
      const perPoint = MAP.samples.map((s, i) => (contact && this.covered(i) ? (mg * this.touches[i]) / contact / area[i] : 0));
      const round = (v, d = 2) => +v.toFixed(d);
      return {
        grams: round(grams, 3), target_cm2: round(targetCm2, 1), covered_cm2: round(coveredTargetCm2, 1),
        mg_per_cm2_target: round(mg / targetCm2),                       // if it had been spread over all target skin
        mg_per_cm2_covered: coveredCm2 ? round(mg / coveredCm2) : null, // on the skin it actually reached
        per_point: perPoint.map((v) => round(v, 3)),
      };
    }

    // The application report: what was missed, how evenly, how symmetric, how, how long, and faults.
    report() {
      const { pct, total } = this.coverage();
      const counts = [];
      MAP.samples.forEach((s, i) => { if (this.target.has(NAMES[s[5]]) && this.covered(i)) counts.push(this.touches[i]); });
      counts.sort((a, b) => a - b);
      const med = counts.length ? counts[Math.floor(counts.length / 2)] : 0;
      // evenness: share of covered skin that got between half and twice the typical amount of contact
      const evenness = counts.length ? (100 * counts.filter((c) => c >= med / 2 && c <= med * 2).length) / counts.length : 0;
      const speeds = this.speeds.slice().sort((a, b) => a - b);
      const q = (p) => (speeds.length ? speeds[Math.min(speeds.length - 1, Math.floor(p * speeds.length))] : null);
      const round = (v, d = 1) => (v == null ? null : +v.toFixed(d));
      const missed = Object.keys(pct).filter((z) => pct[z] < 60).map((z) => LABELS[z]);
      // left-right balance only means something once a cheek has been worked on
      const lr = pct.left_cheek != null && pct.right_cheek != null && Math.max(pct.left_cheek, pct.right_cheek) >= 20
        ? pct.left_cheek - pct.right_cheek : null;
      return {
        product: this.product, total: round(total), pct: Object.fromEntries(Object.entries(pct).map(([k, v]) => [k, round(v)])),
        missed, evenness: round(evenness), left_minus_right: round(lr),
        dwell_s: Object.fromEntries(ZONES.map((z) => [z, round(this.dwell[z], 2)])),
        contact_s: round(this.contactS), speed_median: round(q(0.5), 2), speed_p90: round(q(0.9), 2),
        avoid_s: round(this.avoidS, 2), applicator_touches: this.applicatorTouches,
        target: [...this.target], min_frames: this.minFrames, points: MAP.samples.length,
        touches: Array.from(this.touches),             // per skin point, for the history across sessions
      };
    }
  }

  /* A thumbs-up (to move the routine on without touching the phone): one hand in a fist with the thumb pointing
     up. From MediaPipe's 21 hand points (image coordinates, y down): the thumb is straight and points up, its tip is
     the highest point of the hand, and at least three fingers are curled (tip close to its knuckle).
     aspect = frame width / height. MediaPipe's x is a share of the width and y of the height, so on a portrait
     camera (aspect ~0.45-0.56) an unscaled sideways fist looks about twice as wide as it is and the thumb too short:
     the points are put back in proportion first. */
  function isThumbsUp(raw, aspect = 1) {
    if (!raw || raw.length < 21) return false;
    const h = raw.map((p) => ({ x: p.x * aspect, y: p.y }));
    const d = (a, b) => Math.hypot(h[a].x - h[b].x, h[a].y - h[b].y);
    const size = d(0, 9);                                         // wrist to middle knuckle
    if (!size) return false;
    const thumbUp = h[4].y < h[3].y && h[3].y < h[2].y && h[2].y - h[4].y > 0.55 * size;
    const highest = h.every((p, i) => i <= 4 || p.y > h[4].y + 0.2 * size);
    const curled = [[8, 5], [12, 9], [16, 13], [20, 17]].filter(([tip, mcp]) => d(tip, mcp) < 0.7 * size).length;
    return thumbUp && highest && curled >= 3;
  }

  const api = { isThumbsUp, CoverageTracker, PRODUCTS, COVERAGE_VERSION: VERSION, ZONES, NAMES, LABELS, FINGERTIPS, PALM, THUMB, samplePoints, handMetrics,
    faceWidth, FACE_MAP: MAP };
  Object.assign(root, api);
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
