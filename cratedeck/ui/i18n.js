// SpinList i18n layer (19 Oct 2026). Loaded first, before app.js. Plain script in the browser; also `require()`-able in Node for the tests.
//
//   tx("key", {name: "x"})       text for a key, "{name}" slots filled verbatim. English is the fallback for any key a language lacks.
//   tx("key", {n: 3})            a plural entry ({"one": "...", "other": "...", "0": "..."}) is chosen by vars.n; "{n}" is then shown with fmtN.
//   txh("key", {name: "<b>"})    like tx() but every var is HTML-escaped (except names ending in _html) -- use when the result goes into innerHTML.
//   txs(obj, "message")          text of a message from the engine: translates obj.message_code/message_params if present, else obj.message as-is.
//   txl(obj, "warnings")         the same for a list of messages (obj.warnings_msgs[i] = {code, params}).
//   txc("export.done", p, fb)    translate engine message code (key "msg.<code>"), fb = English fallback text.
//   I18N.nf(n, opts) / I18N.date(d, opts) / I18N.dateTime(d, opts) / I18N.list(arr): locale-aware formatting.
//   I18N.setPref("auto"|"en"|"es"|"nl"|"it"): save the choice and reload the window (no app restart needed).
//
// Strings live in lang/en.json and lang/es.json (flat "screen.name": text). es.json may use {@term} (see "@terms" in es.json and GLOSSARY_es.md).
(function (root) {
  "use strict";
  const SUPPORTED = ["en", "es", "nl", "it"];
  const LOCALE = { en: "en-US", es: "es-419", nl: "nl-NL", it: "it-IT" };          // en-US keeps every English number/date exactly as it was before this layer existed
  const I = { SUPPORTED, tables: { en: {}, es: {}, nl: {}, it: {} }, pref: "auto", lang: "en", locale: "en-US", missing: new Set() };

  // ---- which language: the saved choice, else the system's (es-* -> Spanish, nl-* -> Dutch, it-* -> Italian)
  function resolve(pref, navLangs) {
    if (SUPPORTED.includes(pref)) return pref;
    for (const l of navLangs || []) {
      const b = String(l || "").toLowerCase().split(/[-_]/)[0];
      if (SUPPORTED.includes(b)) return b;
    }
    return "en";
  }
  I.resolve = resolve;

  // ---- tables
  function expandTerms(table) {
    const terms = table["@terms"]; if (!terms) return table;
    const out = {};
    const sub = s => s.replace(/\{@([A-Za-z_]+)\}/g, (m, k) => {
      const cap = /^[A-Z]/.test(k), v = terms[k.charAt(0).toLowerCase() + k.slice(1)];
      return v == null ? m : (cap ? v.charAt(0).toUpperCase() + v.slice(1) : v);
    });
    for (const [k, v] of Object.entries(table)) {
      if (k === "@terms") { out[k] = v; continue; }
      out[k] = typeof v === "string" ? sub(v) : Object.fromEntries(Object.entries(v).map(([c, s]) => [c, sub(s)]));
    }
    return out;
  }
  I.load = (lang, table) => { I.tables[lang] = expandTerms(table || {}); };
  function fetchJson(url) {                                  // synchronous on purpose: the tables must exist before app.js's first line runs
    try { const x = new XMLHttpRequest(); x.open("GET", url, false); x.send(); if (x.status === 200) return JSON.parse(x.responseText); } catch (e) { }
    return {};
  }
  I.setLang = lang => {
    I.lang = SUPPORTED.includes(lang) ? lang : "en"; I.locale = LOCALE[I.lang];
    if (root.document && root.document.documentElement) root.document.documentElement.lang = I.lang;
    try { I._nf = {}; } catch (e) { }
  };

  // ---- lookup + formatting
  function plural(lang, n) { try { return new Intl.PluralRules(LOCALE[lang] || "en-US").select(Number(n)); } catch (e) { return Number(n) === 1 ? "one" : "other"; } }
  function lookup(key) {
    const own = I.tables[I.lang];
    if (own && Object.prototype.hasOwnProperty.call(own, key)) return [own[key], I.lang];
    const en = I.tables.en;
    if (en && Object.prototype.hasOwnProperty.call(en, key)) return [en[key], "en"];
    return null;
  }
  function fill(s, vars, isPlural) {
    return String(s).replace(/\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (m, name) => {
      if (m === "{{") return "{"; if (m === "}}") return "}";
      if (vars && Object.prototype.hasOwnProperty.call(vars, name) && vars[name] != null) {
        if (isPlural && /^n\d*$/.test(name) && typeof vars[name] === "number") return nf(vars[name]);          // n, n2, n3...: a count shown with separators
        return String(vars[name]);
      }
      return m;
    });
  }
  function t(key, vars) {
    const hit = lookup(key);
    if (!hit) { I.missing.add(key); return key; }
    let [v, from] = hit, isPlural = false;
    if (v && typeof v === "object") {
      isPlural = true;
      const n = vars && vars.n;
      const exact = n != null && Object.prototype.hasOwnProperty.call(v, String(n)) ? v[String(n)] : undefined;
      v = exact !== undefined ? exact : (n == null ? (v.other ?? v.one) : (v[plural(from, n)] ?? v.other ?? v.one));
      if (v == null) return key;
    }
    return fill(v, vars, isPlural);
  }
  const escHtml = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function th(key, vars) {
    const safe = {};
    for (const [k, v] of Object.entries(vars || {})) safe[k] = (/_html$/.test(k) || typeof v === "number") ? v : escHtml(v);
    return t(key, safe);
  }
  I.has = key => !!lookup(key);

  // ---- messages from the engine: {x, x_code, x_params}; the English text in x is always there as the fallback
  function tcode(code, params, fallback) {
    const k = "msg." + code;
    return code && lookup(k) ? t(k, params || {}) : (fallback == null ? "" : fallback);
  }
  // an unexpected error arrives as "ValueError: text" (field_prefix = "ValueError: "): English keeps the prefix as it always was, other languages drop it
  const ts = (o, field = "message") => !o ? "" : (o[field + "_code"] ? (I.lang === "en" ? (o[field + "_prefix"] || "") : "") + tcode(o[field + "_code"], o[field + "_params"], o[field]) : (o[field] == null ? "" : o[field]));
  const tsl = (o, field) => ((o && o[field]) || []).map((x, i) => { const m = (o[field + "_msgs"] || [])[i]; return m && m.code ? tcode(m.code, m.params, x) : x; });

  // ---- numbers, dates, lists (always in the chosen locale)
  function nf(n, opts) {
    if (n == null || n === "" || isNaN(n)) return String(n ?? "");
    const key = JSON.stringify(opts || {});
    I._nf = I._nf || {};
    return (I._nf[key] = I._nf[key] || new Intl.NumberFormat(I.locale, opts || { maximumFractionDigits: 2 })).format(Number(n));
  }
  const asDate = d => d instanceof Date ? d : new Date(typeof d === "number" && d < 1e11 ? d * 1000 : d);   // seconds or ms or ISO text
  I.nf = nf;
  I.date = (d, opts) => { const x = asDate(d); return isNaN(x) ? "" : x.toLocaleDateString(I.locale, opts || { year: "numeric", month: "short", day: "numeric" }); };
  I.dateTime = (d, opts) => { const x = asDate(d); return isNaN(x) ? "" : x.toLocaleString(I.locale, opts); };
  I.time = (d, opts) => { const x = asDate(d); return isNaN(x) ? "" : x.toLocaleTimeString(I.locale, opts); };
  I.list = (arr, type = "conjunction") => { try { return new Intl.ListFormat(I.locale, { style: "long", type }).format(arr); } catch (e) { return arr.join(", "); } };

  // ---- static HTML: data-i18n="key" (text), data-i18n-html, data-i18n-title, data-i18n-placeholder, data-i18n-aria-label
  I.apply = function (rootEl) {
    const r = rootEl || (root.document && root.document); if (!r || !r.querySelectorAll) return;
    r.querySelectorAll("[data-i18n]").forEach(e => { e.textContent = t(e.dataset.i18n); });
    r.querySelectorAll("[data-i18n-html]").forEach(e => { e.innerHTML = t(e.dataset.i18nHtml); });
    for (const [attr, ds] of [["title", "i18nTitle"], ["placeholder", "i18nPlaceholder"], ["aria-label", "i18nAriaLabel"]])
      r.querySelectorAll("[data-i18n-" + attr + "]").forEach(e => e.setAttribute(attr, t(e.dataset[ds])));
  };

  // ---- the language setting (Preferences > Language). Stored like every other window preference (bp_* in localStorage; the backup carries it).
  const LS = "bp_lang";
  I.getPref = () => { try { const p = root.localStorage.getItem(LS); return SUPPORTED.includes(p) ? p : "auto"; } catch (e) { return "auto"; } };
  const tellShell = pref => { try { root.webkit.messageHandlers.spinlist.postMessage({ op: "lang", lang: pref }); } catch (e) { } };   // the Mac app's own menus and dialogs follow
  I.setPref = pref => {
    try { if (pref === "auto") root.localStorage.removeItem(LS); else root.localStorage.setItem(LS, pref); } catch (e) { }
    tellShell(pref);
    if (root.location) root.location.reload();            // the whole window redraws in the new language; the engine keeps running
  };
  I.options = () => [["auto", t("lang.auto")], ["en", t("lang.en")], ["es", t("lang.es")], ["nl", t("lang.nl")], ["it", t("lang.it")]];
  I.pickerHtml = (id = "langSel") => `<select id="${id}">${I.options().map(([v, l]) => `<option value="${v}"${v === I.pref ? " selected" : ""}>${escHtml(l)}</option>`).join("")}</select>`;
  I.bindPicker = (id = "langSel") => { const s = root.document && root.document.getElementById(id); if (s) s.onchange = () => I.setPref(s.value); };

  // ---- boot (browser only): a ?lang=es in the address (or #lang=es) picks the language for this window and is remembered
  if (root.document && typeof XMLHttpRequest !== "undefined") {
    let q = null;
    try { q = (/[?&#]lang=(auto|en|es|nl|it)\b/.exec(root.location.search + "&" + root.location.hash.replace("#", "&")) || [])[1]; } catch (e) { }
    if (q) { try { if (q === "auto") root.localStorage.removeItem(LS); else root.localStorage.setItem(LS, q); } catch (e) { } }
    I.pref = I.getPref();
    I.setLang(resolve(I.pref, (root.navigator && (root.navigator.languages || [root.navigator.language])) || []));
    tellShell(I.pref);
    I.load("en", fetchJson("/static/lang/en.json"));
    if (I.lang !== "en") I.load(I.lang, fetchJson("/static/lang/" + I.lang + ".json"));
  }

  Object.assign(I, { t, th, ts, tsl, tcode });
  root.I18N = I; root.tx = t; root.txh = th; root.txs = ts; root.txl = tsl; root.txc = tcode;   // not t/th/ts: the app uses those as variable names (t = a track)
  if (typeof module !== "undefined" && module.exports) module.exports = I;
})(typeof window !== "undefined" ? window : globalThis);
