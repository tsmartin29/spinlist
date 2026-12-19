// Sidebar: every section header (Library, Playlists, USB, Tools ...) collapses, hiding everything underneath it. Remembered between sessions.
const SBC = new Set(); try { JSON.parse(localStorage.getItem("bp_side_collapsed") || "[]").forEach(x => SBC.add(x)); } catch (e) { }
// The collapsed sections are remembered under their English names, whatever the language, so switching language keeps the choice.
const SB_EN = { library: "Library", playlists: "Playlists", tags: "Tags", usb: "USB drives", tools: "Tools", account: "Account" };
function sbCanon(name) { for (const id in SB_EN) if (name === SB_EN[id] || name === tx("sb.section." + id)) return SB_EN[id]; return name; }
function sbEnhance() {
  const side = document.getElementById("side"); if (!side) return;
  const kids = [...side.children]; let group = null;
  for (const el of kids) {
    if (el.tagName === "H4") {
      const name = el.firstChild && el.firstChild.nodeType === 3 ? el.firstChild.textContent.trim() : el.textContent.trim().split("\n")[0].replace(/[⚙+]/g, "").trim();
      const key = el.dataset.sbid || sbCanon(name);
      el.dataset.sb = key; el.classList.toggle("collapsed", SBC.has(key)); el.title = tx(SBC.has(key) ? "sb.show" : "sb.hide", { name }); group = key;
    } else { el.classList.toggle("sbhid", !!group && SBC.has(group)); }
  }
}
document.getElementById("side").addEventListener("click", e => {
  const h = e.target.closest("h4"); if (!h || e.target.closest("button")) return;
  const name = h.dataset.sb; if (!name) return;
  SBC.has(name) ? SBC.delete(name) : SBC.add(name); try { localStorage.setItem("bp_side_collapsed", JSON.stringify([...SBC])); } catch (er) { }
  sbEnhance();
});
new MutationObserver(() => sbEnhance()).observe(document.getElementById("side"), { childList: true });
sbEnhance();
