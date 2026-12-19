"use strict";
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
async function call(method, path, body) {
  const r = await fetch("/api/" + path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  const j = await r.json();
  if (j && j.error) { const e = new Error(txs(j, "error")); e.data = j; throw e; }       // a coded engine error shows in the chosen language; no code: the English text
  return j;
}
const S = {
  cdjDrop3: (() => { try { return !!localStorage.getItem("bp_cdj_drop3"); } catch (e) { return false; } })(),
  cdjColor: (() => { try { return localStorage.getItem("bp_cdj_colorway") || ""; } catch (e) { return ""; } })(),
  tracks: [], byId: new Map(), playlists: [], volumes: [], view: { type: "all" }, notOn: {}, sel: new Set(), anchor: null,
  q: "", filt: { harm: false, bpm: false, star: false, hideMissing: true }, sort: { k: "date_added", d: -1 }, userSorted: false,
  playing: null, detail: null, offset: 0, dupes: null, list: [], trans: [], transKey: "", health: null,
};
const HOT = { 1: "#ff0017", 2: "#00c4ff", 3: "#33ff00", 4: "#4d00ff", 5: "#00ff30", 6: "#ff5e00", 7: "#0000ff", 8: "#ffe800" };
const COLORS = ["", "#ff7fbf", "#ff5252", "#ff9f43", "#ffd93d", "#3ddc84", "#3dd6d0", "#4d8dff", "#a06bff"];
const CNAME = [tx("common.none"), tx("app.color.pink"), tx("app.color.red"), tx("app.color.orange"), tx("app.color.yellow"), tx("app.color.green"), tx("app.color.aqua"), tx("app.color.blue"), tx("app.color.purple")];
const COLS = [
  ["", "34px", null], ["", "22px", null], [tx("app.col.title"), "minmax(160px,1.7fr)", "title"], [tx("app.col.artist"), "minmax(120px,1.2fr)", "artist"],
  [tx("app.col.bpm"), "62px", "bpm"], [tx("app.col.key"), "58px", "key"], [tx("app.col.time"), "54px", "duration"], [tx("app.col.energy"), "92px", "energy"],
  [tx("app.col.genre"), "minmax(80px,.9fr)", "genre"], [tx("app.col.rating"), "84px", "rating"], [tx("app.col.cues"), "44px", "cues"], [tx("app.col.added"), "86px", "date_added"], [tx("app.col.mix"), "150px", null],
];
// one collator for every sort: x.localeCompare(y, locale, options) builds a new one per comparison (3.8 s to sort 38,000 tracks; 1.1.0)
const COLLATE = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" }).compare;
const mixMode = () => S.view.type === "pl" && !S.userSorted;
const cols = () => mixMode() ? COLS : COLS.slice(0, -1);
const tpl = () => cols().map(c => c[1]).join(" ");
let ROW = 44;                       // row height in px; the LD-1 look (deck.js) uses denser rows

// ---------------------------------------------------------------- utils
// Every count or size the person sees (tracks, songs, playlists, cues, files, progress "1,204 / 2,817") goes through fmtN: always with
// thousands separators, the same everywhere (18 Oct 2026). Not for BPM, keys, years, ms, %, dB, ports or versions.
const fmtN = n => I18N.nf(n);                                      // the chosen language's separators (English: 1,204; Spanish: 1,204 too)
const fmtT = s => { s = Math.round(s || 0); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
const fmtTot = s => { const h = Math.floor(s / 3600), m = Math.round(s % 3600 / 60); return h ? tx("app.fmt.hm", { h: fmtN(h), m }) : tx("app.fmt.m", { m }); };
function keyChip(k) {
  if (!k) return '<span class="dim">—</span>';
  const n = parseInt(k), a = k.endsWith("A");
  return `<span class="key" style="--h:${(n - 1) * 30 + (a ? 0 : 8)}" title="${esc(kalt(k))}">${esc(kfmt(k))}</span>`;
}
function toast(msg, ms = 2600) {
  const t = $("#toast"); t.textContent = msg; t.style.display = "block";
  clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", ms);
}
function keyDist(a, b) {
  if (!a || !b) return 9;
  const na = parseInt(a), nb = parseInt(b), s = Math.min((na - nb + 12) % 12, (nb - na + 12) % 12);
  return a.slice(-1) === b.slice(-1) ? s : (s <= 1 ? s + 1 : s + 2);
}
const compat = (a, b) => keyDist(a, b) <= 1 && (a.slice(-1) === b.slice(-1) || parseInt(a) === parseInt(b));

// ---------------------------------------------------------------- data
async function load(keepView = true) {
  S.license = await call("GET", "license").catch(() => null);
  const d = await call("GET", "library");
  S.tracks = d.tracks; S.playlists = d.playlists; S.version = d.version;
  S.byId = new Map(S.tracks.map(t => [t.id, t]));
  const pl = S.playlists.find(p => p.id === S.view.id);
  if (S.view.type === "pl" && !pl) S.view = { type: "all" };
  S.notOn = {};
  if (S.view.type === "notonstick") await loadNotOn(S.view.vol);
  render();
}
// the songs behind "N tracks not on your stick": in the library, not on this drive (same rules as Export all new tracks)
async function loadNotOn(vol) {
  try { const r = await call("POST", "newtracks/ids", { target: vol }); S.notOn[vol] = { ids: r.ids }; if ((S.volumes.find(v => v.has_pioneer) || {}).path === vol) S.newCount = r.ids.length; }
  catch (e) { S.notOn[vol] = { ids: [] }; if (e.data && e.data.restore_backup) offerRestore(vol, e.message, e.data.restore_backup, () => load()); else toast(e.message, 5000); }
}
async function refreshVolumes() {
  try { S.volumes = await call("GET", "volumes"); renderSide(); if (typeof renderLibHead === "function") renderLibHead(); } catch (e) { }
}

// ---------------------------------------------------------------- list computation
function baseList() {
  const v = S.view;
  if (v.type === "usb") return [];
  if (v.type === "health" || v.type === "purchases" || v.type === "grid") return [];
  if (v.type === "pl") {
    const p = S.playlists.find(p => p.id === v.id);
    return (p ? p.tracks : []).map(i => S.byId.get(i)).filter(Boolean);
  }
  let L = S.tracks;
  if (v.type === "recent") L = [...L].filter(t => !t.missing).sort((a, b) => (b.date_added || "").localeCompare(a.date_added || "")).slice(0, 200);
  else if (v.type === "unanalyzed") L = L.filter(t => !t.missing && (!t.analyzed || !t.bpm));
  else if (v.type === "missing") L = L.filter(t => t.missing);
  else if (v.type === "noenergy") L = L.filter(t => !t.missing && !t.energy);
  else if (v.type === "noplaylist") { const used = new Set(); S.playlists.filter(p => !p.is_folder && !p.smart).forEach(p => p.tracks.forEach(i => used.add(i))); L = L.filter(t => !t.missing && !used.has(t.id)); }
  else if (v.type === "dupes") L = S.dupes ? S.dupes.flat().map(x => S.byId.get(x.id)).filter(Boolean) : [];
  else if (v.type === "tag") L = L.filter(t => (t.tags || []).includes(v.tag));
  else if (v.type === "notonstick") L = ((S.notOn[v.vol] || {}).ids || []).map(i => S.byId.get(i)).filter(Boolean);
  else if (S.filt.hideMissing) L = L.filter(t => !t.missing);
  return L;
}
function computeList() {
  let L = baseList();
  let q = S.q.trim().toLowerCase();
  if (q && typeof searchOps === "function") { const o = searchOps(q); q = o.rest; if (o.active) L = L.filter(o.test); }   // bpm:124-128 key:8A e:7+ r:0 genre:house ...
  if (q) {
    const toks = q.split(/\s+/);
    L = L.filter(t => { const h = (t.title + " " + t.artist + " " + t.album + " " + t.genre + " " + t.label + " " + t.remixer + " " + (t.key || "") + " " + kstd(t.key) + " " + (t.tags || []).join(" ") + " " + t.comment).toLowerCase(); return toks.every(x => h.includes(x)); });
  }
  const ref = S.detail && S.byId.get(S.detail.id);
  if (S.filt.harm && ref) L = L.filter(t => t.id === ref.id || (t.key && ref.key && compat(ref.key, t.key)));
  if (S.filt.bpm && ref && ref.bpm) L = L.filter(t => t.bpm && [1, 2, .5].some(m => Math.abs(t.bpm * m - ref.bpm) / ref.bpm <= .06));
  if (S.filt.star) L = L.filter(t => t.rating >= 3);
  const inPl = S.view.type === "pl" && !S.userSorted;
  if (!inPl) {
    const { k, d } = S.sort;
    L = [...L].sort((a, b) => {
      let x = a[k], y = b[k];
      if (k === "key") { x = x ? parseInt(x) * 2 + (x.endsWith("B") ? 1 : 0) : 99; y = y ? parseInt(y) * 2 + (y.endsWith("B") ? 1 : 0) : 99; }
      if (typeof x === "string") return (k === "date_added" ? (x < (y || "") ? -1 : x > (y || "") ? 1 : 0) : COLLATE(x, y || "")) * d;   // ISO dates: plain order, no collator
      return ((x || 0) - (y || 0)) * d || (a.id - b.id);
    });
  }
  S.list = L;
  scheduleTrans();
  return L;
}

// ---------------------------------------------------------------- rendering
function render() { renderSide(); renderChips(); renderToolbar(); renderGrid(true); renderDock(); if (typeof renderBrowser === "function") renderBrowser(); if (typeof renderLibHead === "function") renderLibHead(); }

function renderChips() {
  const hasRef = !!S.detail;
  $("#fchips").innerHTML = [
    ["harm", tx("app.chip.harmonic"), hasRef], ["bpm", tx("app.chip.bpm"), hasRef], ["star", tx("app.chip.star"), true], ["hideMissing", tx("app.chip.hide_missing"), true],
  ].map(([k, l, en]) => `<button class="chip ${S.filt[k] ? "on" : ""}" data-f="${k}" ${en ? "" : "disabled"} title="${k === "harm" ? esc(tx("app.chip.harmonic_tip")) : ""}">${l}</button>`).join("");
  document.querySelectorAll("#fchips .chip").forEach(b => b.onclick = () => { S.filt[b.dataset.f] = !S.filt[b.dataset.f]; render(); });
}

function navItem(icon, label, count, view, extra = "") {
  const on = S.view.type === view.type && S.view.id === view.id && S.view.tag === view.tag && S.view.vol === view.vol;
  return `<div class="nav ${on ? "on" : ""} ${extra}" data-view='${JSON.stringify(view)}' ${view.type === "pl" ? `data-pl="${view.id}" draggable="false"` : ""}><span class="ic">${icon}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(label)}</span>${count != null ? `<span class="n">${fmtN(count)}</span>` : ""}</div>`;
}
function renderSide() {
  const T = S.tracks, live = T.filter(t => !t.missing);
  const un = live.filter(t => !t.analyzed || !t.bpm).length, miss = T.length - live.length, ne = live.filter(t => !t.energy).length;
  let h = `<h4>${tx("app.side.library")}</h4>`;
  h += `<div class="nav ${S.view.type === "health" ? "on" : ""}" data-view='{"type":"health"}'><span class="ic">♥</span><b style="color:var(--text)">${tx("app.side.health")}</b><span class="n" id="hScore">${S.health ? S.health.score : ""}</span></div>`;
  h += navItem("♫", tx("app.side.all"), live.length, { type: "all" });
  h += navItem("✦", tx("app.side.recent"), null, { type: "recent" });
  h += navItem("◔", tx("app.side.unanalyzed"), un, { type: "unanalyzed" });
  if (ne) h += navItem("⚡", tx("app.side.noenergy"), ne, { type: "noenergy" });
  h += navItem("⧉", tx("app.side.dupes"), null, { type: "dupes" });
  h += navItem("♩", tx("app.side.grid"), S.gridProblems || null, { type: "grid" });
  h += navItem("⬇", tx("app.side.purchases"), S.purch ? S.purch.counts.missing + S.purch.counts.other_mix : null, { type: "purchases" });
  if (miss) h += navItem("⚠", tx("app.side.missing"), miss, { type: "missing" });
  h += `<h4>${tx("app.side.playlists")} <span><button class="ghost" id="newSmart" title="${esc(tx("app.side.new_smart"))}">⚙</button><button class="ghost" id="newPl" title="${esc(tx("app.side.new_pl"))}">+</button></span></h4>`;
  const kids = pid => S.playlists.filter(p => (p.parent_id || 0) === pid).sort((a, b) => a.seq - b.seq);
  const walk = (pid, depth) => kids(pid).map(p => {
    const row = navItem(p.is_folder ? "▸" : p.smart ? "⚙" : "≡", p.name, p.is_folder ? null : p.tracks.length, { type: "pl", id: p.id }, depth ? "indent" : "");
    return row + (p.is_folder ? walk(p.id, depth + 1) : "");
  }).join("");
  h += walk(0, 0) || `<div class="hint" style="padding:6px 10px">${esc(tx("app.side.no_playlists"))}</div>`;
  const tags = {}; T.forEach(t => (t.tags || []).forEach(g => tags[g] = (tags[g] || 0) + 1));
  if (Object.keys(tags).length) { h += `<h4>${tx("app.side.tags")}</h4>` + Object.entries(tags).sort().map(([g, n]) => navItem("#", g, n, { type: "tag", tag: g })).join(""); }
  h += `<h4>${tx("app.side.usb_drives")} <button class="ghost" id="rescanVol" title="${esc(tx("app.side.rescan"))}">↻</button></h4>`;
  h += S.volumes.length ? S.volumes.map(v => `<div class="nav" data-vol="${esc(v.path)}" title="${esc(v.path)}"><span class="ic">${v.has_pioneer ? "🔌" : "💾"}</span><span style="overflow:hidden;text-overflow:ellipsis">${esc(v.name)}</span><span class="n">${esc(tx("app.side.gb_free", { gb: fmtN(Math.round(v.free / 1e9)) }))}</span><button class="ghost ej" data-eject="${esc(v.path)}" title="${esc(tx("app.side.eject_tip"))}">${tx("app.side.eject")}</button></div>${v.has_pioneer ? navItem("↳", tx("app.side.not_on_it"), S.notOn[v.path] && !S.notOn[v.path].pending ? S.notOn[v.path].ids.length : null, { type: "notonstick", vol: v.path }, "indent") : ""}`).join("") : `<div class="hint" style="padding:6px 10px">${tx("app.side.no_drives")}</div>`;
  h += `<h4>${tx("app.side.tools")}</h4>
    <div class="nav" id="tSet"><span class="ic">✨</span><b style="color:var(--text)">${tx("app.side.set_builder")}</b></div>
    <div class="nav" id="tImport"><span class="ic">⤓</span>${tx("app.side.import_rb")}</div>
    <div class="nav" id="tFolder" title="${esc(tx("app.side.add_music_tip"))}"><span class="ic">＋</span>${tx("app.side.add_music")}</div>
    <div class="nav" id="tEnergy"><span class="ic">⚡</span>${tx("app.side.rate_energy")}</div>
    <div class="nav" id="tRelink"><span class="ic">⛓</span>${tx("app.side.relink")}</div>
    <div class="nav" id="tHelp"><span>${tx("app.side.help_html")}</span></div>`;
  const s = $("#side"); s.innerHTML = h;
  s.querySelectorAll(".nav[data-view]").forEach(el => {
    const v = JSON.parse(el.dataset.view);
    el.onclick = async () => { S.view = v; S.userSorted = false; S.sel.clear(); if (v.type === "dupes") S.dupes = await call("GET", "duplicates"); if (v.type === "health") S.health = await call("GET", "health-report"); if (v.type === "notonstick") await loadNotOn(v.vol); render(); };
    if (v.type === "pl") {
      el.ondragover = e => { e.preventDefault(); el.classList.add("drop"); };
      el.ondragleave = () => el.classList.remove("drop");
      el.ondrop = async e => { e.preventDefault(); el.classList.remove("drop"); const ids = JSON.parse(e.dataTransfer.getData("text/ids") || "[]"); if (ids.length) { await call("POST", `playlists/${v.id}/tracks`, { ids }); const plN = S.playlists.find(p => p.id === v.id).name; (typeof brUndoToast === "function" ? brUndoToast(tx("app.added_to_pl", { n: ids.length, name: plN }), v.id, ids) : toast(tx("app.added_to_pl", { n: ids.length, name: plN }))); load(); } };
      el.oncontextmenu = e => { e.preventDefault(); plMenu(e, v.id); };
    }
  });
  s.querySelectorAll(".nav[data-vol]").forEach(el => { el.onclick = () => { S.view = { type: "usb", vol: el.dataset.vol }; S.usb = { vol: el.dataset.vol, tab: "cdj", pl: null, path: "/", data: null, usage: null, files: null }; S.sel.clear(); render(); }; el.classList.toggle("on", S.view.type === "usb" && S.view.vol === el.dataset.vol); });
  s.querySelectorAll("[data-eject]").forEach(b => b.onclick = e => { e.stopPropagation(); ejectDrive(b.dataset.eject); });
  $("#newPl").onclick = () => newPlaylist();
  $("#newSmart").onclick = () => smartEditor();
  $("#rescanVol").onclick = refreshVolumes;
  S.volumes.filter(v => v.has_pioneer && !S.notOn[v.path]).forEach(v => { S.notOn[v.path] = { ids: [], pending: true }; loadNotOn(v.path).then(renderSide); });   // counts for the "Not on it yet" rows
  $("#tSet").onclick = () => setBuilder(); $("#tHelp").onclick = helpModal; $("#tImport").onclick = importRb; $("#tFolder").onclick = addFolder; $("#tEnergy").onclick = rateEnergy; $("#tRelink").onclick = () => autoRelink(true);
}

function viewTitle() {
  const v = S.view;
  if (v.type === "usb") return (S.volumes.find(x => x.path === v.vol) || {}).name || tx("app.view.usb_default");
  if (v.type === "pl") return S.playlists.find(p => p.id === v.id)?.name || tx("app.view.playlist");
  if (v.type === "notonstick") return tx("app.view.not_on", { name: (S.volumes.find(x => x.path === v.vol) || {}).name || tx("app.view.usb_default") });
  return { health: tx("app.side.health"), all: tx("app.side.all"), recent: tx("app.side.recent"), unanalyzed: tx("app.side.unanalyzed"), missing: tx("app.side.missing"), dupes: tx("app.view.dupes"), grid: tx("app.view.grid"), purchases: tx("app.side.purchases"), noenergy: tx("app.side.noenergy"), noplaylist: tx("app.view.noplaylist"), tag: "#" + v.tag }[v.type];
}
function renderToolbar() {
  const L = computeList(), tot = L.reduce((a, t) => a + (t.duration || 0), 0), pl = S.view.type === "pl" ? S.playlists.find(p => p.id === S.view.id) : null;
  let h = `<h2>${esc(viewTitle())}</h2>${S.view.type === "health" || S.view.type === "usb" || S.view.type === "purchases" || S.view.type === "grid" ? "" : `<span class="meta">${tx("app.toolbar.count", { n: L.length })} · ${fmtTot(tot)}</span>`}`;
  if (pl && !pl.is_folder) {
    h += `<span class="spacer" style="flex:1"></span>`;
    if (!pl.smart) h += `<select id="seqCurve" title="${esc(tx("app.toolbar.curve"))}"><option value="rise">${tx("app.toolbar.curve_rise")}</option><option value="wave">${tx("app.toolbar.curve_wave")}</option><option value="flat">${tx("app.toolbar.curve_flat")}</option></select><button id="seqBtn" title="${esc(tx("app.toolbar.seq_tip"))}">${tx("app.toolbar.seq")}</button><button id="reorgBtn" title="${esc(tx("app.toolbar.reorg_tip"))}">${tx("app.toolbar.reorg")}</button>`;
    else h += `<button id="editSmart">${tx("app.toolbar.edit_rules")}</button>`;
    h += `<span id="transSum" class="meta"></span><button id="expPl">${tx("common.export")}</button>${curveSvg(L)}`;
  }
  if (S.view.type === "notonstick" && L.length) h += `<span class="spacer" style="flex:1"></span><button class="primary" id="notOnAdd" title="${esc(tx("app.toolbar.add_all_tip"))}">${tx("app.toolbar.add_all", { n: fmtN(L.length) })}</button>`;
  h += `<span id="selBar" style="margin-left:auto;display:flex;gap:8px;align-items:center"></span>`;
  $("#toolbar").innerHTML = h;
  if ($("#notOnAdd")) $("#notOnAdd").onclick = () => usbAddFlow(S.view.vol, L.map(t => t.id), []);
  updateSelBar();
  if (pl && !pl.smart && $("#reorgBtn")) $("#reorgBtn").onclick = () => reorganizeSet(pl.id);
  if (pl && !pl.smart && $("#seqBtn")) $("#seqBtn").onclick = async () => {
    const ids = await call("POST", "sequence", { ids: L.map(t => t.id), curve: $("#seqCurve").value, start: [...S.sel][0] });
    await call("PUT", `playlists/${pl.id}/tracks`, { ids }); S.userSorted = false; toast(tx("app.toolbar.sequenced")); load();
  };
  if (pl && pl.smart && $("#editSmart")) $("#editSmart").onclick = () => smartEditor(pl);
  if ($("#expPl")) $("#expPl").onclick = () => openUsb(null, [pl.id]);
}
function curveSvg(L) {
  const es = L.map(t => t.energy || 0); if (es.length < 2 || !es.some(Boolean)) return "";
  const w = 180, h = 26, pts = es.map((e, i) => `${(i / (es.length - 1) * w).toFixed(1)},${(h - e / 10 * h).toFixed(1)}`).join(" ");
  return `<svg width="${w}" height="${h}" style="margin-left:6px"><title>${esc(tx("app.toolbar.curve"))}</title><polyline fill="none" stroke="var(--accent2)" stroke-width="1.6" points="${pts}"/></svg>`;
}

// ---- transitions between consecutive tracks (playlist view)
const VERD = { good: ["#3ddc84", "✓"], ok: ["#ffb020", "~"], clash: ["#ff5252", "✕"] };
function mixPill(i) {
  if (!(S.view.type === "pl" && !S.userSorted) || i === 0) return "";
  const t = S.trans[i - 1]; if (!t) return "";
  const [c, ic] = VERD[t.verdict];
  return `<span style="color:${c};font-weight:700">${ic}</span> <span class="dim" style="font-size:11.5px">${t.key ? txs(t, "key") + " · " : ""}${t.bpm_gap > 0.3 ? "Δ" + t.bpm_gap + "%" : tx("app.trans.tempo_lock")}</span>`;
}
let transTimer;
function scheduleTrans() {
  if (!(S.view.type === "pl" && !S.userSorted) || S.list.length < 2) { S.trans = []; S.transKey = ""; return; }
  const key = S.list.map(t => t.id + ":" + t.key + ":" + t.bpm).join(",");
  if (key === S.transKey) return; S.transKey = key;
  clearTimeout(transTimer);
  transTimer = setTimeout(async () => {
    S.trans = await call("POST", "transitions", { ids: S.list.map(t => t.id) }); paintRows();
    const clash = S.trans.filter(t => t && t.verdict === "clash").length, ok = S.trans.filter(t => t && t.verdict === "ok").length;
    const el = $("#transSum"); if (el) el.innerHTML = clash ? `<span style="color:var(--bad)">${tx("app.trans.rough", { n: clash })}</span>` : `<span style="color:var(--good)">${tx("app.trans.smooth")}</span>`;
  }, 120);
}

// ---- grid (virtualised)
function renderGrid(reset) {
  const g = $("#grid"), L = S.list;
  if (S.view.type === "health") { renderHealth(); return; }
  if (S.view.type === "purchases") { renderPurchases(); return; }
  if (S.view.type === "grid") { renderGridCheck(); return; }
  if (S.view.type === "usb") { renderUsb(); return; }
  if (!S.tracks.length) { g.innerHTML = welcome(); wireWelcome(); return; }
  if (reset || !$("#rows")) {
    const sc = g.scrollTop;
    g.innerHTML = `<div class="thead" style="grid-template-columns:${tpl()}">${cols().map(c => `<div class="th ${c[2] && S.sort.k === c[2] && (S.userSorted || S.view.type !== "pl") ? "sorted" : ""}" data-k="${c[2] || ""}">${c[0]}${c[2] && S.sort.k === c[2] && (S.userSorted || S.view.type !== "pl") ? (S.sort.d > 0 ? " ▲" : " ▼") : ""}</div>`).join("")}</div><div id="rows" style="height:${L.length * ROW}px"></div>`;
    g.querySelectorAll(".th").forEach(th => th.onclick = () => { const k = th.dataset.k; if (!k) return; S.userSorted = true; S.sort = { k, d: S.sort.k === k ? -S.sort.d : (["title", "artist", "genre", "key"].includes(k) ? 1 : -1) }; render(); });
    g.scrollTop = sc; g.onscroll = () => requestAnimationFrame(paintRows);
  }
  $("#rows").style.height = L.length * ROW + "px";
  paintRows();
}
function paintRows() {
  if (typeof paintBrowser === "function") paintBrowser();
  const g = $("#grid"), rows = $("#rows"); if (!rows) return;
  updateSelBar();
  const L = S.list, top = g.scrollTop, vh = g.clientHeight;
  const a = Math.max(0, Math.floor((top - 30) / ROW) - 4), b = Math.min(L.length, Math.ceil((top + vh) / ROW) + 4);
  let h = "";
  for (let i = a; i < b; i++) {
    const t = L[i], sel = S.sel.has(t.id), playing = S.playing === t.id;
    h += `<div class="row ${sel ? "sel" : ""} ${playing ? "playing" : ""} ${t.missing ? "missing" : ""}" data-i="${i}" data-id="${t.id}" draggable="true" style="top:${i * ROW}px;grid-template-columns:${tpl()}">
      <div class="c"><button class="play" data-play="${t.id}">${playing && !$("#audio").paused ? "❚❚" : "▶"}</button></div>
      <div class="c">${t.color ? `<span class="dot" style="background:${COLORS[t.color]}" title="${CNAME[t.color]}"></span>` : ""}</div>
      <div class="c title" title="${esc(t.title)}">${esc(t.title)}${t.mix_name ? ` <span class="dim">${esc(t.mix_name)}</span>` : ""}</div>
      <div class="c dim" title="${esc(t.artist)}">${esc(t.artist)}</div>
      <div class="c num">${t.bpm ? t.bpm.toFixed(t.bpm % 1 ? 1 : 0) : '<span class="dim">—</span>'}</div>
      <div class="c">${keyChip(t.key)}</div>
      <div class="c num dim">${fmtT(t.duration)}</div>
      <div class="c">${t.energy ? `<span class="bar"><b style="width:${t.energy * 10}%;background:hsl(${200 - t.energy * 18} 85% 55%)"></b></span> <span class="dim" style="font-size:11px">${t.energy}</span>` : ""}</div>
      <div class="c dim">${esc(t.genre)}</div>
      <div class="c"><span class="stars">${"★".repeat(t.rating)}<span class="off">${"★".repeat(5 - t.rating)}</span></span></div>
      <div class="c num dim">${t.cues || ""}</div>
      <div class="c dim">${esc(t.date_added || "")}</div>
      ${mixMode() ? `<div class="c">${mixPill(i)}</div>` : ""}</div>`;
  }
  rows.innerHTML = h;
}
$("#grid").addEventListener("click", e => {
  const pb = e.target.closest("[data-play]"); if (pb) { e.stopPropagation(); playTrack(+pb.dataset.play); return; }
  const row = e.target.closest(".row"); if (!row) return;
  const id = +row.dataset.id, i = +row.dataset.i;
  if (e.shiftKey && S.anchor != null) { const [x, y] = [Math.min(S.anchor, i), Math.max(S.anchor, i)]; S.sel = new Set(S.list.slice(x, y + 1).map(t => t.id)); }
  else if (e.metaKey || e.ctrlKey) { S.sel.has(id) ? S.sel.delete(id) : S.sel.add(id); S.anchor = i; }
  else { S.sel = new Set([id]); S.anchor = i; }
  if (S.sel.size === 1 || !e.shiftKey) selectTrack(id);
  paintRows();
});
$("#grid").addEventListener("dblclick", e => { const row = e.target.closest(".row"); if (row && !e.target.closest("button")) playTrack(+row.dataset.id); });
$("#grid").addEventListener("dragstart", e => {
  const row = e.target.closest(".row"); if (!row) return;
  const id = +row.dataset.id;
  if (!S.sel.has(id)) { S.sel = new Set([id]); $("#grid").querySelectorAll(".row.sel").forEach(r => r.classList.remove("sel")); row.classList.add("sel"); }   // in place: a repaint would replace the dragged row and cancel the drag
  e.dataTransfer.setData("text/ids", JSON.stringify([...S.sel])); e.dataTransfer.setData("text/plain", S.sel.size === 1 ? (S.byId.get(id)?.title || tx("app.drag.track")) : tx("app.toolbar.count", { n: S.sel.size })); e.dataTransfer.effectAllowed = "copyMove";
  S.dragIds = [...S.sel]; S.dragFrom = "main";
});
$("#grid").addEventListener("dragend", () => { S.dragFrom = null; document.querySelectorAll(".row.dragover,.nav.drop").forEach(x => x.classList.remove("dragover", "drop")); paintRows(); });
$("#grid").addEventListener("dragover", e => { const ext = S.dragFrom === "browser"; if (ext && S.view.type !== "pl") { e.preventDefault(); return; } if (S.view.type === "pl" && (!S.userSorted || ext)) { e.preventDefault(); const r = e.target.closest(".row"); document.querySelectorAll(".row.dragover").forEach(x => x.classList.remove("dragover")); if (r && !S.userSorted) r.classList.add("dragover"); } });
$("#grid").addEventListener("drop", async e => {
  if (S.view.type !== "pl" && S.dragFrom === "browser") { e.preventDefault(); S.dragFrom = null; return toast(tx("app.drop.open_pl"), 4500); }
  if (S.view.type !== "pl" || !S.dragIds) return;
  const r = e.target.closest(".row"), pl = S.playlists.find(p => p.id === S.view.id); if (!pl || pl.smart) return;
  if (S.dragFrom === "browser") {      // tracks dragged in from the browser pane: insert at the drop row, or append
    e.preventDefault();
    const cur = pl.tracks, fresh = S.dragIds.filter(i => !cur.includes(i));
    if (!fresh.length) return toast(tx("app.drop.already", { n: S.dragIds.length, name: pl.name }));
    let at = cur.length; if (r && !S.userSorted) { const t = S.list[+r.dataset.i]; const k = t ? cur.indexOf(t.id) : -1; if (k >= 0) at = k; }
    await call("PUT", `playlists/${pl.id}/tracks`, { ids: [...cur.slice(0, at), ...fresh, ...cur.slice(at)] });
    (typeof brUndoToast === "function" ? brUndoToast(tx("app.added_to_pl", { n: fresh.length, name: pl.name }), pl.id, fresh) : toast(tx("app.added_to_pl", { n: fresh.length, name: pl.name }))); S.dragFrom = null; if (typeof BR !== "undefined") BR.sel = new Set(); load(); return;
  }
  if (!r) return; e.preventDefault();
  const at = +r.dataset.i, moving = new Set(S.dragIds), order = S.list.map(t => t.id);
  const before = order.slice(0, at).filter(i => !moving.has(i)), after = order.slice(at).filter(i => !moving.has(i));
  const ids = [...before, ...S.dragIds.filter(i => order.includes(i)), ...after];
  await call("PUT", `playlists/${pl.id}/tracks`, { ids }); load();
});
$("#grid").addEventListener("contextmenu", e => {
  const row = e.target.closest(".row"); if (!row) return; e.preventDefault();
  const id = +row.dataset.id; if (!S.sel.has(id)) { S.sel = new Set([id]); paintRows(); }
  rowMenu(e);
});

// ---------------------------------------------------------------- menus
function showMenu(e, items) {
  const m = $("#menu"); m.innerHTML = items.map((it, i) => it === "-" ? "<hr>" : `<div data-i="${i}">${it.label}</div>`).join("");
  m.style.display = "block"; m.style.left = Math.min(e.clientX, innerWidth - 230) + "px"; m.style.top = Math.min(e.clientY, innerHeight - m.offsetHeight - 10) + "px";
  m.querySelectorAll("div").forEach(d => d.onclick = () => { m.style.display = "none"; items[+d.dataset.i].fn(); });
}
document.addEventListener("click", () => $("#menu").style.display = "none");
function rowMenu(e) {
  const ids = [...S.sel], plist = S.playlists.filter(p => !p.is_folder && !p.smart), cur = S.view.type === "pl" ? S.playlists.find(p => p.id === S.view.id) : null;
  const it = [{ label: tx("app.menu.preview"), fn: () => playTrack(ids[0]) }, "-"];
  plist.slice(0, 14).forEach(p => it.push({ label: "＋ " + esc(p.name), fn: async () => { await call("POST", `playlists/${p.id}/tracks`, { ids }); toast(tx("app.menu.added_plain", { n: ids.length, name: p.name })); load(); } }));
  it.push({ label: tx("app.menu.new_pl_sel"), fn: () => newPlaylist(ids) }, "-");
  it.push({ label: tx("app.menu.rate5"), fn: () => bulk({ rating: 5 }) }, { label: tx("app.menu.clear_rating"), fn: () => bulk({ rating: 0 }) });
  [1, 2, 3, 4, 5, 6, 7, 8].forEach(c => it.push({ label: `<span class="dot" style="background:${COLORS[c]}"></span> ${CNAME[c]}`, fn: () => bulk({ color: c }) }));
  it.push({ label: tx("app.menu.no_color"), fn: () => bulk({ color: 0 }) }, { label: tx("app.menu.add_tag"), fn: async () => { const t = prompt(tx("app.menu.tag_prompt")); if (t) { await call("POST", "tracks/bulk", { ids, set: {}, add_tag: t.trim() }); load(); } } }, "-");
  (S.volumes || []).filter(v => v.has_pioneer || v.removable).forEach(v => it.push({ label: txh("app.menu.add_to_drive", { name: v.name }), fn: () => usbAddFlow(v.path, ids, []) }));
  it.push({ label: tx("app.menu.analyze"), fn: () => analyze(ids) }, { label: tx("app.menu.autocue"), fn: () => autoCue(ids) }, { label: tx("app.menu.autocue_redo"), fn: () => autoCue(ids, "redo") });
  if (cur && !cur.smart) it.push({ label: tx("app.menu.remove_pl"), fn: async () => { await call("DELETE", `playlists/${cur.id}/tracks`, { ids }); load(); } });
  if (S.view.type === "missing" || S.view.type === "dupes") it.push({ label: tx("app.menu.remove_lib"), fn: async () => { if (confirm(tx("app.menu.remove_confirm", { n: ids.length }))) { await call("POST", "dedupe", { ids }); S.dupes = null; load(); } } });
  it.push("-", { label: tx("app.menu.delete_lib"), fn: () => removeTracks(ids) });
  showMenu(e, it);
}
function plMenu(e, id) {
  const p = S.playlists.find(x => x.id === id);
  showMenu(e, [
    { label: tx("app.pl.rename"), fn: async () => { const n = prompt(tx("app.pl.name_prompt"), p.name); if (n) { await call("PATCH", `playlists/${id}`, { name: n }); load(); } } },
    p.smart ? { label: tx("app.pl.edit_smart"), fn: () => smartEditor(p) } : { label: tx("app.pl.duplicate"), fn: async () => { const r = await call("POST", "playlists", { name: p.name + tx("app.pl.copy_suffix"), ids: p.tracks }); load(); } },
    ...(p.smart ? [] : [{ label: tx("app.pl.reorg"), fn: () => reorganizeSet(id) }]),
    { label: tx("app.pl.export_usb"), fn: () => openUsb(null, [id]) },
    ...(S.volumes || []).filter(v => v.has_pioneer || v.removable).map(v => ({ label: txh("app.menu.add_to_drive", { name: v.name }), fn: () => usbAddFlow(v.path, [], [id]) })), "-",
    { label: tx("common.delete"), fn: async () => { if (confirm(tx("app.pl.delete_confirm", { name: p.name }))) { await call("DELETE", `playlists/${id}`); S.view = { type: "all" }; load(); } } },
  ]);
}
async function bulk(set) { await call("POST", "tracks/bulk", { ids: [...S.sel], set }); load(); }
async function newPlaylist(ids) {
  const name = prompt(tx("app.pl.new_prompt"), ""); if (!name) return;
  const r = await call("POST", "playlists", { name, ids: ids || [] }); S.view = { type: "pl", id: r.id }; await load();
}

// ---------------------------------------------------------------- smart playlist editor
const FIELDS = { title: tx("app.col.title"), artist: tx("app.col.artist"), album: tx("app.smart.f.album"), genre: tx("app.col.genre"), label: tx("app.smart.f.label"), comment: tx("app.smart.f.comment"), key: tx("app.col.key"), bpm: tx("app.col.bpm"), rating: tx("app.col.rating"), year: tx("app.smart.f.year"), energy: tx("app.col.energy"), play_count: tx("app.smart.f.play_count"), date_added: tx("app.smart.f.date_added"), tag: tx("app.smart.f.tag"), analyzed: tx("app.smart.f.analyzed"), has_cues: tx("app.smart.f.has_cues") };
const TEXTF = ["title", "artist", "album", "genre", "label", "comment", "key", "tag"];
function smartEditor(pl) {
  const spec = pl ? JSON.parse(pl.smart) : { match: "all", rules: [{ field: "bpm", op: "between", value: 122, value2: 128 }], sort: "date_added", desc: true };
  const ruleRow = r => `<div class="rule"><select class="f">${Object.entries(FIELDS).map(([k, v]) => `<option value="${k}" ${r.field === k ? "selected" : ""}>${v}</option>`).join("")}</select><select class="o"></select><input type="text" class="v" style="width:150px" value="${esc(r.value ?? "")}"><input type="text" class="v2" style="width:70px" placeholder="${esc(tx("app.smart.to"))}" value="${esc(r.value2 ?? "")}"><button class="ghost rm">✕</button></div>`;
  openModal(`<div class="mh">${pl ? tx("app.smart.edit_title") : tx("app.side.new_smart")}</div><div class="body">
    <input type="text" id="spName" placeholder="${esc(tx("app.smart.name"))}" style="width:100%;margin-bottom:10px" value="${esc(pl?.name || "")}">
    ${txh("app.smart.match_html", { sel_html: `<select id="spMatch"><option value="all">${tx("app.smart.all")}</option><option value="any">${tx("app.smart.any")}</option></select>` })}
    <div id="rules">${spec.rules.map(ruleRow).join("")}</div><button id="addRule" class="ghost">${tx("app.smart.add_rule")}</button>
    <div class="hint" style="margin-top:10px">${esc(tx("app.smart.tip"))}</div>
    <div id="spCount" class="hint" style="margin-top:6px"></div></div>
    <div class="mf"><button id="spPrev">${tx("app.smart.preview_count")}</button><button id="spCancel">${tx("common.cancel")}</button><button class="primary" id="spSave">${tx("common.save")}</button></div>`);
  $("#spMatch").value = spec.match;
  const opsFor = f => TEXTF.includes(f) ? (f === "key" ? ["is", "compatible", "is_not"] : f === "tag" ? ["has", "not_has"] : ["contains", "not_contains", "is", "starts"]) : f === "analyzed" || f === "has_cues" ? ["="] : f === "date_added" ? ["=", ">", "<"] : ["=", ">", ">=", "<", "<=", "between"];
  const wire = row => {
    const f = row.querySelector(".f"), o = row.querySelector(".o"), cur = o.dataset.cur;
    const fill = () => { o.innerHTML = opsFor(f.value).map(x => `<option value="${x}">${tx("app.smart.op." + ({ "=": "eq", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte" }[x] || x))}</option>`).join(""); };
    fill(); f.onchange = fill; row.querySelector(".rm").onclick = () => row.remove();
  };
  const rs = spec.rules; document.querySelectorAll("#rules .rule").forEach((row, i) => { wire(row); row.querySelector(".o").value = rs[i].op; });
  $("#addRule").onclick = () => { $("#rules").insertAdjacentHTML("beforeend", ruleRow({ field: "genre" })); wire($("#rules").lastElementChild); };
  const collect = () => ({ match: $("#spMatch").value, sort: spec.sort || "date_added", desc: spec.desc !== false, rules: [...document.querySelectorAll("#rules .rule")].map(r => { const f = r.querySelector(".f").value; const o = { field: f, op: r.querySelector(".o").value, value: r.querySelector(".v").value }; const v2 = r.querySelector(".v2").value; if (v2) o.value2 = v2; if (f === "analyzed" || f === "has_cues") o.value = !["0", "false", "no"].includes(String(o.value).toLowerCase()); return o; }) });
  $("#spPrev").onclick = async () => { const ids = await call("POST", "smart/preview", collect()); $("#spCount").textContent = tx("app.smart.matching", { n: ids.length }); };
  $("#spCancel").onclick = closeModal;
  $("#spSave").onclick = async () => {
    const name = $("#spName").value.trim(); if (!name) return toast(tx("app.smart.need_name"));
    if (pl) { await call("PATCH", `playlists/${pl.id}`, { name, smart: collect() }); } else { const r = await call("POST", "playlists", { name, smart: collect() }); S.view = { type: "pl", id: r.id }; }
    closeModal(); load();
  };
}

// ---------------------------------------------------------------- dock: waveform, cues, suggestions
async function selectTrack(id) {
  prewarm(id);
  const d = await call("GET", "track/" + id); S.detail = d; renderDock(); renderChips();
  if (S.filt.harm || S.filt.bpm) { renderToolbar(); renderGrid(true); }
}
function renderDock() {
  const dock = $("#dock"), d = S.detail;
  if (!d) { dock.className = "empty"; dock.innerHTML = tx("app.dock.empty_html"); return; }
  dock.className = "";
  const slots = [1, 2, 3, 4, 5, 6, 7, 8].map(n => { const c = d.cue_list.find(c => c.kind === "hot" && c.num === n); return c ? `<span class="cue" data-seek="${c.start_ms}" style="background:${col(c)}" title="${esc(c.comment)}">${"ABCDEFGH"[n - 1]} ${cueName(c) ? esc(cueName(c)) + " " : ""}${fmtT(c.start_ms / 1000)}</span>` : `<span class="cue empty" data-set="${n}">${"ABCDEFGH"[n - 1]}</span>`; }).join("");
  dock.innerHTML = `<div class="dockL">
    <div class="np"><span class="t">${esc(d.title)}</span><span class="a">${esc(d.artist)}</span><span style="flex:1"></span>${keyChip(d.key)}<b>${d.bpm ? d.bpm.toFixed(2).replace(/\.?0+$/, "") : "—"}</b> BPM<span class="dim">${fmtT(d.duration)}</span>
      <button id="dPlay">${S.playing === d.id && !$("#audio").paused ? "❚❚" : "▶"} ${tx("app.dock.preview")}</button><button id="dMini" title="${esc(tx("app.dock.mini_tip"))}">${WV.mini ? tx("app.dock.expand") : tx("app.dock.minimize")}</button></div>
    <canvas id="wave" width="1600" height="168"></canvas><canvas id="wavez" width="1600" height="136"></canvas>
    <div class="cues">${slots}<button id="dWaveStyle" title="${esc(tx("app.dock.wavestyle_tip"))}">◐ ${typeof WV_STYLES !== "undefined" ? WV_STYLES[WV.style] : "3-Band"}</button><button id="dAutoCue" title="${esc(tx("app.dock.autocue_tip"))}">${tx("app.dock.autocue")}</button><span class="hint">${d.grid ? tx("app.dock.grid_info", { bpm: d.grid.bpm, ms: d.grid.first_ms }) : d.anlz ? "" : tx("app.dock.not_analyzed")}</span>${d.anlz ? "" : `<button id="dAnalyze">${tx("app.dock.analyze_now")}</button>`}</div>
    <div class="fields">
      ${[["title", tx("app.col.title"), 2], ["artist", tx("app.col.artist"), 2], ["album", tx("app.smart.f.album"), 2], ["genre", tx("app.col.genre"), 1], ["label", tx("app.smart.f.label"), 1], ["key", tx("app.col.key"), 1], ["bpm", tx("app.col.bpm"), 1], ["year", tx("app.smart.f.year"), 1], ["energy", tx("app.dock.f.energy"), 1], ["comment", tx("app.smart.f.comment"), 2]].map(([k, l, sp]) => `<div style="grid-column:span ${sp}"><label>${l}</label><input type="text" data-f="${k}" value="${esc(k === "key" ? kfmt(d[k]) : (d[k] ?? ""))}"></div>`).join("")}
    </div></div>
    <div class="dockR"><h5>${tx("app.dock.mixes_with")}</h5><div id="sugs" class="hint">${tx("app.dock.finding")}</div></div>`;
  drawWave();
  try {                                      // explain the energy rating
    const ep = (JSON.parse(d.feat || "{}")).parts, inp = dock.querySelector('input[data-f="energy"]');
    if (ep && inp) inp.title = tx("app.dock.energy_tip", { sustain: ep.sustain, drums: ep.drums, bass: ep.bass, loud: ep.loud, tempo: ep.tempo, bright: ep.bright });
  } catch (e) { }
  $("#dPlay").onclick = () => playTrack(d.id);
  $("#dMini").onclick = () => (typeof wvToggleMini === "function" ? wvToggleMini() : null);
  if ($("#dAnalyze")) $("#dAnalyze").onclick = () => analyze([d.id]);
  $("#dAutoCue").onclick = e => autoCue([d.id], e.shiftKey || e.altKey ? "redo" : "missing");
  dock.querySelectorAll("[data-seek]").forEach(el => el.onclick = () => seekTo(+el.dataset.seek / 1000));
  dock.querySelectorAll("[data-set]").forEach(el => el.onclick = () => setCue(+el.dataset.set));
  dock.querySelectorAll(".fields input").forEach(inp => inp.onchange = async () => {
    const k = inp.dataset.f; let v = inp.value; if (["bpm", "year", "energy"].includes(k)) v = +v || 0;
    S.detail = await call("PATCH", "track/" + d.id, { [k]: v }); const t = S.byId.get(d.id); if (t) Object.assign(t, { [k]: S.detail[k] }); toast(tx("app.dock.saved")); renderToolbar(); renderGrid(true); if (k === "key") renderDock();
  });
  $("#wave").onclick = e => { const r = e.target.getBoundingClientRect(); seekTo((e.clientX - r.left) / r.width * d.duration); };
  call("GET", `suggest/${d.id}?n=14`).then(list => {
    if (S.detail?.id !== d.id) return;
    $("#sugs").innerHTML = list.map(s => `<div class="sug" data-id="${s.id}"><div style="overflow:hidden"><div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(s.title)}</div><div class="dim" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(s.artist)}</div></div><div>${keyChip(s.key)}<div class="why">${txl(s, "why").join(" · ")}</div></div><div class="num dim">${s.bpm ? s.bpm.toFixed(0) : ""}</div></div>`).join("") || tx("app.dock.no_matches");
    $("#sugs").querySelectorAll(".sug").forEach(el => el.onclick = () => { const id = +el.dataset.id; S.sel = new Set([id]); if (!S.list.some(t => t.id === id)) { S.view = { type: "all" }; S.q = ""; $("#q").value = ""; } selectTrack(id).then(() => { render(); const i = S.list.findIndex(t => t.id === id); if (i >= 0) $("#grid").scrollTop = Math.max(0, i * ROW - 120); }); });
  }).catch(() => { });
}
const cueName = c => { const t = (c.comment || "").replace(/^Auto · /, "").trim(); return /^cue(\(auto\))?$/i.test(t) ? "" : t; };      // hide generic imported names
const col = c => c.color >= 0 ? "#" + c.color.toString(16).padStart(6, "0") : (HOT[c.num] || "#fff");
function drawWave() {
  const cv = $("#wave"), d = S.detail; if (!cv || !d) return;
  const ctx = cv.getContext("2d"), W = cv.width, H = cv.height; ctx.clearRect(0, 0, W, H);
  if (d.wave) {
    const b = Uint8Array.from(atob(d.wave), c => c.charCodeAt(0)), n = b.length, bw = W / n;
    for (let i = 0; i < n; i++) { const h = (b[i] & 31) / 31 * (H * .46) + 1, wh = (b[i] >> 5) / 7; const l = 46 + wh * 42; ctx.fillStyle = `hsl(${18 + wh * 14} ${86 - wh * 30}% ${l}%)`; ctx.fillRect(i * bw + .5, H / 2 - h, Math.max(bw - 1.2, 1), h * 2); }
  } else { ctx.fillStyle = "#333"; ctx.font = "22px system-ui"; ctx.fillText(tx("app.wave.none"), 20, H / 2 + 8); }
  d.cue_list.filter(c => c.kind !== "memory").forEach(c => { const x = c.start_ms / 1000 / d.duration * W; ctx.fillStyle = col(c); ctx.fillRect(x - 1.5, 0, 3, H); ctx.font = "bold 20px system-ui"; ctx.fillText("ABCDEFGHIJKLMNOP"[c.num - 1] || "•", x + 5, 22); });
  if (S.playing === d.id) { const x = trackNow() / d.duration * W; ctx.fillStyle = "#fff"; ctx.fillRect(x - 1, 0, 2.5, H); }
}
async function setCue(n, del = false) {
  const d = S.detail; if (!d) return;
  let cues = d.cue_list.filter(c => !(c.kind === "hot" && c.num === n));
  if (!del) { const pos = S.playing === d.id ? Math.round(trackNow() * 1000) : 0; cues.push({ kind: "hot", num: n, start_ms: pos, end_ms: -1, color: -1, comment: "" }); }
  S.detail = await call("PATCH", "track/" + d.id, { cue_list: cues }); const t = S.byId.get(d.id); if (t) t.cues = S.detail.cue_list.length; renderDock(); paintRows();
}

// ---------------------------------------------------------------- audio preview
const audio = $("#audio");
// MP3 / AAC: the browser plays them on Apple's timeline, which starts lead_ms later than Rekordbox's and the CDJ's (encoder priming).
// Grids, cues and waveforms are on the CDJ's timeline, so convert: track time = player time + lead.
const leadOf = id => (S.detail && S.detail.id === id ? (S.detail.lead_ms || 0) : 0) / 1000;
const trackNow = () => S.offset + audio.currentTime + leadOf(S.playing);
function playTrack(id, t = 0) {
  const tr = S.byId.get(id); if (!tr || tr.missing) return toast(tx("app.play.missing"));
  if (S.playing === id && t === 0 && !audio.paused) { audio.pause(); paintRows(); renderDockPlay(); return; }
  S.offset = 0;
  audio.preload = "auto";
  if (S.loaded !== id || !audio.src) { audio.src = `/api/audio/${id}`; S.loaded = id; }       // already loaded when the track was selected (see prewarm), so this is instant
  S.playing = id;
  if (t) { t = Math.max(0, t - leadOf(id)); try { audio.currentTime = t; } catch (e) { audio.addEventListener("loadedmetadata", () => { audio.currentTime = t; }, { once: true }); } }
  const p = audio.play();                                    // start NOW, inside the click: waiting for an event first loses the gesture and adds a long delay
  if (p && p.catch) p.catch(() => { });
  if (!S.detail || S.detail.id !== id) selectTrack(id); paintRows();
}
// Load the selected track's audio in the background, so pressing play starts at once.
let prewarmTimer;
function prewarm(id) {
  clearTimeout(prewarmTimer);
  prewarmTimer = setTimeout(() => {
    const tr = S.byId.get(id); if (!tr || tr.missing || !audio.paused || S.loaded === id) return;
    audio.preload = "auto"; audio.src = `/api/audio/${id}`; S.loaded = id;
    if (S.playing !== id) S.offset = 0;
  }, 220);
}
function seekTo(sec) {
  if (!S.detail) return;
  S.offset = 0;
  if (S.playing !== S.detail.id || !audio.src) { playTrack(S.detail.id, sec); return; }
  audio.currentTime = Math.max(0, sec - leadOf(S.detail.id)); if (audio.paused) audio.play().catch(() => { }); paintRows();
}
function renderDockPlay() { const b = $("#dPlay"); if (b) b.textContent = (S.playing === S.detail?.id && !audio.paused ? "❚❚" : "▶") + " " + tx("app.dock.preview"); }
audio.onplay = audio.onpause = () => { paintRows(); renderDockPlay(); };
audio.ontimeupdate = drawWave;
audio.onended = () => { S.playing = null; paintRows(); };

// ---------------------------------------------------------------- jobs
// The stick's database went missing (e.g. an interrupted export) but a backup of it is on the stick: restore before anything is added.
function offerRestore(target, msg, backup, after) {
  openModal(`<div class="mh">${tx("app.restore.title")}</div><div class="body"><div class="report"><li class="b">${esc(msg)}</li></div>
    <div class="hint" style="margin-top:10px">${tx("app.restore.hint")}</div></div>
    <div class="mf"><button id="orCancel">${tx("common.cancel")}</button><button class="primary" id="orGo">${tx("app.restore.go")}</button></div>`);
  $("#orCancel").onclick = closeModal;
  $("#orGo").onclick = async () => {
    try { await call("POST", "usb/restore", { target, backup }); } catch (e) { return toast(e.message, 6000); }
    closeModal(); toast(tx("app.restore.done"), 4000); if (after) after();
  };
}
async function runJob(jid, title) {
  const box = $("#job"); box.style.display = "block"; $("#jobTitle").textContent = title;
  for (; ;) {
    let j; try { j = await call("GET", "jobs/" + jid); } catch (e) { box.style.display = "none"; throw e; }       // the engine stopped answering: never leave the bar on screen
    $("#jobMsg").textContent = j.state === "error" ? txs(j, "message") : `${txs(j, "message") || tx("common.working")} ${j.total ? `${fmtN(j.done)}/${fmtN(j.total)}` : ""}`;
    $("#jobBar").style.width = (j.state === "done" ? 100 : j.total ? j.done / j.total * 100 : 8) + "%";
    if (j.state !== "running") { setTimeout(() => box.style.display = "none", j.state === "error" ? 7000 : 1500); if (j.restore_backup && j.target) offerRestore(j.target, txs(j, "message"), j.restore_backup); return j; }
    await new Promise(r => setTimeout(r, 500));
  }
}
async function importRb() {
  if (!confirm(tx("app.import_rb.confirm"))) return;
  const { job } = await call("POST", "import/rekordbox", {}); const j = await runJob(job, tx("app.import_rb.job"));
  if (j.state === "done") toast(tx("app.import_rb.done", { tracks: tx("app.toolbar.count", { n: j.result.tracks + j.result.updated }), cues: tx("app.n.cues", { n: j.result.cues }), playlists: tx("app.n.playlists", { n: j.result.playlists }) }), 5000); await load();
}
// ---------------------------------------------------------------- folder picker (21 Oct 2026: nobody types a path)
// Mac app: the standard folder panel (main.swift op "pickFolder", answer arrives as spinlistFolderPicked). Windows window: pywebview api.pick_folder
// (cratedeck/winapp.py). Only a plain browser has neither; there the old prompt stays, with a hint to paste a folder path.
const PICK_WAIT = new Map(); let PICK_ID = 0;
window.spinlistFolderPicked = (id, paths) => { const f = PICK_WAIT.get(id); if (f) { PICK_WAIT.delete(id); f(Array.isArray(paths) ? paths : []); } };
const pickerKind = () => (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.spinlist) ? "mac"
  : (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) ? "win" : "";
// purpose: "add" | "relink" | "serato" | "backup" | "stems" (names the panel: key pick.<purpose>.title); fallback: the i18n key of the old prompt text.
// Returns an array of folder paths ([] when cancelled).
async function pickFolders({ purpose = "add", multiple = false, start = "", fallback = "app.folder.prompt" } = {}) {
  const kind = pickerKind(), title = tx("pick." + purpose + ".title");
  if (kind === "mac") return new Promise(res => { const id = ++PICK_ID; PICK_WAIT.set(id, res); window.webkit.messageHandlers.spinlist.postMessage({ op: "pickFolder", id, purpose, multiple, title, button: tx("pick.button"), start }); });
  if (kind === "win") { try { const r = await window.pywebview.api.pick_folder(purpose, multiple, start, title); return Array.isArray(r) ? r : []; } catch (e) { return []; } }
  const v = prompt(tx(fallback) + "\n\n" + tx("pick.paste_hint"), start || ""); if (!v) return [];
  return (multiple ? v.split(",") : [v]).map(x => x.trim()).filter(Boolean);
}
// a "Choose…" button for a folder text field (shown only where a native picker exists); one delegated handler fills the field
const chooseBtn = (inputId, purpose) => pickerKind() ? `<button class="ghost" type="button" data-choose-for="${inputId}" data-purpose="${purpose}">${tx("pick.choose_dots")}</button>` : "";
document.addEventListener("click", async e => {
  const b = e.target.closest && e.target.closest("[data-choose-for]"); if (!b) return;
  const inp = document.getElementById(b.dataset.chooseFor); if (!inp) return;
  const r = await pickFolders({ purpose: b.dataset.purpose, start: inp.value.trim() });
  if (r[0]) { inp.value = r[0]; inp.dispatchEvent(new Event("input", { bubbles: true })); }
});

async function addFolder() {
  if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.spinlist) return window.webkit.messageHandlers.spinlist.postMessage({ op: "pick" });   // answer arrives as spinlistDropPaths()
  if (window.pywebview && window.pywebview.api && window.pywebview.api.pick) return window.pywebview.api.pick();   // Windows window (cratedeck/winapp.py): same answer
  const path = (await pickFolders({ purpose: "add", fallback: "app.folder.prompt" }))[0]; if (!path) return;
  if (typeof fdImport === "function") return fdImport([path.trim()]);          // same as the app's picker: add, then analyze BPM, key and waveforms
  const { job } = await call("POST", "import/folder", { path }); const j = await runJob(job, tx("app.folder.job"));
  if (j.state === "done") toast(tx("app.folder.done", { n: j.result.added })); await load();
}
async function analyze(ids) {
  const { job } = await call("POST", "analyze", { ids }); const j = await runJob(job, tx("app.analyze.job", { n: ids.length }));
  if (j.state === "done") toast(j.result.failed ? tx("app.analyze.done_failed", { n: fmtN(j.result.analyzed), failed: fmtN(j.result.failed) }) : tx("app.analyze.done", { n: fmtN(j.result.analyzed) })); await load(); if (S.detail) selectTrack(S.detail.id);
}
async function autoCue(ids, mode = "missing") {
  ids = [...new Set(ids)]; if (!ids.length) return;
  if (ids.length === 1) {
    const b = $("#dAutoCue"); if (b) { b.disabled = true; b.textContent = tx("app.autocue.finding"); }
    const r = await call("POST", "autocue", { ids, mode }).catch(e => ({ error: e.message }));
    if (r.error) toast(tx("app.autocue.error", { msg: r.error }), 5000); else toast(r.added ? tx("app.autocue.placed", { n: r.added }) : tx("app.autocue.nothing"), 3500);
    if (S.detail && S.detail.id === ids[0]) { S.detail = await call("GET", "track/" + ids[0]); const t = S.byId.get(ids[0]); if (t) t.cues = S.detail.cue_list.length; renderDock(); paintRows(); }
    return;
  }
  const { job } = await call("POST", "autocue", { ids, mode }); const j = await runJob(job, tx("app.autocue.job", { n: ids.length }));
  if (j.state === "done") toast(tx("app.autocue.done_many", { cues: tx("app.n.cues", { n: j.result.cues }), tracks: tx("app.toolbar.count", { n: j.result.tracks }) }) + (j.result.skipped ? tx("app.autocue.skipped", { n: fmtN(j.result.skipped) }) : "") + (j.result.not_analyzed ? tx("app.autocue.not_analyzed", { n: fmtN(j.result.not_analyzed) }) : ""), 6000);
  await load(); if (S.detail) selectTrack(S.detail.id);
}
async function rateEnergy() {
  const { job } = await call("POST", "energy", {}); const j = await runJob(job, tx("app.energy.job"));
  if (j.state === "done" && j.result) toast(tx("app.energy.done", { n: j.result.rated }) + (j.result.kept ? tx("app.energy.kept", { n: fmtN(j.result.kept) }) : ""), 6000);
  await load(); if (S.detail) selectTrack(S.detail.id);
}
// "Choose the folder or drive they're on…": the person picks where the music is now; nothing to type
async function relink(roots) {
  roots = roots || await pickFolders({ purpose: "relink", multiple: true, fallback: "app.relink.prompt" }); if (!roots.length) return;
  let j; try { const { job } = await call("POST", "relink", { roots }); j = await runJob(job, tx("app.relink.job")); } catch (e) { relinkFailed(String(e && e.message || e), () => relink(roots)); return; }
  if (j.state === "done") { await load(); showReceipt(j.result.receipt, tx("app.relink.done", { fixed: fmtN(j.result.fixed), still: fmtN(j.result.still_missing) })); return j.result; }
  await load(); relinkFailed(txs(j, "message"), () => relink(roots));
}
// A search that could not finish says so and offers to try again; the bar never stays on "Relinking 0/31" (22 Oct 2026: the library was busy with the grid pass)
function relinkFailed(message, again) {
  openModal(`<div class="mh">${tx("relink.title")}</div><div class="body"><div style="font-size:15px">${esc(message)}</div></div>
    <div class="mf"><button id="rfClose">${tx("common.close")}</button><button class="primary" id="rfAgain">${tx("common.retry")}</button></div>`);
  $("#rfClose").onclick = closeModal;
  $("#rfAgain").onclick = async () => { closeModal(); await again(); };
}
// Missing files are looked for BEFORE the person is asked anything: Music, Downloads, Desktop and every mounted drive (server: locate.py), by name + size.
// Then one plain summary: "Found 412 of 430. 18 still missing." with the folder picker for the rest.
let AUTO_RELINK_BUSY = false;
const missingCount = () => (S.tracks || []).filter(t => t.missing).length;
const relinkSeen = v => { try { if (v === undefined) return localStorage.getItem("bp_relink_seen"); localStorage.setItem("bp_relink_seen", String(v)); } catch (e) { } return null; };
async function autoRelink(manual) {
  if (AUTO_RELINK_BUSY) return;
  if (!missingCount()) { if (manual) toast(tx("relink.none_missing")); return; }
  AUTO_RELINK_BUSY = true;
  try {
    const { job } = await call("POST", "relink", { auto: true }); const j = await runJob(job, tx("relink.auto.job"));
    await load(); relinkSeen(missingCount());
    if (j.state === "done" && j.result.total) relinkSummary(j.result, manual);
    else if (j.state === "error") relinkFailed(txs(j, "message"), () => autoRelink(true));
  } catch (e) { relinkSeen(missingCount()); relinkFailed(String(e && e.message || e), () => autoRelink(true)); } finally { AUTO_RELINK_BUSY = false; }
}
function relinkSummary(r, manual) {
  if (!r.still_missing) { toast(tx("relink.all_found", { total: fmtN(r.total) }), 5000); return; }
  openModal(`<div class="mh">${tx("relink.title")}</div><div class="body">
    <div style="font-size:15px;font-weight:600">${tx("relink.found_of", { found: fmtN(r.fixed), total: fmtN(r.total) })} ${tx("relink.still", { still: fmtN(r.still_missing) })}</div>
    <div class="hint" style="margin-top:10px">${tx("relink.looked_in", { where: esc((r.searched || []).join(", ")) })}${r.capped ? " " + tx("relink.capped") : ""}</div></div>
    <div class="mf"><button id="rlClose">${tx("common.close")}</button><button class="primary" id="rlPick">${tx("relink.choose_btn")}</button></div>`);
  $("#rlClose").onclick = closeModal;
  $("#rlPick").onclick = async () => { closeModal(); await relink(); };
}
const _arLoad = load;
load = async function () { const r = await _arLoad.apply(this, arguments); if (!AUTO_RELINK_BUSY && missingCount() && String(missingCount()) !== relinkSeen()) setTimeout(autoRelink, 1500); return r; };

// ---------------------------------------------------------------- update + problem notices
let noticeDismissed = false;
// release notes in the chosen language when the update listing has them ("notes_es" next to "notes"); English otherwise
const updNotes = a => { const n = a && a["notes_" + I18N.lang]; return (Array.isArray(n) && n.length ? n : a && a.notes) || []; };
async function noticeBar() {
  const el = $("#notice"); if (!el) return;
  const [u, cr] = await Promise.all([call("GET", "update").catch(() => null), call("GET", "crashes").catch(() => [])]);
  if (noticeDismissed) { el.style.display = "none"; return; }
  if (u && u.available) {
    el.innerHTML = `${txh("app.notice.update_html", { version: u.available.version, imp_html: u.available.critical ? tx("app.notice.important") : "" })}<div class="hint">${updNotes(u.available).slice(0, 3).map(esc).join(" · ")}</div><div class="nb"><button class="primary" id="nDl">${tx("app.notice.download")}</button><button id="nLater">${tx("app.notice.later")}</button></div>`;
    el.style.display = "block";
    $("#nLater").onclick = () => { noticeDismissed = true; el.style.display = "none"; };
    $("#nDl").onclick = async () => {
      $("#nDl").disabled = true; $("#nDl").textContent = tx("app.notice.downloading");
      try { const { job } = await call("POST", "update/download", {}); const j = await runJob(job, tx("app.notice.download_job")); if (j.state === "done") { el.style.display = "none"; toast(tx("app.notice.saved"), 8000); } else { $("#nDl").disabled = false; $("#nDl").textContent = tx("app.notice.download"); } }
      catch (e) { toast(e.message, 6000); $("#nDl").disabled = false; $("#nDl").textContent = tx("app.notice.download"); }
    };
  } else if (cr.length) {
    el.innerHTML = `${tx("app.notice.problem_html")}<div class="nb"><button class="primary" id="nSend">${tx("app.notice.send")}</button><button id="nDis">${tx("app.notice.dismiss")}</button></div>`;
    el.style.display = "block";
    $("#nSend").onclick = sendReport; $("#nDis").onclick = async () => { await call("POST", "crashes/seen", {}); el.style.display = "none"; };
  } else el.style.display = "none";
}
// background re-analysis of tracks analyzed by an older SpinList (1.0.3): a small progress line, then one notice when it is done
async function bgReanalysis() {
  const r = await call("GET", "reanalysis").catch(() => null); const el = $("#bgjob"); if (!r || !el) return;
  const busy = r.state === "running" || r.state === "paused";
  if (gridUpBusy) { setTimeout(bgReanalysis, 3000); return; }              // the grid upgrade is using the progress line
  if (busy && r.total) {
    $("#bgMsg").textContent = `${r.state === "paused" ? tx("app.bg.paused") : tx("app.bg.improving")} · ${fmtN(Math.min(r.done, r.total))} / ${fmtN(r.total)}`;
    $("#bgBar").style.width = (r.done / r.total * 100) + "%"; el.style.display = "block";
  } else el.style.display = "none";
  const n = $("#notice");
  if (r.notice && n && n.style.display !== "block") {
    n.innerHTML = `<b>${esc(txs(r.notice, "title") || tx("app.notice.grids_improved"))}</b><div class="hint">${esc((r.notice.text_parts ? txl(r.notice, "text_parts").join(" ") : txs(r.notice, "text")).replace(/^Beat grids improved:\s*/, ""))}</div><div class="nb"><button class="primary" id="nReOk">${tx("app.notice.ok")}</button>${r.notice.undo ? `<button id="nReUndo">${tx("app.notice.undo_cue")}</button>` : ""}</div>`;
    n.style.display = "block";
    $("#nReOk").onclick = async () => { await call("POST", "reanalysis/seen", {}).catch(() => { }); n.style.display = "none"; };
    if (r.notice.undo) $("#nReUndo").onclick = async () => { n.style.display = "none"; await undoCueMove(); };
  }
  if (busy && !bgReanalysis.reload) bgReanalysis.reload = true;
  if (!busy && bgReanalysis.reload) { bgReanalysis.reload = false; load(); }            // show the new BPMs and cues
  setTimeout(bgReanalysis, busy ? 3000 : r.state === "idle" ? 10000 : 60000);
}
// ---------------------------------------------------------------- 1.2.0: "Upgrade grids to the new engine" (opt-in; gridupgrade.py)
let gridUpBusy = false;
function gridUpInfoHtml(g) {
  if (!g) return "";
  const c = g.counts || {}, out = [];
  if (g.checking) return `<div>${tx("app2.grid.checking")}</div>`;
  if (g.state === "running" || g.state === "undoing") out.push(esc(txs(g, "message")) + (g.total ? ` · ${fmtN(Math.min(g.done, g.total))} / ${fmtN(g.total)}` : ""));
  else {
    out.push(c.upgrade ? tx("app2.grid.count", { n: c.upgrade }) : tx("app2.grid.none"));
    if (c.edited) out.push(tx("app2.grid.edited", { n: c.edited }));
    if (c.waiting) out.push(tx("app2.grid.waiting", { n: c.waiting }));
    const l = g.last;
    if (l && l.upgraded != null) out.push(tx("app2.grid.done", { n: l.upgraded }) + (l.edited ? " " + tx("app2.grid.kept", { n: l.edited }) : "") + (l.upgraded ? " " + tx("app2.grid.usb") : ""));
    if (l && l.undone != null) out.push(tx("app2.grid.undone", { n: l.undone }) + (l.kept ? " " + tx("app2.grid.undone_kept", { n: l.kept }) : ""));
  }
  return out.map(x => `<div>${x}</div>`).join("");
}
async function startGridUpgrade() {
  const g = await call("GET", "grid-upgrade").catch(() => null);
  if (!g || !g.can_upgrade) return;
  if (!confirm(tx("app2.grid.confirm", { n: fmtN(g.counts.upgrade) }))) return;
  const r = await call("POST", "grid-upgrade/start", {}).catch(e => ({ error: e.message }));
  if (r.error || r.started === false) { toast(txs(r, "error") || r.error, 6000); return; }
  gridUpBusy = true;
  const bg = $("#bgjob"), n = $("#notice");
  if (n && n.dataset.gridOffer) { n.style.display = "none"; delete n.dataset.gridOffer; }
  for (;;) {
    const s = await call("GET", "grid-upgrade").catch(() => null);
    if (!s) break;
    if ($("#hGuInfo")) $("#hGuInfo").innerHTML = gridUpInfoHtml(s);
    if (s.state === "running" || s.state === "undoing") {
      if (bg) { $("#bgMsg").textContent = `${txs(s, "message")}${s.total ? ` · ${fmtN(Math.min(s.done, s.total))} / ${fmtN(s.total)}` : ""}`; $("#bgBar").style.width = (s.total ? s.done / s.total * 100 : 0) + "%"; bg.style.display = "block"; }
      await new Promise(res => setTimeout(res, 1500));
      continue;
    }
    if (bg) bg.style.display = "none";
    if (s.last && s.last.upgraded != null) toast(tx("app2.grid.done", { n: s.last.upgraded }) + (s.last.edited ? " " + tx("app2.grid.kept", { n: s.last.edited }) : ""), 8000);
    await call("POST", "grid-upgrade/seen", {}).catch(() => { });
    if ($("#hGuInfo")) { $("#hGuInfo").innerHTML = gridUpInfoHtml(s); if ($("#hGuGo")) $("#hGuGo").disabled = true; }
    break;
  }
  gridUpBusy = false; load();
}
async function undoGridUpgrade() {
  if (!confirm(tx("app2.grid.undo_confirm"))) return;
  gridUpBusy = true;
  const r = await call("POST", "grid-upgrade/undo", {}).catch(e => ({ error: e.message }));
  gridUpBusy = false;
  toast(r.error ? r.error : tx("app2.grid.undone", { n: r.restored }) + (r.kept ? " " + tx("app2.grid.undone_kept", { n: r.kept }) : ""), 7000);
  await call("POST", "grid-upgrade/seen", {}).catch(() => { });
  closeModal(); load();
}
// the one-time offer after updating to 1.2: shown once, in the notice bar, until the person upgrades or says not now
async function gridOffer() {
  const g = await call("GET", "grid-upgrade").catch(() => null), n = $("#notice");
  if (g && g.checking && (gridOffer.tries = (gridOffer.tries || 0) + 1) < 40) { setTimeout(gridOffer, 6000); return; }      // a big library is still being counted
  if (!g || !g.offer || !n || n.style.display === "block") return;
  n.dataset.gridOffer = "1";
  n.innerHTML = `<b>${tx("app.notice.grid_offer_title")}</b><div class="hint">${tx("app.notice.grid_offer")}</div><div class="nb"><button class="primary" id="nGuGo">${tx("app2.grid.btn")}</button><button id="nGuLater">${tx("app.notice.grid_later")}</button></div>`;
  n.style.display = "block";
  $("#nGuGo").onclick = () => startGridUpgrade();
  $("#nGuLater").onclick = async () => { await call("POST", "grid-upgrade/dismiss", {}).catch(() => { }); n.style.display = "none"; delete n.dataset.gridOffer; };
}
// Undo the one-time 1.0.3 move of hand-set MP3/AAC cues: from the notice, or later from Help (while there is something to undo)
async function undoCueMove() {
  const u = await call("POST", "reanalysis/undo-cues", {}).catch(e => ({ error: e.message })); await call("POST", "reanalysis/seen", {}).catch(() => { });
  const n = $("#notice"); if (n && $("#nReUndo")) n.style.display = "none";
  toast(u.error ? u.error : tx("app.undo_cues.done", { n: u.restored }) + (u.changed_since ? tx("app.undo_cues.changed", { n: u.changed_since }) : ""), 6000); load();
  return u;
}
async function sendReport() {
  const r = await call("GET", "crash-report");
  await navigator.clipboard.writeText(r.text).catch(() => { });
  const em = r.support_email || "";
  if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(em) && !/YOUR-/i.test(em)) window.open("mailto:" + em + "?subject=" + encodeURIComponent("SpinList problem report") + "&body=" + encodeURIComponent(tx("app.report.mail_body")));
  await call("POST", "crashes/seen", {}); toast(tx("app.report.copied"), 6000); noticeBar();
}

// ---------------------------------------------------------------- delete tracks (safe, verified, undoable)
function updateSelBar() {
  const el = $("#selBar"); if (!el) return; const n = S.sel.size;
  el.innerHTML = n ? `<span class="meta">${tx("app.sel.count", { n })}</span><button class="danger" id="selDel" title="${esc(tx("app.sel.delete_tip"))}">${tx("app.sel.delete")}</button>` : "";
  if (n) $("#selDel").onclick = () => removeTracks([...S.sel]);
}
async function removeTracks(ids) {
  ids = [...new Set(ids)].filter(Number.isInteger); if (!ids.length) return;
  let p; try { p = await call("POST", "tracks/remove-plan", { ids }); } catch (e) { return toast(e.message, 5000); }
  const mb = b => b >= 1e9 ? fmtN(+(b / 1e9).toFixed(1)) + " GB" : fmtN(Math.max(1, Math.round((b) / 1048576))) + " MB";
  openModal(`<div class="mh">${tx("app.rm.title", { n: p.n })}</div><div class="body">
    <div class="hint" style="margin-bottom:12px">${p.sample.map(esc).join("<br>")}${p.n > p.sample.length ? txh("app.rm.more_html", { n: fmtN(p.n - p.sample.length) }) : ""}</div>
    <label style="display:block;padding:10px 12px;border:1px solid var(--line);border-radius:9px;margin-bottom:8px;cursor:pointer"><input type="radio" name="rmMode" value="lib" checked> <b>${tx("app.rm.lib_only")}</b><div class="hint" style="margin:3px 0 0 22px">${tx("app.rm.lib_only_hint")}</div></label>
    <label style="display:block;padding:10px 12px;border:1px solid var(--line);border-radius:9px;cursor:pointer"><input type="radio" name="rmMode" value="trash" ${p.files_on_disk ? "" : "disabled"}> <b>${tx("app.rm.trash")}</b><div class="hint" style="margin:3px 0 0 22px">${p.files_on_disk ? tx("app.rm.trash_hint", { n: p.files_on_disk, size: mb(p.bytes_on_disk) }) : tx("app.rm.trash_none")}</div></label>
    <div class="hint" style="margin-top:12px">${tx("app.rm.also", { n: p.n, pls: tx("app.rm.pls", { n: p.n_playlists }) })}${p.cues ? tx("app.rm.and_cues", { cues: tx("app.rm.cues", { n: p.cues }) }) : ""}.${p.on_usb ? tx("app.rm.on_usb", { n: p.on_usb, c: String(p.on_usb) }) : ""} ${tx("app.rm.undo_after")}</div></div>
    <div class="mf"><button id="rmCancel">${tx("common.cancel")}</button><button class="primary danger" id="rmGo">${tx("app.rm.go", { n: p.n })}</button></div>`);
  $("#rmCancel").onclick = closeModal;
  $("#rmGo").onclick = async () => {
    const trash = document.querySelector('input[name="rmMode"]:checked').value === "trash";
    $("#rmGo").disabled = true; $("#rmGo").textContent = tx("common.working");
    let r; try { r = await call("POST", "tracks/remove", { ids, trash_files: trash }); } catch (e) { closeModal(); return toast(e.message, 6000); }
    closeModal(); S.sel = new Set(); S.detail = null; S.health = null; await load();
    if (r.n_file_failures || !r.receipt.ok) { showReceipt(r.receipt, tx("app.rm.partial", { tracks: tx("app.rm.n_tracks", { n: r.removed }), files: tx("app.rm.n_files", { n: r.n_file_failures }) })); }
    toastUndo(tx("app.rm.done", { tracks: tx("app.rm.n_tracks", { n: r.removed }) }) + (r.trashed ? tx("app.rm.done_trash", { files: tx("app.rm.n_files", { n: r.trashed }) }) : ""), r.undo);
  };
}
function toastUndo(msg, token) {
  const t = $("#toast"); t.innerHTML = `${esc(msg)} <button id="undoBtn" style="margin-left:10px">${tx("common.undo")}</button>`; t.style.display = "block";
  clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 20000);
  $("#undoBtn").onclick = async () => {
    $("#undoBtn").disabled = true;
    try { const r = await call("POST", "tracks/undo", { token }); await load(); toast(tx("app.rm.restored", { tracks: tx("app.rm.n_tracks", { n: r.restored }) }) + (r.files_restored ? tx("app.rm.restored_files", { files: tx("app.rm.n_files", { n: r.files_restored }) }) : ""), 5000); if (r.files_not_restored.length) showReceipt(r.receipt); }
    catch (e) { toast(e.message, 6000); }
  };
}

// ---------------------------------------------------------------- player menu (Rekordbox: Preferences > Devices > Category / Sort)
// the player-menu entries come from the engine in English ("Original artist"); show them in the chosen language when a key exists
const cdjLab = s => { const k = "cdj.lab." + String(s).toLowerCase().replace(/[^a-z0-9]+/g, "_"); return I18N.has(k) ? tx(k) : s; };
function cdjMenuSummary(m) {
  if (!m) return `<span class="hint">${tx("app.cdj.default")}</span>`;
  const lab = (list, id) => { const x = list.find(x => x.id === id); return x ? cdjLab(x.label) : undefined; };
  const cats = m.custom || Object.keys(m.labels || {}).length ? m.chosen.categories.map(id => (m.labels || {})[id] || lab(m.categories, id)).join(", ") : tx("app.cdj.default");
  return `${esc(cats)}${m.dj_name ? txh("app.cdj.dj_name_html", { name: m.dj_name }) : ""}`;
}
async function cdjMenuModal(back) {
  const m = await call("GET", "cdj-menu");
  const st = { cats: [...m.chosen.categories], sorts: new Set(m.chosen.sorts), name: m.dj_name, labels: { ...m.labels } };
  const word = id => (m.categories.find(c => c.id === id) || {}).word;
  const label = id => { const c = m.categories.find(c => c.id === id); return c ? cdjLab(c.label) : undefined; };
  const order = () => [...st.cats, ...m.categories.map(c => c.id).filter(id => !st.cats.includes(id))];
  let drag = null;
  const draw = () => {
    const shown = new Set(st.cats);
    $("#modal").innerHTML = `<div class="mh">${tx("app.cdjm.title")}</div><div class="body">
      <div class="hint" style="margin-bottom:6px">${tx("app.cdjm.hint")}</div>
      <div class="pl-pick" id="cmCats" style="max-height:260px">${order().map(id => `<label draggable="true" data-c="${id}" style="cursor:grab${shown.has(id) ? "" : ";opacity:.55"}"><span class="dim">⠿</span><input type="checkbox" data-cc="${id}" ${shown.has(id) ? "checked" : ""}> ${st.labels[id] ? `<b>${esc(st.labels[id])}</b> <span class="dim">(${esc(label(id))})</span>` : esc(label(id))}<button class="ghost" data-rn="${id}" title="${esc(tx("app.cdjm.rename_tip"))}" style="margin-left:auto;padding:0 8px">✎</button></label>`).join("")}</div>
      <div class="hint" style="margin-top:4px">${tx("app.cdjm.experiment")}</div>
      <div class="hint" style="margin:12px 0 6px">${tx("app.cdjm.sorts")}</div>
      <div class="pl-pick" style="display:grid;grid-template-columns:repeat(3,1fr);max-height:none">${m.sorts.map(s => `<label><input type="checkbox" data-s="${s.id}" ${st.sorts.has(s.id) ? "checked" : ""}> ${esc(cdjLab(s.label))}</label>`).join("")}</div>
      <div class="hint" style="margin:12px 0 6px">${tx("app.cdjm.dj_name_html")}</div>
      <input id="cmName" maxlength="${m.dj_name_max}" value="${esc(st.name)}" placeholder="${esc(tx("app.cdjm.dj_name_ph"))}" style="width:100%">
      <div class="hint" style="margin-top:10px">${tx("app.cdjm.written")}</div></div>
      <div class="mf"><button class="ghost" id="cmReset">${tx("app.cdj.default")}</button><button class="ghost" id="cmPick" style="margin-right:auto" title="${esc(tx("app.cdjm.pick_tip"))}">${tx("app.cdjm.pick")}</button><button id="cmCancel">${tx("common.cancel")}</button><button class="primary" id="cmSave">${tx("common.save")}</button></div>`;
    $("#modal").querySelectorAll("[data-cc]").forEach(cb => cb.onchange = () => { const id = +cb.dataset.cc; st.cats = cb.checked ? order().filter(x => x === id || st.cats.includes(x)) : st.cats.filter(x => x !== id); draw(); });
    $("#modal").querySelectorAll("[data-rn]").forEach(b => b.onclick = e => {
      e.preventDefault(); const id = +b.dataset.rn;
      const v = prompt(tx("app.cdjm.name_prompt", { label: label(id), max: m.label_max, word: word(id) }), st.labels[id] || word(id));
      if (v === null) return; const t = v.trim().toUpperCase();
      if (!t || t === word(id)) delete st.labels[id]; else st.labels[id] = t.slice(0, m.label_max);
      st.name = $("#cmName").value; draw();
    });
    $("#modal").querySelectorAll("[data-s]").forEach(cb => cb.onchange = () => { cb.checked ? st.sorts.add(+cb.dataset.s) : st.sorts.delete(+cb.dataset.s); });
    $("#modal").querySelectorAll("[data-c]").forEach(el => {
      el.ondragstart = e => { drag = +el.dataset.c; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", el.dataset.c); };
      el.ondragover = e => e.preventDefault();
      el.ondrop = e => {
        e.preventDefault(); const to = +el.dataset.c; if (drag === null || drag === to) return;
        const all = order().filter(x => x !== drag); all.splice(all.indexOf(to) + (e.offsetY > el.offsetHeight / 2 ? 1 : 0), 0, drag);
        const vis = new Set(st.cats); vis.add(drag); st.cats = all.filter(x => vis.has(x)); drag = null; draw();
      };
    });
    $("#cmName").oninput = e => st.name = e.target.value;
    $("#cmCancel").onclick = back;
    $("#cmPick").onclick = () => { st.cats = [...m.pick.categories]; st.sorts = new Set(m.pick.sorts); st.name = $("#cmName").value; draw(); };
    $("#cmReset").onclick = async () => { st.name = $("#cmName").value; S.cdjMenu = await call("POST", "cdj-menu", { reset: true, dj_name: st.name }).catch(e => (toast(e.message, 5000), null)) || S.cdjMenu; if (S.cdjMenu) { toast(tx("app.cdjm.reset_done")); back(); } };
    $("#cmSave").onclick = async () => {
      try { S.cdjMenu = await call("POST", "cdj-menu", { categories: st.cats, sorts: [...st.sorts], labels: st.labels, dj_name: $("#cmName").value }); }
      catch (e) { return toast(e.message, 5000); }
      toast(tx("app.cdjm.saved"), 4000); back();
    };
  };
  draw();
}

// ---------------------------------------------------------------- modal + USB export
function openModal(html) { $("#modal").innerHTML = html; $("#modalBg").style.display = "flex"; }
function closeModal() { $("#modalBg").style.display = "none"; }
$("#modalBg").addEventListener("mousedown", e => { if (e.target.id === "modalBg") closeModal(); });
$("#btnUsb").onclick = () => openUsb();
async function openUsb(vol, plIds) {
  S.volumes = await call("GET", "volumes");
  try { S.cdjMenu = await call("GET", "cdj-menu"); } catch (e) { S.cdjMenu = null; }
  const first = vol || (S.volumes.find(v => v.has_pioneer) || S.volumes.find(v => v.removable) || S.volumes[0] || {}).path;
  const st = { target: first, playlists: new Set(plIds || (S.view.type === "pl" ? [S.view.id] : [])), mode: "copy", deep: false, clean: true, sel: !plIds && S.sel.size > 1 };
  const files = S.playlists.filter(p => !p.is_folder);
  const draw = () => {
    $("#modal").innerHTML = `<div class="mh">${tx("app.usb.title")}</div><div class="body">
      <div class="hint" style="margin-bottom:8px">${tx("app.usb.step1")}</div>
      ${S.volumes.map(v => `<div class="vol ${v.path === st.target ? "on" : ""}" data-p="${esc(v.path)}"><div style="font-size:22px">${v.has_pioneer ? "🔌" : "💾"}</div><div style="flex:1"><b>${esc(v.name)}</b> <span class="dim">${esc(v.fs || "?")} · ${v.protocol || tx("app.usb.internal")}${v.has_pioneer ? tx("app.usb.has_pioneer") : ""}</span><div class="u"><i style="width:${v.used / v.total * 100}%"></i></div></div><div class="dim">${esc(tx("app.side.gb_free", { gb: fmtN(Math.round(v.free / 1e9)) }))}</div></div>`).join("") || `<div class="hint">${tx("app.usb.no_drives")}</div>`}
      <div class="hint" style="margin:12px 0 6px">${tx("app.usb.step2")} ${S.sel.size > 1 ? `<label style="margin-left:10px"><input type="checkbox" id="useSel" ${st.sel ? "checked" : ""}> ${esc(tx("app.usb.also_sel", { n: fmtN(S.sel.size) }))}</label>` : ""}</div>
      <div class="pl-pick">${files.map(p => `<label><input type="checkbox" data-pl="${p.id}" ${st.playlists.has(p.id) ? "checked" : ""}> ${esc(p.name)} <span class="dim">${fmtN(p.tracks.length)}${p.smart ? tx("app.usb.smart") : ""}</span></label>`).join("") || `<span class="hint">${tx("app.usb.no_pl")}</span>`}</div>
      <div style="margin-top:6px"><button class="ghost" id="allPl">${tx("app.usb.select_all")}</button><button class="ghost" id="noPl">${tx("common.none")}</button></div>
      <div class="hint" style="margin:10px 0 6px">${tx("app.usb.step3")}</div>
      <div class="seg"><button data-m="copy" class="${st.mode === "copy" ? "on" : ""}">${tx("app.usb.copy_audio")}</button><button data-m="inplace" class="${st.mode === "inplace" ? "on" : ""}">${tx("app.usb.inplace")}</button></div>
      <div style="margin-top:8px"><label><input type="checkbox" id="oClean" ${st.clean ? "checked" : ""}> ${tx("app.usb.clean")}</label> &nbsp; <label><input type="checkbox" id="oDeep" ${st.deep ? "checked" : ""}> ${tx("app.usb.deep")}</label></div>
      <div class="hint" style="margin:14px 0 6px">${tx("app.usb.step4")}</div>
      <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap"><select id="oColor"><option value="">${tx("app.usb.color_orig")}</option>${(typeof WV_ORDER !== "undefined" ? WV_ORDER : []).filter(k => k !== "rgb").map(k => `<option value="${k}" ${S.cdjColor === k ? "selected" : ""}>${WV_STYLES[k]}</option>`).join("")}<option value="testgreen" ${S.cdjColor === "testgreen" ? "selected" : ""}>${tx("app.usb.color_test")}</option></select><canvas id="oColorPrev" width="360" height="54" style="width:360px;height:54px;border-radius:10px;border:1px solid var(--hair)"></canvas></div>
      <label style="display:block;margin-top:8px"><input type="checkbox" id="oDrop3" ${S.cdjDrop3 ? "checked" : ""}> ${tx("app.usb.drop3_html")}</label>
      <div class="hint" style="margin-top:6px">${tx("app.usb.color_hint_html")}</div>
      ${S.cdjMenu && S.cdjMenu.disabled ? "" : `<div class="hint" style="margin:14px 0 6px">${tx("app.usb.step5")}</div>
      <div style="display:flex;gap:12px;align-items:center"><span id="oMenuSum" style="flex:1">${cdjMenuSummary(S.cdjMenu)}</span><button id="oMenu">${tx("app.usb.change")}</button></div>`}
      <div id="report" class="report" style="margin-top:12px"></div></div>
      <div class="mf"><span class="hint" id="exSummary" style="margin-right:auto"></span><button id="mCancel">${tx("common.close")}</button><button id="mCheck">${tx("app.usb.check_first")}</button><button class="primary" id="mGo">${tx("common.export")}</button></div>`;
    $("#modal").querySelectorAll(".vol").forEach(el => el.onclick = () => { st.target = el.dataset.p; draw(); });
    $("#modal").querySelectorAll("[data-pl]").forEach(cb => cb.onchange = () => { cb.checked ? st.playlists.add(+cb.dataset.pl) : st.playlists.delete(+cb.dataset.pl); });
    $("#modal").querySelectorAll("[data-m]").forEach(b => b.onclick = () => { st.mode = b.dataset.m; draw(); });
    if ($("#useSel")) $("#useSel").onchange = e => st.sel = e.target.checked;
    $("#oClean").onchange = e => st.clean = e.target.checked; $("#oDeep").onchange = e => st.deep = e.target.checked;
    $("#oDrop3").onchange = e => { S.cdjDrop3 = e.target.checked; try { localStorage.setItem("bp_cdj_drop3", S.cdjDrop3 ? "1" : ""); } catch (er) { } };
    $("#oColor").onchange = e => { S.cdjColor = e.target.value; try { localStorage.setItem("bp_cdj_colorway", S.cdjColor); } catch (er) { } cdjPreview($("#oColorPrev"), S.cdjColor); };
    cdjPreview($("#oColorPrev"), S.cdjColor);
    $("#allPl").onclick = () => { files.forEach(p => st.playlists.add(p.id)); draw(); }; $("#noPl").onclick = () => { st.playlists.clear(); draw(); };
    $("#mCancel").onclick = closeModal; $("#mCheck").onclick = () => check(); $("#mGo").onclick = go;
    if ($("#oMenu")) $("#oMenu").onclick = () => cdjMenuModal(() => { openModal(""); draw(); });   // hidden when features.CDJ_EXPORT_V2 is off
  };
  const payload = () => ({ target: st.target, playlists: [...st.playlists], tracks: st.sel ? [...S.sel] : undefined, mode: st.mode });
  const check = async () => {
    if (!st.target) return toast(tx("app.usb.pick_drive")); $("#report").innerHTML = `<span class="hint">${tx("app.usb.checking")}</span>`;
    const r = await call("POST", "usb/preflight", payload()); const s = r.stats || {};
    $("#report").innerHTML = `<ul style="padding-left:18px;margin:0">${txl(r, "blockers").map(b => `<li class="b">✕ ${esc(b)}</li>`).join("")}${txl(r, "warnings").map(b => `<li class="w">⚠ ${esc(b)}</li>`).join("")}${!r.blockers.length ? `<li class="g">${tx("app.usb.ready", { n: s.tracks || 0 })}${s.need_bytes ? tx("app.usb.to_copy", { size: s.need_bytes >= 1e9 ? fmtN(+(s.need_bytes / 1e9).toFixed(1)) + " GB" : fmtN(Math.max(1, Math.round((s.need_bytes) / 1e6))) + " MB" }) : tx("app.usb.nothing_new")}</li>` : ""}</ul>${(r.issues || []).length ? `<details style="margin-top:6px"><summary class="hint">${tx("app.usb.details", { n: r.issues.length })}</summary>${r.issues.slice(0, 60).map(i => `<div class="${i.level === "blocker" ? "b" : "w"}" style="font-size:11.5px">${esc(txs(i, "msg"))}</div>`).join("")}</details>` : ""}`;
    return r;
  };
  const go = async () => {
    if (!st.target) return toast(tx("app.usb.pick_drive")); if (!st.playlists.size && !st.sel) return toast(tx("app.usb.pick_one_pl"));
    const r = await check(); if (r.blockers.length) return;
    const gone = (r.dropped || []).length ? tx("app.usb.dropped", { n: r.dropped.length, names: r.dropped.slice(0, 6).join(", "), more: r.dropped.length > 6 ? tx("app.usb.dropped_more", { n: fmtN(r.dropped.length - 6) }) : "" }) : "";
    if (!confirm(tx("app.usb.confirm", { name: S.volumes.find(v => v.path === st.target).name, gone }))) return;
    closeModal(); const { job } = await call("POST", "usb/export", { ...payload(), clean_junk: st.clean, deep: st.deep, colorway: S.cdjColor || "", drop_3band: !!S.cdjDrop3 });
    const j = await runJob(job, tx("app.usb.exporting")); if (j.state !== "done") return;
    const x = j.result, v = x.verify;
    openModal(`<div class="mh">${v.ok ? tx("app.usb.ready_booth") : tx("app.usb.with_problems")}</div><div class="body report"><ul style="padding-left:18px">
      <li class="g">${tx("app.usb.summary", { tracks: fmtN(x.tracks), copied: fmtN(x.copied), skipped: fmtN(x.skipped), anlz: x.anlz })}</li>
      <li class="${v.ok ? "g" : "b"}">${v.ok ? tx("app.usb.verified", { n: v.checked }) : tx("app.usb.problems", { n: v.problems.length })}</li>
      ${v.problems.slice(0, 20).map(p => `<li class="b">${esc(I18N.has("xp.res.kind_" + p.kind) ? tx("xp.res.kind_" + p.kind) : p.kind)}: ${esc(p.path)}</li>`).join("")}${txl(x, "warnings").slice(0, 8).map(w => `<li class="w">${esc(w)}</li>`).join("")}
      ${x.backup ? `<li class="hint">${esc(tx("app.usb.prev_db", { path: x.backup }))}</li>` : ""}</ul>
      <div class="hint">${tx("app.usb.eject_hint")}</div></div>
      <div class="mf"><button id="mUndo">${tx("app.usb.undo")}</button><button id="mVerify">${tx("app.usb.deep_verify")}</button><button id="mEject" class="primary">${tx("app.usb.eject_usb")}</button><button id="mClose">${tx("common.close")}</button></div>`);
    $("#mClose").onclick = closeModal;
    $("#mUndo").onclick = async () => { try { const r = await call("POST", "usb/restore", { target: st.target }); toast(tx("app.usb.restored", { file: r.restored.split("/").pop() }), 4000); } catch (e) { toast(e.message, 6000); } };
    $("#mVerify").onclick = async () => { closeModal(); const { job } = await call("POST", "usb/verify", { target: st.target }); const j = await runJob(job, tx("app.usb.deep_verify")); toast(j.result?.ok ? tx("app.usb.read_back_ok") : tx("app.usb.read_back_problems", { n: j.result?.problems.length }), 6000); };
    $("#mEject").onclick = () => ejectDrive(st.target);
  };
  openModal(""); draw(); if (st.playlists.size || st.sel) check();
}

// ---------------------------------------------------------------- welcome
function welcome() {
  return `<div class="welcome"><h1>${tx("app2.welcome.title")}</h1><div class="hint">${tx("app2.welcome.sub")}</div>
    <div class="card"><div style="flex:1"><b>${tx("app2.welcome.import_title")}</b><div class="hint">${tx("app2.welcome.import_hint")}</div></div><button class="primary" id="wImport">${tx("common.import")}</button></div>
    <div class="card"><div style="flex:1"><b>${tx("app2.welcome.folder_title")}</b><div class="hint">${tx("app2.welcome.folder_hint")}</div></div><button id="wFolder">${tx("app2.welcome.add_folder")}</button></div></div>`;
}
function wireWelcome() { $("#wImport") && ($("#wImport").onclick = importRb); $("#wFolder") && ($("#wFolder").onclick = addFolder); }

// ---------------------------------------------------------------- keyboard + search
$("#q").addEventListener("input", e => { S.q = e.target.value; renderToolbar(); renderGrid(true); });
document.addEventListener("keydown", e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (e.key === "/" && !typing) { e.preventDefault(); $("#q").focus(); return; }
  if ((e.metaKey || e.ctrlKey) && e.key === "f") { e.preventDefault(); $("#q").focus(); return; }
  if (e.key === "Escape") { if ($("#modalBg").style.display === "flex") closeModal(); else { S.q = ""; $("#q").value = ""; $("#q").blur(); render(); } return; }
  if (typing) return;
  if (e.key === " ") { e.preventDefault(); const id = S.detail?.id; if (id) playTrack(id); }
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); const cur = S.list.findIndex(t => t.id === S.detail?.id), nx = Math.max(0, Math.min(S.list.length - 1, cur + (e.key === "ArrowDown" ? 1 : -1)));
    if (S.list[nx]) { S.sel = new Set([S.list[nx].id]); S.anchor = nx; selectTrack(S.list[nx].id); const g = $("#grid"); if (nx * ROW < g.scrollTop) g.scrollTop = nx * ROW; else if ((nx + 2) * ROW + 30 > g.scrollTop + g.clientHeight) g.scrollTop = (nx + 2) * ROW + 30 - g.clientHeight; paintRows(); }
  }
  else if (e.key === "Enter") { if (S.detail) playTrack(S.detail.id); }
  else if ((e.key === "Delete" || e.key === "Backspace") && S.sel.size && $("#modalBg").style.display !== "flex") { e.preventDefault(); removeTracks([...S.sel]); }
  else if (/^[1-8]$/.test(e.key) && S.detail) setCue(+e.key);
  else if (e.shiftKey && /^Digit[1-8]$/.test(e.code) && S.detail) setCue(+e.code.slice(-1), true);
  else if (e.key === "a" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); S.sel = new Set(S.list.map(t => t.id)); paintRows(); }
});

load().then(refreshVolumes).then(noticeBar).then(() => { bgReanalysis(); setTimeout(gridOffer, 8000); }).then(async () => {
  // deep links used for marketing screenshots: #shot=library|playlist|health|usb|wizard
  const m = /shot=(\w+)/.exec(location.hash); if (!m) return; const k = m[1];
  const pick = async n => { S.sel = new Set([S.list[n].id]); await selectTrack(S.list[n].id); render(); };
  if (k === "library") { S.view = { type: "all" }; render(); await pick(3); }
  else if (k === "playlist") { const p = S.playlists[0]; S.view = { type: "pl", id: p.id }; S.userSorted = false; render(); await new Promise(r => setTimeout(r, 700)); await pick(3); }
  else if (k === "health") { S.view = { type: "health" }; S.health = await call("GET", "health-report"); render(); }
  else if (k === "usb") { const v = S.volumes.find(v => v.fs === "exfat" && v.has_pioneer) || S.volumes.find(v => v.has_pioneer); S.view = { type: "usb", vol: v.path }; S.usb = { vol: v.path, tab: "cdj", pl: null, path: "/", data: null }; render(); }
  else if (k === "wave") { const m2 = /track=(\d+)/.exec(location.hash), p2 = /pos=(\d+)/.exec(location.hash); S.view = { type: "all" }; render(); await selectTrack(+m2[1]); WV.pos = p2 ? +p2[1] : 60; const sm = /style=(\w+)/.exec(location.hash); if (sm) { WV.style = sm[1]; WV.cache = null; } WV.dirty = true; wvFrame(true); }
  else if (k === "wizard") { const v = S.volumes.find(v => v.fs === "exfat" && v.has_pioneer) || S.volumes[0]; S.view = { type: "health" }; S.health = await call("GET", "health-report"); render(); newTracksWizard(); }
});
setInterval(refreshVolumes, 8000);


// ---------------------------------------------------------------- health dashboard
async function renderHealth() {
  const g = $("#grid"); g.onscroll = null;
  if (!S.health) S.health = await call("GET", "health-report");
  const H = S.health, col = H.score >= 85 ? "var(--good)" : H.score >= 60 ? "var(--warn)" : "var(--bad)";
  const sev = { high: "var(--bad)", med: "var(--warn)", low: "var(--accent2)", info: "var(--faint)" };
  const view = { missing: "missing", unanalyzed: "unanalyzed", noenergy: "noenergy", dupes: "dupes" };
  const fixLbl = { empty: tx("app2.health.fix_empty"), relink: tx("app2.health.fix_relink"), dedupe: tx("app2.health.fix_dedupe"), analyze: tx("app.dock.analyze_now"), energy: tx("app2.health.fix_energy") };
  const nEmpty = (H.items.find(i => i.id === "empty") || {}).n || 0, nDup = (H.items.find(i => i.id === "dupes") || {}).n || 0;
  g.innerHTML = `<div style="padding:22px 26px;max-width:1080px">
    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:22px">
      <div class="hero"><div class="hn">${fmtN(nEmpty)}</div><div class="hl">${tx("app2.health.hl_empty")}</div><button class="primary" id="oc1" ${nEmpty ? "" : "disabled"}>${tx("app2.health.btn_empty")}</button></div>
      <div class="hero"><div class="hn">${fmtN(nDup)}</div><div class="hl">${tx("app2.health.hl_dupes")}</div><button class="primary" id="oc2" ${nDup ? "" : "disabled"}>${tx("app2.health.btn_dupes")}</button></div>
      <div class="hero"><div class="hn">${S.newCount == null ? "…" : fmtN(S.newCount)}</div><div class="hl">${tx("app2.health.hl_new")}</div><button class="primary" id="oc3">${tx("app2.health.export_new")}</button></div>
    </div>
    <div style="display:flex;align-items:center;gap:22px;margin-bottom:18px">
      <div style="width:104px;height:104px;border-radius:50%;display:grid;place-items:center;background:conic-gradient(${col} ${H.score * 3.6}deg,var(--panel2) 0)"><div style="width:84px;height:84px;border-radius:50%;background:var(--bg);display:grid;place-items:center;font-size:30px;font-weight:800">${H.score}</div></div>
      <div><div style="font-size:20px;font-weight:800">${tx("app.side.health")}</div><div class="hint" style="max-width:560px">${tx("app2.health.intro")}</div></div></div>
    <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px">
    ${H.items.map(it => `<div class="card">
      <div style="display:flex;align-items:baseline;gap:12px"><span style="font-size:30px;font-weight:300;letter-spacing:-.04em;color:${it.n ? sev[it.sev] : "var(--good)"}">${it.n ? fmtN(it.n) : "✓"}</span><b style="font-weight:600">${esc(txs(it, "label"))}</b></div>
      <div class="hint" style="margin:6px 0 10px;min-height:32px">${esc(txs(it, "why"))}${it.extra ? tx("app2.health.reclaims", { gb: fmtN(Math.round(it.extra / 1e9)) }) : ""}</div>
      <div style="display:flex;gap:8px">${it.n && view[it.id] ? `<button data-view="${it.id}">${tx("app2.health.show")}</button>` : ""}${it.n && it.fix ? `<button class="primary" data-fix="${it.fix}">${fixLbl[it.fix]}</button>` : ""}</div></div>`).join("")}
    </div>
    <div style="display:flex;align-items:center;gap:12px;margin:22px 0 8px"><b style="font-weight:650;font-size:15px">${tx("app2.health.activity")}</b><button id="hCheck">${tx("app2.health.run_check")}</button></div><div id="hAct" class="hint">${tx("common.loading")}</div>
    <div class="hint" style="margin-top:16px">${tx("app2.health.tip_html")}</div></div>`;
  $("#oc1").onclick = oneClickEmpty; $("#oc2").onclick = () => g.querySelector('[data-fix="dedupe"]') ? g.querySelector('[data-fix="dedupe"]').click() : oneClickMerge(); $("#oc3").onclick = () => newTracksWizard();
  if (S.newCount == null) call("GET", "volumes").then(v => { const t = (v.find(x => x.has_pioneer) || v[0]); if (!t) { S.newCount = 0; return; } return call("POST", "newtracks/plan", { target: t.path }).then(r => { S.newCount = r.new; if (S.view.type === "health") renderHealth(); }); }).catch(() => { S.newCount = 0; });
  g.querySelectorAll("[data-view]").forEach(b => b.onclick = async () => { S.view = { type: b.dataset.view }; if (S.view.type === "dupes") S.dupes = await call("GET", "duplicates"); render(); });
  g.querySelectorAll("[data-fix]").forEach(b => b.onclick = async () => {
    const f = b.dataset.fix;
    if (f === "empty") { await oneClickEmpty(); return; }
    if (f === "relink") await autoRelink(true);
    else if (f === "energy") await rateEnergy();
    else if (f === "analyze") { const ids = S.tracks.filter(t => !t.missing && (!t.analyzed || !t.bpm || !t.key)).map(t => t.id); if (ids.length) await analyze(ids); }
    else if (f === "dedupe") {
      const p = await call("POST", "dedupe-auto", { dry: true });
      openModal(`<div class="mh">${tx("app2.health.merge_title", { n: p.removed })}</div><div class="body"><div class="hint">${txh("app2.health.merge_body_html", { groups: fmtN(p.groups), gb: fmtN(Math.round(p.reclaim / 1e9)) })}</div>
        <div style="margin-top:10px">${p.sample.map(x => `<div style="padding:3px 0;border-bottom:1px solid var(--line)"><b>${esc(x.title)}</b> <span class="dim">${esc(x.artist)} · ${tx("app2.health.keeping", { n: fmtN(x.losers.length + 1) })}</span></div>`).join("")}${p.groups > p.sample.length ? `<div class="hint" style="margin-top:6px">${tx("app2.health.more", { n: fmtN(p.groups - p.sample.length) })}</div>` : ""}</div></div>
        <div class="mf"><button id="dCancel">${tx("common.cancel")}</button><button class="primary" id="dGo">${tx("app2.health.merge_go", { n: fmtN(p.removed) })}</button></div>`);
      $("#dCancel").onclick = closeModal;
      $("#dGo").onclick = async () => { $("#dGo").disabled = true; $("#dGo").textContent = tx("app2.health.merging"); const r = await call("POST", "dedupe-auto", { dry: false }); S.health = null; await load(); showReceipt(r.receipt); };
    }
    S.health = null; if (S.view.type === "health") renderHealth();
  });
  $("#hScore") && ($("#hScore").textContent = H.score);
  $("#hCheck").onclick = runCheck;
  call("GET", "audit").then(list => { const el = $("#hAct"); if (!el) return; window.__audit = list; el.innerHTML = list.length ? list.slice(0, 8).map((a, i) => `<div data-a="${i}" style="display:grid;grid-template-columns:22px 1fr auto;gap:8px;padding:8px 10px;border-radius:9px;cursor:pointer" onmouseenter="this.style.background='var(--s2)'" onmouseleave="this.style.background=''"><span style="color:${a.ok ? "var(--good)" : "var(--bad)"};font-weight:700">${a.ok ? "✓" : "!"}</span><span style="color:var(--text)">${esc(txs(a, "title"))}</span><span class="dim">${txh("app2.health.checks_at", { passed: fmtN(a.passed), total: fmtN(a.total), at: a.at })}</span></div>`).join("") : tx("app2.health.no_activity"); el.querySelectorAll("[data-a]").forEach(d => d.onclick = () => showReceipt(window.__audit[+d.dataset.a])); });
}

// ---------------------------------------------------------------- set builder
function setBuilder() {
  const src = S.playlists.filter(p => !p.is_folder), seed = S.sel.size ? [...S.sel][0] : null, seedT = seed && S.byId.get(seed);
  openModal(`<div class="mh">${tx("app.side.set_builder")}</div><div class="body">
    <div class="hint" style="margin-bottom:10px">${tx("app2.sb.hint")}</div>
    <div class="fields" style="grid-template-columns:repeat(6,1fr);gap:10px">
      <div style="grid-column:span 3"><label>${tx("app2.sb.name")}</label><input type="text" id="sbName" value="${esc(tx("app2.sb.default_name", { date: I18N.date(new Date(), {}) }))}"></div>
      <div style="grid-column:span 1"><label>${tx("app2.sb.minutes")}</label><input type="text" id="sbMin" value="60"></div>
      <div style="grid-column:span 2"><label>${tx("app2.sb.shape")}</label><select id="sbCurve" style="width:100%"><option value="arc">${tx("app2.sb.shape_arc")}</option><option value="warmup">${tx("app2.sb.shape_warmup")}</option><option value="peak">${tx("app2.sb.shape_peak")}</option><option value="flat">${tx("app2.sb.shape_flat")}</option></select></div>
      <div style="grid-column:span 3"><label>${tx("app2.sb.pull")}</label><select id="sbSrc" style="width:100%"><option value="">${tx("app2.sb.whole_lib")}</option>${src.map(p => `<option value="${p.id}">${esc(p.name)} (${fmtN(p.tracks.length)})</option>`).join("")}</select></div>
      <div style="grid-column:span 1"><label>${tx("app2.sb.bpm_from")}</label><input type="text" id="sbLo" placeholder="${esc(tx("app2.sb.any"))}"></div>
      <div style="grid-column:span 1"><label>${tx("app.smart.to")}</label><input type="text" id="sbHi" placeholder="${esc(tx("app2.sb.any"))}"></div>
      <div style="grid-column:span 1"><label>${tx("app2.sb.min_energy")}</label><input type="text" id="sbMinE" placeholder="0"></div>
      <div style="grid-column:span 6"><label style="text-transform:none;letter-spacing:0;font-size:12px"><input type="checkbox" id="sbHD"> ${tx("app2.sb.half_double")}</label></div>
      <div style="grid-column:span 6"><label>${tx("app2.sb.genres")}</label><input type="text" id="sbGen" placeholder="House, Tech House"></div>
    </div>
    ${seedT ? `<label style="display:block;margin-top:10px"><input type="checkbox" id="sbSeed" checked> ${txh("app2.sb.seed", { title: seedT.title, key: kfmt(seedT.key) || "", bpm: seedT.bpm || "" })}</label>` : ""}
    <div id="sbOut" style="margin-top:12px"></div></div>
    <div class="mf"><span class="hint" id="sbSum" style="margin-right:auto"></span><button id="sbClose">${tx("common.close")}</button><button id="sbPrev">${tx("app2.sb.preview")}</button><button class="primary" id="sbSave" disabled>${tx("app2.sb.save")}</button></div>`);
  let ids = [];
  const payload = save => ({ minutes: +$("#sbMin").value || 60, curve: $("#sbCurve").value, source: $("#sbSrc").value ? S.playlists.find(p => p.id === +$("#sbSrc").value).tracks : undefined,
    bpm_lo: +$("#sbLo").value || undefined, bpm_hi: +$("#sbHi").value || undefined, min_energy: +$("#sbMinE").value || 0, half_double: $("#sbHD").checked,
    genres: $("#sbGen").value.split(",").map(x => x.trim()).filter(Boolean), seeds: $("#sbSeed") && $("#sbSeed").checked ? [seed] : [], save, name: $("#sbName").value });
  $("#sbClose").onclick = closeModal;
  $("#sbPrev").onclick = async () => {
    $("#sbOut").innerHTML = `<span class="hint">${tx("app2.sb.building")}</span>`;
    ids = (await call("POST", "setbuilder", payload(false))).ids;
    if (!ids.length) { $("#sbOut").innerHTML = `<span class="hint">${tx("app2.sb.none")}</span>`; return; }
    const tr = await call("POST", "transitions", { ids }), T = ids.map(i => S.byId.get(i)), tot = T.reduce((a, t) => a + t.duration, 0);
    $("#sbOut").innerHTML = `<div style="max-height:260px;overflow:auto;border:1px solid var(--line);border-radius:9px">${T.map((t, i) => `<div style="display:grid;grid-template-columns:28px 1fr 60px 50px 90px;gap:8px;padding:5px 10px;border-bottom:1px solid var(--line);align-items:center"><span class="dim">${i + 1}</span><span style="overflow:hidden;white-space:nowrap;text-overflow:ellipsis"><b>${esc(t.title)}</b> <span class="dim">${esc(t.artist)}</span></span><span>${keyChip(t.key)}</span><span class="num">${t.bpm ? Math.round(t.bpm) : ""}</span><span style="font-size:11.5px">${i && tr[i - 1] ? `<span style="color:${VERD[tr[i - 1].verdict][0]}">${VERD[tr[i - 1].verdict][1]}</span> ${tr[i - 1].key || ""}` : ""}</span></div>`).join("")}</div>`;
    $("#sbSum").textContent = tx("app2.sb.summary", { tracks: tx("app.toolbar.count", { n: ids.length }), total: fmtTot(tot), rough: tx("app2.sb.rough", { n: tr.filter(x => x && x.verdict === "clash").length }) }); $("#sbSave").disabled = false;
  };
  $("#sbSave").onclick = async () => { const r = await call("POST", "setbuilder", { ...payload(true), source: undefined, seeds: [] , ids }).catch(() => null); };
  $("#sbSave").onclick = async () => {
    const r = await call("POST", "playlists", { name: $("#sbName").value || tx("app2.sb.fallback_name"), ids }); closeModal(); S.view = { type: "pl", id: r.id }; toast(tx("app2.sb.saved"), 3500); await load();
  };
}


// ---------------------------------------------------------------- one-click: empty files
async function oneClickEmpty() {
  const items = await call("GET", "empty");
  if (!items.length) { toast(tx("app2.empty.none")); return; }
  openModal(`<div class="mh">${tx("app2.empty.title", { n: items.length })}</div><div class="body">
    <div class="hint">${tx("app2.empty.body_html")}</div>
    <div style="margin-top:10px;max-height:240px;overflow:auto;border:1px solid var(--line);border-radius:9px;padding:6px 10px">${items.map(i => `<div style="font-size:12px;padding:2px 0" class="dim">${esc(i.path)}</div>`).join("")}</div></div>
    <div class="mf"><button id="eCancel">${tx("common.cancel")}</button><button class="primary" id="eGo">${tx("app2.empty.go", { n: fmtN(items.length) })}</button></div>`);
  $("#eCancel").onclick = closeModal;
  $("#eGo").onclick = async () => { $("#eGo").disabled = true; $("#eGo").textContent = tx("common.working"); const r = await call("POST", "empty/trash", { paths: items.map(i => i.path) }); S.health = null; await load(); showReceipt(r.receipt); };
}
async function oneClickMerge() { toast(tx("app2.dupes.none")); }

// ---------------------------------------------------------------- one-click: export all new tracks, with energy playlists
async function newTracksWizard() {
  S.volumes = await call("GET", "volumes");
  const vol = S.volumes.find(v => v.has_pioneer) || S.volumes.find(v => v.removable);
  if (!vol) { toast(tx("app2.nt.plug_in")); return; }
  const st = { target: vol.path, since: null, plan: null, on: new Set() };
  openModal(`<div class="mh">${tx("app2.health.export_new")}</div><div class="body" id="ntBody"><span class="hint">${txh("app2.nt.reading", { name: vol.name })}</span></div><div class="mf" id="ntFoot"></div>`);
  const load = async () => {
    $("#ntBody").innerHTML = `<span class="hint">${tx("app2.nt.planning")}</span>`;
    try { st.plan = await call("POST", "newtracks/plan", { target: st.target, since_days: st.since }); }
    catch (e) { if (e.data && e.data.restore_backup) return offerRestore(st.target, e.message, e.data.restore_backup, () => newTracksWizard()); throw e; }
    st.plan.specs.forEach((_, i) => st.on.add(i)); draw();
  };
  const draw = () => {
    const p = st.plan, tot = p.new;                 // every new track goes on the stick (no automatic playlists since 1.0.6)
    const tiers = ["Warm-up", "Groove", "Build", "Peak", "Misc"], tc = { "Warm-up": "#4d8dff", Groove: "#3dd6d0", Build: "#ffb020", Peak: "#ff3d6e", Misc: "#8b92a3" };
    $("#ntBody").innerHTML = `<div class="hint" style="margin-bottom:10px">${txh("app2.nt.drive_html", { name: vol.name, stick: fmtN(p.stick_tracks), matched: p.on_stick, only_html: p.unmatched_n ? ` · <span style="color:var(--warn)">${tx("app2.nt.only_usb", { n: p.unmatched_n })}</span>` : "" })}</div>
      <div style="display:flex;gap:10px;align-items:center;margin-bottom:12px"><b style="font-size:22px">${fmtN(p.new)}</b> ${tx("app2.nt.new_tracks")}
        <select id="ntSince"><option value="">${tx("app2.nt.opt_all")}</option><option value="30" ${st.since === 30 ? "selected" : ""}>${tx("app2.nt.opt_30")}</option><option value="90" ${st.since === 90 ? "selected" : ""}>${tx("app2.nt.opt_90")}</option></select>
        ${(() => { const k = p.skipped || {}, n = (k.same_song_on_stick || 0) + (k.duplicate_in_new || 0) + (k.unreadable || 0); return n ? `<span class="hint" title="${esc(tx("app2.nt.skipped_tip", { same: fmtN(k.same_song_on_stick || 0), dup: fmtN(k.duplicate_in_new || 0), bad: fmtN(k.unreadable || 0) }))}">${tx("app2.nt.skipped", { n: fmtN(n) })}</span>` : `<span class="hint">${tx("app2.nt.clean")}</span>`; })()}<span class="hint">${p.to_copy_bytes ? tx("app2.nt.to_copy", { gb: (p.to_copy_bytes / 1e9).toFixed(1) }) : tx("app2.nt.no_copy")}${p.unanalyzed ? tx("app2.nt.analyzed_first", { n: fmtN(p.unanalyzed) }) : ""}</span></div>
      <div class="hint" style="margin-top:10px">${tx("app2.nt.pls_stay", { n: fmtN(p.stick_playlists.length) })}</div>`;
    $("#ntFoot").innerHTML = `<span style="margin-right:auto"></span><button id="ntCancel">${tx("common.cancel")}</button><button class="primary" id="ntGo" ${p.new ? "" : "disabled"}>${tx("app2.nt.export", { n: fmtN(p.new) })}</button>`;
    $("#ntCancel").onclick = closeModal;
    $("#ntSince").onchange = e => { st.since = e.target.value ? +e.target.value : null; load(); };
    $("#ntBody").querySelectorAll("[data-i]").forEach(cb => cb.onchange = () => { cb.checked ? st.on.add(+cb.dataset.i) : st.on.delete(+cb.dataset.i); draw(); });
    $("#ntBody").querySelectorAll("[data-n]").forEach(inp => inp.oninput = () => { p.specs[+inp.dataset.n].name = inp.value; });
    if ($("#ntGo")) $("#ntGo").onclick = go;
  };
  const go = async () => {
    const specs = st.plan.specs.filter((_, i) => st.on.has(i));
    if (!confirm(tx("app2.nt.confirm", { n: fmtN(st.plan.new), name: vol.name }))) return;
    closeModal(); const { job } = await call("POST", "newtracks/export", { target: st.target, specs, since_days: st.since, colorway: S.cdjColor || "", drop_3band: !!S.cdjDrop3 });
    const j = await runJob(job, tx("app2.nt.job")); if (j.state !== "done") return;
    S.health = null; S.newCount = null; await load_(); showExportDone(j.result, st.target);
  };
  const load_ = () => window.__reload();
  await load();
}
window.__reload = () => load();
function showExportDone(x, target) {
  const v = x.verify || { ok: true, checked: x.tracks, problems: [] };
  openModal(`<div class="mh">${v.ok ? tx("app2.done.ready") : tx("app2.done.problems")}</div><div class="body report"><ul style="padding-left:18px">
    <li class="g">${tx("app2.done.line1", { new: fmtN(x.new_tracks ?? x.tracks), kept: x.kept ?? 0, pls: fmtN(x.playlists_created ?? 0) })}${x.adopted ? tx("app2.done.adopted", { n: fmtN(x.adopted) }) : ""}</li>
    <li class="g">${tx("app2.done.line2", { copied: fmtN(x.copied), skipped: fmtN(x.skipped), anlz: x.anlz })}</li>
    ${txl(x, "warnings").slice(0, 8).map(w => `<li class="w">${esc(w)}</li>`).join("")}${x.backup ? `<li class="hint">${txh("app2.done.backup", { path: x.backup })}</li>` : ""}</ul>
    <div class="hint">${tx("app2.done.verify_hint")}</div></div>
    <div class="mf"><button id="mUndo">${tx("common.undo")}</button><button id="mVerify">${tx("app2.done.verify")}</button><button id="mEject" class="primary">${tx("app2.done.eject")}</button><button id="mClose">${tx("common.close")}</button></div>`);
  $("#mClose").onclick = closeModal;
  $("#mUndo").onclick = async () => { try { const r = await call("POST", "usb/restore", { target }); toast(tx("app2.done.restored", { name: r.restored.split("/").pop() }), 4000); } catch (e) { toast(e.message, 6000); } };
  $("#mVerify").onclick = async () => { closeModal(); const { job } = await call("POST", "usb/verify", { target }); const j = await runJob(job, tx("app2.done.verify_job")); toast(j.result?.ok ? tx("app2.done.verify_ok") : tx("app2.done.verify_bad", { n: fmtN(j.result?.problems.length) }), 6000); };
  $("#mEject").onclick = () => ejectDrive(target);
}


// ---------------------------------------------------------------- USB browser
const fmtB = n => n >= 1e9 ? fmtN(+(n / 1e9).toFixed(1)) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(0) + " MB" : n >= 1e3 ? (n / 1e3).toFixed(0) + " KB" : n + " B";
async function renderUsb() {
  const g = $("#grid"); g.onscroll = null;
  const U = S.usb, vol = S.volumes.find(v => v.path === U.vol);
  if (!vol) { g.innerHTML = `<div class="welcome"><h1>${tx("app2.usb.not_found")}</h1><div class="hint">${tx("app2.usb.not_found_hint")}</div></div>`; return; }
  const tabs = [["cdj", tx("app2.usb.tab_cdj")], ["files", tx("app2.usb.tab_files")], ["storage", tx("app2.usb.tab_storage")]];
  const head = `<div style="padding:4px 26px 0;display:flex;align-items:center;gap:10px;flex-wrap:wrap">
    <div class="seg">${tabs.map(([k, l]) => `<button data-tab="${k}" class="${U.tab === k ? "on" : ""}">${l}</button>`).join("")}</div>
    <span class="hint">${txh("app2.usb.space", { fs: vol.fs || "", used: fmtB(vol.used), total: fmtB(vol.total), free: fmtB(vol.free) })}</span><span class="spacer" style="flex:1"></span>
    <button data-act="export">${tx("app2.usb.export")}</button><button data-act="pull" title="${esc(tx("app2.usb.pull_tip"))}">${tx("app2.usb.pull")}</button><button data-act="recolor" title="${esc(tx("app2.usb.recolor_tip"))}">${tx("app2.usb.recolor")}</button><button data-act="verify">${tx("app2.usb.verify")}</button><button data-act="clean">${tx("app2.usb.clean")}</button><button data-act="eject">${tx("app.side.eject")}</button></div><div id="usbBody" style="padding:14px 26px 30px"></div>`;
  g.innerHTML = head;
  g.querySelectorAll("[data-tab]").forEach(b => b.onclick = () => { U.tab = b.dataset.tab; renderUsb(); });
  g.querySelector('[data-act="export"]').onclick = () => openUsb(U.vol);
  g.querySelector('[data-act="recolor"]').onclick = () => usbRecolor(U.vol);
  g.querySelector('[data-act="pull"]').onclick = () => usbPullBack(U.vol);
  g.querySelector('[data-act="verify"]').onclick = async () => { const { job } = await call("POST", "usb/verify", { target: U.vol }); const j = await runJob(job, tx("app2.usb.verify_job")); toast(j.result?.ok ? tx("app2.usb.verify_ok") : tx("app2.usb.verify_bad", { n: fmtN(j.result?.problems.length) }), 6000); };
  g.querySelector('[data-act="clean"]').onclick = async () => { const r = await call("POST", "usb/clean", { target: U.vol }); toast(tx("app2.usb.cleaned", { n: fmtN(r.removed) })); U.data = null; renderUsb(); };
  g.querySelector('[data-act="eject"]').onclick = () => ejectDrive(U.vol);
  const body = $("#usbBody");
  if (U.tab === "cdj") await usbCdj(body, U);
  else if (U.tab === "files") await usbFiles(body, U);
  else await usbStorage(body, U);
}
async function usbCdj(body, U) {
  if (!U.data) { body.innerHTML = `<span class="hint">${tx("app2.usb.reading_db")}</span>`; U.data = await call("GET", "usb-contents?target=" + encodeURIComponent(U.vol)); }
  const D = U.data;
  if (!D.has_db) { body.innerHTML = `<div class="hint">${tx("app2.usb.no_db")}</div>`; return; }
  const byId = new Map(D.tracks.map(t => [t.id, t]));
  const pls = D.playlists.filter(p => !p.folder);
  const all = U.pl ? (D.playlists.find(p => p.id === U.pl)?.tracks || []).map(i => byId.get(i)).filter(Boolean) : D.tracks;
  const toks = S.q.trim().toLowerCase().split(/\s+/).filter(Boolean);   // the search box filters the drive's songs too (title, artist, key, path...)
  const list = toks.length ? all.filter(t => { const h = [t.title, t.artist, t.album, t.genre, t.label, t.key, typeof kstd === "function" ? kstd(t.key) : "", t.path].map(x => x || "").join(" ").toLowerCase(); return toks.every(k => h.includes(k)); }) : all;
  const bad = D.tracks.filter(t => !t.file_ok).length;
  body.innerHTML = `<div style="display:flex;gap:10px;margin-bottom:14px;flex-wrap:wrap">
      <div class="card" style="padding:12px 16px"><b style="font-size:22px;font-weight:300">${fmtN(D.tracks.length)}</b> <span class="hint">${tx("app2.usb.card_tracks")}</span></div>
      <div class="card" style="padding:12px 16px"><b style="font-size:22px;font-weight:300">${fmtN(pls.length)}</b> <span class="hint">${tx("app2.usb.card_playlists")}</span></div>
      <div class="card" style="padding:12px 16px"><b style="font-size:22px;font-weight:300;color:${bad ? "var(--bad)" : "var(--good)"}">${bad || "✓"}</b> <span class="hint">${bad ? tx("app2.usb.card_bad") : tx("app2.usb.card_ok")}</span></div>
      <div class="card" style="padding:12px 16px"><b style="font-size:22px;font-weight:300;color:${D.stick_only ? "var(--warn)" : "var(--good)"}">${D.stick_only || "✓"}</b> <span class="hint">${D.stick_only ? tx("app2.usb.card_only") : tx("app2.usb.card_all")}</span></div>
      <div class="card" style="padding:12px 16px"><b style="font-size:22px;font-weight:300">${D.has_onelib ? "✓" : "—"}</b> <span class="hint">${tx("app2.usb.card_onelib")}</span></div></div>
    <div style="display:grid;grid-template-columns:220px 1fr;gap:18px;align-items:start">
      <div><div class="nav ${U.pl ? "" : "on"}" data-pl="">${tx("app.side.all")}<span class="n">${fmtN(D.tracks.length)}</span></div>
        ${pls.map(p => `<div class="nav ${U.pl === p.id ? "on" : ""}" data-pl="${p.id}"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.name)}</span><span class="n">${fmtN(p.tracks.length)}</span></div>`).join("")}</div>
      <div><div style="display:grid;grid-template-columns:minmax(160px,1.6fr) minmax(100px,1fr) 60px 56px 56px minmax(120px,1.4fr) 92px;padding:0 10px 6px" class="th"><div>${tx("app.col.title")}</div><div>${tx("app.col.artist")}</div><div>${tx("app.col.bpm")}</div><div>${tx("app.col.key")}</div><div>${tx("app.col.time")}</div><div>${tx("app2.usb.col_path")}</div><div>${tx("app2.usb.col_status")}</div></div>
      ${list.slice(0, 1500).map(t => `<div class="urow" data-lib="${t.in_library || ""}" style="display:grid;grid-template-columns:minmax(160px,1.6fr) minmax(100px,1fr) 60px 56px 56px minmax(120px,1.4fr) 92px;align-items:center;padding:8px 10px;border-radius:9px;cursor:${t.in_library ? "pointer" : "default"}">
        <div class="c title">${esc(t.title)}</div><div class="c dim">${esc(t.artist)}</div><div class="c num">${t.bpm ? t.bpm.toFixed(0) : ""}</div><div class="c">${keyChip(t.key)}</div><div class="c dim">${fmtT(t.duration)}</div>
        <div class="c dim" title="${esc(t.path)}" style="font-size:11.5px">${esc(t.path)}</div>
        <div class="c" style="font-size:11.5px">${!t.file_ok ? `<span style="color:var(--bad)">${tx("app2.usb.st_bad")}</span>` : t.in_library ? `<span style="color:var(--good)">${tx("app2.usb.st_lib")}</span>` : `<span style="color:var(--warn)">${tx("app2.usb.st_usb")}</span>`}</div></div>`).join("")}
      ${toks.length && !list.length ? `<div class="hint" style="padding:10px">${txh("app2.usb.no_match", { q: S.q.trim() })}</div>` : ""}
      ${list.length > 1500 ? `<div class="hint" style="padding:10px">${tx("app2.usb.showing", { max: fmtN(1500), n: fmtN(list.length) })}</div>` : ""}</div></div>`;
  body.querySelectorAll("[data-pl]").forEach(el => el.onclick = () => { U.pl = el.dataset.pl ? +el.dataset.pl : null; renderUsb(); });
  body.querySelectorAll(".urow").forEach(el => {
    el.onmouseenter = () => { if (!el.classList.contains("usel")) el.style.background = "var(--s2)"; }; el.onmouseleave = () => { if (!el.classList.contains("usel")) el.style.background = ""; };
    el.onclick = e => {
      const id = +el.dataset.lib;
      if (!id) { toast(tx("app2.usb.only_usb_toast"), 3500); return; }
      if (e.metaKey || e.ctrlKey) {                       // ⌘-click: find it in All tracks (the old behaviour)
        S.view = { type: "all" }; S.q = ""; $("#q").value = ""; S.sel = new Set([id]);
        selectTrack(id).then(() => { render(); const i = S.list.findIndex(t => t.id === id); if (i >= 0) $("#grid").scrollTop = Math.max(0, i * ROW - 120); }); return;
      }
      body.querySelectorAll(".urow.usel").forEach(r => { r.classList.remove("usel"); r.style.background = ""; });   // stay in the USB view: select it, show it in the panel below
      el.classList.add("usel"); el.style.background = "var(--s3)"; S.sel = new Set([id]); selectTrack(id);
    };
    el.ondblclick = () => { const id = +el.dataset.lib; if (id) playTrack(id); };
  });
}
async function usbFiles(body, U) {
  U.files = await call("GET", `usb-files?target=${encodeURIComponent(U.vol)}&path=${encodeURIComponent(U.path)}`);
  const crumbs = ["/", ...U.path.split("/").filter(Boolean)];
  body.innerHTML = `<div style="margin-bottom:10px">${crumbs.map((c, i) => `<span class="chip" data-crumb="${i}">${i ? esc(c) : tx("app2.usb.crumb_root")}</span>`).join(" / ")}</div>
    ${U.files.entries.map(e => `<div class="urow" data-name="${esc(e.name)}" data-dir="${e.dir ? 1 : ""}" style="display:grid;grid-template-columns:1fr 110px 130px;padding:7px 10px;border-radius:9px;cursor:${e.dir ? "pointer" : "default"}"><div class="c">${e.dir ? "▸ " : ""}<span class="${e.dir ? "title" : ""}">${esc(e.name)}</span></div><div class="c dim num">${e.dir ? tx("app2.usb.n_items", { n: e.items }) : fmtB(e.size)}</div><div class="c dim num">${I18N.date(new Date(e.mtime * 1000), {})}</div></div>`).join("") || `<div class="hint">${tx("app2.usb.empty")}</div>`}`;
  body.querySelectorAll("[data-crumb]").forEach(el => el.onclick = () => { const i = +el.dataset.crumb; U.path = i ? "/" + crumbs.slice(1, i + 1).join("/") : "/"; renderUsb(); });
  body.querySelectorAll(".urow").forEach(el => { el.onmouseenter = () => el.style.background = "var(--s2)"; el.onmouseleave = () => el.style.background = ""; if (el.dataset.dir) el.onclick = () => { U.path = (U.path === "/" ? "" : U.path) + "/" + el.dataset.name; renderUsb(); }; });
}
async function usbStorage(body, U) {
  body.innerHTML = `<span class="hint">${tx("app2.usb.measuring")}</span>`;
  const u = await call("GET", "usb-usage?target=" + encodeURIComponent(U.vol)), max = Math.max(...u.folders.map(f => f.bytes), 1);
  body.innerHTML = `<div class="hint" style="margin-bottom:14px">${tx("app2.usb.space2", { used: fmtB(u.total - u.free), free: fmtB(u.free), total: fmtB(u.total) })}</div>
    ${u.folders.filter(f => f.bytes > 1e6).map(f => `<div style="margin:12px 0"><div style="display:flex;justify-content:space-between"><b style="font-weight:600">${esc(f.name)}</b><span class="dim">${fmtB(f.bytes)} · ${tx("app2.usb.n_files", { n: f.files })}</span></div><div style="height:6px;background:var(--s3);border-radius:3px;margin-top:6px"><div style="height:100%;width:${f.bytes / max * 100}%;background:var(--text);border-radius:3px"></div></div></div>`).join("")}
    ${(() => { const c = u.folders.find(f => f.name === "Contents"), m = u.folders.find(f => f.name === "DJ MASTER"); return c && m ? `<div class="hint" style="margin-top:18px">${txh("app2.usb.contents_html", { c: fmtB(c.bytes), m: fmtB(m.bytes) })}</div>` : ""; })()}`;
}


// ---------------------------------------------------------------- verification receipts
function showReceipt(rec, sub) {
  if (!rec) return;
  const ok = rec.ok;
  openModal(`<div class="mh" style="display:flex;align-items:center;gap:12px"><span style="width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font-size:16px;background:${ok ? "var(--good)" : "var(--bad)"};color:#000">${ok ? "✓" : "!"}</span>${txh(ok ? "app2.receipt.ok" : "app2.receipt.bad", { title: txs(rec, "title") })}</div>
    <div class="body"><div class="hint" style="margin-bottom:10px">${tx("app2.receipt.passed", { passed: fmtN(rec.passed), total: fmtN(rec.total) })}${sub ? " · " + esc(sub) : ""}${rec.before != null ? tx("app2.receipt.counts", { before: fmtN(rec.before), after: fmtN(rec.after) }) : ""}</div>
    ${rec.checks.map(c => `<div style="display:grid;grid-template-columns:22px 1fr;gap:8px;padding:9px 0;border-top:1px solid var(--hair)"><span style="color:${c.ok ? "var(--good)" : "var(--bad)"};font-weight:700">${c.ok ? "✓" : "✕"}</span><div><div style="font-weight:600">${esc(txs(c, "name"))}</div>${c.detail ? `<div class="hint">${esc(txs(c, "detail"))}</div>` : ""}</div></div>`).join("")}
    ${rec.reclaimable ? `<div class="hint" style="margin-top:12px">${tx("app2.receipt.reclaimable", { gb: fmtN(Math.round(rec.reclaimable / 1e9)) })}</div>` : ""}</div>
    <div class="mf"><button class="primary" id="rcClose">${tx("common.done")}</button></div>`);
  $("#rcClose").onclick = closeModal;
}
async function runCheck() { const r = await call("POST", "audit/check", {}); showReceipt(r); if (S.view.type === "health") renderHealth(); }

// ---------------------------------------------------------------- eject
async function ejectDrive(path, force = false) {
  audio.pause(); audio.removeAttribute("src"); S.loaded = null; S.playing = null; paintRows();
  const vol = S.volumes.find(v => v.path === path), name = vol ? vol.name : path;
  toast(tx("app2.eject.ejecting", { name }), 30000);
  let r;
  try { r = await call("POST", "usb/eject", { target: path, force }); } catch (e) { toast(e.message, 5000); return; }
  if (r.ok) {
    $("#toast").style.display = "none";
    if (S.view.type === "usb" && S.view.vol === path) { S.view = { type: "all" }; }
    await refreshVolumes(); render(); showReceipt(r.receipt, tx("app2.eject.safe", { name })); return;
  }
  $("#toast").style.display = "none";
  openModal(`<div class="mh">${txh("app2.eject.cant", { name })}</div><div class="body">
    <div class="hint">${r.busy ? esc(txs(r, "message")) : tx("app2.eject.busy")}</div>
    ${(r.blockers || []).length ? `<div style="margin-top:12px">${r.blockers.map(b => `<div style="display:flex;justify-content:space-between;padding:8px 0;border-top:1px solid var(--hair)"><b style="font-weight:600">${esc(b.name || tx("app2.eject.process"))}</b><span class="dim">${tx("app2.eject.pid", { pid: b.pid, files: tx("app2.eject.open_files", { n: b.files }) })}</span></div>`).join("")}</div>` : (r.busy ? "" : `<div class="hint" style="margin-top:10px">${esc(txs(r, "message"))}</div>`)}
    <div class="hint" style="margin-top:12px">${tx("app2.eject.force_hint")}</div></div>
    <div class="mf"><button id="jCancel">${tx("common.cancel")}</button><button id="jRetry">${tx("app2.eject.retry")}</button><button id="jForce" style="color:var(--bad)">${tx("app2.eject.force")}</button></div>`);
  $("#jCancel").onclick = closeModal; $("#jRetry").onclick = () => { closeModal(); ejectDrive(path); };
  $("#jForce").onclick = () => { if (confirm(tx("app2.eject.force_confirm", { name }))) { closeModal(); ejectDrive(path, true); } };
}


// ---------------------------------------------------------------- help, diagnostics, snapshots
async function helpModal() {
  const snaps = await call("GET", "snapshots").catch(() => []);
  const re = await call("GET", "reanalysis").catch(() => ({}));
  const gu = await call("GET", "grid-upgrade").catch(() => null);
  openModal(`<div class="mh">${tx("app.side.help_html")}</div><div class="body">
    <div class="hint">${tx("app2.help.intro")}</div>
    <div style="display:flex;gap:8px;margin:10px 0 18px"><button id="hDiag">${tx("app2.help.copy_diag")}</button><button id="hCompat">${tx("app2.help.compat")}</button></div>
    <b style="font-weight:650">${tx("app2.help.updates")}</b><div class="hint" style="margin:4px 0 8px" id="hUpd">${txh("app2.help.upd_idle", { version: S.version || "" })}</div>
    <div style="display:flex;gap:8px;align-items:center;margin-bottom:6px"><button id="hUpdCheck">${tx("app2.help.upd_check")}</button><label class="hint" style="display:flex;gap:6px;align-items:center"><input type="checkbox" id="hUpdAuto"> ${tx("app2.help.upd_auto")}</label></div>
    <div class="hint" style="margin:0 0 18px">${tx("app2.help.upd_revoked")}</div>
    <b style="font-weight:650">${tx("app2.help.reports")}</b><div class="hint" style="margin:4px 0 8px" id="hCr">${tx("app2.help.reports_idle")}</div>
    <div style="display:flex;gap:8px;margin-bottom:18px"><button id="hCrSend">${tx("app2.help.reports_send")}</button><button id="hCrClear">${tx("app2.help.reports_clear")}</button></div>
    ${re.cue_undo ? `<b style="font-weight:650">${tx("app2.help.cue_title")}</b><div class="hint" style="margin:4px 0 8px">${tx("app2.help.cue_text", { n: re.cue_undo })}</div>
    <div style="display:flex;gap:8px;margin-bottom:18px"><button id="hCueUndo">${tx("app2.help.cue_undo")}</button></div>` : ""}
    ${gu ? `<b style="font-weight:650">${tx("app2.grid.title")}</b><div class="hint" style="margin:4px 0 8px">${tx("app2.grid.intro")}</div>
    <div class="hint" style="margin:0 0 8px" id="hGuInfo">${gridUpInfoHtml(gu)}</div>
    <div style="display:flex;gap:8px;margin-bottom:6px;flex-wrap:wrap"><button id="hGuGo"${gu.can_upgrade ? "" : " disabled"}>${tx("app2.grid.btn")}</button>${gu.undo ? `<button id="hGuUndo">${tx("app2.grid.undo_btn")}</button>` : ""}</div>
    ${gu.undo ? `<div class="hint" style="margin:0 0 18px">${txh("app2.grid.undo_hint", { n: gu.undo.tracks, when: gu.undo.when })}</div>` : `<div style="margin-bottom:18px"></div>`}` : ""}
    <b style="font-weight:650">${tx("app2.help.snaps")}</b><div class="hint" style="margin:4px 0 8px">${tx("app2.help.snaps_hint")}</div>
    ${snaps.slice(0, 8).map(s => `<div style="display:grid;grid-template-columns:1fr auto auto;gap:10px;align-items:center;padding:8px 0;border-top:1px solid var(--hair)"><div><div style="font-weight:600">${esc(s.reason_code ? txs(s, "reason") : s.reason.replace(/-/g, " "))}</div><div class="hint">${txh("app2.help.snap_meta", { when: s.when, tracks: fmtN(s.tracks ?? "?"), playlists: fmtN(s.playlists ?? "?") })}</div></div><span></span><button data-snap="${esc(s.name)}">${tx("app2.help.snap_restore")}</button></div>`).join("") || `<div class="hint">${tx("app2.help.snaps_none")}</div>`}</div>
    <div class="mf"><button class="primary" id="hClose">${tx("common.done")}</button></div>`);
  $("#hClose").onclick = closeModal;
  call("GET", "update").then(u => { $("#hUpdAuto").checked = u.auto; $("#hUpdAuto").disabled = !u.enabled; $("#hUpdCheck").disabled = !u.enabled; if (!u.enabled) $("#hUpd").textContent = tx("app2.help.upd_off", { version: S.version || "" }); else if (u.available) $("#hUpd").textContent = tx("app2.help.upd_available", { version: u.available.version }); });
  $("#hUpdAuto").onchange = e => call("POST", "update/auto", { on: e.target.checked });
  $("#hUpdCheck").onclick = async () => { $("#hUpd").textContent = tx("app2.lic.checking"); const r = await call("POST", "update/check", {}); $("#hUpd").textContent = r.state === "available" ? tx("app2.help.upd_available", { version: r.version }) : r.state === "uptodate" ? tx("app2.help.upd_uptodate") : txs(r, "message") || tx("app2.help.upd_failed"); noticeBar(); };
  call("GET", "crashes?all=1").then(l => { $("#hCr").textContent = l.length ? tx("app2.help.reports_n", { n: l.length }) : tx("app2.help.reports_none"); });
  $("#hCrSend").onclick = sendReport;
  $("#hCrClear").onclick = async () => { await call("POST", "crashes/clear", {}); $("#hCr").textContent = tx("app2.help.reports_cleared"); noticeBar(); };
  $("#hDiag").onclick = async () => { const d = await call("GET", "diagnostics"); await navigator.clipboard.writeText(d.text).catch(() => { }); toast(tx("app2.help.diag_copied")); };
  $("#hCompat").onclick = compatModal;
  if ($("#hGuGo")) $("#hGuGo").onclick = () => startGridUpgrade();
  if (gu && gu.checking) (async function poll() {                              // the library is still being counted: fill the line in when it is done
    await new Promise(r => setTimeout(r, 3000));
    if (!$("#hGuInfo") || gridUpBusy) return;
    const g2 = await call("GET", "grid-upgrade").catch(() => null);
    if (!g2) return;
    $("#hGuInfo").innerHTML = gridUpInfoHtml(g2);
    if (g2.checking) return poll();
    if ($("#hGuGo")) $("#hGuGo").disabled = !g2.can_upgrade;
  })();
  if ($("#hGuUndo")) $("#hGuUndo").onclick = () => undoGridUpgrade();
  if ($("#hCueUndo")) $("#hCueUndo").onclick = async () => { if (!confirm(tx("app2.help.cue_confirm"))) return; await undoCueMove(); closeModal(); };
  document.querySelectorAll("[data-snap]").forEach(b => b.onclick = async () => { if (!confirm(tx("app2.help.snap_confirm"))) return; await call("POST", "snapshots", { name: b.dataset.snap }); closeModal(); toast(tx("app2.help.snap_done"), 4000); S.health = null; await load(); });
}
function compatModal() {
  // `checks` is the English wording that goes into the copied report (it is read by support, so it stays English); the labels shown in the dialog are checkKeys.
  const checkKeys = ["app2.compat.c0", "app2.compat.c1", "app2.compat.c2", "app2.compat.c3", "app2.compat.c4", "app2.compat.c5", "app2.compat.c6", "app2.compat.c7"];
  const checks = ["Playlists browse on the player", "Tracks load", "Waveform + beat grid show", "Hot cues appear on the pads", "Artwork shows", "Key / BPM columns fill in", "Sync / quantize works", "No errors or 'file not found'"];
  openModal(`<div class="mh">${tx("app2.compat.title")}</div><div class="body"><div class="hint" style="margin-bottom:10px">${tx("app2.compat.intro")}</div>
    <div class="fields" style="grid-template-columns:1fr 1fr;gap:10px"><div><label>${tx("app2.compat.model")}</label><input type="text" id="cpModel" placeholder="CDJ-3000, XDJ-AZ…"></div><div><label>${tx("app2.compat.firmware")}</label><input type="text" id="cpFw" placeholder="${esc(tx("app2.compat.firmware_ph"))}"></div>
    <div><label>${tx("app2.compat.fs")}</label><input type="text" id="cpFs" placeholder="exFAT / FAT32 / HFS+"></div><div><label>${tx("app2.compat.n_tracks")}</label><input type="text" id="cpN"></div></div>
    <div style="margin-top:12px">${checkKeys.map((c, i) => `<label style="display:flex;gap:8px;padding:3px 0"><input type="checkbox" data-c="${i}" checked> ${tx(c)}</label>`).join("")}</div>
    <div style="margin-top:10px"><label class="hint">${tx("app2.compat.odd")}</label><input type="text" id="cpNote" style="width:100%"></div></div>
    <div class="mf"><button id="cpCancel">${tx("common.cancel")}</button><button class="primary" id="cpCopy">${tx("app2.compat.copy")}</button></div>`);
  $("#cpCancel").onclick = closeModal;
  $("#cpCopy").onclick = async () => {
    const d = await call("GET", "diagnostics"), ok = [...document.querySelectorAll("[data-c]")].map(c => `${c.checked ? "[x]" : "[ ]"} ${checks[+c.dataset.c]}`).join("\n");
    const txt = `COMPATIBILITY REPORT\nPlayer: ${$("#cpModel").value} (firmware ${$("#cpFw").value})\nDrive: ${$("#cpFs").value}, ${$("#cpN").value} tracks\n${ok}\nNotes: ${$("#cpNote").value}\n\n${d.text}`;
    await navigator.clipboard.writeText(txt).catch(() => { }); closeModal(); toast(tx("app2.compat.copied"));
  };
}
// free-edition banner in the export dialog + wizard
const _origOpenUsb = window.openUsb;

// ---------------------------------------------------------------- purchases: bought but not in your library
async function renderPurchases() {
  const g = $("#grid"); g.onscroll = null;
  S.purch = await call("GET", "purchases"); renderSide();
  const P = S.purch, C = P.counts, tab = S.purchTab || "missing";
  const tabs = [["missing", tx("app2.purch.tab_missing"), C.missing], ["other_mix", tx("app2.purch.tab_other_mix"), C.other_mix], ["file_missing", tx("app2.purch.tab_file_missing"), C.file_missing], ["owned", tx("app2.purch.tab_owned"), C.owned]];
  const rows = P.items.filter(p => p.status === tab);
  const lbl = p => `${p.artist ? esc(p.artist) + " — " : ""}${esc(p.title)}${p.mix ? ` <span class="dim">(${esc(p.mix)})</span>` : ""}`;
  g.innerHTML = `<div style="padding:22px 26px;max-width:1080px">
    <div style="font-size:20px;font-weight:800">${tx("app2.purch.title")}</div>
    <div class="hint" style="max-width:640px;margin:6px 0 14px">${tx("app2.purch.intro")}</div>
    <div class="card" style="margin-bottom:16px">
      <textarea id="pText" rows="4" placeholder="${esc(tx("app2.purch.paste_ph"))}" style="width:100%;resize:vertical"></textarea>
      <div style="display:flex;gap:8px;margin-top:8px;align-items:center;flex-wrap:wrap">
        <button class="primary" id="pAdd">${tx("app2.purch.add")}</button>
        <button id="pFile">${tx("app2.purch.choose")}</button><input type="file" id="pFileIn" accept=".csv,.txt,.tsv,text/plain,text/csv" style="display:none">
        <span class="spacer" style="flex:1"></span>
        ${P.total ? `<button id="pClear">${tx("app2.purch.clear")}</button>` : ""}
      </div>
      <div class="hint" style="margin-top:8px">${tx("app2.purch.tip")}</div>
    </div>
    ${P.total ? `<div style="display:flex;gap:8px;align-items:center;margin-bottom:10px;flex-wrap:wrap">
      <div class="seg">${tabs.map(t => `<button data-t="${t[0]}" class="${t[0] === tab ? "on" : ""}">${t[1]} · ${t[2]}</button>`).join("")}</div>
      <span class="spacer" style="flex:1"></span>
      <button id="pCopy" ${rows.length ? "" : "disabled"}>${tx("app2.purch.copy")}</button><button class="primary" id="pExp" ${rows.length ? "" : "disabled"}>${tx("app2.purch.save_csv")}</button></div>
    <div class="hint" style="margin-bottom:8px">${{ missing: tx("app2.purch.hint_missing"), other_mix: tx("app2.purch.hint_other_mix"), file_missing: tx("app2.purch.hint_file_missing"), owned: tx("app2.purch.hint_owned") }[tab]}</div>
    ${rows.length ? rows.map(p => `<div style="display:grid;grid-template-columns:1fr auto;gap:12px;padding:8px 10px;border-top:1px solid var(--hair)"><span>${lbl(p)}</span><span class="dim" style="font-size:11.5px">${p.match && tab !== "missing" ? esc(p.match) : ""}</span></div>`).join("") : `<div class="hint" style="padding:18px 0">${tx("app2.purch.nothing")}</div>`}` : ""}
  </div>`;
  const add = async (text, source) => { if (!text.trim()) return toast(tx("app2.purch.nothing_to_add")); const r = await call("POST", "purchases/import", { text, source }); toast(tx("app2.purch.read", { read: fmtN(r.read), added: fmtN(r.added) }), 3500); S.purchTab = "missing"; renderPurchases(); };
  $("#pAdd").onclick = () => add($("#pText").value, "pasted");
  $("#pFile").onclick = () => $("#pFileIn").click();
  $("#pFileIn").onchange = e => { const f = e.target.files[0]; if (!f) return; const fr = new FileReader(); fr.onload = () => add(String(fr.result), f.name); fr.readAsText(f); };
  if ($("#pClear")) $("#pClear").onclick = async () => { if (!confirm(tx("app2.purch.clear_confirm"))) return; await call("POST", "purchases/clear", {}); renderPurchases(); };
  g.querySelectorAll("[data-t]").forEach(b => b.onclick = () => { S.purchTab = b.dataset.t; renderPurchases(); });
  if ($("#pExp")) $("#pExp").onclick = async () => { const r = await call("POST", "purchases/export", { statuses: [tab], format: "csv" }); toast(tx("app2.purch.saved_csv", { n: fmtN(r.count), path: r.path }), 5000); };
  if ($("#pCopy")) $("#pCopy").onclick = async () => { const r = await call("POST", "purchases/export", { statuses: [tab], format: "txt" }); try { await navigator.clipboard.writeText(r.text); toast(tx("app2.purch.copied", { n: fmtN(r.count) })); } catch (e) { toast(tx("app2.purch.saved_to", { path: r.path }), 4000); } };
}
