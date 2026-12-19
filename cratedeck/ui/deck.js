// LD-1 "Library Deck" panel look (see deck.css). Off by default again from 18 Oct (SpinList looks sleek, not like the instruments);
// localStorage bp_look = "ld1" turns it on. (bp_skin, the 1.0.8 key that defaulted to LD-1, is no longer read.)
// Switch: right-click the Appearance button (standard look) or the LOOK key in the LD-1 footer.
// Adds only display parts (7-segment tempo, VFD, key readout, spin lamp, level meter, health gauge, footer status LCD) and reads
// app state; every action goes through the app's own buttons and functions, so features and data are untouched.
const LD_UNDO_RE = new RegExp("\\s*" + tx("common.undo").replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "$");     // the Undo button's label at the end of a toast
const LD = { on: false, lic: "", ver: "", raf: 0, lastStat: "", toastUntil: 0 };
LD.on = false; try { LD.on = localStorage.getItem("bp_look") === "ld1"; } catch (e) { }   // sleek standard look by default (18 Oct)
if (/(^#|&)ld1(&|$)/.test(location.hash)) { LD.on = true; try { localStorage.setItem("bp_look", "ld1"); } catch (e) { } }   // the LD-1 test app opens with #ld1

// ---- 7-segment digits (SVG)
const LD_SEG = { a: "8,2 32,2 36,6 32,10 8,10 4,6", b: "30,8 34,4 38,8 38,29 34,33 30,29", c: "30,41 34,37 38,41 38,62 34,66 30,62", d: "8,64 32,64 36,68 32,72 8,72 4,68", e: "2,41 6,37 10,41 10,62 6,66 2,62", f: "2,8 6,4 10,8 10,29 6,33 2,29", g: "8,31 32,31 36,35 32,39 8,39 4,35" };
const LD_MAP = { "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g", " ": "" };
function ldSeg7(str, on, off) {
  const ch = []; for (let i = 0; i < str.length; i++) { if (str[i] === ".") continue; ch.push({ c: str[i], dp: str[i + 1] === "." }); }
  let s = `<svg viewBox="-4 0 ${ch.length * 48 + 4} 76" style="filter:drop-shadow(0 0 4px ${on})"><g transform="skewX(-7) translate(8,0)">`;
  ch.forEach((d, i) => { const lit = LD_MAP[d.c] || ""; s += `<g transform="translate(${i * 48},0)">`; for (const k in LD_SEG) s += `<polygon points="${LD_SEG[k]}" fill="${lit.includes(k) ? on : off}"/>`; s += `<circle cx="44" cy="69" r="3.2" fill="${d.dp ? on : off}"/></g>`; });
  return s + "</g></svg>";
}

// ---- build the parts once (hidden by deck.css unless the LD-1 look is on)
const ldHdr = document.querySelector("header");
const ldSub = document.createElement("div"); ldSub.className = "ldsub";
ldSub.innerHTML = `<span><i style="background:#ff4b3a"></i><i style="background:#2fd36b"></i><i style="background:#2f7dff"></i></span><span class="ldl" style="font-size:8px;color:#a29e95">${tx("dk.sub")}</span>`;
document.querySelector("header .logo").appendChild(ldSub);
const ldDisp = document.createElement("div"); ldDisp.id = "ldDisp";
ldDisp.innerHTML = `<div class="ldbox"><div class="ldbez"><div class="ldglass" id="ldBpm"></div></div><span class="ldl">${tx("dk.lbl.tempo")}</span></div>
  <div class="ldbox" id="ldVfdBox"><div class="ldbez chrome"><div class="ldglass" id="ldVfd"><div class="v1"><span id="ldV1"></span><span class="r" id="ldVPos"></span></div><div class="v2" id="ldV2"></div><div class="v3"><span id="ldV3"></span><span id="ldVTime" style="margin-left:auto"></span></div></div></div><span class="ldl">${tx("dk.lbl.loaded")}</span></div>
  <div class="ldbox"><div class="ldbez"><div class="ldglass" id="ldKeyV"></div></div><span class="ldl">${tx("dk.lbl.key")}</span></div>`;
ldHdr.appendChild(ldDisp);
const ldBreak = document.createElement("div"); ldBreak.id = "ldBreak"; ldHdr.appendChild(ldBreak);
const ldTools = document.createElement("button"); ldTools.id = "ldTools"; ldTools.textContent = tx("dk.tools"); ldTools.title = tx("dk.tools.tip"); ldHdr.appendChild(ldTools);
const ldSpin = document.createElement("div"); ldSpin.id = "ldSpin";
ldSpin.innerHTML = `<div class="ldlamp" id="ldLamp" title="${esc(tx("dk.lamp.tip"))}"><img alt="" src="/static/mark.png"></div><div id="ldMeter" title="${esc(tx("dk.meter.tip"))}"></div>`;
ldHdr.appendChild(ldSpin);
const LD_N = 12; (function () { const m = document.getElementById("ldMeter"); for (let c = 0; c < 2; c++) { const row = document.createElement("div"); for (let i = 0; i < LD_N; i++) { const s = document.createElement("i"); if (i >= 10) s.className = "r"; else if (i >= 8) s.className = "y"; row.appendChild(s); } m.appendChild(row); } })();
const ldFoot = document.createElement("div"); ldFoot.id = "ldFoot";
ldFoot.innerHTML = `<span id="ldStat"></span><span id="ldPlate">CLUBPLUGINS</span><span id="ldLic"></span><button id="ldLook" title="${esc(tx("dk.look.tip"))}">${tx("dk.look.btn")}</button>`;
document.getElementById("app").appendChild(ldFoot);

// ---- tools: the sidebar's own Tools items, from one key
ldTools.onclick = e => {
  e.stopPropagation();
  const items = [["tSet", tx("dk.tool.set")], ["tImport", tx("dk.tool.import")], ["tFolder", tx("dk.tool.add")], ["tEnergy", tx("dk.tool.energy")], ["tRelink", tx("dk.tool.relink")]]
    .filter(([id]) => document.getElementById(id)).map(([id, label]) => ({ label: esc(label), fn: () => document.getElementById(id).click() }));
  const r = ldTools.getBoundingClientRect(); showMenu({ clientX: r.left, clientY: r.bottom + 6 }, items);
};

// ---- denser rows in LD-1 (14 Oct: "can only see like 3-5 songs" with the player and browser up)
function ldDensity() {
  const r = LD.on ? 32 : 44, b = LD.on ? 30 : 36;
  if (typeof ROW !== "undefined" && ROW !== r) ROW = r;
  if (typeof BROW !== "undefined" && BROW !== b) BROW = b;
}
ldDensity();

// ---- look switch
function ldLookMenu(e) {
  e.preventDefault(); e.stopPropagation();
  showMenu(e, [
    { label: tx("dk.look.standard") + (LD.on ? "" : " ✓"), fn: () => ldSet(false) },
    { label: tx("dk.look.ld1") + (LD.on ? " ✓" : ""), fn: () => ldSet(true) },
    "-",
    { label: `<span style="opacity:.55">${tx("dk.look.silver")}</span>`, fn: () => { } },
  ]);
}
document.getElementById("ldLook").onclick = ldLookMenu;
const ldThemeBtn = document.getElementById("btnTheme"); if (ldThemeBtn) { ldThemeBtn.addEventListener("contextmenu", ldLookMenu); ldThemeBtn.title += tx("dk.theme_hint"); }
function ldSet(on) {
  LD.on = on; try { localStorage.setItem("bp_look", on ? "ld1" : "sleek"); } catch (e) { }
  ldDensity(); if (S.tracks.length && typeof render === "function") render();
  document.documentElement.classList.toggle("ld1", on);
  if (typeof WV !== "undefined") { WV.cache = null; WV.dirty = true; }
  ldUpdate(); ldDock(); if (typeof renderLibHead === "function") renderLibHead(); ldKick(); dispatchEvent(new Event("resize"));
  if (["health", "usb", "purchases", "grid"].includes(S.view.type) && typeof renderGrid === "function") renderGrid(true);
  toast(on ? tx("dk.look.on_toast") : tx("dk.look.standard"), 3000);
}

// ---- what the displays show
function ldUpdate() {
  if (!LD.on) return;
  const d = S.detail, bpm = d && d.bpm ? d.bpm : 0;
  document.getElementById("ldBpm").innerHTML = ldSeg7(bpm ? (bpm >= 100 ? "" : " ") + bpm.toFixed(1) : "---.-", "#ff3b22", "#2a0907");
  const kv = document.getElementById("ldKeyV");
  if (d && d.key) { const n = parseInt(d.key), h = (n - 1) * 30 + (d.key.endsWith("A") ? 0 : 8); kv.textContent = kfmt(d.key); kv.style.color = `hsl(${h} 90% 64%)`; kv.style.textShadow = `0 0 8px hsl(${h} 90% 55%)`; kv.style.fontSize = kfmt(d.key).length > 3 ? "22px" : ""; }
  else { kv.textContent = "--"; kv.style.color = "#2a3a30"; kv.style.textShadow = "none"; }
  const view = typeof viewTitle === "function" ? (viewTitle() || "") : "";
  document.getElementById("ldV1").textContent = view;
  const i = d ? S.list.findIndex(t => t.id === d.id) : -1;
  document.getElementById("ldVPos").textContent = i >= 0 ? `${fmtN(i + 1)}/${fmtN(S.list.length)}` : S.list.length ? tx("dk.vfd.tracks", { n: S.list.length }) : "";
  document.getElementById("ldV2").textContent = d ? d.title || tx("dk.vfd.untitled") : tx("dk.vfd.select");
  document.getElementById("ldV3").textContent = d ? [d.artist, fmtT(d.duration), d.energy ? tx("dk.vfd.energy", { e: d.energy }) : "", d.grid ? tx("dk.vfd.first_beat", { ms: d.grid.first_ms }) : d.anlz ? "" : tx("dk.vfd.not_analyzed")].filter(Boolean).join("  ·  ") : tx("dk.vfd.idle");
  ldTime();
  const n = S.newCount; const u = document.getElementById("btnUsb"); if (u) { if (n) u.dataset.new = tx("dk.usb.new", { n: fmtN(n) }); else delete u.dataset.new; }
  ldStatus();
}
function ldTime() {
  const el = document.getElementById("ldVTime"), d = S.detail; if (!el) return;
  el.textContent = d && S.playing === d.id ? fmtT(trackNow()) : "";
}

// ---- dock: pads glow in their colour, PLAY key lights, tag editor behind EDIT TAGS
function ldDock() {
  if (!LD.on) return;
  const dock = document.getElementById("dock"); if (!dock || dock.classList.contains("empty")) return;
  dock.querySelectorAll(".cue:not(.empty)").forEach(c => c.style.setProperty("--ldpad", c.style.backgroundColor));
  let ed = document.getElementById("ldEdit");
  const mini = document.getElementById("dMini");
  if (mini && !ed) { ed = document.createElement("button"); ed.id = "ldEdit"; ed.textContent = tx("dk.edit_tags"); ed.title = tx("dk.edit_tags.tip"); mini.before(ed);
    ed.onclick = () => { const on = !dock.classList.contains("ldedit"); dock.classList.toggle("ldedit", on); ed.classList.toggle("on", on); try { localStorage.setItem("bp_ldedit", on ? "on" : "off"); } catch (e) { } if (typeof WV !== "undefined") { WV.cache = null; WV.dirty = true; } }; }
  let edOn = false; try { edOn = localStorage.getItem("bp_ldedit") === "on"; } catch (e) { }
  dock.classList.toggle("ldedit", edOn); if (ed) ed.classList.toggle("on", edOn);
  ldPlayKey();
}
function ldPlayKey() { const b = document.getElementById("dPlay"); if (b) b.classList.toggle("ldon", !!(S.detail && S.playing === S.detail.id && !audio.paused)); }

// ---- meter bridge: the health ring becomes a needle gauge
function ldGauge(score, cls = "ldgauge", label = "") {
  const cx = 60, cy = 70, R = 52, a0 = -140, a1 = -40, ang = v => (a0 + (a1 - a0) * v / 100) * Math.PI / 180, P = (v, r) => [cx + r * Math.cos(ang(v)), cy + r * Math.sin(ang(v))];
  const arc = (v0, v1, c) => { const [a, b] = P(v0, R), [x, y] = P(v1, R); return `<path d="M${a.toFixed(1)} ${b.toFixed(1)}A${R} ${R} 0 0 1 ${x.toFixed(1)} ${y.toFixed(1)}" stroke="${c}" stroke-width="4" fill="none"/>`; };
  let s = `<svg class="${cls}" viewBox="0 0 120 74">` + (label ? `<text x="42" y="47" font-size="5.5" text-anchor="middle" fill="#6b5a3c" font-family="-apple-system,system-ui,sans-serif" font-weight="800" letter-spacing="1.4">${label}</text>` : "") + arc(0, 60, "#c8402e") + arc(60, 85, "#d99a2b") + arc(85, 100, "#3b9a3a");
  for (let v = 0; v <= 100; v += 10) { const [a, b] = P(v, R - 3), [x, y] = P(v, R - (v % 50 ? 8 : 12)); s += `<line x1="${a.toFixed(1)}" y1="${b.toFixed(1)}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#2b2418" stroke-width="${v % 50 ? 1 : 1.6}"/>`; }
  const v = Math.max(0, Math.min(100, score || 0)), [nx, ny] = P(v, R - 2);
  s += `<text x="60" y="66" font-size="15" text-anchor="middle" fill="#2b2418" font-family="ui-monospace,Menlo,monospace" font-weight="600">${score ?? "…"}</text>`;
  s += `<line x1="${cx}" y1="${cy}" x2="${nx.toFixed(1)}" y2="${ny.toFixed(1)}" stroke="#151210" stroke-width="1.4"/><circle cx="${cx}" cy="${cy}" r="3" fill="#151210"/></svg>`;
  return s;
}
function ldBridge() {
  if (!LD.on) return;
  const ring = document.querySelector("#lhead .lring"); if (ring) ring.outerHTML = ldGauge(S.health?.score);
  const lb = document.querySelector("#lhead .lsend"); if (lb) lb.remove();
  ldUpdate();
}

// ---- footer status: running job > background analysis > last message > ready
function ldStatus() {
  if (!LD.on) return;
  const vis = id => { const e = document.getElementById(id); return e && getComputedStyle(e).display !== "none" && e.textContent.trim(); };
  let s = "";
  if (vis("job")) { const w = (document.getElementById("jobBar").style.width || "").replace("%", ""); s = [document.getElementById("jobTitle").textContent, document.getElementById("jobMsg").textContent].filter(Boolean).join(" · ") + (w ? ` · ${Math.round(+w)}%` : ""); }
  else if (Date.now() < LD.toastUntil && LD.lastToast) s = LD.lastToast;
  else if (document.getElementById("bgjob").style.display === "block" && document.getElementById("bgMsg").textContent.trim()) s = document.getElementById("bgMsg").textContent;
  else s = tx("dk.status.ready", { n: S.tracks.filter(t => !t.missing).length });
  if (s !== LD.lastStat) { LD.lastStat = s; document.getElementById("ldStat").textContent = s; }
}
new MutationObserver(() => { const t = document.getElementById("toast"); if (t.style.display === "block" && t.textContent.trim()) { LD.lastToast = t.textContent.replace(LD_UNDO_RE, "").trim(); LD.toastUntil = Date.now() + 5000; } ldStatus(); })
  .observe(document.getElementById("toast"), { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["style"] });
["job", "bgjob"].forEach(id => new MutationObserver(() => ldStatus()).observe(document.getElementById(id), { childList: true, characterData: true, subtree: true, attributes: true }));
setInterval(ldStatus, 1500);

// ---- level meter + spin lamp: driven by the track's own analysed level at the playhead (no change to audio playback)
function ldLoop() {
  LD.raf = 0; if (!LD.on) return;
  const d = S.detail, playing = !!(d && S.playing === d.id && !audio.paused);
  document.getElementById("ldLamp").classList.toggle("spin", playing);
  const rows = document.getElementById("ldMeter").children;
  let lv = 0;
  if (playing && typeof WV !== "undefined" && WV.pk && WV.id === d.id) {
    const rate = WV.n / (d.duration || 1), i0 = Math.max(0, Math.floor((trackNow() - .03) * rate)), i1 = Math.min(WV.n - 1, i0 + Math.max(1, Math.round(.06 * rate)));
    let p = 0; for (let i = i0; i <= i1; i++) p = Math.max(p, WV.pk[i]); lv = Math.round(Math.min(1, p) * LD_N);
  }
  for (let c = 0; c < 2; c++) { const v = playing ? Math.max(0, lv - (c && Math.random() < .4 ? 1 : 0)) : 0; const segs = rows[c].children; for (let i = 0; i < LD_N; i++) segs[i].classList.toggle("on", i < v); }
  ldTime();
  if (playing) LD.raf = setTimeout(() => requestAnimationFrame(ldLoop), 33);
}
const ldKick = () => { if (LD.on && !LD.raf) ldLoop(); ldPlayKey(); };
audio.addEventListener("play", ldKick); audio.addEventListener("pause", () => { ldKick(); }); audio.addEventListener("ended", ldKick); audio.addEventListener("seeked", ldTime);

// ---- Library health: needle gauge, VFD one-click modules, a jewel lamp per check, green LCD activity log
function ldHealth() {
  if (!LD.on || S.view.type !== "health") return;
  const w = document.getElementById("grid").firstElementChild; if (!w || w.classList.contains("ldhp") || !w.children.length) return;
  w.classList.add("ldhp"); const k = [...w.children];
  k[0].classList.add("ldhp-fix"); k[0].querySelectorAll(".hero").forEach((h, i) => h.dataset.ldk = [tx("dk.health.empty"), tx("dk.health.dupes"), tx("dk.health.usb")][i] || "");
  if (k[1]) { k[1].classList.add("ldhp-head"); const ring = k[1].firstElementChild; if (ring) ring.outerHTML = ldGauge(S.health?.score, "ldbiggauge", tx("dk.gauge.health")); }
  if (k[2]) { k[2].classList.add("ldhp-items");
    k[2].querySelectorAll(".card").forEach(c => { const n = c.querySelector("div>span"); if (!n || n.previousElementSibling?.classList.contains("ldjewel")) return;
      const col = getComputedStyle(n).color, j = document.createElement("span"); j.className = "ldjewel"; c.style.setProperty("--j", col); n.classList.add("ldn"); n.before(j); }); }
  if (k[3]) k[3].classList.add("ldhp-act");
}

// ---- USB view: the deck's rear bay (drive slot, capacity VFD, VIEW switch, jewel lamps, keys)
function ldUsb() {
  if (!LD.on || S.view.type !== "usb") return;
  const g = document.getElementById("grid"), head = g.firstElementChild, body = document.getElementById("usbBody"), U = S.usb;
  if (!head || !body || !U) return;
  const vol = S.volumes.find(v => v.path === U.vol); if (!vol) return;
  head.classList.add("ldbayhead");
  const tabs = [...head.querySelectorAll(".seg [data-tab]")], cur = Math.max(0, tabs.findIndex(b => b.classList.contains("on")));
  if (!head.querySelector(".ldbay")) {
    const on = Math.round(30 * (vol.used || 0) / (vol.total || 1)), bay = document.createElement("div"); bay.className = "ldbay";
    bay.innerHTML = `<div class="ldslot"><span class="port"></span><span class="act"></span><span class="nm"><b>${esc(vol.name)}</b><span class="ldl" style="font-size:8px">${esc(vol.fs || "")}${vol.has_pioneer ? " · " + tx("dk.usb.cdj_ready") : ""}</span></span></div>
      <div class="ldbez chrome"><div class="ldglass ldbayvfd"><div class="a"><span>${esc(vol.name)} · ${esc(vol.fs || "")}</span><span>${tx("dk.usb.free", { free: fmtB(vol.free) })}</span></div><div class="b">${tx("dk.usb.used_of", { used: fmtB(vol.used), total: fmtB(vol.total) })}</div>
        <div class="ldcap">${Array.from({ length: 30 }, (_, i) => `<i class="${i < on ? "on" : ""}"></i>`).join("")}</div></div></div>
      <div class="ldview"><button class="ldrot" title="${esc(tx("dk.usb.change_view"))}" style="transform:rotate(${-40 + cur * 40}deg)"></button><div class="ldvpos">${tabs.map((b, i) => `<span class="${i === cur ? "on" : ""}" data-i="${i}"><i></i>${esc(b.textContent)}</span>`).join("")}</div><span class="ldl" style="writing-mode:vertical-rl;transform:rotate(180deg)">${tx("dk.usb.view")}</span></div>`;
    head.prepend(bay);
    bay.querySelector(".ldrot").onclick = () => tabs[(cur + 1) % tabs.length]?.click();
    bay.querySelectorAll(".ldvpos [data-i]").forEach(s => s.onclick = () => tabs[+s.dataset.i]?.click());
  }
  head.querySelector('[data-act="export"]')?.classList.add("go");
  if (U.tab === "cdj") {
    const stats = body.firstElementChild;
    if (stats && stats.querySelector(".card") && !stats.classList.contains("ldlamps")) {
      stats.classList.add("ldlamps");
      stats.querySelectorAll(".card").forEach(c => { const b = c.querySelector("b"); if (!b) return; const own = b.style.color; c.style.setProperty("--j", own || "#2f7dff"); const j = document.createElement("span"); j.className = "ldjewel"; c.prepend(j); });
      const grid = body.children[1]; if (grid) { grid.classList.add("ldusbgrid"); grid.children[0]?.classList.add("ldusbcrates"); grid.children[1]?.classList.add("ldscreen"); }
    }
  } else if (U.tab === "files") { body.classList.add("ldscreen"); body.style.margin = "6px 26px 26px"; }
  else {
    const items = [...body.children].filter(d => d.querySelector('div[style*="height:6px"]'));
    if (items.length && !body.querySelector(".ldstore")) { const box = document.createElement("div"); box.className = "ldstore"; items[0].before(box); items.forEach(d => box.appendChild(d)); }
  }
}

// ---- other content pages (Purchases, Beat-grid check): panel-style page titles
function ldPage() { if (!LD.on) return; const w = document.getElementById("grid").firstElementChild; if (w) w.classList.add("ldpage"); }

// ---- follow the app's own renders (wrap, never replace)
(function () {
  const run = after => { try { after(); } catch (e) { console.error(e); } };
  const wrap = (name, after) => { const f = window[name]; if (typeof f !== "function") return; window[name] = function () { const r = f.apply(this, arguments); if (r && typeof r.then === "function") r.then(() => run(after), () => { }); else run(after); return r; }; };
  wrap("renderDock", () => { ldDock(); ldUpdate(); });
  wrap("renderToolbar", ldUpdate);
  wrap("renderLibHead", ldBridge);
  wrap("renderDockPlay", ldPlayKey);
  wrap("renderHealth", ldHealth);
  wrap("renderUsb", ldUsb);
  wrap("renderPurchases", ldPage);
  wrap("renderGridCheck", ldPage);
})();

// ---- licence plate
call("GET", "license").then(s => { LD.lic = s.licensed ? (s.plan === "beta" ? (s.beta_label ? txs(s, "beta_label") : tx("dk.lic.beta")) : tx("dk.lic.licensed")) : tx("dk.lic.free"); }).catch(() => { LD.lic = ""; })
  .finally(() => call("GET", "health").then(l => { LD.ver = l.version || ""; }).catch(() => { }).finally(() => { document.getElementById("ldLic").textContent = [LD.lic, LD.ver ? "SpinList " + LD.ver : ""].filter(Boolean).join(" · "); }));

document.documentElement.classList.toggle("ld1", LD.on);
if (LD.on) { ldUpdate(); ldDock(); ldBridge(); if (S.tracks.length && typeof renderGrid === "function") { renderGrid(true); if (typeof renderBrowser === "function") renderBrowser(); } }
