// Waveform: a full-track overview and a scrolling zoom lane, drawn from the 150-points-a-second, three-band
// (low / mid / high) analysis data. Overrides drawWave() from app.js. Bass is the blue-violet core, mids are amber,
// highs are the bright ice-white edge, so you can read the kick, the vocal and the hats at a glance.
const WV = { id: null, src: null, n: 0, pk: null, lo: null, mi: null, hi: null, cen: null, clo: 0, chi: 1, fine: false, cache: null, hover: null, pos: 0, dirty: true, frame: 0,
  zoomOn: true, mini: false, win: 12, style: "rgb" };
const WV_ORDER = ["rgb", "ember", "prism", "aurora", "neon", "mono", "sunset", "ocean", "forest", "lava", "candy", "cyber", "gold", "rose", "thermal", "spectrum", "mint", "violet", "copper", "glacier", "infrared"];
try { WV.zoomOn = localStorage.getItem("bp_wavezoom") !== "off"; WV.mini = localStorage.getItem("bp_dockmini") === "on"; const st = localStorage.getItem("bp_wavestyle2"); if (WV_ORDER.includes(st)) WV.style = st; } catch (e) { }
const WV_STYLES = { rgb: tx("wv.style.rgb"), ember: tx("wv.style.ember"), prism: tx("wv.style.prism"), aurora: tx("wv.style.aurora"), neon: tx("wv.style.neon"), mono: tx("wv.style.mono"), sunset: tx("wv.style.sunset"), ocean: tx("wv.style.ocean"), forest: tx("wv.style.forest"), lava: tx("wv.style.lava"), candy: tx("wv.style.candy"), cyber: tx("wv.style.cyber"), gold: tx("wv.style.gold"), rose: tx("wv.style.rose"), thermal: tx("wv.style.thermal"), spectrum: tx("wv.style.spectrum"), mint: tx("wv.style.mint"), violet: tx("wv.style.violet"), copper: tx("wv.style.copper"), glacier: tx("wv.style.glacier"), infrared: tx("wv.style.infrared") };

// ---- data: the finest source available. 8-bit bands (Rekordbox's own 3-band data, or SpinList's) beat the 3-bit colour waveform.
const wvB64 = s => { const b = atob(s), n = b.length, u = new Uint8Array(n); for (let i = 0; i < n; i++) u[i] = b.charCodeAt(i); return u; };
function wvNorm(a) {                                  // scale a band so its 99th percentile is 1 (keeps the shape, ignores freak peaks)
  const o = new Float32Array(a.length), hist = new Uint32Array(2048); let mx = 0, cnt = 0;
  for (let i = 0; i < a.length; i++) if (a[i] > mx) mx = a[i];
  for (let i = 0; i < a.length; i++) if (a[i] > 0) { hist[Math.min(2047, Math.floor(a[i] / (mx || 1) * 2047))]++; cnt++; }
  let acc = 0, bin = 2047; for (let i = 0; i < 2048; i++) { acc += hist[i]; if (acc >= cnt * .99) { bin = i; break; } }
  const ref = Math.max(1e-9, (bin + 1) / 2048 * mx);                     // 99th percentile from a histogram: no sorting needed
  for (let i = 0; i < a.length; i++) o[i] = Math.min(1.3, a[i] / (ref || 1));
  return o;
}
function wvLoad(d) {
  const key = (d.waveb ? "b" : d.wave7 ? "7" : d.wave5 ? "5" : d.wave ? "w" : "-") + (d.waveb || d.wave7 || d.wave5 || d.wave || "").length;
  if (WV.id === d.id && WV.src === key) return;
  WV.id = d.id; WV.src = key; WV.cache = null; WV.n = 0; WV.hover = null; WV.pos = 0; WV.fine = false; WV.raw5 = null;
  if (d.wave5) { const c = wvB64(d.wave5), m = c.length >> 1; WV.raw5 = new Uint16Array(m); for (let i = 0; i < m; i++) WV.raw5[i] = (c[2 * i] << 8) | c[2 * i + 1]; }       // the colours exactly as Rekordbox stored them
  let pk, lo, mi, hi;
  if (d.waveb) {                                      // SpinList's own bands: peak, low, mid, high
    const b = wvB64(d.waveb), n = b.length >> 2; pk = new Float32Array(n); lo = new Float32Array(n); mi = new Float32Array(n); hi = new Float32Array(n);
    for (let i = 0; i < n; i++) { pk[i] = b[4 * i] / 255; lo[i] = b[4 * i + 1]; mi[i] = b[4 * i + 2]; hi[i] = b[4 * i + 3]; }
    lo = wvNorm(lo); mi = wvNorm(mi); hi = wvNorm(hi); WV.fine = true;
  } else if (d.wave7) {                               // Rekordbox PWV7: low, mid, high, 8 bits each; the height comes from the colour waveform if it is there
    const b = wvB64(d.wave7), n = Math.floor(b.length / 3); lo = new Float32Array(n); mi = new Float32Array(n); hi = new Float32Array(n); pk = new Float32Array(n);
    for (let i = 0; i < n; i++) { lo[i] = b[3 * i]; mi[i] = b[3 * i + 1]; hi[i] = b[3 * i + 2]; }
    lo = wvNorm(lo); mi = wvNorm(mi); hi = wvNorm(hi); WV.fine = true;
    if (d.wave5) { const c = wvB64(d.wave5), m = Math.min(n, c.length >> 1); for (let i = 0; i < m; i++) pk[i] = (((c[2 * i] << 8) | c[2 * i + 1]) >> 2 & 31) / 31; }
    else for (let i = 0; i < n; i++) pk[i] = Math.min(1, (lo[i] + mi[i] + hi[i]) / 2.2);
  } else if (d.wave5) {                               // 3-bit colour waveform (150 a second)
    const b = wvB64(d.wave5), n = b.length >> 1; pk = new Float32Array(n); lo = new Float32Array(n); mi = new Float32Array(n); hi = new Float32Array(n);
    for (let i = 0; i < n; i++) { const v = (b[2 * i] << 8) | b[2 * i + 1]; lo[i] = ((v >> 13) & 7) / 7; mi[i] = ((v >> 10) & 7) / 7; hi[i] = ((v >> 7) & 7) / 7; pk[i] = ((v >> 2) & 31) / 31; }
  } else if (d.wave) {                                // oldest 400-point preview
    const b = wvB64(d.wave), n = b.length; pk = new Float32Array(n); lo = new Float32Array(n); mi = new Float32Array(n); hi = new Float32Array(n);
    for (let i = 0; i < n; i++) { const w = (b[i] >> 5) / 7; pk[i] = (b[i] & 31) / 31; lo[i] = 1 - w; mi[i] = .6; hi[i] = w; }
  } else return;
  const n = pk.length, cen = new Float32Array(n), vals = [];
  for (let i = 0; i < n; i++) { const t = lo[i] + mi[i] + hi[i]; cen[i] = t > 1e-6 ? (mi[i] * .5 + hi[i]) / t : 0; if (lo[i] > .12 && pk[i] > .1) vals.push(cen[i]); }
  vals.sort((p, q) => p - q);
  WV.n = n; WV.pk = pk; WV.lo = lo; WV.mi = mi; WV.hi = hi; WV.cen = cen;
  WV.clo = vals.length ? vals[Math.floor(vals.length * .05)] : 0; WV.chi = vals.length ? vals[Math.floor(vals.length * .95)] : 1; WV.cmed = vals.length ? vals[Math.floor(vals.length * .5)] : .3;   // this track's own range, so the palette is always fully used
  if (WV.chi - WV.clo < .1) { const m = (WV.chi + WV.clo) / 2; WV.clo = m - .05; WV.chi = m + .05; }
}
const wvRate = () => WV.n && S.detail && S.detail.duration ? WV.n / S.detail.duration : 150;
function wvSize(cv) {
  const dpr = devicePixelRatio || 1, w = Math.max(2, Math.round(cv.clientWidth * dpr)), h = Math.max(2, Math.round(cv.clientHeight * dpr));
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; WV.cache = null; }
  return dpr;
}

// ---- palettes: the colour follows the spectral balance of the sound, from bass-heavy (0) to bright and airy (1)
const WV_PAL = {
  rgb: [[0, [255, 0, 0]], [.33, [255, 255, 0]], [.66, [0, 255, 0]], [1, [49, 49, 255]]],   // swatch only: "3-Band" is drawn by mmColumns (mmwave.js)
  ember: [[0, [255, 40, 110]], [.28, [255, 112, 64]], [.52, [255, 190, 50]], [.76, [120, 225, 170]], [1, [150, 225, 255]]],
  prism: [[0, [110, 60, 255]], [.22, [40, 130, 255]], [.42, [30, 225, 190]], [.6, [255, 200, 45]], [.8, [255, 85, 115]], [1, [255, 215, 238]]],
  aurora: [[0, [40, 70, 230]], [.25, [0, 170, 225]], [.5, [30, 230, 150]], [.75, [170, 240, 80]], [1, [245, 255, 190]]],
  neon: [[0, [255, 0, 140]], [.3, [165, 60, 255]], [.55, [0, 190, 255]], [.8, [0, 255, 190]], [1, [225, 255, 110]]],
  mono: [[0, [28, 78, 205]], [.5, [80, 165, 255]], [1, [235, 248, 255]]],
  sunset: [[0, [130, 60, 235]], [.3, [235, 60, 160]], [.6, [255, 130, 60]], [.85, [255, 200, 70]], [1, [255, 240, 190]]],
  ocean: [[0, [30, 90, 215]], [.3, [20, 160, 235]], [.6, [30, 215, 215]], [.85, [140, 240, 215]], [1, [235, 255, 250]]],
  forest: [[0, [30, 150, 90]], [.35, [60, 205, 100]], [.65, [170, 230, 70]], [1, [250, 245, 160]]],
  lava: [[0, [200, 25, 40]], [.3, [255, 70, 30]], [.6, [255, 150, 30]], [.85, [255, 215, 80]], [1, [255, 250, 215]]],
  candy: [[0, [255, 110, 185]], [.3, [195, 140, 255]], [.6, [110, 190, 255]], [.85, [120, 240, 200]], [1, [255, 245, 170]]],
  cyber: [[0, [40, 110, 255]], [.3, [150, 70, 255]], [.6, [255, 60, 190]], [.85, [255, 150, 90]], [1, [240, 255, 90]]],
  gold: [[0, [190, 120, 40]], [.35, [245, 175, 50]], [.7, [255, 220, 110]], [1, [255, 248, 215]]],
  rose: [[0, [190, 35, 85]], [.35, [245, 85, 130]], [.7, [255, 150, 170]], [1, [255, 232, 238]]],
  thermal: [[0, [95, 40, 200]], [.25, [200, 40, 140]], [.5, [250, 70, 60]], [.75, [255, 175, 40]], [1, [255, 250, 190]]],
  spectrum: [[0, [255, 60, 70]], [.17, [255, 150, 40]], [.34, [250, 225, 50]], [.5, [70, 220, 100]], [.67, [40, 200, 235]], [.84, [70, 110, 255]], [1, [175, 90, 250]]],
  mint: [[0, [20, 160, 150]], [.4, [60, 215, 175]], [.75, [150, 240, 195]], [1, [235, 255, 235]]],
  violet: [[0, [90, 70, 225]], [.35, [150, 90, 245]], [.7, [205, 150, 255]], [1, [245, 230, 255]]],
  copper: [[0, [175, 85, 45]], [.35, [225, 125, 65]], [.7, [250, 175, 120]], [1, [255, 232, 205]]],
  glacier: [[0, [30, 120, 180]], [.4, [60, 195, 215]], [.75, [170, 235, 240]], [1, [245, 255, 255]]],
  testgreen: [[0, [0, 255, 0]], [1, [0, 255, 0]]],                 // not in the picker: an unmistakable pattern for checking what a CDJ reads
  infrared: [[0, [175, 20, 55]], [.3, [235, 40, 45]], [.65, [255, 120, 50]], [1, [255, 235, 215]]],
};
function wvPal(style, t) {
  const P = WV_PAL[style]; t = Math.max(0, Math.min(1, t)); let i = 0; while (i < P.length - 2 && t > P[i + 1][0]) i++;
  const [p0, c0] = P[i], [p1, c1] = P[i + 1], u = (t - p0) / (p1 - p0);
  return [c0[0] + (c1[0] - c0[0]) * u, c0[1] + (c1[1] - c0[1]) * u, c0[2] + (c1[2] - c0[2]) * u];
}
// draw the data between tStart and tEnd (seconds) across [0,W), mirrored around the middle. Three things make it read clearly:
//  - a solid BODY (the sound's loudness, lightly smoothed) with a bright core,
//  - a faint PEAK halo around it, so every transient (kick, snare, hat) still pokes out crisply,
//  - a one-pixel EDGE line on the body, which gives the shape a definite outline.
// Every pixel column keeps its own colour, taken from the palette by that moment's spectral balance.
function wvColumns(ctx, W, H, tStart, tEnd, scale) {
  const rate = wvRate(), cy = H / 2, amp = H * .47 * scale, dpr = devicePixelRatio || 1;
  const PK = new Float32Array(W), TT = new Float32Array(W), LOUD = new Float32Array(W);
  for (let x = 0; x < W; x++) {
    const a = Math.floor((tStart + (tEnd - tStart) * x / W) * rate), b = Math.max(a + 1, Math.floor((tStart + (tEnd - tStart) * (x + 1) / W) * rate));
    if (b <= 0 || a >= WV.n) { TT[x] = -1; continue; }
    let pk = 0, lo = 0, mi = 0, hi = 0, cs = 0, cw = 0, spk = 0, slo = 0, smi = 0, shi = 0, cnt = 0;
    for (let i = Math.max(0, a); i < Math.min(WV.n, b); i++) {
      if (WV.pk[i] > pk) pk = WV.pk[i]; if (WV.lo[i] > lo) lo = WV.lo[i]; if (WV.mi[i] > mi) mi = WV.mi[i]; if (WV.hi[i] > hi) hi = WV.hi[i];
      spk += WV.pk[i]; slo += WV.lo[i]; smi += WV.mi[i]; shi += WV.hi[i]; cnt++;
      const w = WV.pk[i] + .05; cs += WV.cen[i] * w; cw += w;
    }
    if (pk <= 0 && lo + mi + hi <= 0) { TT[x] = -1; continue; }
    if (cnt > 3) {                                // dense columns (the full-track overview): blend the average with the peak so dynamics show
      const k = Math.min(.6, .12 * cnt / 3 + .2); pk = pk * (1 - k) * .55 + (spk / cnt) * (k + .45 * (1 - k)); pk = Math.min(1, Math.pow(pk, 1.3) * 1.15);
      lo = lo * .5 + (slo / cnt) * .5; mi = mi * .5 + (smi / cnt) * .5; hi = hi * .5 + (shi / cnt) * .5;
    }
    const loud = Math.min(1, Math.max(pk, Math.min(1, (lo * .9 + mi * .8 + hi) / 2.2)));
    PK[x] = loud; LOUD[x] = loud; TT[x] = cw ? .42 + (cs / cw - WV.cmed) / (WV.chi - WV.clo) * 1.35 : .3;     // the track's typical sound sits mid-palette; its extremes reach the ends
  }
  const r = cnt => Math.max(1, Math.round(cnt)), rad = r(dpr * (tEnd - tStart > 60 ? 1 : 1.2));       // body smoothing: a couple of pixels
  const BD = new Float32Array(W);
  for (let x = 0; x < W; x++) {
    let sum = 0, n = 0; for (let j = Math.max(0, x - rad); j <= Math.min(W - 1, x + rad); j++) { sum += PK[j]; n++; }
    BD[x] = Math.min(PK[x], (sum / n) * .92 + PK[x] * .08);                              // never taller than the peak
  }
  const px = Math.max(1, Math.round(dpr * .75)), line = (x, y0, h, st) => { ctx.fillStyle = st; ctx.fillRect(x, y0, 1, h); };
  for (let x = 0; x < W; x++) {
    if (TT[x] < 0) continue;
    const loud = LOUD[x], k = Math.min(1, .62 + .4 * loud), [r0, g0, b0] = wvPal(WV.style, TT[x]).map(v => v * k);
    const f = (m, al) => `rgba(${Math.min(255, Math.round(r0 * m))},${Math.min(255, Math.round(g0 * m))},${Math.min(255, Math.round(b0 * m))},${al})`;
    if (WV.quant) {                                  // what a CDJ draws: one flat colour per column, 3 bits per channel
      const top = Math.max(r0, g0, b0, 1), lv = 7 * (.62 + .38 * loud), q = c => Math.round(Math.min(7, c / top * lv)) * 255 / 7, A0 = Math.max(.8, PK[x] * amp);
      ctx.fillStyle = `rgb(${q(r0)},${q(g0)},${q(b0)})`; ctx.fillRect(x, cy - A0, 1, A0 * 2); continue;
    }
    const Ap = Math.max(.8, PK[x] * amp), Ab = Math.max(.8, Math.pow(BD[x], 1.12) * amp);
    ctx.fillStyle = f(.62, .55); ctx.fillRect(x, cy - Ap, 1, Ap * 2);                    // peak halo
    ctx.fillStyle = f(1, 1); ctx.fillRect(x, cy - Ab, 1, Ab * 2);                        // body
    ctx.fillStyle = f(1.22, 1); ctx.fillRect(x, cy - Ab * .5, 1, Ab);                    // bright core
    ctx.fillStyle = f(1.5, .95); ctx.fillRect(x, cy - Ab - px * .5, 1, px); ctx.fillRect(x, cy + Ab - px * .5, 1, px);   // crisp edge
  }
  ctx.fillStyle = "rgba(255,255,255,.10)"; ctx.fillRect(0, Math.round(cy), W, Math.max(1, Math.round(dpr * .5)));         // baseline anchors the shape
}
function wvGlow(ctx, W, H, strength) {            // soft halo: the finished image laid over itself, nudged a little in every direction
  if (!strength) return;
  const c = ctx.canvas, d = Math.max(2, Math.round(H * .03));
  ctx.save(); ctx.globalCompositeOperation = "lighter"; ctx.globalAlpha = strength;
  for (const [dx, dy] of [[-d, 0], [d, 0], [0, -d], [0, d]]) ctx.drawImage(c, dx, dy);
  ctx.restore();
}
function wvBeats(d) {                              // beat times in seconds inside the grid, or null
  const g = d.grid; if (!g || !g.bpm) return null; return { first: g.first_ms / 1000, beat: 60 / g.bpm, off: (g.bar_offset || 1) - 1 };
}
function wvFlag(ctx, x, H, c, dpr, label, hot) {
  ctx.fillStyle = col(c); ctx.fillRect(Math.round(x) - dpr, 0, 2 * dpr, H);
  if (hot) { ctx.font = `bold ${11 * dpr}px -apple-system,system-ui`; const fw = Math.max(16 * dpr, ctx.measureText(label).width + 8 * dpr); ctx.fillRect(Math.round(x) - dpr, 0, fw, 15 * dpr); ctx.fillStyle = "#000"; ctx.textBaseline = "top"; ctx.fillText(label, Math.round(x) + 3 * dpr, 2 * dpr); }
  else { ctx.beginPath(); ctx.moveTo(x - 5 * dpr, H); ctx.lineTo(x + 5 * dpr, H); ctx.lineTo(x, H - 8 * dpr); ctx.closePath(); ctx.fill(); }
}
const wvPos = () => S.detail && S.playing === S.detail.id ? trackNow() : WV.pos;

function wvOverview(d) {
  const cv = $("#wave"); if (!cv) return; cv.style.background = WV.style === "rgb" ? "#000" : "";
  const dpr = wvSize(cv), W = cv.width, H = cv.height, ctx = cv.getContext("2d"); ctx.clearRect(0, 0, W, H);
  if (!WV.n) { ctx.fillStyle = "#5c5c63"; ctx.font = `${13 * dpr}px -apple-system,system-ui`; ctx.textBaseline = "middle"; ctx.fillText(tx("wv.none.overview"), 14 * dpr, H / 2); return; }
  if (!WV.cache || WV.cache.w !== W || WV.cache.h !== H || WV.cache.id !== d.id || WV.cache.style !== WV.style) {
    const oc = document.createElement("canvas"); oc.width = W; oc.height = H; const o = oc.getContext("2d");
    if (WV.style === "rgb") mmColumns(o, W, H, 0, d.duration, mmBands(d), .98); else { wvColumns(o, W, H, 0, d.duration, 1); wvGlow(o, W, H, .07); }
    const bt = wvBeats(d);                        // phrase marks (every 16 beats) along the edges
    if (bt) { o.fillStyle = "rgba(255,255,255,.35)"; for (let k = 0; ; k += 16) { const t = bt.first + k * bt.beat; if (t > d.duration) break; if (t < 0) continue; const x = Math.round(t / d.duration * W); o.fillRect(x, 0, 1, 5 * dpr); o.fillRect(x, H - 5 * dpr, 1, 5 * dpr); } }
    WV.cache = { w: W, h: H, id: d.id, style: WV.style, canvas: oc };
  }
  const pos = wvPos(), px = Math.max(0, Math.min(W, pos / d.duration * W)), playing = S.playing === d.id;
  if (playing || WV.pos > 0) { ctx.globalAlpha = .38; ctx.drawImage(WV.cache.canvas, 0, 0); ctx.globalAlpha = 1; ctx.save(); ctx.beginPath(); ctx.rect(0, 0, px, H); ctx.clip(); ctx.drawImage(WV.cache.canvas, 0, 0); ctx.restore(); }
  else ctx.drawImage(WV.cache.canvas, 0, 0);
  d.cue_list.forEach(c => { const x = c.start_ms / 1000 / d.duration * W; if (c.kind !== "memory") wvFlag(ctx, x, H, c, dpr, "ABCDEFGHIJKLMNOP"[c.num - 1] || "", true); else wvFlag(ctx, x, H, c, dpr, "", false); });
  if (WV.hover != null) { const x = WV.hover * W; ctx.fillStyle = "rgba(255,255,255,.35)"; ctx.fillRect(Math.round(x), 0, dpr, H); const t = fmtT(WV.hover * d.duration); ctx.font = `600 ${11 * dpr}px -apple-system,system-ui`; const tw = ctx.measureText(t).width + 12 * dpr, bx = Math.min(W - tw - 2, Math.max(2, x - tw / 2)); ctx.fillStyle = "rgba(15,15,18,.88)"; ctx.fillRect(bx, H - 19 * dpr, tw, 17 * dpr); ctx.fillStyle = "#fff"; ctx.textBaseline = "middle"; ctx.fillText(t, bx + 6 * dpr, H - 10.5 * dpr); }
  if (playing || WV.pos > 0) {                    // playhead + time
    ctx.fillStyle = "#fff"; ctx.shadowColor = "rgba(255,255,255,.9)"; ctx.shadowBlur = 6 * dpr; ctx.fillRect(Math.round(px) - dpr, 0, 2 * dpr, H); ctx.shadowBlur = 0;
    ctx.font = `600 ${11 * dpr}px -apple-system,system-ui`; ctx.textBaseline = "top"; ctx.fillStyle = "rgba(0,0,0,.55)"; const tt = `${fmtT(pos)}  −${fmtT(Math.max(0, d.duration - pos))}`, tw = ctx.measureText(tt).width + 12 * dpr; ctx.fillRect(W - tw - 4 * dpr, 4 * dpr, tw, 17 * dpr); ctx.fillStyle = "#fff"; ctx.fillText(tt, W - tw + 2 * dpr, 7 * dpr);
  }
}

function wvZoom(d) {
  const cv = $("#wavez"); if (!cv) return; cv.style.background = WV.style === "rgb" ? "#000" : "";
  const dpr = wvSize(cv), W = cv.width, H = cv.height, ctx = cv.getContext("2d"); ctx.clearRect(0, 0, W, H);
  if (!WV.n) return;
  const pos = wvPos(), t0 = pos - WV.win / 2, t1 = pos + WV.win / 2;
  if (WV.style === "rgb") mmColumns(ctx, W, H, t0, t1, mmBands(d), .98); else { wvColumns(ctx, W, H, t0, t1, .92); wvGlow(ctx, W, H, .06); }
  const bt = wvBeats(d);
  if (bt) {                                        // beat grid: every beat faint, every downbeat bright with its bar number
    const k0 = Math.floor((t0 - bt.first) / bt.beat), k1 = Math.ceil((t1 - bt.first) / bt.beat);
    ctx.textBaseline = "top"; ctx.font = `600 ${10 * dpr}px -apple-system,system-ui`;
    for (let k = k0; k <= k1; k++) {
      const t = bt.first + k * bt.beat; if (t < 0 || t > d.duration) continue;
      const x = Math.round((t - t0) / WV.win * W), down = (((k + bt.off) % 4) + 4) % 4 === 0;
      ctx.fillStyle = down ? "rgba(255,255,255,.62)" : "rgba(255,255,255,.2)"; ctx.fillRect(x, down ? 0 : H * .72, dpr, down ? H : H * .28);
      if (down) { const bar = Math.floor((k + bt.off) / 4) + 1; if (bar % 4 === 1) { ctx.fillStyle = "rgba(255,255,255,.75)"; ctx.fillText(String(bar), x + 4 * dpr, H - 14 * dpr); } }
    }
  }
  d.cue_list.forEach(c => { const t = c.start_ms / 1000; if (t < t0 || t > t1) return; const x = (t - t0) / WV.win * W; if (c.kind !== "memory") wvFlag(ctx, x, H, c, dpr, ("ABCDEFGHIJKLMNOP"[c.num - 1] || "") + (cueName(c) ? " " + cueName(c) : ""), true); else wvFlag(ctx, x, H, c, dpr, "", false); });
  const x = W / 2; ctx.fillStyle = "#fff"; ctx.shadowColor = "rgba(255,255,255,.95)"; ctx.shadowBlur = 8 * dpr; ctx.fillRect(Math.round(x) - dpr, 0, 2 * dpr, H); ctx.shadowBlur = 0;
}

function drawWave() {                              // replaces the old drawing in app.js
  const d = S.detail; if (!d) return;
  wvLoad(d); const dock = $("#dock"); if (dock) { dock.classList.toggle("nozoom", !WV.zoomOn); dock.classList.toggle("mini", WV.mini); }
  const z = $("#wavez"); if (z) z.style.display = WV.zoomOn && !WV.mini ? "" : "none";
  const b = $("#dMini"); if (b) { b.textContent = WV.mini ? tx("wv.mini.expand") : tx("wv.mini.minimize"); b.title = WV.mini ? tx("wv.mini.expand_tip") : tx("wv.mini.minimize_tip"); }
  WV.dirty = true; wvFrame(true);
}
function wvFrame(force) {
  const d = S.detail; if (!d || !$("#wave")) return;
  const playing = S.playing === d.id && !$("#audio").paused;
  if (!force && !playing && !WV.dirty) return;
  WV.dirty = false; if (!playing && S.playing === d.id) WV.pos = wvPos();
  if (playing) WV.pos = wvPos();
  WV.frame++;
  if (force || !playing || WV.frame % 4 === 0) wvOverview(d);   // the overview barely moves, so it redraws less often while playing
  if (WV.zoomOn && !WV.mini) wvZoom(d);
}
function wvToggleMini() {                         // the player shrinks to one slim bar (title, play, overview) and stays that way
  WV.mini = !WV.mini; try { localStorage.setItem("bp_dockmini", WV.mini ? "on" : "off"); } catch (e) { } drawWave();
}
(function loop() { wvFrame(false); requestAnimationFrame(loop); })();
$("#audio").ontimeupdate = () => { WV.dirty = true; };
$("#audio").addEventListener("seeked", () => { WV.dirty = true; });
window.addEventListener("resize", () => { WV.cache = null; WV.dirty = true; });

// ---- interaction (delegated: the canvases are rebuilt whenever the dock re-renders)
document.addEventListener("mousemove", e => {
  const cv = e.target && e.target.id === "wave" ? e.target : null;
  if (cv) { const r = cv.getBoundingClientRect(); WV.hover = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)); WV.dirty = true; }
  else if (WV.hover != null) { WV.hover = null; WV.dirty = true; }
});
document.addEventListener("click", e => {
  if (!e.target || e.target.id !== "wavez" || !S.detail) return;
  const r = e.target.getBoundingClientRect(); seekTo(Math.max(0, wvPos() + ((e.clientX - r.left) / r.width - .5) * WV.win));
});
document.addEventListener("wheel", e => {         // scroll over the zoom lane to move through the track, ⌘/ctrl + scroll to change the zoom
  if (!e.target || e.target.id !== "wavez" || !S.detail) return; e.preventDefault();
  if (e.ctrlKey || e.metaKey) WV.win = Math.max(4, Math.min(40, WV.win * (e.deltaY > 0 ? 1.15 : .87)));
  else { const t = Math.max(0, Math.min(S.detail.duration, wvPos() + (e.deltaX || e.deltaY) / 100 * WV.win * .25)); if (S.playing === S.detail.id) seekTo(t); else WV.pos = t; }
  WV.dirty = true;
}, { passive: false });
document.addEventListener("keydown", e => {      // Z shows or hides the zoom lane
  if (e.key.toLowerCase() === "m" && !e.metaKey && !e.ctrlKey && !e.altKey && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && $("#modalBg").style.display !== "flex" && S.detail) { e.preventDefault(); wvToggleMini(); return; }
  if (e.key.toLowerCase() === "z" && !e.metaKey && !e.ctrlKey && !e.altKey && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && $("#modalBg").style.display !== "flex") {
    e.preventDefault(); WV.zoomOn = !WV.zoomOn; try { localStorage.setItem("bp_wavezoom", WV.zoomOn ? "on" : "off"); } catch (er) { } drawWave();
  }
});
function wvCycleStyle() {
  WV.style = WV_ORDER[(WV_ORDER.indexOf(WV.style) + 1) % WV_ORDER.length]; try { localStorage.setItem("bp_wavestyle2", WV.style); } catch (e) { }
  WV.cache = null; WV.dirty = true; const b = $("#dWaveStyle"); if (b) b.textContent = "◐ " + WV_STYLES[WV.style]; wvFrame(true); toast(tx("wv.style.toast", { name: WV_STYLES[WV.style] }), 1800);
}
document.addEventListener("keydown", e => {
  if (e.key.toLowerCase() === "w" && !e.metaKey && !e.ctrlKey && !e.altKey && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && $("#modalBg").style.display !== "flex") { e.preventDefault(); wvCycleStyle(); }
});
function wvSetStyle(st) { WV.style = st; try { localStorage.setItem("bp_wavestyle2", st); } catch (e) { } WV.cache = null; WV.dirty = true; const b = $("#dWaveStyle"); if (b) b.textContent = "◐ " + WV_STYLES[st]; wvFrame(true); }
const wvSwatch = st => `<span class="wsw" style="background:linear-gradient(90deg,${WV_PAL[st].map(([p, c]) => `rgb(${c[0]},${c[1]},${c[2]}) ${Math.round(p * 100)}%`).join(",")})"></span>`;
document.addEventListener("click", e => {
  const b = e.target && e.target.closest ? e.target.closest("#dWaveStyle") : null; if (!b) return; e.stopPropagation();
  const r = b.getBoundingClientRect();
  showMenu({ clientX: r.left, clientY: Math.max(10, r.top - 6 - WV_ORDER.length * 30) }, WV_ORDER.map(st => ({ label: `${wvSwatch(st)} ${WV_STYLES[st]}${WV.style === st ? " ✓" : ""}`, fn: () => wvSetStyle(st) })));
});

// ---- CDJ colourway preview (Send to USB): how the stick's waveform will look. key "" = Rekordbox's own colours, as stored.
function cdjPreview(cv, key) {
  if (!cv) return; const d = S.detail, ctx = cv.getContext("2d"), W = cv.width, H = cv.height; ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "#08090c"; ctx.fillRect(0, 0, W, H);
  if (!d) { ctx.fillStyle = "#6b7280"; ctx.font = "12px -apple-system,system-ui"; ctx.fillText(tx("wv.prev.select"), 12, H / 2 + 4); return; }
  wvLoad(d); if (!WV.n) { ctx.fillStyle = "#6b7280"; ctx.font = "12px -apple-system,system-ui"; ctx.fillText(tx("wv.prev.none"), 12, H / 2 + 4); return; }
  const t0 = Math.max(0, Math.min((d.duration || 60) - 10, (d.duration || 60) * .4)), t1 = t0 + 10;
  if (!key) {
    if (!WV.raw5) return; const rate = WV.raw5.length / (d.duration || 1), cy = H / 2;
    for (let x = 0; x < W; x++) {
      const a = Math.floor((t0 + (t1 - t0) * x / W) * rate), b = Math.max(a + 1, Math.floor((t0 + (t1 - t0) * (x + 1) / W) * rate)); let best = 0, e = 0;
      for (let i = a; i < b && i < WV.raw5.length; i++) { const h = (WV.raw5[i] >> 2) & 31; if (h >= best) { best = h; e = WV.raw5[i]; } }
      const A = Math.max(.8, best / 31 * H * .47); ctx.fillStyle = `rgb(${((e >> 13) & 7) * 255 / 7},${((e >> 10) & 7) * 255 / 7},${((e >> 7) & 7) * 255 / 7})`; ctx.fillRect(x, cy - A, 1, A * 2);
    }
    return;
  }
  const keep = WV.style; WV.style = key; WV.quant = true; try { wvColumns(ctx, W, H, t0, t1, 1); } finally { WV.quant = false; WV.style = keep; }
}
