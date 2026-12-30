// ---------- a QR code (the saved picture's link, 96-export.js) ----------
// ISO/IEC 18004: text as bytes, versions 1 to 10 (271 bytes at most), the smallest that holds it, then the strongest correction that
// still fits in it. Checked against another encoder and a reader (tests/test_qr.py). Null when the text is too long.
const QR_TOTAL = [26, 44, 70, 100, 134, 172, 196, 242, 292, 346];  // codewords by version
const QR_LEVELS = [  // correction codewords a block and blocks, by version; the level's two bits
  { bits: 1, ecc: [7, 10, 15, 20, 26, 18, 20, 24, 30, 18], blocks: [1, 1, 1, 1, 1, 2, 2, 2, 2, 4] },     // L
  { bits: 0, ecc: [10, 16, 26, 18, 24, 16, 18, 22, 22, 26], blocks: [1, 1, 1, 2, 2, 4, 4, 4, 5, 5] },    // M
  { bits: 3, ecc: [13, 22, 18, 26, 18, 24, 18, 22, 20, 24], blocks: [1, 1, 2, 2, 4, 4, 6, 6, 8, 8] },    // Q
  { bits: 2, ecc: [17, 28, 22, 16, 22, 28, 26, 26, 24, 28], blocks: [1, 1, 2, 4, 4, 4, 5, 6, 8, 8] }];   // H
const QR_ALIGN = [[], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];
const QR_MASKS = [(x, y) => (x + y) % 2, (x, y) => y % 2, (x, y) => x % 3, (x, y) => (x + y) % 3,
  (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2, (x, y) => x * y % 2 + x * y % 3,
  (x, y) => (x * y % 2 + x * y % 3) % 2, (x, y) => ((x + y) % 2 + x * y % 3) % 2];
function qrMul(a, b) {  // in GF(256), modulo x^8 + x^4 + x^3 + x^2 + 1
  let z = 0;
  for (let i = 7; i >= 0; i--) z = (z << 1) ^ ((z >>> 7) * 0x11d) ^ (((b >>> i) & 1) * a);
  return z;
}
function qrRemainder(data, n) {  // a block's n correction codewords (Reed-Solomon)
  const gen = new Array(n).fill(0), out = new Array(n).fill(0);
  gen[n - 1] = 1;
  for (let i = 0, root = 1; i < n; i++, root = qrMul(root, 2))
    for (let j = 0; j < n; j++) gen[j] = qrMul(gen[j], root) ^ (j + 1 < n ? gen[j + 1] : 0);
  for (const b of data) {
    const f = b ^ out.shift();
    out.push(0);
    for (let j = 0; j < n; j++) out[j] ^= qrMul(gen[j], f);
  }
  return out;
}
function qrCode(text) {  // rows of 0 and 1 (1: dark), without the white margin (4 modules)
  const bytes = [...new TextEncoder().encode(text)];
  const room = (v, l) => QR_TOTAL[v - 1] - l.ecc[v - 1] * l.blocks[v - 1], need = v => Math.ceil((4 + (v < 10 ? 8 : 16) + 8 * bytes.length) / 8);
  let v = 1;
  while (v <= 10 && need(v) > room(v, QR_LEVELS[0])) v++;
  if (v > 10) return null;
  const level = QR_LEVELS.findLast(l => need(v) <= room(v, l)), cap = room(v, level);
  // the codewords: byte mode, the length, the bytes, the padding, then shared among the blocks and interleaved
  const bits = [], put = (x, n) => { for (let i = n - 1; i >= 0; i--) bits.push((x >>> i) & 1); };
  put(4, 4); put(bytes.length, v < 10 ? 8 : 16); bytes.forEach(b => put(b, 8));
  put(0, Math.min(4, 8 * cap - bits.length)); put(0, (8 - bits.length % 8) % 8);
  const data = [];
  for (let i = 0; i < bits.length; i += 8) data.push(bits.slice(i, i + 8).reduce((a, b) => 2 * a + b, 0));
  for (let p = 0xec; data.length < cap; p ^= 0xec ^ 0x11) data.push(p);
  const n = level.blocks[v - 1], ecc = level.ecc[v - 1], short = Math.floor(cap / n), longs = cap % n, blocks = [];
  for (let i = 0, k = 0; i < n; i++) { const m = short + (i >= n - longs ? 1 : 0), d = data.slice(k, k += m); blocks.push([d, qrRemainder(d, ecc)]); }
  const words = [];
  for (const [part, len] of [[0, short + 1], [1, ecc]])
    for (let i = 0; i < len; i++) for (const b of blocks) if (i < b[part].length) words.push(b[part][i]);
  // the fixed patterns (fixed[y][x]: not data), then the words in zigzag from the bottom right
  const size = 4 * v + 17, grid = () => Array.from({ length: size }, () => new Array(size).fill(0)), m = grid(), fixed = grid();
  const set = (x, y, on) => { if (x >= 0 && y >= 0 && x < size && y < size) { m[y][x] = on ? 1 : 0; fixed[y][x] = 1; } };
  for (let i = 0; i < size; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
  for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]])
    for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) { const d = Math.max(Math.abs(dx), Math.abs(dy)); set(cx + dx, cy + dy, d !== 2 && d !== 4); }
  const at = QR_ALIGN[v - 1], last = at.length - 1;
  at.forEach((cx, i) => at.forEach((cy, j) => {
    if ((i === 0 && j === 0) || (i === 0 && j === last) || (i === last && j === 0)) return;  // a corner's pattern is there
    for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) set(cx + dx, cy + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
  }));
  const format = mask => {
    const d = level.bits << 3 | mask;
    let r = d;
    for (let i = 0; i < 10; i++) r = (r << 1) ^ ((r >>> 9) * 0x537);
    const f = (d << 10 | r) ^ 0x5412, b = i => (f >>> i) & 1;
    for (let i = 0; i <= 5; i++) set(8, i, b(i));
    set(8, 7, b(6)); set(8, 8, b(7)); set(7, 8, b(8));
    for (let i = 9; i < 15; i++) set(14 - i, 8, b(i));
    for (let i = 0; i < 8; i++) set(size - 1 - i, 8, b(i));
    for (let i = 8; i < 15; i++) set(8, size - 15 + i, b(i));
    set(8, size - 8, 1);
  };
  format(0);
  if (v >= 7) {
    let r = v;
    for (let i = 0; i < 12; i++) r = (r << 1) ^ ((r >>> 11) * 0x1f25);
    for (let i = 0, f = v << 12 | r; i < 18; i++) { const a = size - 11 + i % 3, b = Math.floor(i / 3); set(a, b, (f >>> i) & 1); set(b, a, (f >>> i) & 1); }
  }
  let k = 0;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let i = 0; i < size; i++) for (let j = 0; j < 2; j++) {
      const x = right - j, y = ((right + 1) & 2) === 0 ? size - 1 - i : i;
      if (!fixed[y][x] && k < 8 * words.length) { m[y][x] = (words[k >>> 3] >>> (7 - (k & 7))) & 1; k++; }
    }
  }
  // the mask that leaves the fewest patterns a reader would stumble on
  const flip = mask => { for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (!fixed[y][x] && QR_MASKS[mask](x, y) === 0) m[y][x] ^= 1; };
  const penalty = () => {
    let p = 0, dark = 0;
    for (const line of [...m, ...m.map((_, x) => m.map(r => r[x]))]) {
      const s = line.join("");
      for (const run of s.match(/0+|1+/g)) if (run.length >= 5) p += run.length - 2;
      for (let i = 0; i + 11 <= size; i++) { const w = s.slice(i, i + 11); if (w === "10111010000" || w === "00001011101") p += 40; }
    }
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
      dark += m[y][x];
      if (x && y && m[y][x] === m[y][x - 1] && m[y][x] === m[y - 1][x] && m[y][x] === m[y - 1][x - 1]) p += 3;
    }
    return p + 10 * Math.floor(Math.abs(20 * dark - 10 * size * size) / (size * size));
  };
  let best = 0, least = Infinity;
  for (let mask = 0; mask < 8; mask++) { flip(mask); format(mask); const p = penalty(); if (p < least) { least = p; best = mask; } flip(mask); }
  flip(best); format(best);
  return m;
}
