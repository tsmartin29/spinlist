// Folder picker + automatic missing-file search, in the real UI (headless Chrome over DevTools) against a throwaway engine.
// Usage: python tests/folder_picker_ui_server.py TEMP_DIR   (prints PORT and EXTRA), then
//        node tests/folder_picker_ui_test.js <chrome> http://127.0.0.1:PORT/ <EXTRA: the dir with the one file the auto-search cannot see>
// A stand-in for the Mac app's message handler answers {op:"pickFolder"} exactly like main.swift does (spinlistFolderPicked(id, paths)).
const cp = require("child_process"), http = require("http"), os = require("os"), fs = require("fs"), path = require("path");
const [chrome, base, extra] = process.argv.slice(2);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const getJson = (u, method = "GET") => new Promise((res, rej) => { const q = http.request(u, { method }, r => { let d = ""; r.on("data", c => d += c); r.on("end", () => { try { res(JSON.parse(d)); } catch (e) { rej(e); } }); }); q.on("error", rej); q.end(); });
let fails = 0; const ok = (c, m) => { if (!c) { fails++; console.log("FAIL:", m); } else console.log("ok:", m); };
const STUB = `(() => { window.__msgs = []; window.__answer = []; window.webkit = { messageHandlers: { spinlist: { postMessage: m => { window.__msgs.push(m); if (m.op === "pickFolder") setTimeout(() => window.spinlistFolderPicked(m.id, window.__answer), 30); } } } }; })()`;
const PLAIN = `(() => { window.__prompts = []; window.prompt = (t, d) => { window.__prompts.push(t); return window.__promptAnswer || null; }; })()`;
async function page(port, init) {
  const tgt = await getJson(`http://127.0.0.1:${port}/json/new?about:blank`, "PUT");
  const ws = new WebSocket(tgt.webSocketDebuggerUrl); await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  let id = 0; const pend = new Map();
  ws.onmessage = ev => { const m = JSON.parse(ev.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  const send = (method, params = {}) => new Promise(r => { const n = ++id; pend.set(n, r); ws.send(JSON.stringify({ id: n, method, params })); });
  const ev = async e => { const r = await send("Runtime.evaluate", { expression: e, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result.result.value; };
  await send("Page.enable"); await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1500, height: 950, deviceScaleFactor: 1, mobile: false });
  await send("Page.addScriptToEvaluateOnNewDocument", { source: init });
  await send("Page.navigate", { url: base });
  for (let k = 0; k < 100; k++) { await sleep(150); try { if (await ev("document.readyState === 'complete' && typeof S !== 'undefined' && !!S.version")) break; } catch (e) { } }
  return { ev, close: () => ws.close() };
}
const until = async (ev, expr, ms = 60000) => { const t = Date.now(); while (Date.now() - t < ms) { try { const v = await ev(expr); if (v) return v; } catch (e) { } await sleep(300); } return null; };
(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sl_chrome_")), port = 9700 + Math.floor(Math.random() * 200);
  const proc = cp.spawn(chrome, ["--headless=new", "--remote-debugging-port=" + port, "--user-data-dir=" + dir, "--no-first-run", "--disable-gpu", "about:blank"], { stdio: "ignore" });
  try {
    for (let i = 0; i < 60; i++) { try { await getJson(`http://127.0.0.1:${port}/json/version`); break; } catch (e) { await sleep(250); } }
    // ---- Mac-app behaviour (stand-in bridge)
    let p = await page(port, STUB);
    const txt = await until(p.ev, `(document.querySelector("#modal")||{}).innerText && document.querySelector("#modalBg").style.display==="flex" ? document.querySelector("#modal").innerText : ""`);
    ok(txt && /Found 3 of 5\. 2 still missing\./.test(txt), "automatic search first: " + JSON.stringify(txt));
    ok(txt && /Looked in: .*Music/.test(txt), "summary says where it looked");
    ok(await p.ev(`window.__msgs.filter(m => m.op === "pickFolder").length === 0`), "no picker opened before the search finished");
    await p.ev(`window.__answer = [${JSON.stringify(extra)}]; document.querySelector("#rlPick").click(); 1`);
    const m1 = await until(p.ev, `window.__msgs.find(m => m.op === "pickFolder" && m.purpose === "relink")`);
    ok(m1 && m1.title === "Choose the drive or folder to search" && m1.multiple === true && m1.button === "Choose", "relink asks the native panel: " + JSON.stringify(m1));
    ok(await until(p.ev, `S.tracks.filter(t => t.missing).length === 1`), "after choosing the folder only the unfindable file is still missing");
    // backup folder: text field kept, Choose… button fills it
    await p.ev(`document.querySelector("#modalBg").style.display = "none"; backupModal(); 1`);
    ok(await until(p.ev, `document.querySelector('[data-choose-for="xpFolder"]')`, 8000), "backup folder has a Choose… button next to the field");
    await p.ev(`window.__answer = ["/Volumes/BACKUPS/SpinList"]; document.querySelector('[data-choose-for="xpFolder"]').click(); 1`);
    ok(await until(p.ev, `document.querySelector("#xpFolder").value === "/Volumes/BACKUPS/SpinList"`, 8000), "chosen folder lands in the backup field");
    ok(await p.ev(`window.__msgs.some(m => m.purpose === "backup" && m.title === "Choose the backup folder")`), "backup panel title");
    ok(await p.ev(`chooseBtn("stDir", "stems").includes('data-purpose="stems"')`), "stems folder gets the same button");
    // Serato locate + add folder go through the same helper
    await p.ev(`window.__answer = ["/Volumes/MUSIC"]; 1`);
    ok(JSON.stringify(await p.ev(`pickFolders({ purpose: "serato", fallback: "se.miss.prompt" })`)) === '["/Volumes/MUSIC"]', "Serato locate returns the panel's folder");
    ok(await p.ev(`window.__msgs.some(m => m.purpose === "serato" && /on now/.test(m.title))`), "Serato panel title");
    // ---- the search cannot finish (22 Oct 2026: the library was locked by the background pass): a plain message and a retry, never an eternal "Relinking 0/31"
    await p.ev(`document.querySelector("#modalBg").style.display = "none"; window.__real = call; window.__mode = "busy";
      call = async (m, u, b) => { if (u === "relink" && window.__mode !== "real") return { job: "x" };
        if (u === "jobs/x") { if (window.__mode === "down") throw new Error("Failed to fetch");
          return { state: "error", retry: true, done: 0, total: 31, message: "SpinList is busy saving other work, so this could not finish. Nothing was lost. Try again in a minute.", message_code: "job.db_busy", message_params: {} }; }
        return window.__real(m, u, b); }; autoRelink(true); 1`);
    const bt = await until(p.ev, `document.querySelector("#rfAgain") ? document.querySelector("#modal").innerText : ""`, 10000);
    ok(bt && /busy saving other work/.test(bt) && /Try again/.test(bt) && !/locked|OperationalError/.test(bt), "a busy library gives a plain message with Try again: " + JSON.stringify(bt));
    ok(await until(p.ev, `document.querySelector("#job").style.display === "none"`, 12000), "the progress bar goes away after the failure");
    await p.ev(`window.__mode = "down"; document.querySelector("#rfAgain").click(); 1`);              // Try again; this time the engine stops answering
    const dt = await until(p.ev, `document.querySelector("#rfAgain") ? document.querySelector("#modal").innerText : ""`, 10000);
    ok(dt && /Failed to fetch/.test(dt), "an engine that stops answering also ends in a message with Try again: " + JSON.stringify(dt));
    ok(await p.ev(`document.querySelector("#job").style.display === "none"`), "the progress bar is not left on screen");
    await p.ev(`window.__mode = "real"; document.querySelector("#rfAgain").click(); 1`);              // Try again, the library is free now
    const rt = await until(p.ev, `document.querySelector("#rlPick") ? document.querySelector("#modal").innerText : ""`, 20000);
    ok(rt && /Found 0 of 1\. 1 still missing\./.test(rt), "Try again runs the real search and ends in the summary: " + JSON.stringify(rt));
    await p.ev(`call = window.__real; document.querySelector("#modalBg").style.display = "none"; 1`);
    p.close();
    // ---- plain browser: prompt fallback with the paste hint, no Choose button
    p = await page(port, PLAIN);
    await sleep(500);
    await p.ev(`window.__promptAnswer = "/tmp/x, /tmp/y"; 1`);
    const got = await p.ev(`pickFolders({ purpose: "relink", multiple: true, fallback: "app.relink.prompt" })`);
    ok(JSON.stringify(got) === '["/tmp/x","/tmp/y"]', "browser fallback splits pasted paths: " + JSON.stringify(got));
    ok(await p.ev(`window.__prompts[0].includes("paste the folder path")`), "browser fallback shows the paste hint");
    ok(await p.ev(`chooseBtn("xpFolder", "backup") === ""`), "no Choose… button where there is no native picker");
    p.close();
  } catch (e) { fails++; console.log("ERROR", e.stack || e); }
  proc.kill(); try { fs.rmSync(dir, { recursive: true, force: true }); } catch (e) { }
  console.log(fails ? `${fails} FAILED` : "folder picker UI: all OK"); process.exit(fails ? 1 : 0);
})();
