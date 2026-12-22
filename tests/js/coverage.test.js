// node tests/js/coverage.test.js  (also run from pytest: tests/test_coverage.py)
const assert = require('assert');
const { CoverageTracker, PRODUCTS, ZONES, NAMES, FINGERTIPS, PALM, THUMB, samplePoints, handMetrics, faceWidth,
  FACE_MAP } = require('../../coverage/coverage.js');

// A realistic face: MediaPipe's canonical face, s frame-units per cm, centred at (cx, cy), turned by yawDeg.
// Image x grows to the person's left (unmirrored camera), y grows down, z is smaller nearer the camera.
function canonFace(s = 0.02, cx = 0.5, cy = 0.5, yawDeg = 0) {
  const th = (yawDeg * Math.PI) / 180;
  const pts = FACE_MAP.canon.map(([X, Y, Z]) => {
    const Xr = X * Math.cos(th) + Z * Math.sin(th), Zr = -X * Math.sin(th) + Z * Math.cos(th);
    return { x: cx + Xr * s, y: cy - Y * s, z: -Zr * s };
  });
  while (pts.length < 478) pts.push({ x: cx, y: cy, z: 0 });   // iris points: unused
  return pts;
}
// A hand whose index, middle and ring fingertips sit at (x, y); every other point far away (thumb included).
function fakeHand(x, y) {
  const pts = Array.from({ length: 21 }, () => ({ x: 5, y: 5, z: 0 }));
  for (const i of FINGERTIPS) pts[i] = { x, y, z: 0 };
  return pts;
}
const frames = (tr, face, hands, n = 3, t0 = 0, opts) => { let o; for (let k = 0; k < n; k++) o = tr.update(face, hands, t0 + k / 30, opts); return o; };
const face = canonFace();
const pts = samplePoints(face);
// the point of a zone nearest the zone's centre (well inside it)
const first = (zone) => {
  const zs = pts.filter((p) => p.zone === zone);
  const cx = zs.reduce((a, p) => a + p.x, 0) / zs.length, cy = zs.reduce((a, p) => a + p.y, 0) / zs.length;
  return zs.reduce((b, p) => (Math.hypot(p.x - cx, p.y - cy) < Math.hypot(b.x - cx, b.y - cy) ? p : b));
};
let t, r;

// 0. The map: ~900 evenly spaced points, every zone present
assert.deepStrictEqual(ZONES, ['forehead', 'eyes', 'nose', 'left_cheek', 'right_cheek', 'chin']);
assert.ok(FACE_MAP.samples.length > 800);
for (const z of NAMES) assert.ok(pts.some((p) => p.zone === z), z);
// left_cheek is the person's left: larger image x than the nose on an unmirrored frame
assert.ok(first('left_cheek').x > face[1].x && first('right_cheek').x < face[1].x);

// 1. No face: nothing found, nothing covered
t = new CoverageTracker();
r = t.update(null, [fakeHand(0.5, 0.5)], 0);
assert.strictEqual(r.face_found, 0);
assert.strictEqual(r.total, 0);

// 2. A fingertip held on the left cheek covers points there after 3 frames, not after 1 (a brush)
const lc = first('left_cheek');
t = new CoverageTracker();
r = t.update(face, [fakeHand(lc.x, lc.y)], 0);
assert.strictEqual(r.hands_on_face, 1);
assert.strictEqual(r.pct.left_cheek, 0, 'one frame is a brush');
r = frames(t, face, [fakeHand(lc.x, lc.y)], 2, 0.033);
assert.ok(r.pct.left_cheek > 0 && r.total > 0 && r.total < 10);
assert.strictEqual(r.active, 'left_cheek');

// 3. Coverage is cumulative; a far hand adds nothing
const before = r.total;
r = t.update(face, [fakeHand(0.95, 0.05)], 0.2);
assert.strictEqual(r.total, before);
assert.strictEqual(r.hands_on_face, 0);

// 4. Touch radius scales with face size
const big = canonFace(0.04), small = canonFace(0.01);
const nb = samplePoints(big).filter((p) => p.zone === 'nose')[30];
const off = 0.012;   // 0.05 face widths is ~0.031 on the big face, ~0.0077 on the small one
assert.strictEqual(new CoverageTracker().update(big, [fakeHand(nb.x + off, nb.y)], 0).hands_on_face, 1);
assert.ok(0.05 * faceWidth(small, 1) < off && 0.05 * faceWidth(big, 1) > off);

// 5. Face width is 3-D: turning the head 40 degrees changes it by under 5 % (the 2-D width drops ~25 %)
const turned = canonFace(0.02, 0.5, 0.5, 40);
assert.ok(Math.abs(faceWidth(turned, 1) / faceWidth(face, 1) - 1) < 0.05);

// 6. Pinched fingertips (holding a dropper) don't cover anything; their touch is an applicator contact, counted once
t = new CoverageTracker();
const pinch = fakeHand(lc.x, lc.y);
pinch[THUMB] = { x: lc.x + 0.001, y: lc.y, z: 0 };
r = frames(t, face, [pinch], 5);
assert.strictEqual(r.total, 0);
assert.strictEqual(r.applicator_touch, 1);
t.update(face, [], 0.5);
frames(t, face, [pinch], 3, 1);
assert.strictEqual(t.report().applicator_touches, 2, 'two separate contacts');

// 7. A big gripping hand in front of the face (a glass) is ignored; big but straight, or curled but small, counts
function world(curled) {
  const w = Array.from({ length: 21 }, () => ({ x: 0, y: 0, z: 0 }));
  for (const [m, p, d, tt] of [[5, 6, 7, 8], [9, 10, 11, 12], [13, 14, 15, 16]]) {
    w[m] = { x: 0, y: 0, z: 0 }; w[p] = { x: 0, y: 1, z: 0 };
    w[d] = curled ? { x: 0, y: 1, z: 1 } : { x: 0, y: 2, z: 0 };
    w[tt] = curled ? { x: 0, y: 0, z: 1 } : { x: 0, y: 3, z: 0 };
  }
  return w;
}
assert.ok(Math.abs(handMetrics(fakeHand(0, 0), world(true), 1).curl[8] - 180) < 1e-6);
const fw = faceWidth(face, 1);
function sizedHand(size) { const hnd = fakeHand(lc.x, lc.y); hnd[0] = { x: 0.9, y: 0.9 }; hnd[9] = { x: 0.9, y: 0.9 - size * fw }; return hnd; }
const run = (hand, w) => frames(new CoverageTracker(), face, [hand], 4, 0, { world: [w] });
r = run(sizedHand(0.8), world(true));
assert.strictEqual(r.hands_holding, 1);
assert.strictEqual(r.total, 0);
assert.ok(run(sizedHand(0.8), world(false)).total > 0, 'big flat hand (palm press) counts');
assert.ok(run(sizedHand(0.3), world(true)).total > 0, 'curled fingers on the face count');

// 8. Not counting (outside a recording): touches seen, no coverage or dwell
t = new CoverageTracker();
r = frames(t, face, [fakeHand(lc.x, lc.y)], 4, 0, { counting: false });
assert.strictEqual(r.hands_on_face, 1);
assert.strictEqual(r.total, 0);
assert.strictEqual(t.dwell.left_cheek, 0);

// 9. Products: eye cream only counts the eye area; serum doesn't include it
const ey = first('eyes');
t = new CoverageTracker({ product: 'eye_cream' });
assert.strictEqual(frames(t, face, [fakeHand(lc.x, lc.y)]).total, 0, 'cheek is not an eye-cream target');
assert.ok(frames(t, face, [fakeHand(ey.x, ey.y)], 3, 1).total > 0);
assert.deepStrictEqual(Object.keys(new CoverageTracker({ product: 'serum' }).update(face, [], 0).pct),
  ['forehead', 'nose', 'left_cheek', 'right_cheek', 'chin']);
assert.ok('eyes' in new CoverageTracker({ product: 'sunscreen' }).update(face, [], 0).pct);
assert.deepStrictEqual(Object.keys(PRODUCTS), ['serum', 'moisturiser', 'sunscreen', 'eye_cream', 'cleanser', 'toner']);
// every result carries the method that produced it
const m = new CoverageTracker().method();
assert.strictEqual(m.min_frames, 3);
assert.strictEqual(m.face_map_points, require('../../coverage/face_map.js').samples.length);
assert.ok(/^coverage-/.test(m.version));

// 10. Touching a zone to avoid (the eyelid) is flagged and timed
const lid = first('eye');
t = new CoverageTracker();
r = frames(t, face, [fakeHand(lid.x, lid.y)], 4);
assert.strictEqual(r.avoid_touch, 1);
t.update(face, [], 0.5);
assert.ok(t.report().avoid_s > 0);

// 11. The palm counts only while the fingertips are on the face
const palmOnly = fakeHand(5, 5);
for (const i of PALM) palmOnly[i] = { x: lc.x, y: lc.y, z: 0 };
assert.strictEqual(frames(new CoverageTracker(), face, [palmOnly], 4).total, 0, 'knuckles alone: not applying');
const both = fakeHand(first('chin').x, first('chin').y);
for (const i of PALM) both[i] = { x: lc.x, y: lc.y, z: 0 };
r = frames(new CoverageTracker(), face, [both], 4);
assert.ok(r.pct.left_cheek > 0 && r.pct.chin > 0 && r.palm_on_face === 1);

// 12. Dwell: each frame holds until the next (3 frames 0.5 s apart on the chin = 1.5 s)
t = new CoverageTracker();
const c = first('chin');
for (const s of [0, 0.5, 1.0]) t.update(face, [fakeHand(c.x, c.y)], s);
t.update(face, [], 1.5);
t.update(face, [], 3.0);
assert.ok(Math.abs(t.dwell.chin - 1.5) < 1e-9, `${t.dwell.chin}`);

// 13. Speed relative to the face: 1/30 face width per frame at 30 frames/s = 1 face width/s
t = new CoverageTracker();
for (let k = 0; k < 4; k++) r = t.update(face, [fakeHand(lc.x + (k * fw) / 30, lc.y)], k / 30);
assert.ok(Math.abs(r.speed - 1) < 0.05, `speed ${r.speed}`);

// 13b. A jump faster than 6 face widths/s is a tracking glitch, not a stroke; a second hand doesn't confuse speed
t = new CoverageTracker();
t.update(face, [fakeHand(lc.x, lc.y)], 0);
r = t.update(face, [fakeHand(lc.x + fw, lc.y)], 1 / 30);   // 30 face widths/s
assert.strictEqual(r.speed, null);
const rc = first('right_cheek');
t = new CoverageTracker();
for (let k = 0; k < 4; k++) {
  const hs = [fakeHand(lc.x + (k * fw) / 30, lc.y), fakeHand(rc.x, rc.y)];
  r = t.update(face, k % 2 ? hs.reverse() : hs, k / 30);    // MediaPipe swaps the hand order
}
assert.ok(Math.abs(r.speed - 1) < 0.05, `speed with swapped hands ${r.speed}`);

// 13d. Pressing just under the eye (0.7 of the touch radius from the nearest eyelid point) isn't an eyelid touch
{
  const lid = first('eye');
  const below = { x: lid.x, y: lid.y + 0.7 * 0.05 * fw };
  const d = Math.min(...pts.filter((p) => p.zone === 'eye').map((p) => Math.hypot(p.x - below.x, p.y - below.y)));
  assert.ok(d > 0.5 * 0.05 * fw && d < 0.05 * fw, `test point ${d / (0.05 * fw)} radii from the eyelid`);
  assert.strictEqual(frames(new CoverageTracker(), face, [fakeHand(below.x, below.y)], 4).avoid_touch, 0);
}

// 13c. The palm (knuckles) over the eye isn't an eyelid touch; a fingertip there is
const lid0 = first('eye');
const cup = fakeHand(lc.x, lc.y);
for (const i of PALM) cup[i] = { x: lid0.x, y: lid0.y, z: 0 };
assert.strictEqual(frames(new CoverageTracker(), face, [cup], 4).avoid_touch, 0);

// 14. Report: missed zones, evenness, left-right balance (only once a cheek is worked on)
t = new CoverageTracker();
frames(t, face, [fakeHand(lc.x, lc.y)], 6);
let rep = t.report();
assert.ok(rep.missed.includes('Forehead') && rep.missed.includes('Right cheek'));
assert.strictEqual(rep.evenness, 100, 'every covered point got the same contact');
assert.strictEqual(rep.left_minus_right, null, 'too little covered to compare');
t.touches.fill(10);
rep = t.report();
assert.strictEqual(rep.left_minus_right, 0);
assert.strictEqual(rep.total, 100);
assert.strictEqual(rep.product, 'serum');

// 15. Reset clears everything
t.reset();
assert.strictEqual(t.update(face, [], 2).total, 0);

// 16. A short face dropout (hand covering it) keeps the last face; a long one loses it
t = new CoverageTracker();
t.update(face, [], 0);
assert.strictEqual(t.update(null, [fakeHand(lc.x, lc.y)], 0.3).face_found, 1);
assert.strictEqual(t.update(null, [], 1.0).face_found, 0);

// 17. Grams per area: every point has a skin area; dose shares the grams by contact over that area
const M = require('../../coverage/face_map.js');
assert.strictEqual(M.area.length, M.samples.length);
assert.ok(M.area.every((a) => a >= 0.25 - 1e-9 && a <= 0.75 + 1e-9), 'between the grid square and 3x it');
const faceCm2 = M.area.reduce((a, b) => a + b, 0);
assert.ok(faceCm2 > 250 && faceCm2 < 450, `face ${faceCm2} cm2`);
t = new CoverageTracker();
assert.strictEqual(t.dose(null), null);
assert.strictEqual(t.dose(0), null);
t.touches.fill(0);
const cheekIdx = M.samples.map((s, i) => i).filter((i) => NAMES[M.samples[i][5]] === 'left_cheek');
cheekIdx.forEach((i) => { t.touches[i] = 5; });
let dz = t.dose(0.3);
const cheekCm2 = cheekIdx.reduce((a, i) => a + M.area[i], 0);
assert.ok(Math.abs(dz.covered_cm2 - cheekCm2) < 0.1);
assert.ok(Math.abs(dz.mg_per_cm2_covered - 300 / cheekCm2) < 0.01, 'all of it on the cheek');
assert.ok(dz.mg_per_cm2_target < dz.mg_per_cm2_covered);
const massBack = dz.per_point.reduce((a, v, i) => a + v * M.area[i], 0);
assert.ok(Math.abs(massBack - 300) < 1, `mass conserved ${massBack}`);
// twice the contact -> twice the share
t.touches[cheekIdx[0]] = 10;
dz = t.dose(0.3);
assert.ok(Math.abs(dz.per_point[cheekIdx[0]] * M.area[cheekIdx[0]] - 2 * dz.per_point[cheekIdx[1]] * M.area[cheekIdx[1]]) < 0.01);
// the report carries what the history needs
rep = t.report();
assert.strictEqual(rep.touches.length, M.samples.length);
assert.deepStrictEqual(rep.target.sort(), PRODUCTS.serum.target.slice().sort());
assert.strictEqual(rep.min_frames, 3);

// thumbs-up: a sideways fist with the thumb straight up (image coordinates, y down)
const { isThumbsUp } = require('../../coverage/coverage.js');
const P = (x, y) => ({ x, y, z: 0 });
const thumbsUp = [P(0.40, 0.75), P(0.44, 0.68), P(0.46, 0.60), P(0.47, 0.53), P(0.48, 0.47),   // wrist, thumb 1-4
  P(0.50, 0.62), P(0.56, 0.62), P(0.52, 0.65), P(0.46, 0.64),                                  // index: knuckle..tip, curled
  P(0.52, 0.67), P(0.57, 0.67), P(0.53, 0.70), P(0.47, 0.69),
  P(0.52, 0.72), P(0.56, 0.72), P(0.52, 0.75), P(0.47, 0.74),
  P(0.50, 0.77), P(0.54, 0.77), P(0.50, 0.79), P(0.46, 0.78)];
assert.ok(isThumbsUp(thumbsUp));
// thumbs down (mirror vertically) and an open hand (fingers up, tips above the thumb) are not
assert.ok(!isThumbsUp(thumbsUp.map((p) => P(p.x, 1.5 - p.y))));
const open = thumbsUp.map((p, i) => (i > 4 && i % 4 === 0 ? P(p.x, 0.30) : p));
assert.ok(!isThumbsUp(open));
// a fist with the thumb tucked in front of the fingers
assert.ok(!isThumbsUp(thumbsUp.map((p, i) => (i >= 2 && i <= 4 ? P(0.50, 0.66) : p))));
assert.ok(!isThumbsUp(null) && !isThumbsUp([]));
// a portrait phone camera (9:16): MediaPipe's x is a share of the width, y of the height, so the same hand's
// sideways fist looks ~1.8x wider than it is. Seen through that frame it must still count, given the aspect.
const ASPECT = 9 / 16;
const portrait = thumbsUp.map((p) => P(0.5 + (p.x - 0.5) / ASPECT, p.y));
assert.ok(isThumbsUp(portrait, ASPECT), 'thumbs-up seen by a portrait camera');
assert.ok(!isThumbsUp(portrait.map((p) => P(p.x, 1.5 - p.y)), ASPECT), 'thumbs-down seen by a portrait camera');
// a real thumbs-up from the user's test video (2026-12-21 16:51, portrait 576x1280): missed before the aspect fix
const real = [[0.9644, 0.6384], [0.9127, 0.58], [0.8242, 0.5261], [0.7461, 0.4836], [0.7322, 0.4435], [0.7207, 0.513],
  [0.539, 0.5275], [0.572, 0.5551], [0.6294, 0.5596], [0.7132, 0.5495], [0.5343, 0.5805], [0.5912, 0.6011], [0.6525, 0.5951],
  [0.7141, 0.5916], [0.5551, 0.6206], [0.6183, 0.6352], [0.6785, 0.627], [0.7237, 0.6361], [0.5907, 0.6552],
  [0.6387, 0.6635], [0.6901, 0.657]].map(([x, y]) => P(x, y));
assert.ok(isThumbsUp(real, 576 / 1280), 'real portrait thumbs-up');

console.log('coverage tests passed');
