// Songs and folders dragged in from Finder (or picked with Add music…). The SpinList app window hands over the real file paths:
// spinlistDragOver(x, y) while hovering and spinlistDropPaths(paths, x, y) on drop (x = -1 for the picker).
// Where they land decides what happens: a USB drive adds them to the drive, a playlist adds them to it, anywhere else adds them to the library.
function fdTarget(x, y) {
  if (x < 0) return { kind: "library" };
  const el = document.elementFromPoint(x, y); if (!el) return { kind: "library" };
  const vol = el.closest(".nav[data-vol]"); if (vol) return { kind: "usb", vol: vol.dataset.vol, el: vol };
  const nav = el.closest(".nav[data-view]");
  if (nav) {
    let v; try { v = JSON.parse(nav.dataset.view); } catch (e) { v = {}; }
    if (v.type === "notonstick") return { kind: "usb", vol: v.vol, el: nav };
    const p = v.type === "pl" && S.playlists.find(x => x.id === v.id);
    if (p && !p.is_folder && !p.smart) return { kind: "pl", pl: p, el: nav };
  }
  if (S.view.type === "usb" && el.closest("#grid")) return { kind: "usb", vol: S.view.vol, el: document.getElementById("grid") };
  return { kind: "library" };
}
function fdClear() {
  document.querySelectorAll(".nav.drop").forEach(n => n.classList.remove("drop"));
  const g = document.getElementById("grid"); if (g) g.classList.remove("usbdrop");
  const o = document.getElementById("fdOverlay"); if (o) o.remove();
}
window.spinlistDragOver = (x, y) => {
  fdClear(); if (x < 0) return;
  const t = fdTarget(x, y);
  if (t.kind === "usb") return t.el.id === "grid" ? t.el.classList.add("usbdrop") : t.el.classList.add("drop");
  if (t.kind === "pl") return t.el.classList.add("drop");
  const o = document.createElement("div"); o.id = "fdOverlay";
  o.innerHTML = `<div>${tx("ud.fd.drop_lib")}<small>${tx("ud.fd.drop_usb")}</small></div>`;
  document.body.appendChild(o);
};

async function fdImport(paths) {
  const { job } = await call("POST", "import/paths", { paths });
  const j = await runJob(job, tx("ud.fd.job")); if (j.state !== "done") return null;
  const r = j.result, a = r.analysis;
  if (!r.ids.length) { toast(r.ignored ? tx("ud.fd.no_audio") : tx("ud.fd.nothing"), 5000); await load(); return null; }
  toast(`${r.added ? tx("ud.fd.added", { n: r.added }) : tx("ud.fd.already_in")}${r.already && r.added ? ` · ${tx("ud.fd.n_already", { n: String(r.already) })}` : ""}${a && a.failed ? ` · ${tx("ud.fd.n_failed", { n: fmtN(a.failed) })}` : ""}${r.ignored ? ` · ${tx("ud.fd.n_skipped", { n: String(r.ignored) })}` : ""}`, 5000);
  await load();
  return r.ids;
}

window.spinlistDropPaths = async (paths, x, y) => {
  const t = fdTarget(x, y); fdClear();
  if (!paths || !paths.length) return;
  const ids = await fdImport(paths); if (!ids) return;
  if (t.kind === "usb") return usbAddFlow(t.vol, ids, []);
  if (t.kind === "pl") { await call("POST", `playlists/${t.pl.id}/tracks`, { ids }); toast(tx("ud.fd.added_pl", { n: fmtN(ids.length), name: t.pl.name }), 4000); return load(); }
  S.view = { type: "all" }; S.q = ""; const q = document.getElementById("q"); if (q) q.value = ""; S.sel = new Set(ids); render();   // show what just came in
  const i = S.list.findIndex(t => ids.includes(t.id)); if (i >= 0) document.getElementById("grid").scrollTop = Math.max(0, i * ROW - 120);
};

// In a plain web browser the dropped files have no path, so point people to the app (or Add music… with a typed path).
const fdInApp = !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.spinlist);
if (!fdInApp) {
  const isFiles = e => [...((e.dataTransfer && e.dataTransfer.types) || [])].includes("Files");
  window.addEventListener("dragover", e => { if (isFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", e => { if (isFiles(e)) { e.preventDefault(); toast(tx("ud.fd.web_only"), 5000); } });
}
