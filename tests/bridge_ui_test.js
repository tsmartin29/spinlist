// UI logic test for cratedeck/ui/bridge.js (the user-facing Serato/rekordbox bridge), run in a sandbox with fake
// globals -- no browser needed. Checks: the welcome screen gains an auto-detect banner with a "make a CDJ USB" primary
// action (and a stub card for a detected-only ecosystem); the export flow shows a "what will transfer" preview before
// the real export dialog opens, and Continue hands off to it. Uses the real en.json so the tx() keys must exist.
// Run: node tests/bridge_ui_test.js
const fs = require("fs"), path = require("path"), vm = require("vm");
const UI = path.join(__dirname, "..", "cratedeck", "ui");
const en = JSON.parse(fs.readFileSync(path.join(UI, "lang", "en.json"), "utf8"));
let ok = 0, fail = 0;
const check = (name, cond, extra) => { if (cond) ok++; else { fail++; console.log("FAIL:", name, extra !== undefined ? JSON.stringify(extra) : ""); } };
const tick = () => new Promise(r => setImmediate(r));

// ---- fake DOM: elements are created for any id="..." that appears in assigned innerHTML
const els = {};
function mkEl(id) {
  return { id, _html: "", onclick: null, set innerHTML(v) { this._html = v; regIds(v); }, get innerHTML() { return this._html; } };
}
function regIds(html) { const re = /id="([^"]+)"/g; let m; while ((m = re.exec(html))) els[m[1]] = els[m[1]] || mkEl(m[1]); }
els.brDetect = mkEl("brDetect");                      // welcome host exists before fillDetect runs

// ---- fake i18n using the real tables (so a missing key would blow up here too)
function tx(key, vars) {
  let v = en[key]; if (v && typeof v === "object") v = v.other || v["1"] || Object.values(v)[0];
  if (v == null) { throw new Error("missing en key: " + key); }
  return String(v).replace(/\{(\w+)\}/g, (m, k) => (vars && k in vars) ? vars[k] : m);
}

// ---- fakes + spies
const spy = () => { const f = (...a) => { f.calls.push(a); return f.ret; }; f.calls = []; return f; };
let modalHTML = "";
const seratoImport = spy(), importRb = spy();
const baseWelcome = () => `<div class="cards"></div>`;
const baseWire = spy();
const baseOpenUsb = spy();
const call = async (method, p, body) => {
  if (method === "GET" && p === "bridge/state") return { enabled: true };
  if (method === "GET" && p === "bridge/detect") return {
    enabled: true, recognised: true,
    primary: { ecosystem: "serato", label: "Serato DJ", reads: true, maps: ["crates", "hot cues"] },
    found: [{ ecosystem: "serato", label: "Serato DJ", reads: true, maps: ["crates"] },
            { ecosystem: "traktor", label: "Traktor", reads: false, maps: ["hot cues"] }],
  };
  if (method === "POST" && p === "bridge/export-preview") return {
    enabled: true, summary: { tracks: 3, ready: 2, unanalyzed: 1, missing: 0, cues_transfer: 4, cues_at_risk: 1, ok: false },
    at_risk: [{ id: 9, title: "Raw", reason: "unanalyzed", cues: 1 }],
  };
  return {};
};

const sandbox = {
  console, setImmediate, Promise,
  document: { getElementById: id => els[id] || null, querySelector: sel => (sel === ".welcome" ? null : null) },
  welcome: baseWelcome, wireWelcome: baseWire, openUsb: baseOpenUsb,
  call, tx, txh: tx, openModal: h => { modalHTML = h; regIds(h); }, closeModal: spy(),
  seratoImport, importRb,
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(UI, "bridge.js"), "utf8"), sandbox, { filename: "bridge.js" });

(async () => {
  await tick();                                        // let init() resolve bridge/state
  check("enabled after state()", sandbox.window.__bridgeUI.BR.enabled === true);

  // welcome() now carries the detect host, and still includes the base cards
  const w = sandbox.welcome();
  check("welcome has the detect host", /id="brDetect"/.test(w), w);
  check("welcome still renders the base cards", /class="cards"/.test(w), w);

  // wireWelcome() runs the base wiring AND fills the detect banner
  sandbox.wireWelcome();
  check("base wireWelcome still called", baseWire.calls.length === 1);
  await tick(); await tick();
  const banner = els.brDetect.innerHTML;
  check("banner: 'We found your Serato DJ library'", banner.includes("We found your Serato DJ library"), banner);
  check("banner: a primary 'Make a CDJ USB' button", /id="brMake"/.test(banner) && banner.includes("Make a CDJ USB"), banner);
  check("banner: a stub card for the detected-only Traktor", banner.includes("Traktor detected"), banner);
  // clicking the primary imports the detected (Serato) library
  els.brMake.onclick();
  check("primary action imports the detected Serato library", seratoImport.calls.length === 1 && importRb.calls.length === 0);

  // export flow: the preview comes up before the real export dialog
  await sandbox.openUsb("/Volumes/USB", [1, 2], [10, 11]);
  await tick();
  check("export: preview modal titled 'What will transfer'", modalHTML.includes("What will transfer"), modalHTML);
  check("export: preview shows the ready count (2 tracks)", modalHTML.includes("2 tracks"), modalHTML);
  check("export: preview flags the unanalyzed risk", modalHTML.includes("won't transfer"), modalHTML);
  check("export: the real export dialog has NOT opened yet", baseOpenUsb.calls.length === 0);
  check("export: a Continue button is offered", /id="brGo"/.test(modalHTML));
  // Continue hands off to the real export dialog with the same args
  els.brGo.onclick();
  await tick();
  check("export: Continue opens the real dialog with the same args", baseOpenUsb.calls.length === 1
    && JSON.stringify(baseOpenUsb.calls[0]) === JSON.stringify(["/Volumes/USB", [1, 2], [10, 11]]), baseOpenUsb.calls);

  console.log(`bridge UI tests: ${ok} ok, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})();
