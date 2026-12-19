"use strict";
// Stems from Your Library (1.1.0, dev flag features.STEMS): split songs into stems that are ordinary tracks locked to the original.
// Own file: wraps app.js functions by name (renderSide, baseList, viewTitle, rowMenu, plMenu, showMenu, removeTracks, load).
// Nothing shows unless GET /api/stems says the feature is on.

const ST = { on: false, info: null, byId: new Map(), byParent: new Map(), poll: null, last: "" };
const ST_ORDER = ["vocals", "drums", "bass", "other", "instrumental"];
const stLabel = k => ({ vocals: tx("st.k.vocals"), drums: tx("st.k.drums"), bass: tx("st.k.bass"), other: tx("st.k.other"), instrumental: tx("st.k.instrumental") })[k] || k;

async function stRefresh() {
  let r; try { r = await call("GET", "stems"); } catch (e) { r = { enabled: false }; }
  ST.on = !!r.enabled; ST.info = r; ST.byId = new Map(); ST.byParent = new Map();
  if (!ST.on) return;
  r.stems.forEach(s => { ST.byId.set(s.id, s); if (!ST.byParent.has(s.parent_id)) ST.byParent.set(s.parent_id, { name: s.parent, ids: [] }); ST.byParent.get(s.parent_id).ids.push(s.id); });
  if (r.queue && r.queue.active) stPoll();
}
const _stLoad = load;
load = async function (keepView = true) { await stRefresh(); return _stLoad(keepView); };

// ---------------------------------------------------------------- sidebar section + views
const _stSide = renderSide;
renderSide = function () {
  _stSide();
  if (!ST.on) return;
  const side = $("#side"), h4s = [...side.querySelectorAll("h4")], pl = h4s.find(h => /Playlists/i.test(h.textContent) || h.textContent.includes(tx("app.side.playlists")) || h.textContent.includes(tx("sb.section.playlists")));
  const q = (ST.info && ST.info.queue) || {}, run = q.running;
  let h = `<h4>${tx("st.title")}</h4>`;
  h += navItem("◫", tx("st.all"), ST.byId.size, { type: "stems" });
  [...ST.byParent.entries()].slice(0, 40).forEach(([pid, g]) => { h += navItem("↳", g.name, g.ids.length, { type: "stemsof", id: pid }, "indent"); });
  if (q.active) h += `<div class="nav st-q" id="stQueueNav"><span class="st-spin"></span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${run ? txh("st.splitting", { title: run.title }) : tx("st.waiting")}</span><span class="n">${q.active}</span></div>`;
  else h += `<div class="nav st-q" id="stQueueNav"><span class="ic">◫</span><span class="hint">${tx("st.hint_select")}</span></div>`;
  const box = document.createElement("div"); box.innerHTML = h;
  side.insertBefore(box, pl || null);
  box.querySelectorAll(".nav[data-view]").forEach(el => { const v = JSON.parse(el.dataset.view); el.onclick = () => { S.view = v; S.userSorted = false; S.sel.clear(); render(); }; });
  $("#stQueueNav").onclick = () => q.active ? stQueueModal() : (S.sel.size ? stSplitModal([...S.sel]) : toast(tx("st.toast_select"), 4000));
};
const _stBase = baseList;
baseList = function () {
  const v = S.view;
  if (v.type === "stems") return [...ST.byParent.values()].flatMap(g => g.ids).map(i => S.byId.get(i)).filter(Boolean);
  if (v.type === "stemsof") { const g = ST.byParent.get(v.id); return [S.byId.get(v.id), ...(g ? g.ids : []).map(i => S.byId.get(i))].filter(Boolean); }
  return _stBase();
};
const _stTitle = viewTitle;
viewTitle = function () {
  if (S.view.type === "stems") return tx("st.title");
  if (S.view.type === "stemsof") return tx("st.view_of", { name: (ST.byParent.get(S.view.id) || {}).name || "" });
  return _stTitle();
};
const _stToolbar = renderToolbar;
renderToolbar = function () {
  _stToolbar();
  if (!ST.on || (S.view.type !== "stems" && S.view.type !== "stemsof")) return;
  const tb = document.querySelector(".toolbar"); if (!tb || tb.querySelector("#stUsb")) return;
  const test = ST.info && ST.info.stems && ST.info.stems.some(s => s.test);
  const span = document.createElement("span"); span.className = "st-tools";
  span.innerHTML = `${test ? `<span class="st-badge" title="${esc(tx("st.badge_title"))}">${tx("st.badge")}</span>` : ""}<button id="stUsb">${tx("st.send_usb")}</button>`;
  tb.appendChild(span);
  $("#stUsb").onclick = () => { const ids = baseList().map(t => t.id).filter(i => ST.byId.has(i)); if (!ids.length) return toast(tx("st.none_yet")); openUsb(null, [], S.sel.size ? [...S.sel].filter(i => ST.byId.has(i)) : ids); };
};

// ---------------------------------------------------------------- menus: Split stems… / Show stems / Show original
let stInRow = false, stInPl = null;
const _stRow = rowMenu, _stPl = plMenu, _stShow = showMenu;
rowMenu = function (e) { stInRow = true; try { return _stRow(e); } finally { stInRow = false; } };
plMenu = function (e, id) { stInPl = id; try { return _stPl(e, id); } finally { stInPl = null; } };
showMenu = function (e, items) {
  if (ST.on && stInRow) {
    const ids = [...S.sel], songs = ids.filter(i => !ST.byId.has(i)), one = ids.length === 1 ? ids[0] : null, add = [];
    if (songs.length) add.push({ label: songs.length > 1 ? tx("st.menu.split_n", { n: fmtN(songs.length) }) : tx("st.menu.split"), fn: () => stSplitModal(songs) });
    if (one && ST.byParent.has(one)) add.push({ label: tx("st.menu.show"), fn: () => { S.view = { type: "stemsof", id: one }; S.sel.clear(); render(); } });
    if (one && ST.byId.has(one)) add.push({ label: tx("st.menu.original"), fn: () => { S.view = { type: "stemsof", id: ST.byId.get(one).parent_id }; S.sel = new Set([ST.byId.get(one).parent_id]); render(); } });
    if (add.length) { items = items.slice(); const i = items.findIndex(x => x === "-"); items.splice(i >= 0 ? i + 1 : items.length, 0, ...add, "-"); }
  }
  if (ST.on && stInPl != null) { const pid = stInPl, p = S.playlists.find(x => x.id === pid); if (p && !p.is_folder) items = items.concat(["-", { label: tx("st.menu.split_pl"), fn: () => stSplitModal([], [pid]) }]); }
  return _stShow(e, items);
};

// ---------------------------------------------------------------- split dialog
function stSplitModal(ids, plIds = []) {
  const info = ST.info || {}, be = info.backend || {};
  const n = plIds.length ? (S.playlists.find(p => p.id === plIds[0]) || { tracks: [] }).tracks.filter(i => !ST.byId.has(i)).length : ids.length;
  let kinds = new Set(JSON.parse((() => { try { return localStorage.getItem("bp_stem_kinds"); } catch (e) { return null; } })() || '["vocals","drums","bass","other"]'));
  let fmt = (() => { try { return localStorage.getItem("bp_stem_format") || "wav"; } catch (e) { return "wav"; } })();
  const draw = () => {
    openModal(`<div class="mh">${tx("st.split.title")}</div><div class="body">
      <div class="hint">${tx("st.split.count", { n })}${plIds.length ? " " + tx("st.split.from_pl") : ""}. ${tx("st.split.intro_html")}</div>
      ${be.test ? `<div class="st-warn">${txh("st.split.test_warn", { label: be.label })}</div>` : `<div class="hint" style="margin-top:6px">${txh("st.split.model", { label: be.label || "" })}</div>`}
      <div class="hint xp-step">${tx("st.split.step_stems")}</div>
      <div class="st-kinds">${ST_ORDER.map(k => `<label class="xp-opt"><input type="checkbox" data-k="${k}" ${kinds.has(k) ? "checked" : ""}><span><b>${stLabel(k)}</b>${k === "other" ? `<span class="hint">${tx("st.split.other_hint")}</span>` : k === "instrumental" ? `<span class="hint">${tx("st.split.inst_hint")}</span>` : ""}</span></label>`).join("")}</div>
      <div style="margin-top:8px"><button class="ghost" data-sc="all">${tx("st.split.all_four")}</button><button class="ghost" data-sc="inst">${tx("st.split.inst")}</button><button class="ghost" data-sc="aca">${tx("st.split.aca")}</button></div>
      <div class="hint xp-step">${tx("st.split.save_to")}</div>
      <div class="xp-row"><input type="text" id="stDir" value="${esc(info.dir || "")}" style="flex:1" spellcheck="false">${chooseBtn("stDir", "stems")}</div>
      <div class="hint xp-step">${tx("st.split.format")}</div>
      <div class="seg"><button data-f="wav" class="${fmt === "wav" ? "on" : ""}">WAV</button><button data-f="aiff" class="${fmt === "aiff" ? "on" : ""}">AIFF</button></div>
      <div class="hint" style="margin-top:12px">${tx("st.split.note")}</div></div>
      <div class="mf"><button id="stCancel">${tx("common.cancel")}</button><button class="primary" id="stGo">${tx("st.split.go", { n })}</button></div>`);
    document.querySelectorAll("[data-k]").forEach(c => c.onchange = () => { c.checked ? kinds.add(c.dataset.k) : kinds.delete(c.dataset.k); });
    document.querySelectorAll("[data-sc]").forEach(b => b.onclick = () => { kinds = new Set(b.dataset.sc === "all" ? ["vocals", "drums", "bass", "other"] : b.dataset.sc === "inst" ? ["instrumental"] : ["vocals"]); draw(); });
    document.querySelectorAll("[data-f]").forEach(b => b.onclick = () => { fmt = b.dataset.f; draw(); });
    $("#stCancel").onclick = closeModal;
    $("#stGo").onclick = async () => {
      if (!kinds.size) return toast(tx("st.split.choose_one"));
      try { localStorage.setItem("bp_stem_kinds", JSON.stringify([...kinds])); localStorage.setItem("bp_stem_format", fmt); } catch (e) { }
      let r; try { r = await call("POST", "stems/split", { ids, playlists: plIds, kinds: [...kinds], format: fmt, dir: $("#stDir").value.trim() }); } catch (e) { return toast(e.message, 6000); }
      closeModal(); toast(r.queued ? `${tx("st.split.queued", { n: r.queued })}${r.skipped ? ` · ${tx("st.split.skipped", { n: fmtN(r.skipped) })}` : ""}` : tx("st.split.nothing"), 4500);
      await stRefresh(); renderSide(); stPoll();
    };
  };
  if (!n) return toast(tx("st.split.nothing_here"));
  draw();
}

// ---------------------------------------------------------------- queue: progress, cancel
function stPoll() {
  if (ST.poll) return;
  ST.poll = setInterval(async () => {
    let q; try { q = await call("GET", "stems/queue"); } catch (e) { return; }
    const sig = JSON.stringify(q.items.map(i => [i.id, i.state]));
    if (ST.info) ST.info.queue = q;
    if ($("#stQ")) stQueueBody(q);
    const nav = $("#stQueueNav"); if (nav && q.running) nav.querySelector("span:nth-child(2)").textContent = `${tx("st.splitting", { title: q.running.title })}${q.running.total ? ` · ${Math.round(q.running.done / q.running.total * 100)}%` : ""}`;
    if (sig !== ST.last) { const done = ST.last && q.items.some(i => i.state === "done"); ST.last = sig; if (done) await load(); else renderSide(); }
    if (!q.active) { clearInterval(ST.poll); ST.poll = null; await load(); }
  }, 1000);
}
function stQueueBody(q) {
  const box = $("#stQ"); if (!box) return;
  box.innerHTML = q.items.slice().reverse().map(i => { const pct = i.state === "done" ? 100 : i.total ? Math.min(100, i.done / i.total * 100) : i.state === "running" ? 6 : 0;
    return `<div class="xp-stick ${i.state === "error" ? "bad" : i.state === "done" ? "ok" : ""}"><div class="xp-sh"><b>${esc(i.title)}</b><span class="hint">${esc(i.state === "running" ? txs(i, "message") : i.state === "queued" ? tx("xp.state.waiting") : i.state === "done" ? txs(i, "message") : i.state === "cancelled" ? tx("st.q.cancelled") : txs(i, "error") || tx("st.q.problem"))}</span></div>
      <div class="xp-bar"><i style="width:${pct}%"></i></div><div class="hint" style="margin-top:4px">${i.kinds.map(stLabel).join(", ")} · ${i.format.toUpperCase()}${i.backend === "test" ? " · " + tx("st.q.test_splitter") : ""}${(i.state === "queued" || i.state === "running") ? ` <button class="ghost" data-cx="${i.id}">${tx("common.cancel")}</button>` : ""}</div></div>`; }).join("") || `<div class="hint">${tx("st.q.none")}</div>`;
  box.querySelectorAll("[data-cx]").forEach(b => b.onclick = async () => { await call("POST", "stems/cancel", { id: +b.dataset.cx }); stPoll(); });
}
async function stQueueModal() {
  const q = await call("GET", "stems/queue");
  openModal(`<div class="mh">${tx("st.q.title")}</div><div class="body"><div id="stQ"></div></div>
    <div class="mf"><button id="stClear" style="margin-right:auto">${tx("st.q.clear")}</button><button id="stCxAll">${tx("st.q.cancel_all")}</button><button class="primary" id="stDone">${tx("common.done")}</button></div>`);
  stQueueBody(q);
  $("#stDone").onclick = closeModal;
  $("#stCxAll").onclick = async () => { await call("POST", "stems/cancel", {}); stPoll(); };
  $("#stClear").onclick = async () => stQueueBody(await call("POST", "stems/clear", {}));
  stPoll();
}

// ---------------------------------------------------------------- deleting stems: files go to the Trash only from the stems folder
const _stRemove = removeTracks;
removeTracks = async function (ids) {
  ids = [...new Set(ids)].filter(Number.isInteger);
  if (!ST.on || !ids.length || !ids.every(i => ST.byId.has(i))) return _stRemove(ids);
  const dir = (ST.info && ST.info.dir) || "";
  openModal(`<div class="mh">${tx("st.del.title", { n: ids.length })}</div><div class="body">
    <div class="hint" style="margin-bottom:12px">${ids.slice(0, 5).map(i => esc((S.byId.get(i) || {}).title || "")).join("<br>")}${ids.length > 5 ? `<br>…${tx("xp.usb.and_more", { n: String(ids.length - 5) })}` : ""}</div>
    <label class="xp-opt" style="margin-bottom:8px"><input type="radio" name="stRm" value="lib" checked><span><b>${tx("st.del.lib_only")}</b><span class="hint">${tx("st.del.lib_hint")}</span></span></label>
    <label class="xp-opt"><input type="radio" name="stRm" value="trash"><span><b>${tx("st.del.trash")}</b><span class="hint">${dir ? txh("st.del.trash_hint_dir", { dir }) : tx("st.del.trash_hint")}</span></span></label>
    <div class="hint" style="margin-top:12px">${tx("st.del.note")}</div></div>
    <div class="mf"><button id="srCancel">${tx("common.cancel")}</button><button class="primary danger" id="srGo">${tx("common.delete")}</button></div>`);
  $("#srCancel").onclick = closeModal;
  $("#srGo").onclick = async () => {
    const trash = document.querySelector('input[name="stRm"]:checked').value === "trash";
    let r; try { r = await call("POST", "stems/delete", { ids, trash_files: trash }); } catch (e) { closeModal(); return toast(e.message, 6000); }
    closeModal(); S.sel = new Set(); S.detail = null; await load();
    toast(`${tx("st.del.done", { n: r.removed })}${r.trashed ? ` · ${tx("st.del.trashed", { n: r.trashed })}` : ""} · ${tx("st.del.cmdz")}`, 5000);
  };
};

stRefresh().then(() => { if (ST.on) render(); });
