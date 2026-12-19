"use strict";
// LINK EXPORT: players on Ethernet browse and load the SpinList library from this Mac, no USB stick (cratedeck/prolink).
// A header button opens the panel; the dot on it is lit while SpinList is on the link.
(function () {
  const PL = { st: null, timer: 0, open: false, busy: false };
  const btn = document.createElement("button");
  btn.id = "btnLink";
  btn.innerHTML = '<i class="plk-dot"></i>LINK EXPORT';
  btn.title = tx("pl.btn_title");
  const usb = document.getElementById("btnUsb");
  if (usb) usb.parentNode.insertBefore(btn, usb);
  btn.onclick = () => panel();

  async function refresh() {
    try { PL.st = await call("GET", "prolink"); } catch (e) { return; }
    btn.classList.toggle("on", PL.st.state === "on");
    btn.classList.toggle("busy", PL.st.state === "listening" || PL.st.state === "claiming");
    if (PL.open) render();
    clearTimeout(PL.timer);
    if (PL.open || PL.st.running) PL.timer = setTimeout(refresh, PL.open ? 1200 : 5000);
  }
  async function toggle(on) {
    if (PL.busy) return;
    PL.busy = true; render();
    try {
      const sel = document.getElementById("plkIf");
      PL.st = await call("POST", on ? "prolink/start" : "prolink/stop", on && sel && sel.value ? { interface: sel.value } : {});
    } catch (e) { toast(e.message, 7000); }
    PL.busy = false; refresh();
  }
  function panel() {
    PL.open = true;
    openModal(`<div class="plk"><div class="plk-h"><h3>LINK EXPORT</h3><button class="ghost" id="plkClose">${tx("common.done")}</button></div><div id="plkBody"></div></div>`);
    document.getElementById("plkClose").onclick = () => { PL.open = false; closeModal(); };
    const bg = document.getElementById("modalBg");
    const watch = setInterval(() => { if (bg.style.display !== "flex") { PL.open = false; clearInterval(watch); } }, 500);
    render(); refresh();
  }
  const esc2 = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  function render() {
    const body = document.getElementById("plkBody"); if (!body) return;
    const s = PL.st;
    if (!s) { body.innerHTML = '<p class="plk-dim">…</p>'; return; }
    const on = s.running, ifs = s.interfaces || [];
    const label = { on: tx("common.on"), listening: tx("pl.starting_net"), claiming: tx("pl.starting_link"), off: tx("common.off"), error: tx("common.off") }[s.state] || s.state;
    const pick = !on && ifs.length > 1 ? `<label class="plk-row">${tx("pl.network")} <select id="plkIf">${ifs.map(i => `<option value="${esc2(i.name)}">${esc2(i.label)} · ${esc2(i.ip)}</option>`).join("")}</select></label>` : "";
    const players = (s.players || []).filter(p => p.number !== s.number);
    body.innerHTML = `
      <div class="plk-switch"><div><b class="plk-state ${s.state}">${esc2(label)}</b>
        <div class="plk-dim">${on && s.interface ? txh("pl.shows_as", { label: s.interface.label, ip: s.interface.ip, name: s.name }) :
          ifs.length ? txh("pl.uses", { label: ifs[0].label, ip: ifs[0].ip }) : tx("pl.no_wired")}</div></div>
        <button class="${on ? "" : "primary"}" id="plkGo" ${PL.busy || (!on && !ifs.length) ? "disabled" : ""}>${on ? tx("pl.turn_off") : tx("pl.turn_on")}</button></div>
      ${s.error ? `<div class="plk-err">${esc2(txs(s, "error"))}</div>` : ""}
      ${pick}
      ${on ? `<h4>${tx("pl.players")}</h4>${players.length ? `<div class="plk-players">${players.map(p => `<div><b>${esc2(p.name)}</b> <span class="plk-dim">${txh("pl.player_n", { n: p.number, ip: p.ip })}</span>
        <span class="plk-tag ${p.linked ? "ok" : ""}">${p.linked ? tx("pl.linked") : p.mounted ? tx("pl.connecting") : tx("pl.seen")}</span></div>`).join("")}</div>` :
        `<p class="plk-dim">${tx("pl.none_yet")}</p>`}` : ""}
      <h4>${tx("pl.how")}</h4>
      <p class="plk-dim">${tx("pl.how_text")}</p>
      ${(s.log || []).length ? `<details><summary>${tx("pl.activity")}</summary><pre class="plk-log">${esc2(txl(s, "log").slice().reverse().join("\n"))}</pre></details>` : ""}`;
    document.getElementById("plkGo").onclick = () => toggle(!on);
  }
  refresh();
})();
