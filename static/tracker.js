/* Steadies live OCR results across camera frames, the way Live Text does, instead of redrawing each
   frame's raw (flickery) result.
   - Each word becomes a track, matched frame to frame by position (box overlap).
   - A track is shown only after it has been seen in CONFIRM frames, and kept (fading) for KEEP frames
     after it was last seen, so a word missed in one frame doesn't blink.
   - Box positions are smoothed; the text is the reading seen most often (one misread can't change it).
   Boxes are fractions (0-1) of the camera frame. */
(function (root) {
  const CONFIRM = 2;     // frames seen before a word is shown
  const KEEP = 5;        // frames a word stays after it was last seen
  const SMOOTH = 0.45;   // weight of the newest box position

  function iou(a, b) {
    const x1 = Math.max(a.x, b.x), y1 = Math.max(a.y, b.y);
    const x2 = Math.min(a.x + a.w, b.x + b.w), y2 = Math.min(a.y + a.h, b.y + b.h);
    const inter = Math.max(0, x2 - x1) * Math.max(0, y2 - y1);
    const union = a.w * a.h + b.w * b.h - inter;
    return union > 0 ? inter / union : 0;
  }

  function near(a, b) {
    // centres within about one word-height (camera shake), similar height
    const dx = (a.x + a.w / 2) - (b.x + b.w / 2), dy = (a.y + a.h / 2) - (b.y + b.h / 2);
    const h = Math.max(a.h, b.h);
    return Math.abs(dy) < h && Math.abs(dx) < Math.max(a.w, b.w) / 2 + h && Math.min(a.h, b.h) / h > 0.6;
  }

  class WordTracker {
    constructor() { this.tracks = []; this.frame = 0; this.nextId = 1; }

    update(lines) {
      this.frame += 1;
      const obs = [];
      for (const line of lines || []) for (const w of line.words) obs.push(w);
      // greedy matching: best-overlapping pairs first
      const pairs = [];
      obs.forEach((o, oi) => this.tracks.forEach((t, ti) => {
        const score = iou(o, t.box) + (near(o, t.box) ? 0.2 : 0) + (o.text === t.text ? 0.1 : 0);
        if (score > 0.25) pairs.push([score, oi, ti]);
      }));
      pairs.sort((a, b) => b[0] - a[0]);
      const usedO = new Set(), usedT = new Set();
      for (const [, oi, ti] of pairs) {
        if (usedO.has(oi) || usedT.has(ti)) continue;
        usedO.add(oi); usedT.add(ti);
        const t = this.tracks[ti], o = obs[oi];
        for (const k of ['x', 'y', 'w', 'h']) t.box[k] += SMOOTH * (o[k] - t.box[k]);
        t.votes[o.text] = (t.votes[o.text] || 0) + 1;
        t.text = Object.keys(t.votes).reduce((a, b) => (t.votes[a] >= t.votes[b] ? a : b));
        t.hits += 1; t.last = this.frame;
      }
      obs.forEach((o, oi) => {
        if (usedO.has(oi)) return;
        this.tracks.push({ id: this.nextId++, box: { x: o.x, y: o.y, w: o.w, h: o.h }, votes: { [o.text]: 1 },
          text: o.text, hits: 1, first: this.frame, last: this.frame });
      });
      this.tracks = this.tracks.filter((t) => this.frame - t.last < KEEP);
    }

    /* Confirmed words, each with an opacity that fades while it is missing. */
    words() {
      return this.tracks.filter((t) => t.hits >= CONFIRM).map((t) => ({
        id: t.id, text: t.text, ...t.box, alpha: 1 - (this.frame - t.last) / KEEP,
      }));
    }

    /* Confirmed words grouped into lines (top to bottom), each line's words left to right.
       The KEY biggest lines with real words are marked: that is the text the search will use. */
    lines(key = 3) {
      const ws = this.words().sort((a, b) => (a.y + a.h / 2) - (b.y + b.h / 2));
      const out = [];
      for (const w of ws) {
        const cy = w.y + w.h / 2;
        const line = out.find((l) => Math.abs(l.cy - cy) < 0.6 * Math.max(l.h, w.h));
        if (line) { line.words.push(w); line.h = Math.max(line.h, w.h); }
        else out.push({ cy, h: w.h, words: [w] });
      }
      for (const l of out) {
        l.words.sort((a, b) => a.x - b.x);
        l.text = l.words.map((w) => w.text).join(' ');
      }
      out.filter((l) => /[A-Za-z]{3}/.test(l.text)).sort((a, b) => b.h - a.h)
        .slice(0, key).forEach((l) => { l.key = true; });
      return out;
    }
  }

  root.WordTracker = WordTracker;
  if (typeof module !== 'undefined') module.exports = { WordTracker };
})(typeof window !== 'undefined' ? window : globalThis);
