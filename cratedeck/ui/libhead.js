// Library overview: the strip above the track list on the All tracks screen.
// Everything in it is live data from the library, and every chart is a shortcut: click a tempo bar, a key or an
// energy level to filter the list, click a health issue to fix it. Shared helpers come from app.js.
const LH = { pref: null, cache: { src: null }, fetching: false, planning: "" };       // pref: what the person chose ("hidden" | "shown"); null = automatic
try { LH.pref = localStorage.getItem("bp_lhead"); } catch (e) { }
const lhHidden = () => LH.pref === "hidden" || (LH.pref !== "shown" && !/overview/.test(location.hash) && innerHeight < (document.documentElement.classList.contains("ld1") ? 1150 : 860));   // the LD-1 panel look (deck.css) needs more height   // short windows start with the slim bar

// ---- search operators for the main search box: bpm:124-128  key:8A  e:7+  r:3  r:0 (unrated)  genre:house  tag:x ...
function searchOps(q) {
  const toks = [], tests = [];
  for (const w of q.split(/\s+/).filter(Boolean)) {
    let m;
    if ((m = /^bpm:(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?$/.exec(w))) { const a = m[2] ? +m[1] : +m[1] - 1, b = m[2] ? +m[2] : +m[1] + 1; tests.push(t => t.bpm >= a && t.bpm <= b); }
    else if ((m = /^key:([a-g][#b♯♭]?m?|\d{1,2}[ab])$/i.exec(w)) && toCam(m[1])) { const k = toCam(m[1]); tests.push(t => t.key === k); }
    else if ((m = /^(?:e|energy):(\d+)(?:(\+)|-(\d+))?$/.exec(w))) { const a = +m[1], b = m[2] ? 10 : m[3] ? +m[3] : a; tests.push(t => t.energy >= a && t.energy <= b); }
    else if ((m = /^(?:r|rating):(\d)(\+)?$/.exec(w))) { const n = +m[1], plus = !!m[2] || n > 0; tests.push(t => plus ? t.rating >= n : !t.rating); }
    else if ((m = /^(genre|label|tag|artist|title|album):(.+)$/.exec(w))) { const f = m[1], v = m[2]; tests.push(t => f === "tag" ? (t.tags || []).some(x => x.toLowerCase().includes(v)) : String(t[f] || "").toLowerCase().includes(v)); }
    else toks.push(w);
  }
  return { rest: toks.join(" "), test: t => tests.every(f => f(t)), active: tests.length > 0 };
}

// ---- stats (recomputed only when the library data changes)
function lhStats() {
  if (LH.cache.src === S.tracks && LH.cache.pl === S.playlists) return LH.cache;
  const live = S.tracks.filter(t => !t.missing), c = { src: S.tracks, pl: S.playlists, n: live.length, missing: S.tracks.length - live.length };
  c.dur = live.reduce((a, t) => a + (t.duration || 0), 0);
  c.analyzed = live.filter(t => t.analyzed && t.bpm).length;
  const bpms = live.map(t => t.bpm).filter(b => b > 0).sort((a, b) => a - b);
  if (bpms.length) {
    const lo = Math.floor(bpms[Math.floor(bpms.length * .02)] / 4) * 4, hi = Math.ceil((bpms[Math.floor(bpms.length * .98)] + .01) / 4) * 4;
    c.bins = []; for (let b = lo; b < hi; b += 4) c.bins.push({ lo: b, hi: b + 4, n: 0 });
    for (const x of bpms) { const bin = c.bins.find(b => x >= b.lo && x < b.hi); if (bin) bin.n++; }
    const top = c.bins.reduce((a, b) => b.n > a.n ? b : a, c.bins[0]); c.topBpm = top ? `${top.lo}–${top.hi - 1}` : "";
  } else c.bins = [];
  c.keys = {}; live.forEach(t => { if (t.key) c.keys[t.key] = (c.keys[t.key] || 0) + 1; });
  c.topKey = Object.entries(c.keys).sort((a, b) => b[1] - a[1])[0]?.[0] || "";
  c.energy = Array(11).fill(0); live.forEach(t => { if (t.energy >= 1 && t.energy <= 10) c.energy[t.energy]++; });
  c.noEnergy = live.filter(t => !t.energy).length;
  c.unrated = live.filter(t => !t.rating).length;
  c.noCues = live.filter(t => t.analyzed && !t.cues).length;
  c.unanalyzed = live.filter(t => !t.analyzed || !t.bpm).length;
  const cut = new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 10);
  c.newWeek = live.filter(t => (t.date_added || "") >= cut).length;
  const used = new Set(); S.playlists.filter(p => !p.is_folder && !p.smart).forEach(p => p.tracks.forEach(i => used.add(i)));
  c.noPlaylist = live.filter(t => !used.has(t.id)).length;
  return Object.assign(LH.cache, c);
}

// ---- build once
const lhMain = document.getElementById("mview") || document.querySelector("main");
const lhEl = document.createElement("section"); lhEl.id = "lhead"; lhEl.hidden = true;
lhMain.insertBefore(lhEl, lhMain.firstChild);
const lhCount = n => fmtN(n);
const lhPct = (a, b) => b ? Math.round(a / b * 1000) / 10 : 0;

function lhActive() { const q = S.q.trim().toLowerCase(), o = {}; let m; if ((m = /bpm:(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?/.exec(q))) o.bpm = [+m[1], m[2] ? +m[2] : +m[1] + 1]; if ((m = /key:([a-g][#b]?m?|\d{1,2}[ab])/i.exec(q)) && toCam(m[1])) o.key = toCam(m[1]); if ((m = /(?:^|\s)(?:e|energy):(\d+)/.exec(q))) o.e = +m[1]; return o; }

function wheelSvg(c, act) {
  const max = Math.max(1, ...Object.values(c.keys)), cx = 50, cy = 50;
  const arc = (r0, r1, a0, a1) => { const p = (r, a) => [cx + r * Math.sin(a * Math.PI / 180), cy - r * Math.cos(a * Math.PI / 180)]; const [x0, y0] = p(r1, a0), [x1, y1] = p(r1, a1), [x2, y2] = p(r0, a1), [x3, y3] = p(r0, a0); return `M${x0.toFixed(1)} ${y0.toFixed(1)}A${r1} ${r1} 0 0 1 ${x1.toFixed(1)} ${y1.toFixed(1)}L${x2.toFixed(1)} ${y2.toFixed(1)}A${r0} ${r0} 0 0 0 ${x3.toFixed(1)} ${y3.toFixed(1)}Z`; };
  let s = "";
  for (let n = 1; n <= 12; n++) for (const L of ["B", "A"]) {
    const k = n + L, cnt = c.keys[k] || 0, a0 = (n % 12) * 30 - 14, a1 = a0 + 28, [r0, r1] = L === "B" ? [34, 48] : [19, 32];
    const hue = (n - 1) * 30 + (L === "A" ? 0 : 8), on = act.key === k;
    s += `<path d="${arc(r0, r1, a0, a1)}" fill="hsl(${hue} 75% 60% / ${(.1 + .9 * cnt / max).toFixed(2)})" stroke="${on ? "#fff" : "none"}" stroke-width="1.6" data-q="key:${k}"><title>${tx("lh.wheel.tip", { n: cnt, k: kfmt(k), alt: kalt(k) })}</title></path>`;
  }
  return `<svg viewBox="0 0 100 100" width="84" height="84">${s}<text x="50" y="54" text-anchor="middle" font-size="13" font-weight="700" fill="currentColor">${kfmt(c.topKey) || ""}</text></svg>`;
}

// the health card's short names: keyed by the check's id (the engine's English label is only used for English and for unknown checks)
// keys: "lh.issue.empty" "lh.issue.missing" "lh.issue.dupes" "lh.issue.unanalyzed" "lh.issue.noenergy" "lh.issue.nokey" "lh.issue.nocues" "lh.issue.orphans" "lh.issue.scattered"
function lhIssue(i) {
  const k = "lh.issue." + i.id;
  if (I18N.lang !== "en" && I18N.has(k)) return tx(k);
  return i.label.replace(/\s*\(.*\)/, "").replace(/^Tracks in /i, "In ").replace(/^Not analy[sz]ed.*/i, "Not analyzed");
}
function renderLibHead(light) {
  const show = S.view.type === "all" && S.tracks.length > 0;
  lhEl.hidden = !show; if (!show) return;
  const c = lhStats(), act = lhActive(), wide = lhMain.clientWidth;
  const compact = wide < 760, tiny = wide < 520;
  // lazy: health score, and how many tracks the connected stick is missing
  if (!S.health && !LH.fetching) { LH.fetching = true; call("GET", "health-report").then(h => { S.health = h; LH.fetching = false; renderLibHead(); }).catch(() => { LH.fetching = false; }); }
  const vol = (S.volumes || []).find(v => v.has_pioneer) || (S.volumes || []).find(v => v.removable) || (S.volumes || [])[0];
  if (vol && vol.has_pioneer && S.newCount == null && LH.planning !== vol.path) { LH.planning = vol.path; call("POST", "newtracks/plan", { target: vol.path }).then(r => { S.newCount = r.new; renderLibHead(); }).catch(() => { S.newCount = 0; }); }
  const items = (S.health?.items || []).filter(i => i.n).sort((a, b) => ({ high: 0, med: 1, low: 2, info: 3 }[a.sev] - { high: 0, med: 1, low: 2, info: 3 }[b.sev]));
  const score = S.health?.score, ringCol = score >= 85 ? "var(--good)" : score >= 60 ? "var(--warn)" : "var(--bad)";
  const cards = [];
  cards.push(`<div class="lcard hero"><div class="lk">${tx("lh.hero.library")}</div><div class="lbig">${lhCount(c.n)}<span>${tx("lh.hero.tracks_unit", { n: c.n })}</span></div>
    <div class="lsub">${tx("lh.hero.of_music", { dur: fmtTot(c.dur) })}${c.missing ? ` · <b class="lwarn">${tx("lh.hero.missing", { n: fmtN(c.missing) })}</b>` : ""}</div>
    <div class="lbar" title="${esc(tx("lh.hero.bar_tip", { pct: lhPct(c.analyzed, c.n) }))}"><i style="width:${lhPct(c.analyzed, c.n)}%"></i></div>
    <div class="lsub">${tx("lh.hero.analyzed", { pct: lhPct(c.analyzed, c.n) })}${c.topBpm ? ` · ${tx("lh.hero.most_at", { bpm: c.topBpm })}` : ""}</div></div>`);
  cards.push(`<div class="lcard clickable" data-act="health" title="${esc(tx("lh.health.open"))}"><div class="lk">${tx("lh.health.title")}</div>
    <div class="lhealth"><div class="lring" style="background:conic-gradient(${ringCol} ${(score || 0) * 3.6}deg,var(--s3) 0)"><b>${score ?? "…"}</b></div>
    <div class="lissues">${items.length ? items.slice(0, 3).map(i => `<div><span style="color:${i.sev === "high" ? "var(--bad)" : i.sev === "med" ? "var(--warn)" : "var(--dim)"}">${lhCount(i.n)}</span> ${esc(lhIssue(i))}</div>`).join("") : S.health ? `<div class="lgood">${tx("lh.health.clear")}</div>` : `<div class="dim">${tx("lh.health.checking")}</div>`}</div></div></div>`);
  cards.push(`<div class="lcard"><div class="lk">${tx("lh.usb.title")}</div>${vol ? `<div class="lusb"><b>${esc(vol.name)}</b><div class="lbar"><i style="width:${lhPct(vol.used, vol.total)}%"></i></div><div class="lsub">${tx("lh.usb.free_of", { free: fmtB(vol.free), total: fmtB(vol.total) })}</div>
      ${vol.has_pioneer ? `<div class="lsub">${S.newCount == null ? tx("lh.usb.checking") : S.newCount ? tx("lh.usb.not_on_html", { n: S.newCount }) : tx("lh.usb.all_on")}</div>` : `<div class="lsub">${tx("lh.usb.not_setup")}</div>`}
      <button class="primary lsend" data-act="usb">${tx("lh.usb.send")}</button></div>` : `<div class="lsub" style="margin-top:6px">${tx("lh.usb.none")}</div><div class="lsub dim">${tx("lh.usb.plug_in")}</div>`}</div>`);
  if (!compact) {
    const mx = Math.max(1, ...c.bins.map(b => b.n));
    cards.push(`<div class="lcard"><div class="lk">${tx("lh.tempo.title")}</div><svg class="lbars" viewBox="0 0 ${Math.max(1, c.bins.length) * 14} 56" preserveAspectRatio="none">${c.bins.map((b, i) => { const h = Math.max(2, b.n / mx * 50), on = act.bpm && b.lo < act.bpm[1] && b.hi > act.bpm[0]; return `<rect x="${i * 14 + 1}" y="${54 - h}" width="12" height="${h}" rx="3" class="${on ? "on" : ""}" data-q="bpm:${b.lo}-${b.hi - .01}"><title>${tx("lh.tempo.tip", { n: b.n, range: `${b.lo}–${b.hi - 1}` })}</title></rect>`; }).join("")}</svg>
      <div class="lscale"><span>${c.bins[0]?.lo ?? ""}</span><span>${tx("lh.tempo.bpm")}</span><span>${c.bins.length ? c.bins[c.bins.length - 1].hi : ""}</span></div></div>`);
    cards.push(`<div class="lcard"><div class="lk">${tx("lh.keys.title")}</div><div class="lwheel">${wheelSvg(c, act)}<div class="lsub">${tx("lh.keys.hint_html")}</div></div></div>`);
    const me = Math.max(1, ...c.energy);
    cards.push(`<div class="lcard"><div class="lk">${tx("lh.energy.title")}</div><div class="lenergy">${c.energy.slice(1).map((n, i) => { const e = i + 1; return `<div class="${act.e === e ? "on" : ""}" data-q="e:${e}" title="${esc(tx("lh.energy.tip", { n, level: e }))}"><i style="height:${Math.max(3, n / me * 46)}px;background:hsl(${200 - e * 18} 85% 55%)"></i><span>${e}</span></div>`; }).join("")}</div>
      ${c.noEnergy ? `<div class="lsub"><a data-view='{"type":"noenergy"}'>${tx("lh.energy.unrated", { n: lhCount(c.noEnergy) })}</a></div>` : ""}</div>`);
  }
  const chip = (n, label, attr, tone) => n ? `<button class="lchip ${tone || ""}" ${attr}><b>${lhCount(n)}</b> ${label}</button>` : "";
  const chips = [
    chip(c.newWeek, tx("lh.chip.new_week"), `data-view='{"type":"recent"}'`),
    chip(c.noCues, tx("lh.chip.need_cues"), `data-act="autocue"`, "acc"),
    chip(c.unanalyzed, tx("lh.chip.need_analysis"), `data-view='{"type":"unanalyzed"}'`, "warn"),
    c.unrated < c.n * .9 ? chip(c.unrated, tx("lh.chip.unrated"), `data-q="r:0"`) : "",
    chip(c.noPlaylist, tx("lh.chip.no_playlist"), `data-view='{"type":"noplaylist"}'`),
    chip(c.missing, tx("lh.chip.missing"), `data-view='{"type":"missing"}'`, "bad"),
  ].join("");
  const filt = S.q.trim() && searchOps(S.q.trim().toLowerCase()).active ? `<button class="lchip on" data-act="clearq">${txh("lh.filter", { q: S.q.trim() })}</button>` : "";
  lhEl.className = (compact ? "compact " : "") + (tiny ? "tiny " : "") + (wide >= 1040 ? "six " : "") + (lhHidden() ? "slim" : "");
  lhEl.innerHTML = (lhHidden() ? "" : `<div class="lcards">${tiny ? cards.slice(0, 1).join("") : cards.join("")}</div>`) +
    `<div class="lchips"><span class="lk" style="margin-right:4px">${tx("lh.jump")}</span>${chips}${filt}<span class="sp"></span><button class="ghost" data-act="collapse" title="${esc(lhHidden() ? tx("lh.collapse.show_tip") : tx("lh.collapse.hide_tip"))}">${lhHidden() ? tx("lh.collapse.show") : tx("lh.collapse.hide")}</button></div>`;
}

lhEl.addEventListener("click", async e => {
  const t = e.target.closest("[data-q],[data-view],[data-act]"); if (!t) return;
  if (t.dataset.q) { const v = t.dataset.q; S.q = S.q.trim() === v ? "" : v; $("#q").value = S.q; S.sel.clear(); renderToolbar(); renderGrid(true); renderLibHead(); }
  else if (t.dataset.view) { S.view = JSON.parse(t.dataset.view); S.userSorted = false; S.sel.clear(); S.q = ""; $("#q").value = ""; render(); }
  else if (t.dataset.act === "health") { S.view = { type: "health" }; S.health = await call("GET", "health-report"); render(); }
  else if (t.dataset.act === "usb") $("#btnUsb").click();
  else if (t.dataset.act === "autocue") { const ids = S.tracks.filter(t => !t.missing && t.analyzed && !t.cues).map(t => t.id); if (ids.length && confirm(tx("lh.autocue.confirm", { n: ids.length }))) autoCue(ids); }
  else if (t.dataset.act === "clearq") { S.q = ""; $("#q").value = ""; renderToolbar(); renderGrid(true); renderLibHead(); }
  else if (t.dataset.act === "collapse") { LH.pref = lhHidden() ? "shown" : "hidden"; try { localStorage.setItem("bp_lhead", LH.pref); } catch (e) { } renderLibHead(); }
});
$("#q").addEventListener("input", () => { if (!lhEl.hidden) renderLibHead(); });
window.addEventListener("resize", () => { if (!lhEl.hidden) renderLibHead(); });
if (S.tracks.length) renderLibHead();
