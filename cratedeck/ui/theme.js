// Theme: Auto (follows macOS), Light, or Dark. The header button cycles through them; the choice is remembered.
const THEMES = ["auto", "light", "dark"], THEME_LABEL = { auto: "◐ " + tx("th.label.auto"), light: "☀ " + tx("th.label.light"), dark: "☾ " + tx("th.label.dark") };
let THEME = "auto"; try { const t = localStorage.getItem("bp_theme"); if (THEMES.includes(t)) THEME = t; } catch (e) { }
const themeMQ = window.matchMedia ? matchMedia("(prefers-color-scheme: light)") : null;
function applyTheme() {
  const eff = THEME === "auto" ? (themeMQ && themeMQ.matches ? "light" : "dark") : THEME;
  document.documentElement.dataset.theme = eff;
  const b = document.getElementById("btnTheme"); if (b) { b.textContent = THEME_LABEL[THEME]; b.title = tx("th.tip", { mode: tx("th.mode." + THEME) }); }
  if (typeof WV !== "undefined") { WV.cache = null; WV.dirty = true; }
}
if (themeMQ) themeMQ.addEventListener ? themeMQ.addEventListener("change", () => { if (THEME === "auto") applyTheme(); }) : null;
const tbtn = document.createElement("button"); tbtn.id = "btnTheme";
document.querySelector("header").insertBefore(tbtn, document.getElementById("btnKey") || document.getElementById("btnBrowser") || document.getElementById("btnUsb"));
tbtn.onclick = () => { THEME = THEMES[(THEMES.indexOf(THEME) + 1) % THEMES.length]; try { localStorage.setItem("bp_theme", THEME); } catch (e) { } applyTheme(); toast(tx("th.toast", { name: THEME_LABEL[THEME].slice(2) }), 1600); };
applyTheme();
