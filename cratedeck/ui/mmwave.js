// "3-Band" waveform, drawn the way a 3-band meter draws one: on black, one solid mirrored column per pixel, as tall as the true
// peak level (linear, full scale = full height, no normalising), coloured by the balance of the low / mid / high bands:
// low = red, mid = green, high = blue, mixed in proportion to each band's loudness (bass alone is red, bass + mids yellow,
// everything at once near white). Data: the 150-a-second 3-band detail (PWV7 in ANLZ0000.2EX, low < 250 Hz <= mid < 2.5 kHz <= high),
// turned back into full-scale levels with the curve analyze.B3_DETAIL writes it with.
const MM_COL = { lo: [255, 0, 0], mi: [0, 255, 0], hi: [49, 49, 255] };
const MM_FIT = [[99.1, .85], [81.1, .80], [165.8, 1.70]];          // analyze.B3_DETAIL: value = c * level ** g
// The meter colours by each band's loudness (RMS); the stored data are band PEAKS, which over-weight spiky mids and highs. Measured on
// three library tracks (ids 4055, 2872, 4048), band RMS = stored peak x 1 / 0.6 / 0.6 for low / mid / high, steady across tracks.
const MM_GAIN = [.8, .6, .6];                         // low 1 -> .8 (14 Oct): the red was a touch over-dominant in drops
const MM_EDGE = .5;                                   // body opacity at its outer edge (1 at the centre line): the outer edge is mostly bass peaks
const MM_LAYER = [[MM_COL.mi, .25], [MM_COL.hi, .35]];  // mids and highs drawn again over the body at their own levels, added as light
const MM_CACHE = new Map();
function mmB64(s) { const b = atob(s), n = b.length, u = new Uint8Array(n); for (let i = 0; i < n; i++) u[i] = b.charCodeAt(i); return u; }
function mmBands(t) {                                 // { n, rate, pk, lo, mi, hi } in full-scale units, or null
  if (!t) return null;
  const src = t.wave7 || t.wave5 || t.wave || "", key = t.id + ":" + (t.wave7 ? "7" : t.wave5 ? "5" : "w") + src.length;
  if (MM_CACHE.has(key)) return MM_CACHE.get(key);
  let r = null;
  if (t.wave7) {
    const b = mmB64(t.wave7), n = Math.floor(b.length / 3), L = [0, 1, 2].map(() => new Float32Array(n)), pk = new Float32Array(n);
    const inv = MM_FIT.map(([c, g]) => { const T = new Float32Array(128); for (let v = 1; v < 128; v++) T[v] = Math.pow(v / c, 1 / g); return T; });
    for (let i = 0; i < n; i++) { let m = 0; for (let k = 0; k < 3; k++) { const v = inv[k][b[3 * i + k] & 127]; L[k][i] = v; if (v > m) m = v; } pk[i] = m; }   // the loudest band is the peak (measured: median 1.00x)
    r = { n, rate: 150, pk, lo: L[0], mi: L[1], hi: L[2] };
  } else if (t.wave5) {                               // only the CDJ colour waveform: 3-bit bands, 5-bit height
    const b = mmB64(t.wave5), n = b.length >> 1, pk = new Float32Array(n), lo = new Float32Array(n), mi = new Float32Array(n), hi = new Float32Array(n);
    for (let i = 0; i < n; i++) { const v = (b[2 * i] << 8) | b[2 * i + 1]; pk[i] = ((v >> 2) & 31) / 31; lo[i] = ((v >> 13) & 7) / 7; mi[i] = ((v >> 10) & 7) / 7; hi[i] = ((v >> 7) & 7) / 7; }
    r = { n, rate: 150, pk, lo, mi, hi };
  } else if (t.wave) {                                // oldest 400-point preview: height only
    const b = mmB64(t.wave), n = b.length, pk = new Float32Array(n), lo = new Float32Array(n), z = new Float32Array(n);
    for (let i = 0; i < n; i++) { pk[i] = (b[i] & 31) / 31; lo[i] = 1; }
    r = { n, rate: n / Math.max(1, t.duration || 1), pk, lo, mi: z, hi: z };
  }
  if (MM_CACHE.size > 8) MM_CACHE.delete(MM_CACHE.keys().next().value);
  MM_CACHE.set(key, r);
  return r;
}
function mmRGB(l, m, h) {                             // band loudness -> colour: the band colours mixed in proportion, brightest channel full
  l *= MM_GAIN[0]; m *= MM_GAIN[1]; h *= MM_GAIN[2];
  const c = [0, 1, 2].map(k => l * MM_COL.lo[k] + m * MM_COL.mi[k] + h * MM_COL.hi[k]), top = Math.max(c[0], c[1], c[2]);
  return top > 0 ? c.map(v => Math.round(v / top * 255)) : [172, 192, 222];
}
// draw seconds t0..t1 of the bands across [0, W), mirrored around the middle; scale = height of full scale as a share of the half-height.
// Three passes, so you can see where each part sits in the mix:
//  1. the body: one column per pixel at the true peak, in the band-balance colour, fading from solid at the centre to MM_EDGE at the edge;
//  2. the mids, then the highs, as their own mirrored shapes at their own levels, added as light over the body with the same fade,
//     so a drop shows its green / blue core inside the red instead of one flat colour.
const MM_OFF = new Map();                             // one offscreen buffer per size (deck lane, overview, dock), reused every frame
function mmColumns(g, W, H, t0, t1, B, scale) {
  if (!B) return;
  const cy = H / 2, A = cy * (scale || .98), spp = (t1 - t0) / W;
  const key = W + "x" + H; let off = MM_OFF.get(key);
  if (!off) { if (MM_OFF.size > 6) MM_OFF.clear(); off = document.createElement("canvas"); off.width = W; off.height = H; MM_OFF.set(key, off); }
  const o = off.getContext("2d"); o.globalCompositeOperation = "source-over"; o.clearRect(0, 0, W, H);
  const MID = new Float32Array(W), HIGH = new Float32Array(W);
  let last = "";
  for (let x = 0; x < W; x++) {
    const a = Math.floor((t0 + x * spp) * B.rate), b = Math.max(a + 1, Math.floor((t0 + (x + 1) * spp) * B.rate));
    if (b <= 0 || a >= B.n) continue;
    let p = 0, l = 0, m = 0, h = 0, k = 0, mp = 0, hp = 0;   // height: the column's peak; colour: each band's RMS over the column
    for (let i = Math.max(0, a), e = Math.min(B.n, b); i < e; i++) {
      if (B.pk[i] > p) p = B.pk[i]; l += B.lo[i] * B.lo[i]; m += B.mi[i] * B.mi[i]; h += B.hi[i] * B.hi[i]; k++;
      if (B.mi[i] > mp) mp = B.mi[i]; if (B.hi[i] > hp) hp = B.hi[i];
    }
    if (p <= 0) continue;
    MID[x] = Math.min(p, mp) * A; HIGH[x] = Math.min(p, hp) * A;
    const c = mmRGB(Math.sqrt(l / k), Math.sqrt(m / k), Math.sqrt(h / k)), st = `rgb(${c[0]},${c[1]},${c[2]})`, y = Math.max(.5, Math.min(1, p) * A);
    if (st !== last) { o.fillStyle = st; last = st; }
    o.fillRect(x, cy - y, 1, 2 * y);
  }
  const fade = (ctx, a0, a1) => {                    // vertical gradient: a1 at the centre line, a0 at the top and bottom
    const gr = ctx.createLinearGradient(0, cy - A, 0, cy + A);
    gr.addColorStop(0, `rgba(0,0,0,${a0})`); gr.addColorStop(.5, `rgba(0,0,0,${a1})`); gr.addColorStop(1, `rgba(0,0,0,${a0})`);
    return gr;
  };
  o.globalCompositeOperation = "destination-in"; o.fillStyle = fade(o, MM_EDGE, 1); o.fillRect(0, 0, W, H);
  o.globalCompositeOperation = "source-over";
  g.drawImage(off, 0, 0);
  g.save(); g.globalCompositeOperation = "lighter";
  for (const [arr, [col, al]] of [[MID, MM_LAYER[0]], [HIGH, MM_LAYER[1]]]) {
    const gr = g.createLinearGradient(0, cy - A, 0, cy + A), rgb = col.join(",");
    gr.addColorStop(0, `rgba(${rgb},${al * .25})`); gr.addColorStop(.5, `rgba(${rgb},${al})`); gr.addColorStop(1, `rgba(${rgb},${al * .25})`);
    g.fillStyle = gr; g.beginPath();
    for (let x = 0; x < W; x++) if (arr[x] > .5) g.rect(x, cy - arr[x], 1, 2 * arr[x]);
    g.fill();
  }
  g.restore();
}
