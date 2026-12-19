// Song browser pane (v2): a second, independent song list beside (or above) the main view, so you can browse the whole
// library, audition tracks and add them to the playlist you have open without switching views.
// Independent of the main grid's selection, search and sort. Shared helpers come from app.js.
const BR = {
  open: false, src: "all", q: "", sort: { k: "date_added", d: -1 }, sorted: false, hideIn: false, h: 300, w: 560, layout: "side",
  f: { harm: false, bpm: false, star: false }, audition: false, pin: null, sug: { key: "", ids: [], pending: "" },
  sel: new Set(), anchor: null, list: [],
};
let BROW = 36;                      // row height; the LD-1 look (deck.js) uses denser rows
const BCOL = { play: "36px", title: "minmax(110px,1.8fr)", artist: "minmax(80px,1.1fr)", fit: "34px", bpm: "52px", key: "54px", time: "50px", energy: "70px", add: "38px" };
const BHEAD = { play: "", title: tx("br.head.title"), artist: tx("br.head.artist"), fit: tx("br.head.fit"), bpm: tx("br.head.bpm"), key: tx("br.head.key"), time: tx("br.head.time"), energy: tx("br.head.energy"), add: "" };
const BSORT = { title: "title", artist: "artist", fit: "fit", bpm: "bpm", key: "key", time: "duration", energy: "energy" };
const brSide = () => BR.layout === "side";
try { const o = JSON.parse(localStorage.getItem("bp_browser") || "{}"); BR.open = !!o.open; BR.src = o.src || "all"; BR.h = +o.h || 300; BR.w = +o.w || 560; BR.layout = o.layout === "stack" ? "stack" : "side"; BR.hideIn = !!o.hideIn; BR.audition = !!o.audition; Object.assign(BR.f, o.f || {}); } catch (e) { }
const brSave = () => { try { localStorage.setItem("bp_browser", JSON.stringify({ open: BR.open, src: BR.src, h: BR.h, w: BR.w, layout: BR.layout, hideIn: BR.hideIn, audition: BR.audition, f: BR.f })); } catch (e) { } };
function brCols() {                      // which columns fit: the pane shows more when it is wide
  const wide = !brSide() || BR.w >= 640;
  return wide ? ["play", "title", "artist", "fit", "bpm", "key", "time", "energy", "add"] : ["play", "title", "artist", "fit", "bpm", "key", "add"];
}

// ---- the playlist tracks are added to, and the track the browser measures fit against
function brTarget() {
  if (S.view.type !== "pl") return null;
  const p = S.playlists.find(p => p.id === S.view.id);
  return p && !p.is_folder && !p.smart ? p : null;
}
function brRef() {                       // pinned track, else the track selected in the open playlist, else its last track
  if (BR.pin && S.byId.get(BR.pin)) return S.byId.get(BR.pin);
  const tg = brTarget(); if (!tg) return null;
  const inPl = new Set(tg.tracks), sel = [...S.sel].filter(i => inPl.has(i));
  const id = sel.length ? sel[sel.length - 1] : tg.tracks[tg.tracks.length - 1];
  return id != null ? S.byId.get(id) || null : null;
}
const FIT = { good: ["#3ddc84", tx("br.fit.good")], ok: ["#ffb020", tx("br.fit.ok")], clash: ["#ff5252", tx("br.fit.clash")] };
function brFit(t, ref) {
  if (!ref || t.id === ref.id) return null;
  const kd = keyDist(ref.key, t.key);
  let gap = 99; if (t.bpm && ref.bpm) gap = Math.min(...[1, 2, .5].map(m => Math.abs(t.bpm * m - ref.bpm) / ref.bpm * 100));
  const v = kd <= 1 && gap <= 3 ? "good" : kd <= 2 && gap <= 6 ? "ok" : "clash";
  const ed = t.energy && ref.energy ? t.energy - ref.energy : 0;
  const bits = [kd === 0 ? tx("br.why.same_key") : kd === 1 ? tx("br.why.adjacent_key") : kd === 9 ? tx("br.why.key_unknown") : tx("br.why.key_move", { from: kfmt(ref.key || "?"), to: kfmt(t.key) }), gap < 99 ? tx("br.why.bpm", { d: (t.bpm - ref.bpm >= 0 ? "+" : "") + (t.bpm - ref.bpm).toFixed(1) }) : "", ed ? tx("br.why.energy", { d: (ed > 0 ? "+" : "") + ed }) : ""].filter(Boolean);
  return { v, kd, gap, score: kd * 3 + gap + Math.abs(ed) * .3, why: bits.join(" · ") };
}

// ---- build the pane once
const brMain = document.querySelector("main");
const brPane = document.createElement("section"); brPane.id = "bpane"; brPane.hidden = true;
const brSplit = document.createElement("div"); brSplit.id = "bsplit"; brSplit.hidden = true; brSplit.title = tx("br.split.tip");
brPane.innerHTML = `<div class="bhead">
    <b>${tx("br.pane.title")}</b><select id="bSrc" title="${esc(tx("br.src.tip"))}"></select>
    <input id="bQ" type="search" placeholder="${esc(tx("br.q.placeholder"))}" autocomplete="off" title="${esc(tx("br.q.tip"))}">
    <span class="meta" id="bCount"></span><span class="sp"></span>
    <button id="bLayout" class="ghost"></button><button id="bClose" class="ghost" title="${esc(tx("br.close.tip"))}">✕</button></div>
  <div class="bchips"><button class="chip" id="cHarm" title="${esc(tx("br.chip.harm_tip"))}">${tx("br.chip.harm")}</button><button class="chip" id="cBpm" title="${esc(tx("br.chip.bpm_tip"))}">${tx("br.chip.bpm")}</button><button class="chip" id="cStar" title="${esc(tx("br.chip.star_tip"))}">${tx("br.chip.star")}</button><button class="chip" id="bHide" title="${esc(tx("br.chip.hide_tip"))}">${tx("br.chip.hide")}</button>
    <button class="chip" id="bMatch" style="display:none"></button><button class="chip" id="bAud" title="${esc(tx("br.chip.aud_tip"))}">${tx("br.chip.aud")}</button>
    <span class="sp"></span><button id="bAdd" class="primary" style="display:none"></button></div>
  <div id="bgrid" tabindex="0"><div class="bthead" id="bthead"></div><div id="brows" style="position:relative"></div><div id="bempty" class="bempty" hidden></div></div>`;
brMain.insertBefore(brPane, brMain.firstChild);
const brView = document.createElement("div"); brView.id = "mview";       // the main view (toolbar + list) lives in its own column so the pane can sit beside or above it
brView.append(document.getElementById("toolbar"), document.getElementById("grid")); brMain.append(brView);
brMain.insertBefore(brSplit, brView);
const brBtn = document.createElement("button"); brBtn.id = "btnBrowser"; brBtn.textContent = tx("br.btn.label"); brBtn.title = tx("br.btn.tip");
document.querySelector("header").insertBefore(brBtn, document.getElementById("btnUsb"));
brBtn.onclick = () => brToggle();
const $b = id => document.getElementById(id);

function brToggle(on) {
  BR.open = on == null ? !BR.open : on; brSave(); renderBrowser(true);
  if (BR.open) setTimeout(() => $b("bgrid").focus({ preventScroll: true }), 0);
}
function brClamp() {
  const mh = brMain.clientHeight, mw = brMain.clientWidth;
  const keep = document.documentElement.classList.contains("ld1") ? 190 : 280;   // the LD-1 look's denser list needs less room below the browser
  BR.h = Math.max(150, Math.min(BR.h, Math.max(150, mh - keep)));
  BR.w = Math.max(340, Math.min(BR.w, Math.max(340, mw - 420)));
}
function brSize() {
  brMain.classList.toggle("bside", BR.open && brSide());
  if (!BR.open) { brPane.style.width = brPane.style.height = ""; return; }
  brClamp();
  if (brSide()) { brPane.style.width = BR.w + "px"; brPane.style.height = ""; } else { brPane.style.height = BR.h + "px"; brPane.style.width = ""; }
}

// ---- search operators
function brParse(q) {
  const f = { toks: [], fields: [] };
  for (const w of q.trim().toLowerCase().split(/\s+/).filter(Boolean)) {
    let m;
    if ((m = /^bpm:(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?$/.exec(w))) f.bpm = m[2] ? [+m[1], +m[2]] : [+m[1] - 1, +m[1] + 1];
    else if ((m = /^key:([a-g][#b♯♭]?m?|\d{1,2}[ab])$/i.exec(w)) && toCam(m[1])) f.key = toCam(m[1]);
    else if ((m = /^(?:e|energy):(\d+)(?:(\+)|-(\d+))?$/.exec(w))) f.e = [+m[1], m[2] ? 10 : m[3] ? +m[3] : +m[1]];
    else if ((m = /^(?:r|rating):(\d)\+?$/.exec(w))) f.r = +m[1];
    else if ((m = /^(genre|label|tag|artist|title|album):(.+)$/.exec(w))) f.fields.push([m[1], m[2]]);
    else f.toks.push(w);
  }
  return f;
}

// ---- the list
function brBase() {
  if (BR.src.startsWith("pl:")) { const p = S.playlists.find(p => p.id === +BR.src.slice(3)); return p ? (p.tracks || []).map(i => S.byId.get(i)).filter(Boolean) : S.tracks; }
  if (BR.src.startsWith("tag:")) { const tg = BR.src.slice(4); return S.tracks.filter(t => (t.tags || []).includes(tg)); }
  if (BR.src === "recent") return [...S.tracks].sort((a, b) => (b.date_added || "").localeCompare(a.date_added || "")).slice(0, 300);
  if (BR.src === "noplaylist") { const used = new Set(); S.playlists.filter(p => !p.is_folder && !p.smart).forEach(p => p.tracks.forEach(i => used.add(i))); return S.tracks.filter(t => !used.has(t.id)); }
  if (BR.src === "sug") {
    const ref = brRef(); if (!ref) return [];
    const tg = brTarget(), key = ref.id + "|" + (tg ? tg.tracks.length : 0);
    if (BR.sug.key === key) return BR.sug.ids.map(i => S.byId.get(i)).filter(Boolean);
    if (BR.sug.pending !== key) {
      BR.sug.pending = key;
      const ex = tg ? tg.tracks.slice(-150).join(",") : "";
      call("GET", `suggest/${ref.id}?n=80&ex=${ex}`).then(r => { BR.sug = { key, ids: r.map(x => x.id), pending: "" }; renderBrowser(); }).catch(() => { BR.sug.pending = ""; });
    }
    return [];
  }
  return S.tracks;
}
function brList() {
  let L = brBase().filter(t => !t.missing);
  const q = brParse(BR.q);
  if (q.toks.length) L = L.filter(t => { const h = (t.title + " " + t.artist + " " + t.album + " " + t.genre + " " + t.label + " " + t.remixer + " " + (t.key || "") + " " + (t.tags || []).join(" ")).toLowerCase(); return q.toks.every(x => h.includes(x)); });
  if (q.bpm) L = L.filter(t => t.bpm && t.bpm >= q.bpm[0] && t.bpm <= q.bpm[1]);
  if (q.key) L = L.filter(t => t.key === q.key);
  if (q.e) L = L.filter(t => t.energy >= q.e[0] && t.energy <= q.e[1]);
  if (q.r) L = L.filter(t => t.rating >= q.r);
  for (const [fld, v] of q.fields) L = L.filter(t => fld === "tag" ? (t.tags || []).some(x => x.toLowerCase().includes(v)) : String(t[fld] || "").toLowerCase().includes(v));
  const ref = brRef();
  if (BR.f.harm && ref) L = L.filter(t => t.id === ref.id || (t.key && ref.key && compat(ref.key, t.key)));
  if (BR.f.bpm && ref && ref.bpm) L = L.filter(t => t.id === ref.id || (t.bpm && [1, 2, .5].some(m => Math.abs(t.bpm * m - ref.bpm) / ref.bpm <= .06)));
  if (BR.f.star) L = L.filter(t => t.rating >= 3);
  const tg = brTarget();
  if (BR.hideIn && tg) { const have = new Set(tg.tracks); L = L.filter(t => !have.has(t.id)); }
  const keepOrder = !BR.sorted && (BR.src.startsWith("pl:") || BR.src === "recent" || BR.src === "sug");
  if (!keepOrder) {
    const { k, d } = BR.sort;
    if (k === "fit") {
      const sc = new Map(L.map(t => { const f = brFit(t, ref); return [t.id, f ? f.score : 999]; }));
      L = [...L].sort((a, b) => (sc.get(a.id) - sc.get(b.id)) * d || (a.id - b.id));
    } else L = [...L].sort((a, b) => {
      let x = a[k], y = b[k];
      if (k === "key") { x = x ? parseInt(x) * 2 + (x.endsWith("B") ? 1 : 0) : 99; y = y ? parseInt(y) * 2 + (y.endsWith("B") ? 1 : 0) : 99; }
      if (typeof x === "string") return COLLATE(x, y || "") * d;
      return ((x || 0) - (y || 0)) * d || (a.id - b.id);
    });
  }
  return L;
}

// ---- render (called from app.js render() after every data change)
function renderBrowser() {
  brPane.hidden = !BR.open; brSplit.hidden = !BR.open; brBtn.classList.toggle("on", BR.open);
  brSize();
  if (!BR.open) return;
  $b("bLayout").textContent = brSide() ? "⇅" : "⇆";
  $b("bLayout").title = brSide() ? tx("br.layout.above") : tx("br.layout.beside");
  const sel = $b("bSrc"), pls = S.playlists.filter(p => !p.is_folder), tags = [...new Set(S.tracks.flatMap(t => t.tags || []))].sort();
  if (BR.src.startsWith("pl:") && !pls.some(p => "pl:" + p.id === BR.src)) BR.src = "all";
  sel.innerHTML = `<option value="all">${esc(tx("br.src.all"))}</option><option value="sug">${esc(tx("br.src.sug"))}</option><option value="recent">${esc(tx("br.src.recent"))}</option><option value="noplaylist">${esc(tx("br.src.noplaylist"))}</option>` +
    (pls.length ? `<optgroup label="${esc(tx("br.src.playlists"))}">${pls.map(p => `<option value="pl:${p.id}">${esc(p.name)}</option>`).join("")}</optgroup>` : "") +
    (tags.length ? `<optgroup label="${esc(tx("br.src.tags"))}">${tags.map(t => `<option value="tag:${esc(t)}">#${esc(t)}</option>`).join("")}</optgroup>` : "");
  sel.value = BR.src;
  const tg = brTarget(), ref = brRef();
  BR.list = brList();
  const have = new Set(BR.list.map(t => t.id)); for (const id of [...BR.sel]) if (!have.has(id)) BR.sel.delete(id);
  // chips
  $b("cHarm").classList.toggle("on", BR.f.harm); $b("cBpm").classList.toggle("on", BR.f.bpm); $b("cStar").classList.toggle("on", BR.f.star);
  $b("cHarm").disabled = $b("cBpm").disabled = !ref;
  $b("bHide").classList.toggle("on", BR.hideIn); $b("bHide").style.display = tg ? "" : "none";
  $b("bAud").classList.toggle("on", BR.audition);
  const mc = $b("bMatch");
  mc.style.display = ref ? "" : "none";
  if (ref) { mc.innerHTML = tx("br.match.label_html", { title_html: esc(ref.title.length > 26 ? ref.title.slice(0, 25) + "…" : ref.title) }) + (BR.pin ? " ✕" : ""); mc.title = BR.pin ? tx("br.match.pinned_tip") : tx("br.match.following_tip"); mc.classList.toggle("on", !!BR.pin); }
  // header + count
  const cols = brCols(), tpl = cols.map(c => BCOL[c]).join(" ");
  $b("bthead").style.gridTemplateColumns = tpl;
  $b("bthead").innerHTML = cols.map(c => { const k = BSORT[c], on = k && BR.sorted && BR.sort.k === k; return `<div class="th ${on ? "sorted" : ""}" data-k="${k || ""}" ${c === "fit" ? `title="${esc(tx("br.head.fit_tip"))}"` : ""}>${BHEAD[c]}${on ? (BR.sort.d > 0 ? " ▲" : " ▼") : ""}</div>`; }).join("");
  document.querySelectorAll("#bthead .th").forEach(th => th.onclick = () => {
    const k = th.dataset.k; if (!k) return; BR.sorted = true;
    BR.sort = { k, d: BR.sort.k === k ? -BR.sort.d : (["title", "artist", "key", "fit"].includes(k) ? 1 : -1) }; renderBrowser();
  });
  brCount();
  $b("brows").style.height = BR.list.length * BROW + "px";
  const em = $b("bempty");
  em.hidden = BR.list.length > 0;
  if (!em.hidden) em.textContent = BR.src === "sug" ? (ref ? tx("br.empty.finding") : tx("br.empty.sug")) : BR.hideIn && tg ? tx("br.empty.all_added") : tx("br.empty.none");
  paintBrowser(); brActionBtn();
}
function brCount() {
  const n = BR.sel.size;
  if (!n) { $b("bCount").textContent = tx("br.count.tracks", { n: BR.list.length }); return; }
  const sum = BR.list.filter(t => BR.sel.has(t.id)).reduce((a, t) => a + (t.duration || 0), 0);
  $b("bCount").textContent = tx("br.count.selected", { n, total: fmtTot(sum) });
}
function brActionBtn() {
  const b = $b("bAdd"), n = BR.sel.size, tg = brTarget();
  b.style.display = n ? "" : "none";
  b.textContent = tg ? tx("br.add.to_pl", { n: fmtN(n), name: tg.name.length > 22 ? tg.name.slice(0, 21) + "…" : tg.name }) : tx("br.add.to_new", { n: fmtN(n) });
  brCount();
}
function paintBrowser() {
  const g = $b("bgrid"), rows = $b("brows"); if (!g || !rows || !BR.open) return;
  const L = BR.list, top = g.scrollTop, vh = g.clientHeight;
  const a = Math.max(0, Math.floor((top - 28) / BROW) - 4), b = Math.min(L.length, Math.ceil((top + vh) / BROW) + 4);
  const tg = brTarget(), have = tg ? new Set(tg.tracks) : null, ref = brRef(), cols = brCols(), tpl = cols.map(c => BCOL[c]).join(" ");
  const playingNow = !$("#audio").paused;
  let h = "";
  for (let i = a; i < b; i++) {
    const t = L[i], sel = BR.sel.has(t.id), playing = S.playing === t.id, inpl = have && have.has(t.id), fit = brFit(t, ref);
    const cell = c => {
      switch (c) {
        case "play": return `<div class="c"><button class="play" data-bplay="${t.id}">${playing && playingNow ? "❚❚" : "▶"}</button></div>`;
        case "title": return `<div class="c title" title="${esc(t.title)}${t.album ? " · " + esc(t.album) : ""}${t.label ? " · " + esc(t.label) : ""}">${esc(t.title)}${t.mix_name ? ` <span class="dim">${esc(t.mix_name)}</span>` : ""}</div>`;
        case "artist": return `<div class="c dim" title="${esc(t.artist)}">${esc(t.artist)}</div>`;
        case "fit": return `<div class="c" style="text-align:center">${fit ? `<span class="fit" style="background:${FIT[fit.v][0]}" title="${esc(FIT[fit.v][1])}: ${esc(fit.why)}"></span>` : ""}</div>`;
        case "bpm": return `<div class="c num">${t.bpm ? t.bpm.toFixed(t.bpm % 1 ? 1 : 0) : '<span class="dim">—</span>'}</div>`;
        case "key": return `<div class="c">${keyChip(t.key)}</div>`;
        case "time": return `<div class="c num dim">${fmtT(t.duration)}</div>`;
        case "energy": return `<div class="c">${t.energy ? `<span class="bar"><b style="width:${t.energy * 10}%;background:hsl(${200 - t.energy * 18} 85% 55%)"></b></span> <span class="dim" style="font-size:11px">${t.energy}</span>` : ""}</div>`;
        case "add": return `<div class="c">${inpl ? `<span class="tick" title="${txh("br.row.already_in", { name: tg.name })}">✓</span>` : `<button class="badd" data-badd="${t.id}" title="${tg ? txh("br.row.add_to", { name: tg.name }) : esc(tx("br.row.add_pl"))}">＋</button>`}</div>`;
      }
    };
    h += `<div class="brow ${sel ? "sel" : ""} ${playing ? "playing" : ""} ${inpl ? "inpl" : ""}" data-i="${i}" data-id="${t.id}" draggable="true" style="top:${i * BROW}px;grid-template-columns:${tpl}">${cols.map(cell).join("")}</div>`;
  }
  rows.innerHTML = h;
}

// ---- adding
function brUndoToast(msg, plId, ids) {
  const t = $("#toast"); t.innerHTML = `${esc(msg)} <button id="brUndo" style="margin-left:10px">${esc(tx("common.undo"))}</button>`; t.style.display = "block";
  clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 9000);
  $b("brUndo").onclick = async () => { $b("brUndo").disabled = true; await call("DELETE", `playlists/${plId}/tracks`, { ids }); t.style.display = "none"; await load(); toast(tx("br.undo.done")); };
}
async function brAdd(ids, ev, opts = {}) {
  ids = [...new Set(ids)]; if (!ids.length) return;
  const tg = brTarget();
  if (tg) {
    const cur = tg.tracks, have = new Set(cur), fresh = ids.filter(i => !have.has(i));
    if (!fresh.length) return toast(tx("br.add.already_in", { name: tg.name }));
    let at = cur.length;
    if (opts.after) { const pos = [...S.sel].map(i => cur.indexOf(i)).filter(i => i >= 0); if (pos.length) at = Math.max(...pos) + 1; }
    if (at >= cur.length) await call("POST", `playlists/${tg.id}/tracks`, { ids: fresh });
    else await call("PUT", `playlists/${tg.id}/tracks`, { ids: [...cur.slice(0, at), ...fresh, ...cur.slice(at)] });
    const dup = fresh.length < ids.length, after = at < cur.length;
    const msg = tx(after ? (dup ? "br.add.done_dup_after" : "br.add.done_after") : (dup ? "br.add.done_dup" : "br.add.done"), { n: fresh.length, name: tg.name, m: fmtN(ids.length - fresh.length) });
    if (!opts.keepSel) BR.sel = new Set();
    await load(); brUndoToast(msg, tg.id, fresh); return;
  }
  const pls = S.playlists.filter(p => !p.is_folder && !p.smart), e = ev || { clientX: innerWidth / 2, clientY: 120 };
  const items = pls.slice(0, 16).map(p => ({ label: "＋ " + esc(p.name), fn: async () => { await call("POST", `playlists/${p.id}/tracks`, { ids }); BR.sel = new Set(); await load(); brUndoToast(tx("br.add.done", { n: ids.length, name: p.name }), p.id, ids); } }));
  items.push("-", { label: tx("br.menu.new_from_these"), fn: async () => { await newPlaylist(ids); } });
  showMenu(e, items);
}
function brSelectIndex(i, extend) {
  i = Math.max(0, Math.min(BR.list.length - 1, i)); const t = BR.list[i]; if (!t) return;
  const g = $b("bgrid");
  if (extend && BR.anchor != null) { const [x, y] = [Math.min(BR.anchor, i), Math.max(BR.anchor, i)]; BR.sel = new Set(BR.list.slice(x, y + 1).map(t => t.id)); BR.cursor = i; }
  else { BR.sel = new Set([t.id]); BR.anchor = i; BR.cursor = i; selectTrack(t.id); if (BR.audition && S.playing !== t.id) playTrack(t.id); }
  if (i * BROW < g.scrollTop) g.scrollTop = i * BROW; else if ((i + 1) * BROW + 28 > g.scrollTop + g.clientHeight) g.scrollTop = (i + 1) * BROW + 28 - g.clientHeight;
  paintBrowser(); brActionBtn();
}

// ---- events
const brGrid = $b("bgrid");
brGrid.addEventListener("scroll", () => requestAnimationFrame(paintBrowser));
brGrid.addEventListener("click", e => {
  const pb = e.target.closest("[data-bplay]"); if (pb) { e.stopPropagation(); playTrack(+pb.dataset.bplay); return; }
  const ab = e.target.closest("[data-badd]"); if (ab) { e.stopPropagation(); brAdd([+ab.dataset.badd], e); return; }
  const row = e.target.closest(".brow"); if (!row) return;
  const id = +row.dataset.id, i = +row.dataset.i;
  if (e.shiftKey && BR.anchor != null) { const [x, y] = [Math.min(BR.anchor, i), Math.max(BR.anchor, i)]; BR.sel = new Set(BR.list.slice(x, y + 1).map(t => t.id)); BR.cursor = i; }
  else if (e.metaKey || e.ctrlKey) { BR.sel.has(id) ? BR.sel.delete(id) : BR.sel.add(id); BR.anchor = i; BR.cursor = i; }
  else { BR.sel = new Set([id]); BR.anchor = i; BR.cursor = i; if (BR.audition && S.playing !== id) playTrack(id); }
  if (BR.sel.size === 1 || !e.shiftKey) selectTrack(id);
  paintBrowser(); brActionBtn(); brGrid.focus({ preventScroll: true });
});
brGrid.addEventListener("dblclick", e => { const row = e.target.closest(".brow"); if (row && !e.target.closest("button")) playTrack(+row.dataset.id); });
brGrid.addEventListener("dragstart", e => {
  const row = e.target.closest(".brow"); if (!row) return;
  const id = +row.dataset.id;
  if (!BR.sel.has(id)) {          // mark the row in place: repainting here would replace the element being dragged and cancel the drag
    BR.sel = new Set([id]); BR.anchor = +row.dataset.i;
    brGrid.querySelectorAll(".brow.sel").forEach(r => r.classList.remove("sel")); row.classList.add("sel"); brActionBtn();
  }
  const ids = [...BR.sel], n = ids.length, first = S.byId.get(ids[0]);
  e.dataTransfer.setData("text/ids", JSON.stringify(ids));
  e.dataTransfer.setData("text/plain", n === 1 ? (first?.title || tx("br.drag.track")) : tx("br.drag.n_tracks", { n }));
  e.dataTransfer.effectAllowed = "copyMove";
  const ghost = document.createElement("div");      // a small label that follows the pointer: the song, or how many
  ghost.textContent = n === 1 ? (first ? first.title.slice(0, 40) : tx("br.drag.one_song")) : tx("br.drag.n_songs", { n });
  ghost.style.cssText = "position:fixed;top:-200px;left:-200px;padding:8px 16px;border-radius:999px;background:#f4f4f5;color:#09090a;font:600 13px -apple-system,sans-serif;white-space:nowrap;box-shadow:0 6px 20px #0008";
  document.body.appendChild(ghost); e.dataTransfer.setDragImage(ghost, 14, 18); setTimeout(() => ghost.remove(), 0);
  S.dragIds = ids; S.dragFrom = "browser";
});
brGrid.addEventListener("dragend", () => brDragDone());
function brDragDone() { S.dragFrom = null; document.querySelectorAll(".row.dragover,.nav.drop").forEach(x => x.classList.remove("dragover", "drop")); $("#grid").classList.remove("dropping"); paintBrowser(); }
brGrid.addEventListener("contextmenu", e => {
  const row = e.target.closest(".brow"); if (!row) return; e.preventDefault();
  const id = +row.dataset.id; if (!BR.sel.has(id)) { BR.sel = new Set([id]); BR.anchor = +row.dataset.i; paintBrowser(); brActionBtn(); }
  const ids = [...BR.sel], tg = brTarget(), pls = S.playlists.filter(p => !p.is_folder && !p.smart);
  const hasSelInPl = tg && [...S.sel].some(i => tg.tracks.includes(i));
  const it = [{ label: tx("br.menu.preview"), fn: () => playTrack(ids[0]) }, { label: tx("br.menu.match"), fn: () => { BR.pin = ids[0]; BR.sorted = true; BR.sort = { k: "fit", d: 1 }; renderBrowser(); toast(tx("br.menu.match_toast")); } }, "-"];
  if (tg) it.push({ label: txh("br.menu.add_to", { name: tg.name }), fn: () => brAdd(ids) });
  if (hasSelInPl) it.push({ label: tx("br.menu.add_after"), fn: () => brAdd(ids, null, { after: true }) });
  if (tg) it.push("-");
  pls.filter(p => !tg || p.id !== tg.id).slice(0, 14).forEach(p => it.push({ label: "＋ " + esc(p.name), fn: async () => { await call("POST", `playlists/${p.id}/tracks`, { ids }); brUndoToast(tx("br.add.done", { n: ids.length, name: p.name }), p.id, ids); load(); } }));
  it.push({ label: tx("br.menu.new_from_sel"), fn: () => newPlaylist(ids) }, "-", { label: tx("br.menu.select_all", { n: fmtN(BR.list.length) }), fn: () => { BR.sel = new Set(BR.list.map(t => t.id)); paintBrowser(); brActionBtn(); } }, { label: tx("br.menu.delete"), fn: () => removeTracks(ids) });
  showMenu(e, it);
});
brGrid.addEventListener("keydown", e => {
  const meta = e.metaKey || e.ctrlKey, cur = BR.cursor ?? BR.anchor ?? -1, stop = () => { e.preventDefault(); e.stopPropagation(); };
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { stop(); brSelectIndex(cur + (e.key === "ArrowDown" ? 1 : -1), e.shiftKey); }
  else if (e.key === "PageDown" || e.key === "PageUp") { stop(); const step = Math.max(3, Math.floor(brGrid.clientHeight / BROW) - 1); brSelectIndex(cur + (e.key === "PageDown" ? step : -step), e.shiftKey); }
  else if (e.key === "Home" || e.key === "End") { stop(); brSelectIndex(e.key === "Home" ? 0 : BR.list.length - 1, e.shiftKey); }
  else if (e.key === "Enter") {      // add, then step to the next row so holding Enter builds a playlist quickly
    stop(); if (!BR.sel.size) return;
    const idx = Math.max(...[...BR.sel].map(id => BR.list.findIndex(t => t.id === id))), next = BR.list[idx + 1];
    const hadTarget = !!brTarget();
    brAdd([...BR.sel], null, { after: e.altKey, keepSel: true }).then(() => { if (!hadTarget) return; if (next && BR.list.some(t => t.id === next.id)) { const i = BR.list.findIndex(t => t.id === next.id); brSelectIndex(i, false); } else { BR.sel = new Set(); paintBrowser(); brActionBtn(); } });
  }
  else if (e.key === "Escape") { stop(); if (BR.sel.size) { BR.sel = new Set(); paintBrowser(); brActionBtn(); } else if (BR.q) { BR.q = ""; $b("bQ").value = ""; renderBrowser(); } else brGrid.blur(); }
  else if (e.key === "a" && meta) { stop(); BR.sel = new Set(BR.list.map(t => t.id)); paintBrowser(); brActionBtn(); }
  else if ((e.key === "m" || e.key === "M") && !meta && BR.cursor != null && BR.list[BR.cursor]) { stop(); BR.pin = BR.list[BR.cursor].id; renderBrowser(); toast(tx("br.match.toast")); }
  else if (e.key === "Delete" || e.key === "Backspace") { stop(); if (BR.sel.size) removeTracks([...BR.sel]); }
});
$b("bSrc").onchange = e => { BR.src = e.target.value; BR.sorted = false; BR.sel = new Set(); BR.cursor = BR.anchor = null; brSave(); renderBrowser(); brGrid.scrollTop = 0; };
$b("bQ").oninput = e => { BR.q = e.target.value; renderBrowser(); };
$b("cHarm").onclick = () => { BR.f.harm = !BR.f.harm; brSave(); renderBrowser(); };
$b("cBpm").onclick = () => { BR.f.bpm = !BR.f.bpm; brSave(); renderBrowser(); };
$b("cStar").onclick = () => { BR.f.star = !BR.f.star; brSave(); renderBrowser(); };
$b("bHide").onclick = () => { BR.hideIn = !BR.hideIn; brSave(); renderBrowser(); };
$b("bAud").onclick = () => { BR.audition = !BR.audition; brSave(); renderBrowser(); toast(BR.audition ? tx("br.aud.on") : tx("br.aud.off")); };
$b("bMatch").onclick = () => { if (BR.pin) { BR.pin = null; renderBrowser(); } };
$b("bAdd").onclick = e => brAdd([...BR.sel], e);
$b("bClose").onclick = () => brToggle(false);
$b("bLayout").onclick = () => { BR.layout = brSide() ? "stack" : "side"; brSave(); renderBrowser(); renderGrid(false); };

// ---- drag and drop helpers: drop-zone highlight on the main list, and edge auto-scroll while dragging
document.addEventListener("dragover", e => {
  if (!S.dragFrom) return;
  const gridEl = $("#grid");
  gridEl.classList.toggle("dropping", S.dragFrom === "browser" && S.view.type === "pl" && gridEl.contains(e.target));
  for (const sc of [gridEl, brGrid]) {
    const r = sc.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) continue;
    if (e.clientY < r.top + 40) sc.scrollTop -= 16; else if (e.clientY > r.bottom - 40) sc.scrollTop += 16;
  }
}, true);
document.addEventListener("drop", () => { $("#grid").classList.remove("dropping"); }, true);
document.addEventListener("dragleave", e => { if (!e.relatedTarget) $("#grid").classList.remove("dropping"); }, true);

// ---- resizing the split (vertical bar when side by side, horizontal bar when stacked)
brSplit.addEventListener("pointerdown", e => {
  e.preventDefault(); brSplit.setPointerCapture(e.pointerId); brSplit.classList.add("drag"); document.body.classList.add("bresizing", brSide() ? "bcol" : "brow-");
  const x0 = e.clientX, y0 = e.clientY, w0 = BR.w, h0 = BR.h, side = brSide();
  const move = ev => { if (side) BR.w = w0 + (ev.clientX - x0); else BR.h = h0 + (ev.clientY - y0); brSize(); renderBrowser(); };
  const up = () => { brSplit.removeEventListener("pointermove", move); brSplit.removeEventListener("pointerup", up); brSplit.classList.remove("drag"); document.body.classList.remove("bresizing", "bcol", "brow-"); brSave(); renderGrid(false); };
  brSplit.addEventListener("pointermove", move); brSplit.addEventListener("pointerup", up);
});
window.addEventListener("resize", () => { if (BR.open) renderBrowser(); });

// ---- keyboard: B toggles the browser
document.addEventListener("keydown", e => {
  if (e.key.toLowerCase() === "b" && !e.metaKey && !e.ctrlKey && !e.altKey && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && $("#modalBg").style.display !== "flex") { e.preventDefault(); brToggle(); }
});

if (BR.open) renderBrowser();
