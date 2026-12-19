// SpinList 1.1.0 library-view features (18 Oct 2026). Loaded after app.js / wave.js; wraps (never rewrites) their functions.
//  1. Key order: musical (Camelot wheel) or alphabetical. Right-click the Key column header, or Preferences.
//  2. CDJ preview: hear the selected track at another tempo (±6 / 10 / 16 % / WIDE, Master Tempo on or off) and/or key (±6 semitones)
//     before mixing it. Signalsmith Stretch (MIT, vendor/SignalsmithStretch.js, the same stretcher as the dev player), loaded only
//     when first used. Plain playback (tempo 0, key 0) stays on the normal <audio> player.
//  3. VU meter: RMS + peak for both channels, with peak hold, on whatever the preview plays.
//  4. Waveform zoom for placing grids: zoom lane from 0.25 s to 60 s (⌘/ctrl-scroll, or − / + buttons), the real audio drawn sample-
//     accurately below 4 s (/api/peaks), the grid drawn beat by beat (tempo changes included), and grid tools: nudge, set beat 1,
//     tempo, ½ / ×2, shift-drag to move the grid, undo.
//  5. Status bar with Report bug; Preferences (⌘,) with Report bug.
//  6. window.spinlistScript for the AppleScript commands (app_build/Scripting.swift).
"use strict";

// ---------------------------------------------------------------- settings
const PAR = (() => {
  const get = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } };
  return { keySort: get("bp_keysort", "musical"), range: +get("bp_pv_range", "10"), mt: get("bp_pv_mt", "on") === "on" };
})();
const parSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { } };

// ---------------------------------------------------------------- 1. key order
const KEY_ALPHA = k => k ? kstd(k).replace(/m$/, " m") : "￿";
const KEY_MUSICAL = k => k ? parseInt(k) * 2 + (/B$/i.test(k) ? 1 : 0) : 99;
const _computeList = computeList;
computeList = function () {
  const L = _computeList.apply(this, arguments);
  if (S.sort.k === "key" && PAR.keySort === "alpha" && !(S.view.type === "pl" && !S.userSorted)) {
    const d = S.sort.d;
    L.sort((a, b) => COLLATE(KEY_ALPHA(a.key), KEY_ALPHA(b.key)) * d || a.id - b.id);
  }
  return L;
};
function parKeyHeader() {
  const th = document.querySelector('.th[data-k="key"]'); if (!th || th.dataset.par) return;
  th.dataset.par = "1";
  th.title = tx(PAR.keySort === "alpha" ? "par.key.title_alpha" : "par.key.title_musical");
  th.addEventListener("contextmenu", e => {
    e.preventDefault();
    showMenu(e, [
      { label: (PAR.keySort === "musical" ? "✓ " : "") + tx("par.key.menu_musical"), fn: () => parKeySort("musical") },
      { label: (PAR.keySort === "alpha" ? "✓ " : "") + tx("par.key.menu_alpha"), fn: () => parKeySort("alpha") },
    ]);
  });
}
function parKeySort(mode) {
  PAR.keySort = mode; parSet("bp_keysort", mode);
  S.userSorted = true; S.sort = { k: "key", d: 1 }; render();
  toast(tx(mode === "alpha" ? "par.key.sorted_alpha" : "par.key.sorted_musical"));
}

// ---------------------------------------------------------------- list shown (startup measurement) + header hooks
const _renderGrid = renderGrid;
renderGrid = function () {
  const r = _renderGrid.apply(this, arguments);
  parKeyHeader();
  if (!window.__spinlistListShown && S.tracks.length && document.querySelector("#rows .row")) {
    window.__spinlistListShown = performance.now();
    try { performance.mark("spinlist-list-shown"); } catch (e) { }
  }
  return r;
};

// ---------------------------------------------------------------- 2 + 3. CDJ preview engine and meter
const PV = { rate: 1, semis: 0, ctx: null, out: null, an: null, node: null, nodeP: null, id: null, loading: null, dur: 0, lead: 0,
  playing: false, t0In: 0, t0Ctx: 0, media: null, meter: { rms: [-90, -90], pk: [-90, -90], hold: [-90, -90], holdT: [0, 0] } };
window.__spinlistPV = PV;                               // for diagnostics (read-only use)
const pvActive = () => Math.abs(PV.rate - 1) > 1e-6 || PV.semis !== 0;
const pvPitch = () => PV.semis + (PAR.mt ? 0 : 12 * Math.log2(PV.rate));     // Master Tempo off: tempo changes the pitch, as on a CDJ

function pvCtx() {
  if (!PV.ctx) {
    try {
      PV.ctx = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: "playback" });
      PV.out = PV.ctx.createGain();
      const sp = PV.ctx.createChannelSplitter(2);
      PV.an = [PV.ctx.createAnalyser(), PV.ctx.createAnalyser()];
      PV.an.forEach((a, i) => { a.fftSize = 2048; sp.connect(a, i); });
      PV.out.connect(sp); PV.out.connect(PV.ctx.destination);
    } catch (e) { PV.ctx = null; return null; }
  }
  if (PV.ctx.state !== "running") PV.ctx.resume().catch(() => { });
  return PV.ctx;
}
// the meter on normal playback: the <audio> element is routed through the same context, but only once that context is running
// (a suspended context would silence it)
function pvAttachMedia() {
  if (PV.media || !PV.ctx) return;
  const go = () => { if (PV.media || PV.ctx.state !== "running") return; try { PV.media = PV.ctx.createMediaElementSource(audio); PV.media.connect(PV.out); } catch (e) { } };
  if (PV.ctx.state === "running") go(); else PV.ctx.resume().then(go).catch(() => { });
}
function pvLoadLib() {
  if (window.SignalsmithStretch) return Promise.resolve();
  return new Promise((ok, bad) => { const s = document.createElement("script"); s.src = "/static/vendor/SignalsmithStretch.js"; s.onload = ok; s.onerror = bad; document.head.appendChild(s); });
}
async function pvNode() {
  if (PV.node) return PV.node;
  if (!PV.nodeP) PV.nodeP = (async () => {
    await pvLoadLib();
    const n = await window.SignalsmithStretch(PV.ctx);
    n.connect(PV.out);
    n.setUpdateInterval(0.05, t => { PV.t0In = t; PV.t0Ctx = PV.ctx.currentTime; });
    PV.node = n; return n;
  })();
  return PV.nodeP;
}
async function pvLoad(id) {
  if (PV.id === id && !PV.loading) return;
  if (PV.loading && PV.loadingId === id) return PV.loading;
  PV.loadingId = id;
  PV.loading = (async () => {
    const node = await pvNode();
    toast(tx("par.pv.loading"), 1500);
    const buf = await fetch(`/api/audio/${id}`).then(r => r.arrayBuffer());
    const ab = await PV.ctx.decodeAudioData(buf);
    node.dropBuffers();
    const ch = [0, 1].map(c => ab.getChannelData(Math.min(c, ab.numberOfChannels - 1)).slice());
    await node.addBuffers(ch, ch.map(a => a.buffer));                   // moved to the audio thread, not copied again
    PV.id = id; PV.dur = ab.duration; PV.lead = (S.detail && S.detail.id === id ? S.detail.lead_ms || 0 : 0) / 1000;
  })();
  try { await PV.loading; } finally { PV.loading = null; }
}
const pvNow = () => PV.playing ? PV.t0In + (PV.ctx.currentTime - PV.t0Ctx) * PV.rate : PV.t0In;
async function pvPlay(id, t) {
  if (!pvCtx()) return toast(tx("par.pv.no_ctx"));
  if (!audio.paused) audio.pause();
  S.playing = id; S.offset = 0; paintRows();
  try { await pvLoad(id); } catch (e) { toast(tx("par.pv.load_fail")); return; }
  const node = PV.node, at = Math.max(0, t - PV.lead);
  node.schedule({ active: true, input: at, rate: PV.rate, semitones: pvPitch() });
  PV.t0In = at; PV.t0Ctx = PV.ctx.currentTime; PV.playing = true;
  if (!S.detail || S.detail.id !== id) selectTrack(id);
  pvUi();
}
function pvPause() {
  if (!PV.node || !PV.playing) return;
  PV.t0In = pvNow(); PV.playing = false; PV.node.stop(); pvUi(); paintRows();
}
function pvRetune() {                                   // tempo or key changed
  if (PV.playing && PV.node) { PV.t0In = pvNow(); PV.t0Ctx = PV.ctx.currentTime; PV.node.schedule({ rate: PV.rate, semitones: pvPitch() }); }
  const was = S.playing && S.detail && S.playing === S.detail.id;
  if (pvActive() && was && !audio.paused) { const pos = trackNow(); pvPlay(S.detail.id, pos); }                  // normal playback -> preview
  else if (!pvActive() && PV.playing) { const pos = PV.t0In + PV.lead; pvPause(); S.offset = 0; _playTrack(S.playing, Math.max(pos, .001)); } // back to normal
  pvUi();
}
const _playTrack = playTrack;
playTrack = function (id, t = 0) {
  if (pvCtx()) pvAttachMedia();                         // inside the click / key press, so the context may start
  if (!pvActive()) { if (PV.playing) pvPause(); return _playTrack(id, t); }
  if (PV.playing && S.playing === id && !t) { pvPause(); return; }
  const from = t || (S.playing === id ? (PV.id === id ? PV.t0In + PV.lead : trackNow()) : 0);
  pvPlay(id, from);
};
const _seekTo = seekTo;
seekTo = function (sec) {
  if (pvActive() && S.detail) { pvPlay(S.detail.id, sec); return; }
  return _seekTo(sec);
};
const _renderDockPlay = renderDockPlay;
renderDockPlay = function () {
  _renderDockPlay();
  const b = $("#dPlay"); if (b && pvActive() && S.detail) b.textContent = (PV.playing && S.playing === S.detail.id ? "❚❚" : "▶") + " " + tx("par.pv.preview");
};

// the playhead: while the preview plays, the track time comes from the stretcher (app.js's trackNow() = S.offset + audio time + lead)
(function pvLoop() {
  if (PV.playing && S.playing) {
    const now = pvNow();
    if (now >= PV.dur - .05) { pvPause(); S.playing = null; paintRows(); }
    else { S.offset = now + PV.lead - audio.currentTime - leadOf(S.playing); if (typeof WV !== "undefined") WV.dirty = true; }
  }
  pvMeterDraw();
  requestAnimationFrame(pvLoop);
})();

// ---- meter: RMS (300 ms) and true sample peak per channel, peak hold 1.5 s, -48..0 dBFS
const PV_BUF = new Float32Array(2048);
function pvMeterDraw() {
  const cv = document.getElementById("pvMeter"); if (!cv) return;
  const m = PV.meter, live = PV.an && (PV.playing || (PV.media && !audio.paused)), now = performance.now();
  for (let c = 0; c < 2; c++) {
    let rms = -90, pk = -90;
    if (live) {
      PV.an[c].getFloatTimeDomainData(PV_BUF);
      let s = 0, p = 0; for (let i = 0; i < PV_BUF.length; i++) { const v = PV_BUF[i]; s += v * v; const a = v < 0 ? -v : v; if (a > p) p = a; }
      rms = 10 * Math.log10(s / PV_BUF.length + 1e-12); pk = 20 * Math.log10(p + 1e-9);
    }
    m.rms[c] = rms > m.rms[c] ? m.rms[c] * .6 + rms * .4 : m.rms[c] * .9 + rms * .1;           // fast up, slower down
    m.pk[c] = Math.max(pk, m.pk[c] - 1.2);
    if (pk >= m.hold[c] || now - m.holdT[c] > 1500) { m.hold[c] = pk; m.holdT[c] = now; }
  }
  const dpr = devicePixelRatio || 1, W = Math.round(cv.clientWidth * dpr), H = Math.round(cv.clientHeight * dpr);
  if (!W || !H) return;
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  const g = cv.getContext("2d"); g.clearRect(0, 0, W, H);
  const x = db => Math.max(0, Math.min(1, (db + 48) / 48)) * W, bh = H / 2 - dpr;
  for (let c = 0; c < 2; c++) {
    const y = c * (bh + 2 * dpr);
    g.fillStyle = "rgba(255,255,255,.07)"; g.fillRect(0, y, W, bh);
    const r = x(m.rms[c]);
    const grd = g.createLinearGradient(0, 0, W, 0); grd.addColorStop(0, "#1aa3ff"); grd.addColorStop(.8, "#1aa3ff"); grd.addColorStop(.92, "#fbbf24"); grd.addColorStop(1, "#f87171");
    g.fillStyle = grd; g.fillRect(0, y, r, bh);
    g.fillStyle = "rgba(255,255,255,.45)"; g.fillRect(0, y + bh * .35, x(m.pk[c]), bh * .3);                 // peak (thin)
    g.fillStyle = m.hold[c] > -.5 ? "#f87171" : "#fff"; g.fillRect(Math.max(0, x(m.hold[c]) - dpr), y, 2 * dpr, bh);   // held peak
  }
  const t = document.getElementById("pvMeterTxt");
  if (t) t.textContent = live ? tx("par.pv.meter_live", { pk: Math.max(m.hold[0], m.hold[1]).toFixed(1), rms: Math.max(m.rms[0], m.rms[1]).toFixed(1) }) : tx("par.pv.meter_idle");
}

// ---- the strip under the waveform: tempo, Master Tempo, key, meter, zoom and grid tools
const pvKeyAfter = k => { if (!k || !PV.semis && PAR.mt) return k; const st = Math.round(pvPitch()); if (!st) return k; const n = parseInt(k), ab = k.slice(-1); return ((((n - 1 + 7 * st) % 12) + 12) % 12 + 1) + ab; };
function pvUi() {
  const d = S.detail, st = document.getElementById("pvStrip"); if (!st || !d) return;
  const pct = (PV.rate - 1) * 100, bpm = d.bpm ? d.bpm * PV.rate : 0;
  st.querySelector("#pvTempo").value = pct.toFixed(2);
  st.querySelector("#pvTempoTxt").textContent = `${pct >= 0 ? "+" : "−"}${Math.abs(pct).toFixed(2)} %`;
  st.querySelector("#pvBpm").textContent = bpm ? bpm.toFixed(2) : "—";
  st.querySelector("#pvMT").classList.toggle("on", PAR.mt);
  st.querySelector("#pvKeyTxt").innerHTML = `${PV.semis > 0 ? "+" : ""}${PV.semis} st`;
  const nk = pvKeyAfter(d.key); st.querySelector("#pvKeyNow").innerHTML = nk ? keyChip(nk) : "";
  st.querySelector("#pvReset").disabled = !pvActive();
  st.classList.toggle("active", pvActive());
  renderDockPlay();
}
function pvStrip() {
  const d = S.detail, cues = document.querySelector("#dock .cues"); if (!d || !cues || document.getElementById("pvStrip")) return;
  const el = document.createElement("div"); el.id = "pvStrip"; el.className = "pv-strip";
  const R = PAR.range;
  el.innerHTML = `
    <div class="pv-grp" title="${esc(tx("par.pv.tempo_title"))}">
      <span class="pv-lab">${tx("par.pv.tempo")}</span><input id="pvTempo" type="range" min="${-R}" max="${R}" step="0.02" value="0"><span id="pvTempoTxt" class="pv-num">+0.00 %</span>
      <span class="pv-num"><b id="pvBpm">—</b> BPM</span>
      <button id="pvMT" class="pv-key" title="${esc(tx("par.pv.mt_title"))}">MT</button></div>
    <div class="pv-grp" title="${esc(tx("par.pv.key_title"))}">
      <span class="pv-lab">${tx("par.pv.key")}</span><button id="pvKeyDn" class="pv-key">−</button><span id="pvKeyTxt" class="pv-num">0 st</span><button id="pvKeyUp" class="pv-key">+</button><span id="pvKeyNow"></span>
      <button id="pvReset" class="pv-key" title="${esc(tx("par.pv.reset_title"))}">${tx("common.reset")}</button></div>
    <div class="pv-grp pv-meter" title="${esc(tx("par.pv.meter_title"))}"><canvas id="pvMeter"></canvas><span id="pvMeterTxt" class="pv-num">${tx("par.pv.meter_idle")}</span></div>
    <div class="pv-grp pv-grid" title="${esc(tx("par.pv.grid_title"))}">
      <span class="pv-lab">${tx("par.pv.zoom")}</span><button id="gzOut" class="pv-key">−</button><span id="gzTxt" class="pv-num"></span><button id="gzIn" class="pv-key">+</button>
      <span class="pv-lab">${tx("par.pv.grid")}</span><button class="pv-key" data-nudge="-10" title="${esc(tx("par.pv.earlier10"))}">«</button><button class="pv-key" data-nudge="-1" title="${esc(tx("par.pv.earlier1"))}">‹</button><button class="pv-key" data-nudge="1" title="${esc(tx("par.pv.later1"))}">›</button><button class="pv-key" data-nudge="10" title="${esc(tx("par.pv.later10"))}">»</button>
      <button id="gSet1" class="pv-key" title="${esc(tx("par.pv.set1_title"))}">${tx("par.pv.set1")}</button>
      <input id="gBpm" type="text" inputmode="decimal" title="${esc(tx("par.pv.bpm_title"))}">
      <button id="gHalf" class="pv-key" title="${esc(tx("par.pv.half_title"))}">½</button><button id="gDbl" class="pv-key" title="${esc(tx("par.pv.double_title"))}">×2</button>
      <button id="gUndo" class="pv-key" title="${esc(tx("par.pv.undo_title"))}">${tx("common.undo")}</button></div>`;
  cues.after(el);
  const t = el.querySelector("#pvTempo");
  t.oninput = () => { let v = +t.value; if (Math.abs(v) < .06) v = 0; PV.rate = 1 + v / 100; pvRetune(); };
  t.ondblclick = () => { PV.rate = 1; pvRetune(); };
  el.querySelector("#pvMT").onclick = () => { PAR.mt = !PAR.mt; parSet("bp_pv_mt", PAR.mt ? "on" : "off"); pvRetune(); };
  el.querySelector("#pvKeyDn").onclick = () => { PV.semis = Math.max(-6, PV.semis - 1); pvRetune(); };
  el.querySelector("#pvKeyUp").onclick = () => { PV.semis = Math.min(6, PV.semis + 1); pvRetune(); };
  el.querySelector("#pvReset").onclick = () => { PV.rate = 1; PV.semis = 0; pvRetune(); };
  el.querySelector("#gzIn").onclick = () => gzSet(WV.win / 1.6);
  el.querySelector("#gzOut").onclick = () => gzSet(WV.win * 1.6);
  el.querySelectorAll("[data-nudge]").forEach(b => b.onclick = () => gEdit({ op: "shift", value: +b.dataset.nudge }));
  el.querySelector("#gSet1").onclick = () => gEdit({ op: "downbeat", at_ms: wvPos() * 1000 });
  el.querySelector("#gHalf").onclick = () => gEdit({ op: "half", at_ms: wvPos() * 1000 });
  el.querySelector("#gDbl").onclick = () => gEdit({ op: "double", at_ms: wvPos() * 1000 });
  el.querySelector("#gUndo").onclick = () => gEdit({ op: "revert" });
  const gb = el.querySelector("#gBpm");
  gb.onkeydown = e => { if (e.key === "Enter") { const v = parseFloat(gb.value.replace(",", ".")); if (v) gEdit({ op: "bpm", value: v, at_ms: wvPos() * 1000 }); gb.blur(); } };
  pvUi(); gzUi(); gLoad(d.id);
}
const _renderDock = renderDock;
renderDock = function () {
  const r = _renderDock.apply(this, arguments);
  pvStrip();
  return r;
};

// ---------------------------------------------------------------- 4. zoom + grid
const GZ = { beats: null, id: null, per: null, edited: false, peaks: null, peaksKey: "", pending: false, drag: null };
function gzSet(w) { WV.win = Math.max(.25, Math.min(60, w)); WV.dirty = true; gzUi(); GZ.peaks = null; }
function gzUi() { const t = document.getElementById("gzTxt"); if (t) t.textContent = WV.win < 1 ? `${Math.round(WV.win * 1000)} ms` : `${WV.win < 10 ? WV.win.toFixed(1) : Math.round(WV.win)} s`; }
async function gLoad(id) {
  GZ.beats = null; GZ.id = id; GZ.peaks = null;
  try {
    const g = await call("GET", "beats/" + id);
    if (GZ.id !== id || g.error) return;
    GZ.beats = g.beats_ms.map(v => v / 1000); GZ.per = g.beat_bpms; GZ.bp = g.downbeat_phase; GZ.edited = g.edited; GZ.variable = g.variable;
    const gb = document.getElementById("gBpm"); if (gb && !gb.matches(":focus")) gb.value = g.variable ? tx("par.grid.varies") : (+g.bpm).toFixed(2).replace(/\.?0+$/, "");
    const u = document.getElementById("gUndo"); if (u) u.disabled = !g.edited;
    const h = document.querySelector("#dock .cues .hint");
    if (h && g.variable) { const p = g.beat_bpms.filter((v, i, a) => i > 0 && i < a.length - 1); h.textContent = tx("par.grid.follows", { lo: Math.min(...p).toFixed(2), hi: Math.max(...p).toFixed(2) }); }
    WV.dirty = true;
  } catch (e) { }
}
async function gEdit(body) {
  const d = S.detail; if (!d) return;
  try {
    const g = await call("POST", "grid/" + d.id, body);
    if (g.error) return toast(txs(g, "error"), 4000);
    const was = WV.pos;
    S.detail = await call("GET", "track/" + d.id);
    const t = S.byId.get(d.id); if (t) t.bpm = S.detail.bpm;
    renderDock(); WV.pos = was; renderGrid(true);
    toast(body.op === "revert" ? tx("par.grid.reverted") : body.op === "shift" ? tx("par.grid.moved", { v: `${body.value > 0 ? "+" : ""}${body.value}` }) : tx("par.grid.updated"), 1400);
  } catch (e) { toast(e.message, 4000); }
}
// the beat grid in the zoom lane, from the stored beats (draws tempo changes correctly); the 150-a-second bands are replaced by the
// real audio below 4 s
const _wvBeats = wvBeats;
const _wvZoom = wvZoom;
wvZoom = function (d) {
  const mine = GZ.beats && GZ.id === d.id;
  if (mine) wvBeats = () => null;
  try { _wvZoom(d); } finally { if (mine) wvBeats = _wvBeats; }
  if (!mine) return;
  const cv = $("#wavez"); if (!cv || !WV.n) return;
  const ctx = cv.getContext("2d"), W = cv.width, H = cv.height, dpr = devicePixelRatio || 1;
  const pos = wvPos(), t0 = pos - WV.win / 2, t1 = pos + WV.win / 2;
  if (WV.win <= 4) gzFine(ctx, W, H, d, t0, t1, dpr);
  const B = GZ.beats; let i = Math.max(0, gzIndex(t0) - 1);
  ctx.textBaseline = "top"; ctx.font = `600 ${10 * dpr}px -apple-system,system-ui`;
  for (; i < B.length && B[i] <= t1; i++) {
    if (B[i] < t0) continue;
    const x = Math.round((B[i] - t0) / WV.win * W), lab = (((i - GZ.bp) % 4) + 4) % 4 + 1, down = lab === 1;
    ctx.fillStyle = down ? "rgba(255,255,255,.7)" : "rgba(255,255,255,.28)";
    ctx.fillRect(x, down ? 0 : H * .62, dpr, down ? H : H * .38);
    if (down) { const bar = Math.floor((i - GZ.bp) / 4) + 1; if (bar % 4 === 1 || WV.win < 12) { ctx.fillStyle = "rgba(255,255,255,.8)"; ctx.fillText(String(bar), x + 4 * dpr, H - 14 * dpr); } }
    if (WV.win <= 8 && GZ.per && GZ.variable && (i === 0 || Math.abs(GZ.per[i] - GZ.per[i - 1]) > .05)) { ctx.fillStyle = "#fbbf24"; ctx.fillText(GZ.per[i].toFixed(2), x + 4 * dpr, 3 * dpr); }
  }
  if (GZ.drag) { ctx.fillStyle = "rgba(26,163,255,.9)"; ctx.fillText(`${GZ.drag.ms > 0 ? "+" : ""}${GZ.drag.ms.toFixed(1)} ms`, 6 * dpr, 4 * dpr); }
  const x = W / 2; ctx.fillStyle = "#fff"; ctx.fillRect(Math.round(x) - dpr, 0, 2 * dpr, H);
};
function gzIndex(t) { const B = GZ.beats; let lo = 0, hi = B.length; while (lo < hi) { const m = (lo + hi) >> 1; if (B[m] < t) lo = m + 1; else hi = m; } return lo; }
function gzFine(ctx, W, H, d, t0, t1, dpr) {
  const span = t1 - t0, key = `${d.id}`;
  const P = GZ.peaks;
  if (!P || P.id !== d.id || t0 < P.t0 || t1 > P.t1 || Math.abs(P.span - span) / span > .3) {
    if (!GZ.pending) {
      GZ.pending = true;
      const a = t0 - span, b = t1 + span, n = Math.min(4096, Math.round(W * 3));
      call("GET", `peaks/${d.id}?t0=${a.toFixed(4)}&t1=${b.toFixed(4)}&n=${n}`).then(r => {
        GZ.pending = false; if (r.error || !S.detail || S.detail.id !== d.id) return;
        const raw = Uint8Array.from(atob(r.data), c => c.charCodeAt(0)), v = new Int8Array(raw.buffer);
        GZ.peaks = { id: d.id, t0: r.t0, t1: r.t1, n: r.n, v, span }; WV.dirty = true;
      }).catch(() => { GZ.pending = false; });
    }
    if (!P || P.id !== d.id) return;
  }
  ctx.save(); ctx.fillStyle = "rgba(0,0,0,.55)"; ctx.fillRect(0, 0, W, H);
  const cy = H / 2, amp = H * .46, per = (P.t1 - P.t0) / P.n;
  ctx.fillStyle = "rgba(160,215,255,.95)";
  for (let x = 0; x < W; x++) {
    const ta = t0 + span * x / W, tb = t0 + span * (x + 1) / W;
    let ia = Math.floor((ta - P.t0) / per), ib = Math.max(ia + 1, Math.floor((tb - P.t0) / per));
    if (ib <= 0 || ia >= P.n) continue;
    let lo = 0, hi = 0;
    for (let i = Math.max(0, ia); i < Math.min(P.n, ib); i++) { const a = P.v[2 * i], b = P.v[2 * i + 1]; if (a < lo) lo = a; if (b > hi) hi = b; }
    const y0 = cy - hi / 127 * amp, y1 = cy - lo / 127 * amp;
    ctx.fillRect(x, y0, 1, Math.max(dpr * .6, y1 - y0));
  }
  ctx.restore();
}
// ⌘ / ctrl + scroll zooms (0.25 s - 60 s) before wave.js's own handler (4 - 40 s); shift-drag moves the grid
document.addEventListener("wheel", e => {
  if (!e.target || e.target.id !== "wavez" || !S.detail || !(e.ctrlKey || e.metaKey)) return;
  e.preventDefault(); e.stopImmediatePropagation(); gzSet(WV.win * (e.deltaY > 0 ? 1.15 : .87));
}, { passive: false, capture: true });
document.addEventListener("mousedown", e => {
  if (!e.target || e.target.id !== "wavez" || !e.shiftKey || !GZ.beats) return;
  e.preventDefault(); e.stopImmediatePropagation();
  const r = e.target.getBoundingClientRect(); GZ.drag = { x0: e.clientX, w: r.width, ms: 0 };
}, true);
document.addEventListener("mousemove", e => { if (GZ.drag) { GZ.drag.ms = (e.clientX - GZ.drag.x0) / GZ.drag.w * WV.win * 1000; WV.dirty = true; } });
document.addEventListener("mouseup", e => {
  if (!GZ.drag) return; const ms = Math.round(GZ.drag.ms * 10) / 10; GZ.drag = null; WV.dirty = true;
  if (Math.abs(ms) >= .5) gEdit({ op: "shift", value: ms });
});
document.addEventListener("click", e => { if (e.target && e.target.id === "wavez" && e.shiftKey) { e.stopImmediatePropagation(); } }, true);
document.addEventListener("keydown", e => {
  if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || $("#modalBg").style.display === "flex" || !S.detail) return;
  if ((e.key === "=" || e.key === "+") && !e.metaKey && !e.ctrlKey) { e.preventDefault(); gzSet(WV.win / 1.6); }
  else if (e.key === "-" && !e.metaKey && !e.ctrlKey) { e.preventDefault(); gzSet(WV.win * 1.6); }
});

// ---------------------------------------------------------------- 5. status bar, Report bug, Preferences
function parStatus() {
  if (document.getElementById("slStatus")) return;
  const f = document.createElement("footer"); f.id = "slStatus";
  f.innerHTML = `<span id="slStatusL"></span><span class="spacer"></span><button class="ghost" id="slPrefs" title="${esc(tx("par.status.prefs_title"))}">${tx("par.status.prefs")}</button><button class="ghost" id="slBug" title="${esc(tx("par.status.bug_title"))}">${tx("par.status.bug")}</button>`;
  document.getElementById("app").appendChild(f);
  f.querySelector("#slBug").onclick = () => bugDialog();
  f.querySelector("#slPrefs").onclick = () => prefsDialog();
}
function parStatusText() {
  const el = document.getElementById("slStatusL"); if (!el || !S.tracks) return;
  const live = S.tracks.length - S.tracks.reduce((a, t) => a + (t.missing ? 1 : 0), 0), un = S.tracks.reduce((a, t) => a + (!t.missing && (!t.analyzed || !t.bpm) ? 1 : 0), 0);
  const txt = `${tx("par.status.tracks", { n: live })}${un ? ` · ${tx("par.status.need", { n: fmtN(un) })}` : ""} · SpinList ${S.version || ""}`;
  if (el.textContent !== txt) el.textContent = txt;
}
setInterval(parStatusText, 2000);
function prefsDialog() {
  openModal(`<div class="mh">${tx("par.prefs.title")}</div><div class="body">
    <div class="rule"><b style="min-width:160px">${tx("lang.label")}</b>${I18N.pickerHtml("langSel")}</div>
    ${I18N.lang !== "en" ? `<div class="rule"><a id="pfTrans" style="color:var(--accent);font-size:13px" href="mailto:support@clubplugins.com?subject=${encodeURIComponent(I18N.lang === "nl" ? "SpinList vertaling" : I18N.lang === "it" ? "SpinList traduzione" : "SpinList traducción")}&body=${encodeURIComponent(tx("par.prefs.translation_mail_body", { v: S.version || "" }))}">${tx("par.prefs.translation_link")}</a></div>` : ""}
    <div class="rule"><b style="min-width:160px">${tx("par.prefs.key_order")}</b><div class="seg" id="pfKey"><button data-v="musical" class="${PAR.keySort === "musical" ? "on" : ""}">${tx("par.prefs.key_musical")}</button><button data-v="alpha" class="${PAR.keySort === "alpha" ? "on" : ""}">${tx("par.prefs.key_alpha")}</button></div></div>
    <div class="rule"><b style="min-width:160px">${tx("par.prefs.range")}</b><div class="seg" id="pfRange">${[6, 10, 16, 50].map(v => `<button data-v="${v}" class="${PAR.range === v ? "on" : ""}">${v === 50 ? "WIDE" : "±" + v + " %"}</button>`).join("")}</div></div>
    <div class="rule"><b style="min-width:160px">Master Tempo</b><div class="seg" id="pfMT"><button data-v="on" class="${PAR.mt ? "on" : ""}">${tx("par.prefs.mt_on")}</button><button data-v="off" class="${PAR.mt ? "" : "on"}">${tx("par.prefs.mt_off")}</button></div></div>
    <div class="rule" style="margin-top:18px"><b style="min-width:160px">${tx("par.prefs.problems")}</b><button id="pfBug">${tx("par.prefs.report")}</button><span class="hint">SpinList ${esc(S.version || "")}</span></div>
  </div><div class="mf"><button class="primary" id="pfClose">${tx("common.done")}</button></div>`);
  I18N.bindPicker("langSel");
  const seg = (id, fn) => document.querySelectorAll(`#${id} button`).forEach(b => b.onclick = () => { document.querySelectorAll(`#${id} button`).forEach(x => x.classList.toggle("on", x === b)); fn(b.dataset.v); });
  seg("pfKey", v => { PAR.keySort = v; parSet("bp_keysort", v); render(); });
  seg("pfRange", v => { PAR.range = +v; parSet("bp_pv_range", v); const s = document.getElementById("pvStrip"); if (s) { s.remove(); pvStrip(); } });
  seg("pfMT", v => { PAR.mt = v === "on"; parSet("bp_pv_mt", v); pvRetune(); });
  $("#pfBug").onclick = () => bugDialog();
  $("#pfClose").onclick = closeModal;
}
function bugDialog() {
  openModal(`<div class="mh">${tx("par.bug.title")}</div><div class="body bug-form">
    <label>${tx("par.bug.what")}<textarea id="bgWhat" rows="3" placeholder="${esc(tx("par.bug.what_ph"))}"></textarea></label>
    <label>${tx("par.bug.expected")}<textarea id="bgExp" rows="2"></textarea></label>
    <label>${tx("par.bug.steps")}<textarea id="bgSteps" rows="3" placeholder="1. …  2. …  3. …"></textarea></label>
    <label class="bug-row"><input type="checkbox" id="bgDiag" checked> ${tx("par.bug.diag")}</label>
    <label>${tx("par.bug.email")}<input type="text" id="bgMail" placeholder="${esc(tx("par.bug.email_ph"))}"></label>
    <div class="hint" id="bgNote">${tx("par.bug.note")}</div>
  </div><div class="mf"><button id="bgCancel">${tx("common.cancel")}</button><button class="primary" id="bgSend">${tx("par.bug.send")}</button></div>`);
  $("#bgCancel").onclick = closeModal;
  $("#bgSend").onclick = async () => {
    const body = { what: $("#bgWhat").value, expected: $("#bgExp").value, steps: $("#bgSteps").value, diagnostics: $("#bgDiag").checked, email: $("#bgMail").value };
    try {
      const r = await call("POST", "bugreport", body);
      if (r.error) return toast(txs(r, "error"), 4000);
      try { await navigator.clipboard.writeText(r.text); } catch (e) { }
      const em = r.support_email || "";
      if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(em) && !/YOUR-/i.test(em)) {
        const max = 1800, txt = r.text.length > max ? r.text.slice(0, max) + "\n\n" + tx("par.bug.full_clip") : r.text;
        window.open("mailto:" + em + "?subject=" + encodeURIComponent(r.subject) + "&body=" + encodeURIComponent(txt));
        closeModal(); toast(tx("par.bug.sent_mail"), 6000);
      } else { closeModal(); toast(tx("par.bug.saved"), 6000); }
    } catch (e) { toast(e.message, 5000); }
  };
  setTimeout(() => $("#bgWhat") && $("#bgWhat").focus(), 50);
}
document.addEventListener("keydown", e => { if (e.key === "," && (e.metaKey || e.ctrlKey)) { e.preventDefault(); prefsDialog(); } });

// ---------------------------------------------------------------- 6. AppleScript bridge (app_build/Scripting.swift)
window.spinlistScript = {
  search(q) {
    q = String(q || "");
    if (S.view.type !== "all" && q) S.view = { type: "all" };
    const i = $("#q"); i.value = q; S.q = q; render();
    return S.list.length;
  },
  openTrack(q) {
    q = String(q || "").trim(); const ql = q.toLowerCase();
    let t = /^\d+$/.test(q) ? S.byId.get(+q) : null;
    const live = S.tracks.filter(x => !x.missing);
    t = t || live.find(x => (x.title || "").toLowerCase() === ql) || live.find(x => `${x.artist} - ${x.title}`.toLowerCase() === ql)
      || live.find(x => `${x.artist} ${x.title}`.toLowerCase().includes(ql));
    if (!t) return "error:No track matches “" + q + "”.";
    S.view = { type: "all" }; S.q = ""; $("#q").value = ""; S.sel = new Set([t.id]);
    selectTrack(t.id).then(() => { render(); const i = S.list.findIndex(x => x.id === t.id); if (i >= 0) $("#grid").scrollTop = Math.max(0, i * ROW - 120); });
    return `${t.artist || ""} - ${t.title || ""}`;
  },
};

parStatus();
// release switches: show what this build has on (GET /api/features, routes_analysis.py)
call("GET", "features").then(f => { document.documentElement.classList.toggle("f-link", !!f.link_export); }).catch(() => { });
