// node tests/js/tracker.test.js  (also run from pytest: tests/test_static.py)
const assert = require('assert');
const { WordTracker } = require('../../static/tracker.js');

const word = (text, x, y, w = 0.2, h = 0.08) => ({ text, x, y, w, h });
const frame = (...words) => [{ text: '', words }];

// 1. A word is shown only after two frames, and survives a missed frame
let t = new WordTracker();
t.update(frame(word('CeraVe', 0.1, 0.1)));
assert.strictEqual(t.words().length, 0, 'not shown after one frame');
t.update(frame(word('CeraVe', 0.102, 0.101)));
assert.strictEqual(t.words().length, 1, 'shown after two frames');
t.update(frame());                                   // OCR missed it this frame
assert.strictEqual(t.words().length, 1, 'kept through a missed frame');
assert.ok(t.words()[0].alpha < 1, 'fading while missing');
for (let i = 0; i < 5; i++) t.update(frame());
assert.strictEqual(t.words().length, 0, 'gone after being missing for a while');

// 2. One misread doesn't change the text; jitter is smoothed
t = new WordTracker();
for (const txt of ['CeraVe', 'CeraVe', 'CeraVc', 'CeraVe']) t.update(frame(word(txt, 0.1 + Math.random() * 0.004, 0.1)));
assert.strictEqual(t.words()[0].text, 'CeraVe');
assert.strictEqual(t.tracks.length, 1, 'one track despite jitter and the misread');

// 3. Lines: grouped by row, ordered left to right, biggest marked as key
t = new WordTracker();
for (let i = 0; i < 2; i++) {
  t.update(frame(word('CeraVe', 0.1, 0.1, 0.3, 0.12),
                 word('CLEANSER', 0.42, 0.40, 0.25, 0.07), word('HYDRATING', 0.1, 0.405, 0.28, 0.07),
                 word('skin', 0.1, 0.7, 0.08, 0.03)));
}
const lines = t.lines(2);
assert.deepStrictEqual(lines.map((l) => l.text), ['CeraVe', 'HYDRATING CLEANSER', 'skin']);
assert.deepStrictEqual(lines.map((l) => !!l.key), [true, true, false]);
console.log('tracker ok');
