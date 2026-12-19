"use strict";
// Import > From Serato (19 Oct 2026; serato.py, routes_serato.py). Own file: wraps app.js functions by name (renderSide, welcome,
// wireWelcome) and never rewrites them. Flow: look (what was found) -> import (progress bar) -> summary (counts via fmtN) ->
// build waveforms; plus the missing-files list with "Locate folder…" and the list of grids that differ from SpinList's check.

const SR_ROWS = (rows) => rows.filter(r => r[1] !== null && r[1] !== undefined).map(([label, n, note, cls]) =>
  `<div class="sr-row${cls ? " " + cls : ""}"><span>${esc(label)}${note ? `<span class="hint"> · ${esc(note)}</span>` : ""}</span><b>${typeof n === "number" ? fmtN(n) : esc(String(n))}</b></div>`).join("");

async function seratoImport() {
  let j;
  try { const { job } = await call("POST", "serato/scan", {}); j = await runJob(job, tx("se.look_job")); }
  catch (e) { return toast(e.message, 6000); }
  if (j.state !== "done") { if (j.message) toast(txs(j, "message"), 8000); return; }
  const r = j.result;
  const libs = r.libraries.map(l => `<div class="sr-row"><span>${esc(l.drive)}<span class="hint"> · ${esc(l.folder)}</span></span><b>${tx("se.n_tracks", { n: l.tracks })}</b></div>`).join("");
  openModal(`<div class="mh">${tx("se.scan.title")}</div><div class="body sr-body">
    <div class="hint" style="margin-bottom:10px">${tx("se.scan.hint")}</div>
    <div class="sr-group">${SR_ROWS([
      [tx("se.row.tracks"), r.tracks, r.drives ? tx("se.scan.on_mac_drives", { n: r.drives }) : ""],
      [tx("se.row.crates"), r.crates], [tx("se.row.smart"), r.smart],
      [tx("se.row.hot_cues"), r.cues], [tx("se.row.loops"), r.loops], [tx("se.row.grids"), r.grids],
      [tx("se.row.missing_scan"), r.missing || null, tx("se.row.missing_scan_note"), "warn"],
      [tx("se.row.not_cdj_scan"), r.not_cdj || null, tx("se.row.left_out"), "warn"]])}</div>
    <h5 class="sr-h">${tx("se.scan.found_h")}</h5><div class="sr-group">${libs}</div></div>
    <div class="mf"><button id="srCancel">${tx("common.cancel")}</button><button class="primary" id="srGo">${tx("se.scan.import_n", { n: r.tracks })}</button></div>`);
  $("#srCancel").onclick = closeModal;
  $("#srGo").onclick = async () => {
    closeModal();
    let k;
    try { const { job } = await call("POST", "serato/import", {}); k = await runJob(job, tx("se.import_job")); }
    catch (e) { return toast(e.message, 6000); }
    await load();
    if (k.state === "done") seratoSummary(k.result); else if (k.message) toast(txs(k, "message"), 8000);
  };
}

function seratoSummary(s) {
  const kept = (s.kept_fields || 0) + (s.kept_cues || 0) + (s.kept_grids || 0) + (s.kept_playlists || 0);
  openModal(`<div class="mh">${tx("se.sum.title")}</div><div class="body sr-body">
    <div class="sr-group">${SR_ROWS([
      [tx("se.sum.new_tracks"), s.tracks], [tx("se.sum.merged"), s.merged || null],
      [tx("se.row.crates"), s.crates], [tx("se.sum.smart_live"), s.smart_live || null],
      [tx("se.sum.smart_fixed"), s.smart_fixed || null, tx("se.sum.smart_fixed_note")],
      [tx("se.row.hot_cues"), s.cues], [tx("se.sum.loops"), s.loops],
      [tx("se.row.grids"), s.grids, s.tempo_maps ? tx("se.sum.tempo_maps", { n: fmtN(s.tempo_maps) }) : ""],
      [tx("se.sum.kept"), kept || null, tx("se.sum.kept_note")],
      [tx("se.sum.kept_deleted"), s.kept_deleted || null],
      [tx("se.sum.missing"), s.missing || null, "", "warn"],
      [tx("se.sum.not_cdj"), s.not_cdj || null, "", "warn"],
      [tx("se.sum.flips"), s.flips || null, "", "warn"],
      [tx("se.sum.unreadable"), s.unreadable || null, "", "warn"]])}</div>
    ${(s.notes || []).length ? `<h5 class="sr-h">${tx("se.sum.notes")}</h5>${txl(s, "notes").map(n => `<div class="hint sr-note">${esc(n)}</div>`).join("")}` : ""}
    ${(s.errors || []).length ? `<h5 class="sr-h">${tx("se.sum.errors")}</h5>${txl(s, "errors").map(n => `<div class="hint sr-note">${esc(n)}</div>`).join("")}` : ""}
    <div class="hint" style="margin-top:12px">${tx("se.sum.building")}</div></div>
    <div class="mf">${s.missing ? `<button id="srMissing">${tx("se.sum.find_missing")}</button>` : ""}<button class="primary" id="srOk">${tx("common.ok")}</button></div>`);
  $("#srOk").onclick = closeModal;
  if ($("#srMissing")) $("#srMissing").onclick = seratoMissing;
  seratoAnalyze();
}

async function seratoAnalyze() {
  const { job } = await call("POST", "serato/analyze", {}); const j = await runJob(job, tx("se.an.job"));
  await load();
  if (j.state !== "done") return;
  const r = j.result;
  toast(`${tx("se.an.built", { n: r.analyzed })}${r.failed ? ` · ${tx("se.an.unreadable", { n: fmtN(r.failed) })}` : ""}`, 6000);
  if (r.grid_differs && $("#modalBg").style.display !== "flex") seratoGrids();
  else if (r.grid_differs) toast(tx("se.an.differ", { n: r.grid_differs }), 9000);
}

async function seratoMissing() {
  const r = await call("GET", "serato/missing");
  const rows = r.items.slice(0, 300).map(t => `<div class="sr-row sr-miss"><span><b>${esc(t.title || "")}</b>${t.artist ? " · " + esc(t.artist) : ""}<div class="hint">${esc(t.path)}</div></span></div>`).join("");
  openModal(`<div class="mh">${tx("se.miss.title", { n: r.total })}</div><div class="body sr-body">
    <div class="hint" style="margin-bottom:10px">${tx("se.miss.hint")}</div>
    <div class="sr-group sr-scroll">${rows || `<div class="hint">${tx("se.miss.none")}</div>`}</div>${r.total > 300 ? `<div class="hint">${tx("se.miss.more", { n: fmtN(r.total - 300) })}</div>` : ""}</div>
    <div class="mf"><button id="srMClose">${tx("common.close")}</button>${r.total ? `<button class="primary" id="srLocate">${tx("se.miss.locate")}</button>` : ""}</div>`);
  $("#srMClose").onclick = closeModal;
  if ($("#srLocate")) $("#srLocate").onclick = async () => {
    const folder = (await pickFolders({ purpose: "serato", fallback: "se.miss.prompt" }))[0]; if (!folder) return;
    closeModal();
    let j;
    try { const { job } = await call("POST", "serato/relink", { folder: folder.trim() }); j = await runJob(job, tx("se.miss.job")); }
    catch (e) { return toast(e.message, 6000); }
    await load();
    if (j.state === "done") toast(`${tx("se.miss.found", { n: fmtN(j.result.fixed) })}${j.result.still_missing ? ` · ${tx("se.miss.still", { n: fmtN(j.result.still_missing) })}` : ""}${j.result.already ? ` · ${tx("se.miss.already", { n: fmtN(j.result.already) })}` : ""}`, 7000);
  };
}

let SR_GRIDS = 0;
async function srGridCount() { try { SR_GRIDS = (await call("GET", "serato/grids")).total || 0; } catch (e) { SR_GRIDS = 0; } }
const _srLoad = load;
load = async function () { await srGridCount(); return _srLoad.apply(this, arguments); };

async function seratoGrids() {
  const r = await call("GET", "serato/grids");
  const what = g => g.status === "differs" ? `${g.rel_ms > 0 ? "+" : ""}${g.rel_ms} ms` : g.status === "tempo-half" ? tx("se.gr.half") : g.status === "tempo-double" ? tx("se.gr.double") : tx("se.gr.different");
  const rows = r.items.slice(0, 300).map(g => `<div class="sr-row"><span><b>${esc(g.title || "")}</b>${g.artist ? " · " + esc(g.artist) : ""}</span><b>${esc(what(g))}</b></div>`).join("");
  openModal(`<div class="mh">${tx("se.gr.title", { n: r.total })}</div><div class="body sr-body">
    <div class="hint" style="margin-bottom:10px">${tx("se.gr.hint")}</div>
    <div class="sr-group sr-scroll">${rows || `<div class="hint">${tx("se.gr.agree")}</div>`}</div></div>
    <div class="mf"><button class="primary" id="srGClose">${tx("common.ok")}</button></div>`);
  $("#srGClose").onclick = closeModal;
}

// sidebar: "Import from Serato" right under "Import from Rekordbox"
const _srSide = renderSide;
renderSide = function () {
  _srSide.apply(this, arguments);
  const rb = $("#tImport"); if (!rb || $("#tSerato")) return;
  const el = document.createElement("div"); el.className = "nav"; el.id = "tSerato";
  el.innerHTML = `<span class="ic">⤓</span>${tx("se.side.import")}`;
  el.onclick = seratoImport;
  rb.insertAdjacentElement("afterend", el);
  if (SR_GRIDS) {
    const g = document.createElement("div"); g.className = "nav"; g.id = "tSeratoGrids";
    g.innerHTML = `<span class="ic">▦</span>${tx("se.side.grids")}<span class="n">${fmtN(SR_GRIDS)}</span>`;
    g.onclick = seratoGrids;
    el.insertAdjacentElement("afterend", g);
  }
};
// welcome screen: a Serato card next to the rekordbox one
const _srWelcome = welcome;
welcome = function () {
  return _srWelcome.apply(this, arguments).replace(/(<div class="card"><div style="flex:1"><b>[^<]*<\/b><div class="hint">[^<]*<\/div><\/div><button id="wFolder")/,
    `<div class="card"><div style="flex:1"><b>${tx("se.welcome.title")}</b><div class="hint">${tx("se.welcome.hint")}</div></div><button id="wSerato">${tx("common.import")}</button></div>$1`);
};
const _srWire = wireWelcome;
wireWelcome = function () { _srWire.apply(this, arguments); const b = $("#wSerato"); if (b) b.onclick = seratoImport; };
// the first screen may already be drawn before this file loads: draw it again with the Serato parts
(function srRefresh() {
  if (document.querySelector(".welcome") && !document.querySelector("#wSerato") && typeof renderGrid === "function") renderGrid(true);
  if (document.querySelector("#tImport") && !document.querySelector("#tSerato")) renderSide();
})();
