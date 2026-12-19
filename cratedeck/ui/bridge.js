// SpinList Serato / rekordbox bridge, made user-facing (22 Oct 2026). Behind BRIDGE_EXPORT (forward): when /api/bridge answers
// disabled this file does nothing and the welcome screen + export flow are exactly as before. It only WRAPS existing
// globals (welcome, wireWelcome, openUsb), never replaces them, so the plain app is untouched when the flag is off.
//
// First run: auto-detect the DJ's library (read-only, /api/bridge/detect) and offer one primary action --
// "We found your <Serato|rekordbox> library — make a CDJ USB". Export: a preview BEFORE a stick is written -- "what will
// transfer, what won't" (/api/bridge/export-preview) -- so losses are seen up front, not in the booth.
(function () {
  "use strict";
  const BR = { enabled: false };

  // ---------------------------------------------------------------- welcome: auto-detect + "make a CDJ USB"
  const _welcome = (typeof welcome === "function") ? welcome : null;
  if (_welcome) welcome = function () { return `<div id="brDetect"></div>` + _welcome.apply(this, arguments); };
  const _wire = (typeof wireWelcome === "function") ? wireWelcome : null;
  if (_wire) wireWelcome = function () { _wire.apply(this, arguments); if (BR.enabled) fillDetect(); };

  async function fillDetect() {
    const host = document.getElementById("brDetect");
    if (!host) return;
    let d;
    try { d = await call("GET", "bridge/detect"); } catch (e) { return; }
    if (!d || !d.enabled || !d.recognised) return;
    const primary = d.primary, stubs = (d.found || []).filter(f => !f.reads);
    let html = "";
    if (primary) {
      html += `<div class="card" style="border-color:var(--accent,#4d8dff)"><div style="flex:1"><b>${txh("br.welcome.found_title", { app: primary.label })}</b>` +
        `<div class="hint">${tx("br.welcome.found_hint")}</div></div><button class="primary" id="brMake">${tx("br.welcome.make_usb")}</button></div>`;
    }
    for (const s of stubs) {
      html += `<div class="card"><div style="flex:1"><b>${txh("br.welcome.stub_title", { app: s.label })}</b>` +
        `<div class="hint">${tx("br.welcome.stub_hint")}</div></div></div>`;
    }
    host.innerHTML = html;
    const b = document.getElementById("brMake");
    if (b && primary) b.onclick = () => (primary.ecosystem === "serato" && typeof seratoImport === "function") ? seratoImport() : importRb();
  }

  // ---------------------------------------------------------------- export: preview before a stick is written
  const _openUsb = (typeof openUsb === "function") ? openUsb : null;
  if (_openUsb) openUsb = async function (vol, plIds, trackIds) {
    const args = arguments;
    if (!BR.enabled) return _openUsb.apply(this, args);
    let prev = null;
    try {
      prev = await call("POST", "bridge/export-preview",
        { track_ids: trackIds || [], playlist_ids: Array.isArray(plIds) ? plIds : (plIds ? [].concat([...plIds]) : []) });
    } catch (e) { prev = null; }
    if (!prev || !prev.enabled || !prev.summary || !prev.summary.tracks) return _openUsb.apply(this, args);
    showPreview(prev, () => _openUsb.apply(null, args));
  };

  function showPreview(prev, cont) {
    const s = prev.summary, rows = [];
    rows.push(`<div class="br-line" style="margin:4px 0"><b>${tx("app.toolbar.count", { n: s.ready })}</b> — ${tx("br.prev.ready_sub")}</div>`);
    if (s.unanalyzed) rows.push(`<div class="br-line warn" style="margin:4px 0;color:var(--warn,#e0641b)">${tx("br.prev.risk_unanalyzed", { n: s.unanalyzed })}</div>`);
    if (s.missing) rows.push(`<div class="br-line warn" style="margin:4px 0;color:var(--warn,#e0641b)">${tx("br.prev.risk_missing", { n: s.missing })}</div>`);
    if (s.ok) rows.push(`<div class="br-line" style="margin:4px 0">${tx("br.prev.all_good")}</div>`);
    openModal(`<div class="mh">${tx("br.prev.title")}</div><div class="body">${rows.join("")}</div>` +
      `<div class="mf"><button id="brCancel">${tx("common.cancel")}</button><button class="primary" id="brGo">${tx("br.prev.continue")}</button></div>`);
    const c = document.getElementById("brCancel"), g = document.getElementById("brGo");
    if (c) c.onclick = () => (typeof closeModal === "function") ? closeModal() : null;
    if (g) g.onclick = () => { if (typeof closeModal === "function") closeModal(); cont(); };
  }

  // ---------------------------------------------------------------- turn on when the flag is on
  (async function init() {
    try {
      const st = await call("GET", "bridge/state");
      BR.enabled = !!(st && st.enabled);
    } catch (e) { BR.enabled = false; }
    if (BR.enabled && document.querySelector && document.querySelector(".welcome")) fillDetect();
  })();

  if (typeof window !== "undefined") window.__bridgeUI = { BR, fillDetect, showPreview };
})();
