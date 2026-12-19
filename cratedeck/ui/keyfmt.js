// Key notation: the library stores Camelot (8A); the display can be Camelot or standard (Am, F#m, Db). Toggle in the header.
const KSTD = { "1A": "G#m", "2A": "Ebm", "3A": "Bbm", "4A": "Fm", "5A": "Cm", "6A": "Gm", "7A": "Dm", "8A": "Am", "9A": "Em", "10A": "Bm", "11A": "F#m", "12A": "C#m",
  "1B": "B", "2B": "F#", "3B": "Db", "4B": "Ab", "5B": "Eb", "6B": "Bb", "7B": "F", "8B": "C", "9B": "G", "10B": "D", "11B": "A", "12B": "E" };
const KCAM = {}; Object.entries(KSTD).forEach(([c, n]) => KCAM[n.toLowerCase()] = c);
Object.assign(KCAM, { "d#m": "2A", "a#m": "3A", "g#": "4B", "db": "3B", "c#": "3B", "d#": "5B", "a#": "6B", "gb": "2B", "abm": "1A", "dbm": "12A", "gbm": "11A", "bbm": "3A" });
let KEYMODE = "camelot"; try { KEYMODE = localStorage.getItem("bp_keymode") === "standard" ? "standard" : "camelot"; } catch (e) { }
const kstd = k => k ? (KSTD[String(k).toUpperCase()] || k) : "";
const kfmt = k => !k ? "" : KEYMODE === "standard" ? kstd(k) : k;
const kalt = k => !k ? "" : KEYMODE === "standard" ? k : kstd(k);        // the other notation, for tooltips
function toCam(s) {                                                     // "8A", "Am", "f#m", "Db" -> "8A"
  s = String(s || "").trim().replace("♯", "#").replace("♭", "b"); if (!s) return null;
  if (/^(1[0-2]|[1-9])[ab]$/i.test(s)) return s.toUpperCase();
  return KCAM[s.toLowerCase()] || null;
}
const kbtn = document.createElement("button"); kbtn.id = "btnKey"; kbtn.title = tx("kf.tip");
const kupd = () => { kbtn.innerHTML = tx("kf.btn_html", { ex: KEYMODE === "camelot" ? "8A" : "Am" }); };
kupd(); document.querySelector("header").insertBefore(kbtn, document.getElementById("btnUsb"));
kbtn.onclick = () => {
  KEYMODE = KEYMODE === "camelot" ? "standard" : "camelot"; try { localStorage.setItem("bp_keymode", KEYMODE); } catch (e) { }
  kupd(); if (typeof render === "function" && S.tracks.length) { render(); renderDock(); }
  toast(KEYMODE === "standard" ? tx("kf.toast_std") : tx("kf.toast_cam"));
};
document.addEventListener("keydown", e => { if (e.key.toLowerCase() === "k" && !e.metaKey && !e.ctrlKey && !e.altKey && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && document.getElementById("modalBg").style.display !== "flex") { e.preventDefault(); kbtn.click(); } });
