// Re-organize my setlist: finds the best order for the open playlist (keys, tempo, an energy shape), shows a before / after preview,
// and applies it only when asked, with Undo.
const RS = { curve: "arc", lockFirst: false, lockLast: false, plId: null, orig: [], res: null, busy: false, timer: null };
const RS_CURVES = { arc: tx("sl.curve.arc"), build: tx("sl.curve.build"), waves: tx("sl.curve.waves"), steady: tx("sl.curve.steady") };
async function reorganizeSet(plId) {
  const pl = S.playlists.find(p => p.id === plId); if (!pl) return;
  if (pl.tracks.length < 4) return toast(tx("sl.min_tracks"));
  RS.plId = plId; RS.orig = [...pl.tracks]; RS.res = null;
  openModal(`<div class="mh">${txh("sl.title", { name: pl.name })}</div><div class="body">
    <div class="hint" style="margin-bottom:10px">${tx("sl.intro", { n: pl.tracks.length })}</div>
    <div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-bottom:12px">
      <label>${tx("sl.energy_shape")} <select id="rsCurve">${Object.entries(RS_CURVES).map(([k, v]) => `<option value="${k}" ${k === RS.curve ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <label><input type="checkbox" id="rsFirst" ${RS.lockFirst ? "checked" : ""}> ${tx("sl.keep_first")}</label>
      <label><input type="checkbox" id="rsLast" ${RS.lockLast ? "checked" : ""}> ${tx("sl.keep_last")}</label></div>
    <div id="rsSum" class="rs-sum">${tx("sl.searching")}</div><div id="rsList" class="rs-list"></div></div>
    <div class="mf"><span class="hint" id="rsNote" style="margin-right:auto"></span><button id="rsCancel">${tx("common.cancel")}</button><button class="primary" id="rsApply" disabled>${tx("sl.apply")}</button></div>`);
  const go = () => { clearTimeout(RS.timer); RS.timer = setTimeout(rsRun, 150); };
  $("#rsCurve").onchange = e => { RS.curve = e.target.value; go(); };
  $("#rsFirst").onchange = e => { RS.lockFirst = e.target.checked; go(); };
  $("#rsLast").onchange = e => { RS.lockLast = e.target.checked; go(); };
  $("#rsCancel").onclick = closeModal; $("#rsApply").onclick = rsApply;
  rsRun();
}
async function rsRun() {
  const sum = $("#rsSum"); if (!sum) return;
  sum.textContent = tx("sl.searching_best"); $("#rsApply").disabled = true; $("#rsList").style.opacity = .4;
  const r = await call("POST", `playlists/${RS.plId}/reorganize`, { curve: RS.curve, lock_first: RS.lockFirst, lock_last: RS.lockLast }).catch(e => ({ error: e.message }));
  if (!$("#rsSum")) return; $("#rsList").style.opacity = 1;
  if (r.error) { sum.textContent = txs(r, "error"); return; }
  RS.res = r; const b = r.before, a = r.after;
  sum.innerHTML = `<div class="rs-big"><span>${b.flow}</span> → <b>${a.flow}</b><small>${tx("sl.flow_score")}</small></div>
    <div class="rs-stats"><div>${tx("sl.stat.smooth_html", { n: a.good, was: b.good })}</div><div>${tx("sl.stat.workable_html", { n: a.ok, was: b.ok })}</div><div>${tx("sl.stat.clashes_html", { n: a.clash, was: b.clash })}</div><div>${tx("sl.stat.moves_html", { n: r.moved, count: fmtN(r.moved) })}</div></div>`;
  const ic = { good: ["✓", "var(--good)"], ok: ["~", "var(--warn)"], clash: ["✕", "var(--bad)"] };
  $("#rsList").innerHTML = r.tracks.map(t => `<div class="rs-row"><span class="rs-n">${t.now}</span><span class="rs-was ${t.was === t.now ? "same" : t.was > t.now ? "up" : "down"}">${t.was === t.now ? "" : (t.was > t.now ? "▲" : "▼") + Math.abs(t.was - t.now)}</span>
    <span class="rs-t"><b>${esc(t.title)}</b> <span class="dim">${esc(t.artist || "")}</span></span>${keyChip(t.key)}<span class="num">${t.bpm ? Math.round(t.bpm) : "—"}</span>
    <span class="bar"><b style="width:${(t.energy || 0) * 10}%;background:hsl(${200 - (t.energy || 5) * 18} 85% 55%)"></b></span>
    <span class="rs-v" style="color:${t.next ? ic[t.next.verdict][1] : "transparent"}" title="${t.next ? esc(t.next.key || "") + " · BPM Δ" + t.next.bpm_gap + "%" : ""}">${t.next ? ic[t.next.verdict][0] : "·"}</span></div>`).join("");
  $("#rsNote").textContent = tx("sl.tried", { n: r.tried });
  $("#rsApply").disabled = !r.moved;
}
async function rsApply() {
  const r = RS.res; if (!r) return; $("#rsApply").disabled = true;
  const pl = S.playlists.find(p => p.id === RS.plId), orig = [...RS.orig];
  await call("PUT", `playlists/${RS.plId}/tracks`, { ids: r.order }); closeModal(); S.userSorted = false; await load();
  const t = $("#toast"); t.innerHTML = `${esc(tx("sl.done", { from: r.before.flow, to: r.after.flow }))} <button id="rsUndo" style="margin-left:10px">${esc(tx("common.undo"))}</button>`; t.style.display = "block";
  clearTimeout(toast.t); toast.t = setTimeout(() => t.style.display = "none", 20000);
  $("#rsUndo").onclick = async () => { await call("PUT", `playlists/${RS.plId}/tracks`, { ids: orig }); t.style.display = "none"; await load(); toast(tx("sl.restored")); };
}
