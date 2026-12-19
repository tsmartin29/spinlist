"use strict";
// SpinList 1.1.0: export + library safety.
//  - Send to USB: several drives at once (same playlists, each verified), progress per drive, Auto Eject, Max Compatibility.
//  - Undo / redo for library edits: Cmd+Z / Shift+Cmd+Z and Edit > Undo / Redo (main.swift calls spinlistUndo / spinlistRedo).
//  - Complete backup + restore (Help & support > Backup & restore).
//  - Artwork… in the track menu (drop or paste a picture; undoable).
// Own file; wraps app.js functions by name (openUsb, helpModal, rowMenu, showMenu, spinlistDropPaths) instead of editing them.

const XP = {
  autoEject: (() => { try { return localStorage.getItem("bp_auto_eject") === "1"; } catch (e) { return false; } })(),
  opts: null, dropHandler: null,
};
const xpSave = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { } };
const xpN = (n, w) => tx("xp.count." + w.replace(" ", "_"), { n: n ?? 0 });
const xpSize = b => b >= 1e9 ? fmtN(+(b / 1e9).toFixed(1)) + " GB" : fmtN(Math.max(1, Math.round((b || 0) / 1e6))) + " MB";
async function xpOptions() { try { XP.opts = await call("GET", "export-options"); } catch (e) { XP.opts = XP.opts || { max_compat: false }; } return XP.opts; }

// ---------------------------------------------------------------- Send to USB (one or several drives)
openUsb = async function (vol, plIds, trackIds) {          // trackIds: songs to send without a playlist (e.g. stems)
  S.volumes = await call("GET", "volumes");
  try { S.cdjMenu = await call("GET", "cdj-menu"); } catch (e) { S.cdjMenu = null; }
  await xpOptions();
  const first = vol || (S.volumes.find(v => v.has_pioneer) || S.volumes.find(v => v.removable) || S.volumes[0] || {}).path;
  const st = { targets: new Set(first ? [first] : []), playlists: new Set(plIds || (S.view.type === "pl" ? [S.view.id] : [])), mode: "copy", deep: false, clean: true, sel: !plIds && S.sel.size > 1, extra: trackIds && trackIds.length ? trackIds : null };
  const files = S.playlists.filter(p => !p.is_folder);
  const name = p => (S.volumes.find(v => v.path === p) || {}).name || p.split("/").pop();
  const draw = () => {
    const n = st.targets.size;
    $("#modal").innerHTML = `<div class="mh">${tx("xp.usb.title")}</div><div class="body">
      <div class="hint xp-step">${tx("xp.usb.step1")} <span class="xp-dim">${S.volumes.length > 1 ? tx("xp.usb.step1_hint") : ""}</span></div>
      ${S.volumes.map(v => `<div class="vol xp-vol ${st.targets.has(v.path) ? "on" : ""}" data-p="${esc(v.path)}"><span class="xp-tick">${st.targets.has(v.path) ? "✓" : ""}</span><div style="flex:1"><b>${esc(v.name)}</b> <span class="dim">${esc(v.fs || "?")} · ${v.protocol || tx("xp.usb.internal")}${v.has_pioneer ? " · " + tx("xp.usb.has_pioneer") : ""}</span><div class="u"><i style="width:${v.used / v.total * 100}%"></i></div></div><div class="dim">${tx("xp.usb.gb_free", { n: fmtN(Math.round(v.free / 1e9)) })}</div></div>`).join("") || `<div class="hint">${tx("xp.usb.no_drives")}</div>`}
      ${S.volumes.length > 1 ? `<div style="margin:-2px 0 4px"><button class="ghost" id="xAllV">${tx("xp.usb.all_drives")}</button><button class="ghost" id="xOneV">${tx("xp.usb.clear_drives")}</button></div>` : ""}
      <div class="hint xp-step">${tx("xp.usb.step2")} ${st.extra ? `<span class="xp-dim">${tx("xp.usb.plus_chosen", { n: st.extra.length })}</span>` : S.sel.size > 1 ? `<label style="margin-left:10px"><input type="checkbox" id="useSel" ${st.sel ? "checked" : ""}> ${tx("xp.usb.also_sel", { n: fmtN(S.sel.size) })}</label>` : ""}</div>
      <div class="pl-pick">${files.map(p => `<label><input type="checkbox" data-pl="${p.id}" ${st.playlists.has(p.id) ? "checked" : ""}> ${esc(p.name)} <span class="dim">${fmtN(p.tracks.length)}${p.smart ? " · " + tx("xp.usb.smart") : ""}</span></label>`).join("") || `<span class="hint">${tx("xp.usb.no_playlists")}</span>`}</div>
      <div style="margin-top:6px"><button class="ghost" id="allPl">${tx("xp.usb.select_all")}</button><button class="ghost" id="noPl">${tx("common.none")}</button></div>
      <div class="hint xp-step">${tx("xp.usb.step3")}</div>
      <div class="seg"><button data-m="copy" class="${st.mode === "copy" ? "on" : ""}">${tx("xp.usb.mode_copy")}</button><button data-m="inplace" class="${st.mode === "inplace" ? "on" : ""}">${tx("xp.usb.mode_inplace")}</button></div>
      <div class="xp-opts">
        <label class="xp-opt"><input type="checkbox" id="xCompat" ${XP.opts.max_compat ? "checked" : ""}><span><b>${tx("xp.usb.compat")}</b><span class="hint">${tx("xp.usb.compat_hint")}</span></span></label>
        <label class="xp-opt"><input type="checkbox" id="xEject" ${XP.autoEject ? "checked" : ""}><span><b>${tx("xp.usb.auto_eject")}</b><span class="hint">${tx("xp.usb.auto_eject_hint")}</span></span></label>
        <label class="xp-opt"><input type="checkbox" id="oClean" ${st.clean ? "checked" : ""}><span><b>${tx("xp.usb.clean")}</b></span></label>
        <label class="xp-opt"><input type="checkbox" id="oDeep" ${st.deep ? "checked" : ""}><span><b>${tx("xp.usb.deep")}</b><span class="hint">${tx("xp.usb.deep_hint")}</span></span></label>
      </div>
      <div class="hint xp-step">${tx("xp.usb.step4")}</div>
      <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap"><select id="oColor"><option value="">${tx("xp.usb.color_orig")}</option>${(typeof WV_ORDER !== "undefined" ? WV_ORDER : []).filter(k => k !== "rgb").map(k => `<option value="${k}" ${S.cdjColor === k ? "selected" : ""}>${WV_STYLES[k]}</option>`).join("")}<option value="testgreen" ${S.cdjColor === "testgreen" ? "selected" : ""}>${tx("xp.usb.color_test")}</option></select><canvas id="oColorPrev" width="360" height="54" style="width:360px;height:54px;border-radius:10px;border:1px solid var(--hair)"></canvas></div>
      <label style="display:block;margin-top:8px"><input type="checkbox" id="oDrop3" ${S.cdjDrop3 ? "checked" : ""}> ${tx("xp.usb.drop3")} <span class="hint">${tx("xp.usb.drop3_hint")}</span></label>
      <div class="hint" style="margin-top:6px">${tx("xp.usb.color_note_html")}</div>
      ${S.cdjMenu && S.cdjMenu.disabled ? "" : `<div class="hint xp-step">${tx("xp.usb.step5")}</div>
      <div style="display:flex;gap:12px;align-items:center"><span id="oMenuSum" style="flex:1">${cdjMenuSummary(S.cdjMenu)}</span><button id="oMenu">${tx("xp.usb.change")}</button></div>`}
      <div id="report" class="report" style="margin-top:12px"></div></div>
      <div class="mf"><span class="hint" id="exSummary" style="margin-right:auto">${n > 1 ? tx("xp.usb.n_drives_same", { n: fmtN(n) }) : ""}</span><button id="mCancel">${tx("common.close")}</button><button id="mCheck">${tx("xp.usb.check_first")}</button><button class="primary" id="mGo">${n > 1 ? tx("xp.usb.export_n", { n: fmtN(n) }) : tx("common.export")}</button></div>`;
    $("#modal").querySelectorAll(".xp-vol").forEach(el => el.onclick = () => { const p = el.dataset.p; st.targets.has(p) ? st.targets.delete(p) : st.targets.add(p); draw(); });
    if ($("#xAllV")) { $("#xAllV").onclick = () => { S.volumes.forEach(v => st.targets.add(v.path)); draw(); }; $("#xOneV").onclick = () => { st.targets.clear(); draw(); }; }
    $("#modal").querySelectorAll("[data-pl]").forEach(cb => cb.onchange = () => { cb.checked ? st.playlists.add(+cb.dataset.pl) : st.playlists.delete(+cb.dataset.pl); });
    $("#modal").querySelectorAll("[data-m]").forEach(b => b.onclick = () => { st.mode = b.dataset.m; draw(); });
    if ($("#useSel")) $("#useSel").onchange = e => st.sel = e.target.checked;
    $("#oClean").onchange = e => st.clean = e.target.checked; $("#oDeep").onchange = e => st.deep = e.target.checked;
    $("#xCompat").onchange = async e => { try { XP.opts = await call("POST", "export-options", { max_compat: e.target.checked }); } catch (er) { toast(er.message, 5000); } };
    $("#xEject").onchange = e => { XP.autoEject = e.target.checked; xpSave("bp_auto_eject", XP.autoEject ? "1" : ""); };
    $("#oDrop3").onchange = e => { S.cdjDrop3 = e.target.checked; xpSave("bp_cdj_drop3", S.cdjDrop3 ? "1" : ""); };
    $("#oColor").onchange = e => { S.cdjColor = e.target.value; xpSave("bp_cdj_colorway", S.cdjColor); cdjPreview($("#oColorPrev"), S.cdjColor); };
    cdjPreview($("#oColorPrev"), S.cdjColor);
    $("#allPl").onclick = () => { files.forEach(p => st.playlists.add(p.id)); draw(); }; $("#noPl").onclick = () => { st.playlists.clear(); draw(); };
    $("#mCancel").onclick = closeModal; $("#mCheck").onclick = () => check(); $("#mGo").onclick = go;
    if ($("#oMenu")) $("#oMenu").onclick = () => cdjMenuModal(() => { openModal(""); draw(); });
  };
  const payload = () => ({ targets: [...st.targets], playlists: [...st.playlists], tracks: st.extra ? [...st.extra, ...(st.sel ? [...S.sel] : [])] : st.sel ? [...S.sel] : undefined, mode: st.mode, max_compat: !!(XP.opts && XP.opts.max_compat) });
  const check = async () => {
    if (!st.targets.size) { toast(tx("xp.usb.pick_drive")); return null; }
    $("#report").innerHTML = `<span class="hint">${tx("xp.usb.checking")}</span>`;
    let results;
    try { ({ results } = await call("POST", "usb/preflight-multi", payload())); }
    catch (e) { $("#report").innerHTML = `<ul style="padding-left:18px;margin:0"><li class="b">${txh("xp.usb.check_failed", { msg: e.message })}</li></ul>`; return null; }   // never left on "Checking…"
    const many = st.targets.size > 1;
    $("#report").innerHTML = Object.entries(results).map(([t, r]) => { const s = r.stats || {};
      return `${many ? `<div class="xp-rhead">${esc(name(t))}</div>` : ""}<ul style="padding-left:18px;margin:0 0 6px">${txl(r, "blockers").map(b => `<li class="b">✕ ${esc(b)}</li>`).join("")}${txl(r, "warnings").map(b => `<li class="w">⚠ ${esc(b)}</li>`).join("")}${!r.blockers.length ? `<li class="g">${tx("xp.usb.ready", { n: s.tracks || 0 })}${s.need_bytes ? ` · ${tx("xp.usb.to_copy", { size: xpSize(s.need_bytes) })}` : " · " + tx("xp.usb.nothing_new")}</li>` : ""}</ul>${(r.issues || []).length ? `<details style="margin:0 0 6px"><summary class="hint">${tx("xp.usb.details", { n: fmtN(r.issues.length) })}</summary>${r.issues.slice(0, 60).map(i => `<div class="${i.level === "blocker" ? "b" : "w"}" style="font-size:11.5px">${esc(txs(i, "msg"))}</div>`).join("")}</details>` : ""}`; }).join("");
    return results;
  };
  const go = async () => {
    if (!st.targets.size) return toast(tx("xp.usb.pick_drive")); if (!st.playlists.size && !st.sel && !st.extra) return toast(tx("xp.usb.pick_pl"));
    const res = await check(); if (!res) return;
    const blocked = Object.entries(res).filter(([, r]) => r.blockers.length);
    if (blocked.length) return toast(blocked.length === 1 && st.targets.size === 1 ? tx("xp.usb.fix_one") : tx(blocked.length === 1 ? "xp.usb.fix_many_it" : "xp.usb.fix_many_them", { names: blocked.map(([t]) => name(t)).join(", ") }), 6000);
    const gone = Object.entries(res).filter(([, r]) => (r.dropped || []).length).map(([t, r]) => `${name(t)}: ${r.dropped.slice(0, 6).join(", ")}${r.dropped.length > 6 ? " " + tx("xp.usb.and_more", { n: String(r.dropped.length - 6) }) : ""}`);
    const names = [...st.targets].map(t => `“${name(t)}”`).join(", ");
    if (!confirm(`${tx("xp.usb.confirm", { names })}${gone.length ? `\n\n${tx("xp.usb.confirm_gone")}\n${gone.join("\n")}` : ""}\n\n${tx("xp.usb.confirm_backup")}`)) return;
    let job; try { ({ job } = await call("POST", "usb/export-multi", { ...payload(), clean_junk: st.clean, deep: st.deep, colorway: S.cdjColor || "", drop_3band: !!S.cdjDrop3, auto_eject: XP.autoEject })); }
    catch (e) { return toast(e.message, 6000); }
    xpProgress(job, payload());
  };
  openModal(""); draw(); if (st.playlists.size || st.sel || st.extra) check();
};

const XP_STATE = { waiting: tx("xp.state.waiting"), running: tx("xp.state.running"), verifying: tx("xp.state.verifying"), ejecting: tx("xp.state.ejecting"), done: tx("common.done"), error: tx("xp.state.error") };
async function xpProgress(jid, sent) {
  const paint = j => {
    const sticks = j.sticks || [];
    const head = j.state === "running" ? (j.message && !sticks.some(s => s.state !== "waiting") ? esc(txs(j, "message")) + (j.total ? ` ${fmtN(j.done)}/${fmtN(j.total)}` : "") : tx("xp.prog.writing", { n: sticks.length })) : "";
    openModal(`<div class="mh">${j.state === "running" ? tx("xp.prog.title_running") : j.state === "error" ? tx("xp.prog.title_error") : j.result && j.result.ok ? tx("xp.prog.title_ok") : tx("xp.prog.title_warn")}</div><div class="body">
      ${head ? `<div class="hint" style="margin-bottom:10px">${head}</div>` : ""}${j.state === "error" ? `<div class="report"><li class="b">${esc(txs(j, "message"))}</li></div>` : ""}
      ${sticks.map((s, i) => xpStickRow(s, i, j.state !== "running")).join("")}</div>
      <div class="mf">${j.state === "running" ? `<span class="hint" style="margin-right:auto">${tx("xp.prog.keep_working")}</span><button id="xpHide">${tx("xp.prog.hide")}</button>` : `<button class="primary" id="xpClose">${tx("common.close")}</button>`}</div>`);
    if ($("#xpHide")) $("#xpHide").onclick = () => { closeModal(); toast(tx("xp.prog.hidden_toast"), 4000); };
    if ($("#xpClose")) $("#xpClose").onclick = closeModal;
    document.querySelectorAll("[data-xact]").forEach(b => b.onclick = async () => {
      const s = sticks[+b.dataset.i], act = b.dataset.xact;
      if (act === "undo") { try { const r = await call("POST", "usb/restore", { target: s.target }); toast(tx("xp.prog.restored", { name: s.name, file: r.restored.split("/").pop() }), 5000); } catch (e) { toast(e.message, 6000); } }
      if (act === "verify") { const { job } = await call("POST", "usb/verify", { target: s.target }); const v = await runJob(job, tx("xp.prog.deep_title", { name: s.name })); toast(v.result?.ok ? tx("xp.prog.verify_ok", { name: s.name }) : tx("xp.prog.verify_bad", { name: s.name, n: v.result?.problems.length }), 6000); }
      if (act === "eject") { await ejectDrive(s.target); }
      if (act === "restore") offerRestore(s.target, s.error, s.restore_backup, () => xpProgress(jid, sent));
    });
  };
  let shown = true;
  $("#modalBg").addEventListener("mousedown", function hide(e) { if (e.target.id === "modalBg") { shown = false; $("#modalBg").removeEventListener("mousedown", hide); } });
  for (; ;) {
    let j; try { j = await call("GET", "jobs/" + jid); } catch (e) { return; }
    if (shown || j.state !== "running") { if (j.state !== "running" || $("#modalBg").style.display === "flex") paint(j); }
    if (j.state !== "running") { await refreshVolumes(); return j; }
    await new Promise(r => setTimeout(r, 500));
  }
}
const xpKind = kd => I18N.has("xp.res.kind_" + kd) ? tx("xp.res.kind_" + kd) : kd;
function xpStickRow(s, i, final) {
  const pct = s.state === "done" ? 100 : s.total ? Math.min(100, s.done / s.total * 100) : s.state === "waiting" ? 0 : 6;
  const x = s.result, v = s.verify, ej = s.ejected;
  const bad = s.state === "error" || (v && !v.ok);
  let detail = "";
  if (s.state === "error") detail = `<li class="b">${esc(txs(s, "error") || txs(s, "message"))}</li>`;
  else if (s.state === "done" && x && v) {
    const c = x.compat || {};
    detail = `<li class="g">${tx("xp.res.summary", { n: x.tracks, copied: fmtN(x.copied), skipped: fmtN(x.skipped), anlz: String(x.anlz) })}</li>`
      + ((c.converted || c.cached || c.kept_wav) ? `<li class="g">${tx("xp.res.compat", { n: c.converted + c.cached })}${c.cached ? ` ${tx("xp.res.compat_cached", { n: fmtN(c.cached) })}` : ""}${c.kept_wav ? `, ${tx("xp.res.compat_kept", { n: fmtN(c.kept_wav) })}` : ""}</li>` : "")
      + `<li class="${v.ok ? "g" : "b"}">${v.ok ? tx("xp.res.verified", { n: v.checked }) : tx("xp.res.problems_found", { n: v.problems.length })}</li>`
      + v.problems.slice(0, 8).map(p => `<li class="b">${esc(xpKind(p.kind))}: ${esc(p.path)}</li>`).join("")
      + txl(x, "warnings").slice(0, 5).map(w => `<li class="w">${esc(w)}</li>`).join("")
      + (ej ? `<li class="${ej.ok ? "g" : "w"}">${ej.ok ? tx("xp.res.ejected") : esc(txs(ej, "message") || tx("xp.res.eject_failed"))}</li>` : "");
  }
  const acts = !final ? "" : s.state === "error" ? (s.restore_backup ? `<button data-xact="restore" data-i="${i}">${tx("xp.res.restore_db")}</button>` : "")
    : `${x && x.backup ? `<button data-xact="undo" data-i="${i}">${tx("common.undo")}</button>` : ""}${ej && ej.ok ? "" : `<button data-xact="verify" data-i="${i}">${tx("xp.usb.deep")}</button><button data-xact="eject" data-i="${i}">${tx("xp.res.eject")}</button>`}`;
  return `<div class="xp-stick ${bad ? "bad" : s.state === "done" ? "ok" : ""}"><div class="xp-sh"><b>${esc(s.name)}</b><span class="hint">${esc(s.state === "running" || s.state === "verifying" ? (txs(s, "message") || XP_STATE[s.state]) + (s.total > 1 ? ` · ${fmtN(s.done)}/${fmtN(s.total)}` : "") : XP_STATE[s.state] || s.state)}</span></div>
    <div class="xp-bar"><i style="width:${pct}%"></i></div>${detail ? `<ul class="report xp-res">${detail}</ul>` : ""}${acts ? `<div class="xp-acts">${acts}</div>` : ""}</div>`;
}

// ---------------------------------------------------------------- undo / redo
let xpLastKey = 0;
const xpTyping = () => { const a = document.activeElement; return a && (/INPUT|TEXTAREA|SELECT/.test(a.tagName) || a.isContentEditable); };
async function xpUndoRedo(which) {
  let r; try { r = await call("POST", "history/" + which, {}); } catch (e) { return toast(e.message, 5000); }
  if (!r.done) return toast(tx(which === "undo" ? "xp.undo.nothing_undo" : "xp.undo.nothing_redo"));
  const keep = S.detail && S.detail.id;
  await load();
  if (keep && S.byId.has(keep) && typeof selectTrack === "function") selectTrack(keep);
  const t = $("#toast"); const other = which === "undo" ? "redo" : "undo";
  t.innerHTML = `${txh(which === "undo" ? "xp.undo.undone" : "xp.undo.redone", { what: txs(r, "done") })} <button id="xpUR" style="margin-left:10px">${other === "redo" ? tx("common.redo") : tx("common.undo")}</button>`; t.style.display = "block";
  clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 5000);
  $("#xpUR").onclick = () => xpUndoRedo(other);
}
window.spinlistUndo = src => { if (src === "menu" && Date.now() - xpLastKey < 400) return; if (xpTyping()) return document.execCommand("undo"); if ($("#modalBg").style.display === "flex") return; xpUndoRedo("undo"); };
window.spinlistRedo = src => { if (src === "menu" && Date.now() - xpLastKey < 400) return; if (xpTyping()) return document.execCommand("redo"); if ($("#modalBg").style.display === "flex") return; xpUndoRedo("redo"); };
document.addEventListener("keydown", e => {
  if (!(e.metaKey || e.ctrlKey) || e.altKey || xpTyping()) return;
  const k = e.key.toLowerCase();
  if (k === "z" || (k === "y" && !e.shiftKey)) {
    if ($("#modalBg").style.display === "flex") return;
    e.preventDefault(); xpLastKey = Date.now();
    (k === "z" && !e.shiftKey) ? xpUndoRedo("undo") : xpUndoRedo("redo");
  }
}, true);

// ---------------------------------------------------------------- complete backup + restore
const _xpHelp = helpModal;
helpModal = async function () {
  await _xpHelp();
  const body = $("#modal .body"); if (!body) return;
  const sec = document.createElement("div");
  sec.innerHTML = `<b style="font-weight:650">${tx("xp.bk.title_html")}</b><div class="hint" style="margin:4px 0 8px">${tx("xp.bk.help")}</div>
    <div style="display:flex;gap:8px;margin-bottom:18px"><button id="xpBk">${tx("xp.bk.back_up_now_dots")}</button><button id="xpRs">${tx("xp.bk.restore_dots")}</button></div>`;
  body.insertBefore(sec, body.children[2] || null);          // after the support buttons
  $("#xpBk").onclick = () => backupModal(); $("#xpRs").onclick = () => backupModal(true);
};
function xpPrefs() { const o = {}; try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k && k.startsWith("bp_")) o[k] = localStorage.getItem(k); } } catch (e) { } return o; }
async function backupModal(restoreFirst) {
  const opts = await xpOptions();
  let list = { folder: opts.backup_folder, backups: [] };
  const draw = async () => {
    try { list = await call("GET", "full-backups"); } catch (e) { }
    openModal(`<div class="mh">${tx("xp.bk.title_html")}</div><div class="body">
      <div class="hint">${tx("xp.bk.intro")}</div>
      <div class="xp-row" style="margin-top:14px"><input type="text" id="xpFolder" value="${esc(list.folder)}" style="flex:1" spellcheck="false">${chooseBtn("xpFolder", "backup")}<button class="primary" id="xpBkGo">${tx("xp.bk.back_up_now")}</button></div>
      <div class="hint xp-step">${tx("xp.bk.in_folder")}${restoreFirst ? " · " + tx("xp.bk.or_drop") : ""}</div>
      ${list.backups.map((b, i) => `<div class="xp-bk"><div style="flex:1"><div style="font-weight:600">${esc(b.made || b.name)}</div><div class="hint">${tx("xp.bk.counts", { tracks: xpN(b.counts?.tracks, "track"), playlists: xpN(b.counts?.playlists, "playlist"), songs: xpN(b.counts?.analysis_songs, "song"), size: xpSize(b.size) })}${b.app_version ? ` · SpinList ${esc(b.app_version)}` : ""}</div></div><button data-rv="${i}" class="ghost">${tx("xp.bk.show")}</button><button data-rs="${i}">${tx("xp.bk.restore_dots")}</button></div>`).join("") || `<div class="hint">${tx("xp.bk.none")}</div>`}
      </div><div class="mf"><button class="primary" id="xpDone">${tx("common.done")}</button></div>`);
    $("#xpDone").onclick = () => { XP.dropHandler = null; closeModal(); };
    $("#xpBkGo").onclick = async () => {
      const folder = $("#xpFolder").value.trim();
      if (folder && folder !== list.folder) await call("POST", "export-options", { backup_folder: folder }).catch(() => { });
      const { job } = await call("POST", "backup/full", { folder, ui_prefs: xpPrefs() });
      closeModal(); const j = await runJob(job, tx("xp.bk.running"));
      if (j.state !== "done") return toast(txs(j, "message") || tx("xp.bk.failed"), 7000);
      toast(tx("xp.bk.done", { n: j.result.counts.tracks, size: xpSize(j.result.size) }), 5000); backupModal();
    };
    document.querySelectorAll("[data-rs]").forEach(b => b.onclick = () => restoreModal(list.backups[+b.dataset.rs]));
    document.querySelectorAll("[data-rv]").forEach(b => b.onclick = () => call("POST", "backup/reveal", { path: list.backups[+b.dataset.rv].path }).catch(e => toast(e.message)));
  };
  XP.dropHandler = async paths => {
    const z = paths.find(p => /\.zip$/i.test(p)); if (!z) return false;
    const m = await call("GET", "full-backup-info?path=" + encodeURIComponent(z)).catch(e => ({ error: e.message }));
    if (m.error) { toast(m.error, 5000); return true; }
    restoreModal(m); return true;
  };
  await draw();
}
function restoreModal(b) {
  const has = b.has || {}, c = b.counts || {};
  const parts = [["library", tx("xp.rs.part_library"), tx("xp.rs.d_library", { tracks: xpN(c.tracks, "track"), playlists: xpN(c.playlists, "playlist"), cues: xpN(c.cues, "cue"), tags: xpN(c.tags, "tag") })],
    ["analysis", tx("xp.rs.part_analysis"), tx("xp.rs.d_analysis", { songs: xpN(c.analysis_songs, "song") })],
    ["artwork", tx("xp.rs.part_artwork"), xpN(c.artwork_files, "cover file")], ["settings", tx("xp.rs.part_settings"), tx("xp.rs.d_settings")]];
  openModal(`<div class="mh">${tx("xp.rs.title")}</div><div class="body"><div class="hint" style="margin-bottom:12px">${txh("xp.rs.header", { name: b.name, made: b.made || "?" })}</div>
    <div class="seg" style="margin-bottom:12px"><button data-all="1" class="on">${tx("xp.rs.everything")}</button><button data-all="0">${tx("xp.rs.choose_parts")}</button></div>
    <div id="xpParts">${parts.map(([k, t, d]) => `<label class="xp-opt"><input type="checkbox" data-part="${k}" ${has[k] ? "checked" : "disabled"}><span><b>${t}</b><span class="hint">${has[k] ? d : tx("xp.rs.not_in")}</span></span></label>`).join("")}</div>
    <div class="hint" style="margin-top:12px">${tx("xp.rs.note")}</div></div>
    <div class="mf"><button id="xrCancel">${tx("common.cancel")}</button><button class="primary" id="xrGo">${tx("xp.rs.go")}</button></div>`);
  const boxes = [...document.querySelectorAll("[data-part]")];
  const setAll = all => { document.querySelectorAll("[data-all]").forEach(x => x.classList.toggle("on", x.dataset.all === (all ? "1" : "0"))); boxes.forEach(x => { if (!x.disabled) { x.checked = all ? true : x.checked; } }); $("#xpParts").classList.toggle("xp-locked", all); };
  document.querySelectorAll("[data-all]").forEach(x => x.onclick = () => setAll(x.dataset.all === "1")); setAll(true);
  boxes.forEach(x => x.onclick = () => { if ($("#xpParts").classList.contains("xp-locked")) setAll(false); });
  $("#xrCancel").onclick = () => backupModal(true);
  $("#xrGo").onclick = async () => {
    const chosen = boxes.filter(x => x.checked && !x.disabled).map(x => x.dataset.part); if (!chosen.length) return toast(tx("xp.rs.choose_toast"));
    if (!confirm(chosen.length === boxes.filter(x => !x.disabled).length ? tx("xp.rs.confirm_all") : tx("xp.rs.confirm_some", { parts: chosen.map(p => tx("xp.rs.pn_" + p)).join(", ") }))) return;
    let job; try { ({ job } = await call("POST", "backup/restore", { path: b.path, parts: chosen })); } catch (e) { return toast(e.message, 6000); }
    XP.dropHandler = null; closeModal();
    const j = await runJob(job, tx("xp.rs.running")); if (j.state !== "done") return toast(txs(j, "message") || tx("xp.rs.failed"), 7000);
    const prefs = j.result.ui_prefs;
    if (prefs && Object.keys(prefs).length) { try { Object.entries(prefs).forEach(([k, v]) => localStorage.setItem(k, v)); } catch (e) { } }
    S.health = null; await load(); showReceipt(j.result.receipt, tx("xp.rs.receipt"));
    if (prefs && Object.keys(prefs).length) toast(tx("xp.rs.reload"), 2500), setTimeout(() => location.reload(), 2600);
  };
}

// a picture or backup dropped from Finder while one of these windows is open goes to it, not to the library
const _xpDrop = window.spinlistDropPaths;
window.spinlistDropPaths = async (paths, x, y) => {
  if (XP.dropHandler && $("#modalBg").style.display === "flex" && paths && paths.length) { if (await XP.dropHandler(paths)) { if (typeof fdClear === "function") fdClear(); return; } }
  return _xpDrop ? _xpDrop(paths, x, y) : undefined;
};

// ---------------------------------------------------------------- artwork edits
let xpInRowMenu = false;
const _xpRowMenu = rowMenu, _xpShowMenu = showMenu;
rowMenu = function (e) { xpInRowMenu = true; try { return _xpRowMenu(e); } finally { xpInRowMenu = false; } };
showMenu = function (e, items) {
  if (xpInRowMenu) { const ids = [...S.sel]; const i = items.lastIndexOf("-"); items = items.slice(); items.splice(i >= 0 ? i : items.length, 0, "-", { label: tx("xp.art.menu"), fn: () => artworkModal(ids) }); }
  return _xpShowMenu(e, items);
};
async function artworkModal(ids) {
  ids = ids.filter(Number.isInteger); if (!ids.length) return;
  const one = ids.length === 1, t = S.byId.get(ids[0]) || {};
  XP.artIds = ids;
  const cur = await call("GET", "artwork/" + ids[0]).catch(() => ({ image: "" }));
  const set = async body => {
    let r; try { r = await call("POST", "artwork", { ids, ...body }); } catch (e) { return toast(e.message, 5000); }
    XP.dropHandler = null; closeModal(); toast(tx(body.clear ? "xp.art.set_clear" : body.none ? "xp.art.set_none" : "xp.art.set", { n: r.n }), 4000);
  };
  openModal(`<div class="mh">${tx("xp.art.title")}</div><div class="body"><div class="hint" style="margin-bottom:12px">${one ? esc(`${t.artist ? t.artist + " – " : ""}${t.title || ""}`) : tx("xp.art.n_tracks", { n: ids.length })}</div>
    <div class="xp-art"><div class="xp-cover" id="xpCover">${cur.image ? `<img src="${cur.image}" alt="">` : `<span class="hint">${tx("xp.art.no_cover")}</span>`}</div>
    <div class="hint" style="flex:1">${tx("xp.art.body_html")}${one && cur.source ? `<br><br>${tx(cur.source === "user" ? "xp.art.now_user" : cur.source === "file" ? "xp.art.now_file" : "xp.art.now_none")}` : ""}</div></div></div>
    <div class="mf"><button id="xaFile" style="margin-right:auto">${tx("xp.art.use_file")}</button><button id="xaNone">${tx("xp.art.no_cover")}</button><button id="xaCancel">${tx("common.cancel")}</button></div>`);
  $("#xaCancel").onclick = () => { XP.dropHandler = null; closeModal(); };
  $("#xaFile").onclick = () => set({ clear: true }); $("#xaNone").onclick = () => set({ none: true });
  XP.dropHandler = async paths => { const p = paths.find(p => /\.(jpe?g|png|gif|webp|heic|tiff?|bmp)$/i.test(p)); if (!p) { toast(tx("xp.art.drop_pic")); return true; } await set({ path: p }); return true; };
}
document.addEventListener("paste", e => {
  if (!XP.dropHandler || !$("#xpCover") || $("#modalBg").style.display !== "flex") return;
  const item = [...(e.clipboardData?.items || [])].find(i => i.type.startsWith("image/")); if (!item) return;
  e.preventDefault(); const f = item.getAsFile(), rd = new FileReader();
  rd.onload = async () => { const ids = XP.artIds || []; try { await call("POST", "artwork", { ids, image: rd.result }); XP.dropHandler = null; closeModal(); toast(tx("xp.art.set", { n: ids.length }), 4000); } catch (er) { toast(er.message, 5000); } };
  rd.readAsDataURL(f);
});
