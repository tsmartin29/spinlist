// Drag songs or playlists onto a USB drive to add them. Everything already on the drive stays; only what you dropped is added.
const udAccepts = e => { const t = [...((e.dataTransfer && e.dataTransfer.types) || [])]; return t.includes("text/ids") || t.includes("text/playlists"); };
function udPayload(dt) {
  const j = k => { try { return JSON.parse(dt.getData(k) || "[]"); } catch (e) { return []; } };
  return { tracks: j("text/ids"), pls: j("text/playlists") };
}
function udDrives() { return (S.volumes || []).filter(v => v.has_pioneer || v.removable); }

async function usbAddFlow(vol, tracks, pls) {
  if (!tracks.length && !pls.length) return;
  const p = await call("POST", "usb/add-plan", { target: vol, tracks, playlists: pls }).catch(e => ({ error: e.message, restore_backup: e.data && e.data.restore_backup }));
  if (p.restore_backup) return offerRestore(vol, p.error, p.restore_backup, () => usbAddFlow(vol, tracks, pls));
  if (p.error) return toast(txs(p, "error"), 5000);
  const gb = b => b >= 1e9 ? fmtN(+(b / 1e9).toFixed(1)) + " GB" : fmtN(Math.max(1, Math.round((b) / 1048576))) + " MB";
  const nothing = !p.to_add && !(p.playlists || []).length;
  openModal(`<div class="mh">${txh("ud.add.title", { vol: p.volume })}</div><div class="body">
    <div class="rs-sum"><div class="rs-big"><b>${p.to_add}</b><small>${tx("ud.add.songs_to_add")}</small></div>
      <div class="rs-stats">${p.already ? `<div><b>${p.already}</b> ${tx("ud.add.already")}</div>` : ""}${(p.playlists || []).length ? `<div><b>${fmtN(p.playlists.length)}</b> ${tx("ud.add.playlist_word", { n: p.playlists.length })}</div>` : ""}
      <div><b>${gb(p.need_bytes)}</b> ${tx("ud.add.to_copy")} <small>${tx("ud.add.free", { size: gb(p.free) })}</small></div></div></div>
    ${(p.playlists || []).length ? `<div class="hint" style="margin:8px 0">${tx("ud.add.playlists_label")} ${p.playlists.map(esc).join(", ")}</div>` : ""}
    ${p.names.length ? `<div class="hint" style="margin:8px 0">${p.names.map(esc).join(" · ")}${p.to_add > p.names.length ? ` · ${tx("xp.usb.and_more", { n: String(p.to_add - p.names.length) })}` : ""}</div>` : ""}
    ${p.missing ? `<div class="report"><li class="w">${tx("ud.add.missing", { n: p.missing })}</li></div>` : ""}
    ${txl(p, "blockers").map(b => `<div class="report"><li class="b">${esc(b)}</li></div>`).join("")}${txl(p, "warnings").map(b => `<div class="report"><li class="w">${esc(b)}</li></div>`).join("")}
    ${nothing && !(p.blockers || []).length ? `<div class="hint">${tx("ud.add.nothing")}</div>` : ""}
    <div class="hint" style="margin-top:10px">${S.cdjColor ? txh("ud.add.note_color", { color: WV_STYLES[S.cdjColor] || S.cdjColor }) : tx("ud.add.note_plain")}</div></div>
    <div class="mf"><button id="uaCancel">${tx("common.cancel")}</button><button class="primary" id="uaGo" ${(p.blockers || []).length || nothing ? "disabled" : ""}>${tx("ud.add.go")}</button></div>`);
  $("#uaCancel").onclick = closeModal;
  $("#uaGo").onclick = async () => {
    closeModal(); const { job } = await call("POST", "usb/add", { target: vol, tracks, playlists: pls, colorway: S.cdjColor || "", drop_3band: !!S.cdjDrop3 });
    const j = await runJob(job, tx("ud.add.job")); if (j.state !== "done") return;
    S.health = null; S.newCount = null; if (S.usb && S.view.type === "usb") S.usb.data = null; await load(); showExportDone(j.result, vol);
  };
}

// ---- sidebar: drives accept drops, playlists can be dragged
function udEnhance() {
  const side = document.getElementById("side"); if (!side) return;
  side.querySelectorAll(".nav[data-vol]").forEach(el => {
    el.title = tx("ud.drop_title");
    el.ondragover = e => { if (!udAccepts(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = "copy"; el.classList.add("drop"); };
    el.ondragleave = () => el.classList.remove("drop");
    el.ondrop = e => { e.preventDefault(); e.stopPropagation(); el.classList.remove("drop"); const { tracks, pls } = udPayload(e.dataTransfer); usbAddFlow(el.dataset.vol, tracks, pls); };
  });
  side.querySelectorAll(".nav[data-view]").forEach(el => {
    let v; try { v = JSON.parse(el.dataset.view); } catch (e) { return; }
    if (v.type !== "pl") return;
    el.draggable = true;
    el.ondragstart = e => {
      const p = S.playlists.find(x => x.id === v.id); e.dataTransfer.setData("text/playlists", JSON.stringify([v.id])); e.dataTransfer.setData("text/plain", p ? p.name : tx("ud.drag_fallback")); e.dataTransfer.effectAllowed = "copyMove";
      const g = document.createElement("div"); g.textContent = "♫ " + (p ? p.name : tx("ud.drag_fallback")); g.style.cssText = "position:fixed;top:-200px;left:-200px;padding:8px 16px;border-radius:999px;background:#f4f4f5;color:#09090a;font:600 13px -apple-system,sans-serif;white-space:nowrap";
      document.body.appendChild(g); e.dataTransfer.setDragImage(g, 14, 18); setTimeout(() => g.remove(), 0); S.dragFrom = "playlist";
    };
    el.ondragend = () => { S.dragFrom = null; document.querySelectorAll(".nav.drop").forEach(n => n.classList.remove("drop")); };
  });
}
new MutationObserver(() => udEnhance()).observe(document.getElementById("side"), { childList: true });
udEnhance();

// ---- the USB view itself, and the Send to USB button, accept drops too
const udGrid = document.getElementById("grid");
udGrid.addEventListener("dragover", e => { if (S.view.type === "usb" && udAccepts(e)) { e.preventDefault(); e.stopImmediatePropagation(); e.dataTransfer.dropEffect = "copy"; udGrid.classList.add("usbdrop"); } }, true);
udGrid.addEventListener("dragleave", e => { if (!udGrid.contains(e.relatedTarget)) udGrid.classList.remove("usbdrop"); }, true);
udGrid.addEventListener("drop", e => { if (S.view.type === "usb" && udAccepts(e)) { e.preventDefault(); e.stopImmediatePropagation(); udGrid.classList.remove("usbdrop"); const { tracks, pls } = udPayload(e.dataTransfer); usbAddFlow(S.view.vol, tracks, pls); } }, true);
const udBtn = document.getElementById("btnUsb");
udBtn.addEventListener("dragover", e => { if (udAccepts(e)) { e.preventDefault(); udBtn.classList.add("udrop"); } });
udBtn.addEventListener("dragleave", () => udBtn.classList.remove("udrop"));
udBtn.addEventListener("drop", e => {
  e.preventDefault(); udBtn.classList.remove("udrop"); const { tracks, pls } = udPayload(e.dataTransfer), dr = udDrives();
  if (!dr.length) return toast(tx("ud.plug_first"), 3000);
  if (dr.length === 1) return usbAddFlow(dr[0].path, tracks, pls);
  showMenu(e, dr.map(v => ({ label: txh("ud.menu.add_to", { name: v.name }), fn: () => usbAddFlow(v.path, tracks, pls) })));
});

// ---- recolor every song already on a drive (the colors are written per song, at export, so songs exported earlier keep their old ones)
function usbRecolor(vol) {
  const v = S.volumes.find(x => x.path === vol) || { name: tx("ud.this_drive") };
  openModal(`<div class="mh">${txh("ud.rc.title", { name: v.name })}</div><div class="body">
    <div class="hint" style="margin-bottom:10px">${tx("ud.rc.hint_html")}</div>
    <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap"><select id="rcColor"><option value="">${tx("ud.rc.orig")}</option>${WV_ORDER.map(k => `<option value="${k}" ${S.cdjColor === k ? "selected" : ""}>${WV_STYLES[k]}</option>`).join("")}<option value="testgreen" ${S.cdjColor === "testgreen" ? "selected" : ""}>${tx("xp.usb.color_test")}</option></select>
      <canvas id="rcPrev" width="360" height="54" style="width:360px;height:54px;border-radius:10px;border:1px solid var(--hair)"></canvas></div>
    <label style="display:block;margin-top:10px"><input type="checkbox" id="rcDrop" ${S.cdjDrop3 ? "checked" : ""}> ${tx("ud.rc.drop")} <span class="hint">${tx("xp.usb.drop3_hint")}</span></label>
    <div class="hint" style="margin-top:8px">${tx("ud.rc.note_html")}</div></div>
    <div class="mf"><button id="rcCancel">${tx("common.cancel")}</button><button class="primary" id="rcGo">${tx("ud.rc.go")}</button></div>`);
  const sel = $("#rcColor"); cdjPreview($("#rcPrev"), sel.value);
  sel.onchange = () => { S.cdjColor = sel.value; try { localStorage.setItem("bp_cdj_colorway", S.cdjColor); } catch (e) { } cdjPreview($("#rcPrev"), S.cdjColor); };
  $("#rcDrop").onchange = e => { S.cdjDrop3 = e.target.checked; try { localStorage.setItem("bp_cdj_drop3", S.cdjDrop3 ? "1" : ""); } catch (er) { } };
  $("#rcCancel").onclick = closeModal;
  $("#rcGo").onclick = async () => {
    closeModal(); const { job } = await call("POST", "usb/recolor", { target: vol, colorway: S.cdjColor || "", drop_3band: !!S.cdjDrop3 });
    const j = await runJob(job, tx("ud.rc.job")); if (j.state !== "done") return;
    if (S.usb && S.view.type === "usb") S.usb.data = null; await load(); showExportDone(j.result, vol);
  };
}

// ---- sync back: bring cues, play counts and ratings changed on the drive (on the CDJs, or in Rekordbox) back into the library
async function usbPullBack(vol) {
  const v = S.volumes.find(x => x.path === vol) || { name: tx("ud.this_drive") };
  toast(tx("ud.pb.reading"), 2500);
  const r = await call("POST", "usb/pull-scan", { target: vol }).catch(e => ({ error: e.message }));
  if (r.error) return toast(txs(r, "error"), 5000);
  const total = r.cues.length + r.plays.length + r.ratings.length;
  if (!total) { openModal(`<div class="mh">${tx("ud.pb.nothing_title")}</div><div class="body"><div class="hint">${txh("ud.pb.nothing_body", { name: v.name, n: r.matched })}</div></div><div class="mf"><button class="primary" id="pbOk">${tx("common.ok")}</button></div>`); $("#pbOk").onclick = closeModal; return; }
  openModal(`<div class="mh">${txh("ud.pb.title", { name: v.name })}</div><div class="body">
    <div class="hint" style="margin-bottom:10px">${tx("ud.pb.intro", { n: r.matched })}</div>
    ${r.cues.length ? `<div class="pb-h"><label><input type="checkbox" id="pbCuesAll" checked> ${tx("ud.pb.cues_html", { n: r.cues.length })}</label><span class="hint">${tx("ud.pb.cues_hint")}</span></div>
      <div class="pb-list">${r.cues.map(c => `<label class="pb-row"><input type="checkbox" class="pbCue" data-id="${c.id}" checked><span class="pb-t">${esc(c.title)}</span><span class="dim">${tx("ud.pb.cue_row", { lib: fmtN(c.library), drive: fmtN(c.drive) })}</span><span class="pb-d">${c.added ? tx("ud.pb.new_moved", { n: fmtN(c.added) }) : ""} ${c.removed ? tx("ud.pb.gone", { n: fmtN(c.removed) }) : ""}</span></label>`).join("")}</div>` : ""}
    ${r.plays.length ? `<div class="pb-h"><label><input type="checkbox" id="pbPlays" checked> ${tx("ud.pb.plays_html", { n: r.plays.length })}</label><span class="hint">${r.plays.slice(0, 3).map(p => esc(p.title) + " " + p.library + "→" + p.drive).join(" · ")}${r.plays.length > 3 ? " …" : ""}</span></div>` : ""}
    ${r.ratings.length ? `<div class="pb-h"><label><input type="checkbox" id="pbRatings" checked> ${tx("ud.pb.ratings_html", { n: r.ratings.length })}</label><span class="hint">${r.ratings.slice(0, 3).map(p => esc(p.title) + " " + p.library + "★→" + p.drive + "★").join(" · ")}</span></div>` : ""}</div>
    <div class="mf"><button id="pbCancel">${tx("common.cancel")}</button><button class="primary" id="pbGo">${tx("ud.pb.go")}</button></div>`);
  const all = $("#pbCuesAll"); if (all) all.onchange = () => document.querySelectorAll(".pbCue").forEach(c => c.checked = all.checked);
  $("#pbCancel").onclick = closeModal;
  $("#pbGo").onclick = async () => {
    const cues = [...document.querySelectorAll(".pbCue:checked")].map(c => +c.dataset.id), plays = $("#pbPlays") && $("#pbPlays").checked ? r.plays.map(p => p.id) : [], ratings = $("#pbRatings") && $("#pbRatings").checked ? r.ratings.map(p => p.id) : [];
    closeModal(); const n = await call("POST", "usb/pull-apply", { target: vol, cues, plays, ratings });
    S.health = null; await load(); if (S.detail) selectTrack(S.detail.id);
    toast(`${tx("ud.pb.done_cues", { n: n.cues })}, ${tx("ud.pb.done_plays", { n: n.plays })}, ${tx("ud.pb.done_ratings", { n: n.ratings })}`, 6000);
  };
}
