// Beat-grid check: does each track's grid really sit on its beats? Finds grids that are off the beat, drift, or have the wrong tempo,
// and can replace just the grid with one measured from the audio (originals are kept, so it can be undone).
const GC = { tab: "problem", sel: new Set() };
// the grid check stores short English words for what it found; show them in the chosen language (unknown words are shown as they are)
const GC_WORDS = { "off-beat": "gv.word.off_beat", "drifts": "gv.word.drifts", "half-time": "gv.word.half_time", "double-time": "gv.word.double_time", "wrong tempo": "gv.word.wrong_tempo", "downbeat looks different": "gv.word.downbeat",
  "no grid": "gv.word.no_grid", "too short": "gv.word.too_short", "no kick": "gv.word.no_kick", "unclear": "gv.word.unclear" };
const gcWord = s => GC_WORDS[s] ? tx(GC_WORDS[s]) : s;
const gcFixLabel = () => tx("gv.fix.label", { n: GC.sel.size, count: GC.sel.size || "" });
async function renderGridCheck() {
  const g = $("#grid"); g.onscroll = null;
  const r = await call("GET", "grid-check").catch(() => ({ items: [], counts: { ok: 0, problem: 0, unclear: 0, total: 0 } }));
  const C = r.counts; S.gridProblems = C.problem; renderSide();
  const tabs = [["problem", tx("gv.tab.problems"), C.problem], ["ok", tx("common.ok"), C.ok], ["unclear", tx("gv.tab.unclear"), C.unclear]];
  const rows = r.items.filter(i => GC.tab === "unclear" ? !["ok", "problem"].includes(i.status) : i.status === GC.tab);
  const chip = p => `<span class="gc-chip">${esc(gcWord(p))}</span>`;
  g.innerHTML = `<div style="padding:22px 26px;max-width:1080px">
    <div style="font-size:20px;font-weight:800">${tx("gv.title")}</div>
    <div class="hint" style="max-width:660px;margin:6px 0 14px">${tx("gv.intro")}</div>
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:14px"><button class="primary" id="gcRun">${C.total ? tx("gv.run.again") : tx("gv.run.first")}</button>
      ${C.total ? `<div class="seg">${tabs.map(([k, l, n]) => `<button data-tab="${k}" class="${GC.tab === k ? "on" : ""}">${l} · ${fmtN(n)}</button>`).join("")}</div>` : ""}
      <span class="spacer" style="flex:1"></span>${GC.tab === "problem" && rows.length ? `<button id="gcFix" class="primary" ${GC.sel.size ? "" : "disabled"}>${gcFixLabel()}</button>` : ""}</div>
    ${!C.total ? `<div class="hint">${tx("gv.nothing_yet")}</div>` : ""}
    ${rows.length ? `<div class="gc-list"><div class="gc-row gc-head"><span></span><span>${tx("gv.col.track")}</span><span>${tx("gv.col.grid")}</span><span>${tx("gv.col.audio")}</span><span>${tx("gv.col.offset")}</span><span>${tx("gv.col.drift")}</span><span>${tx("gv.col.wrong")}</span></div>${rows.map(i => `<label class="gc-row"><input type="checkbox" data-id="${i.track_id}" ${GC.sel.has(i.track_id) ? "checked" : ""} ${i.status === "problem" ? "" : "disabled"}>
      <span class="gc-t"><b>${esc(i.title)}</b> <span class="dim">${esc(i.artist || "")}</span></span><span class="num">${i.grid_bpm ?? "—"}</span><span class="num">${i.audio_bpm ?? "—"}</span>
      <span class="num ${Math.abs(i.offset_ms) > 25 ? "bad" : ""}">${i.offset_ms ?? "—"} ms</span><span class="num ${Math.abs(i.drift_ms) > 30 ? "bad" : ""}">${i.drift_ms ?? "—"} ms</span>
      <span>${i.problems.map(chip).join("")}${i.notes.map(n => `<span class="gc-chip note">${esc(gcWord(n))}</span>`).join("")}${i.fixed ? `<button class="ghost" data-undo="${i.track_id}">${tx("gv.undo_fix")}</button>` : ""}${!["ok", "problem"].includes(i.status) ? `<span class="dim">${esc(gcWord(i.status))}</span>` : ""}</span></label>`).join("")}</div>`
      : C.total ? `<div class="hint" style="padding:18px 0">${GC.tab === "problem" ? tx("gv.none_found") : tx("gv.nothing_here")}</div>` : ""}
    ${GC.tab === "problem" && rows.length ? `<div class="hint" style="margin-top:12px">${tx("gv.fix_hint")}</div>` : ""}</div>`;
  g.querySelectorAll("[data-tab]").forEach(b => b.onclick = () => { GC.tab = b.dataset.tab; GC.sel.clear(); renderGridCheck(); });
  g.querySelectorAll(".gc-row input[data-id]").forEach(cb => cb.onchange = () => { cb.checked ? GC.sel.add(+cb.dataset.id) : GC.sel.delete(+cb.dataset.id); const f = $("#gcFix"); if (f) { f.disabled = !GC.sel.size; f.textContent = gcFixLabel(); } });
  g.querySelectorAll("[data-undo]").forEach(b => b.onclick = async e => { e.preventDefault(); await call("POST", "grid-check/revert", { ids: [+b.dataset.undo] }); toast(tx("gv.restored")); await load(); renderGridCheck(); });
  $("#gcRun").onclick = async () => { const { job } = await call("POST", "grid-check/run", {}); const j = await runJob(job, tx("gv.job.checking")); if (j.state === "done") toast(tx("gv.checked", { n: j.result.checked, m: fmtN(j.result.problems) }), 6000); renderGridCheck(); };
  if ($("#gcFix")) $("#gcFix").onclick = async () => {
    const ids = [...GC.sel]; if (!ids.length) return; $("#gcFix").disabled = true; $("#gcFix").textContent = tx("gv.fixing");
    const f = await call("POST", "grid-check/fix", { ids }); const bad = f.results.filter(x => x.error).length;
    const { job } = await call("POST", "grid-check/run", { ids }); await runJob(job, tx("gv.job.checking_fixed"));
    GC.sel.clear(); await load(); toast(tx(bad ? "gv.fixed_bad" : "gv.fixed", { n: ids.length - bad, m: fmtN(bad) }), 7000); renderGridCheck();
  };
}
