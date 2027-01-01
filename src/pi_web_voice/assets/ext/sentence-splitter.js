  // Sentence splitter (mirrors speech/text.py for low-latency streaming)
  const ABBREV_RE =
    /(?:^|[\s(])(?:Mr|Mrs|Ms|Dr|Prof|Jr|Sr|St|vs|etc|e\.g|i\.e|Fig|No|Nr|z\.B|d\.h|u\.a|bzw|ca|S|Abs|т\.е|т\.д|т\.п|г|гг|др|см|стр)\.$/i;

  class SentenceSplitter {
    constructor() {
      this._buf = "";
    }

    feed(delta) {
      if (!delta) return [];
      this._buf += delta;
      const out = [];
      while (true) {
        const idx = this._findSplit(this._buf);
        if (idx === -1) break;
        const piece = this._buf.slice(0, idx).trim();
        this._buf = this._buf.slice(idx).replace(/^\s+/, "");
        if (piece) out.push(piece);
      }
      return out;
    }

    flush() {
      const piece = this._buf.trim();
      this._buf = "";
      return piece ? [piece] : [];
    }

    reset() {
      this._buf = "";
    }

    _findSplit(text) {
      const candidates = [];
      const para = text.indexOf("\n\n");
      if (para !== -1 && para > 0) candidates.push(para + 2);
      const blockRe = /\n(?=[ \t]{0,3}(?:#{1,6}[ \t]|[-*+][ \t]|\d+[.)][ \t]|>|`{3}|~{3}))/g;
      let bm;
      while ((bm = blockRe.exec(text)) !== null) {
        if (bm.index > 0 && text.slice(0, bm.index).trim()) {
          candidates.push(bm.index + 1);
          break;
        }
      }
      const re = /[.!?…]+["')\]»”]*(\s+|$)/g;
      let m;
      while ((m = re.exec(text)) !== null) {
        if (!m[1]) continue;
        const end = m.index + m[0].length;
        const candidate = text.slice(0, m.index + m[0].trimEnd().length);
        if (candidate.length < 3 || ABBREV_RE.test(candidate)) continue;
        candidates.push(end);
        break;
      }
      if (!candidates.length) return -1;
      return Math.min(...candidates);
    }
  }
