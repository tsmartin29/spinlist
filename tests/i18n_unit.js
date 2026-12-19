// Unit tests for cratedeck/ui/i18n.js (node tests/i18n_unit.js). Exits non-zero on the first failure.
const assert = require("assert");
const path = require("path");
const I = require(path.join(__dirname, "..", "cratedeck", "ui", "i18n.js"));
let n = 0;
const T = (name, fn) => { try { fn(); n++; } catch (e) { console.error("FAIL:", name, "\n ", e.message); process.exitCode = 1; } };

I.load("en", { "a.plain": "Hello", "a.vars": "Hi {name}, you have {c} items", "a.html": "<b>{x}</b> {y_html}", "a.braces": "Use {{name}} like this",
  "a.plural": { "one": "{n} track", "other": "{n} tracks", "0": "No tracks" }, "a.only_en": "Only English", "a.quirk": { "other": "{n} tracks" } });
I.load("es", { "@terms": { "track": "tema", "tracks": "temas", "key_short": "Key" },
  "a.plain": "Hola", "a.vars": "Hola {name}, tienes {c} elementos", "a.plural": { "one": "{n} {@track}", "other": "{n} {@tracks}" }, "a.term": "{@Tracks} y {@key_short}", "a.quirk": { "one": "{n} {@track}", "other": "{n} {@tracks}" } });

T("english plain and vars", () => { I.setLang("en"); assert.equal(I.t("a.plain"), "Hello"); assert.equal(I.t("a.vars", { name: "Z", c: 3 }), "Hi Z, you have 3 items"); });
T("missing var stays as a slot", () => { I.setLang("en"); assert.equal(I.t("a.vars", { name: "Z" }), "Hi Z, you have {c} items"); });
T("literal braces", () => { I.setLang("en"); assert.equal(I.t("a.braces"), "Use {name} like this"); });
T("spanish uses its own text", () => { I.setLang("es"); assert.equal(I.t("a.plain"), "Hola"); assert.equal(I.t("a.vars", { name: "Z", c: 3 }), "Hola Z, tienes 3 elementos"); });
T("a key missing in Spanish falls back to English", () => { I.setLang("es"); assert.equal(I.t("a.only_en"), "Only English"); });
T("a key missing everywhere returns the key and is recorded", () => { I.setLang("es"); assert.equal(I.t("no.such.key"), "no.such.key"); assert.ok(I.missing.has("no.such.key")); });
T("english plurals", () => { I.setLang("en"); assert.equal(I.t("a.plural", { n: 1 }), "1 track"); assert.equal(I.t("a.plural", { n: 2 }), "2 tracks"); assert.equal(I.t("a.plural", { n: 0 }), "No tracks"); assert.equal(I.t("a.plural", { n: 2817 }), "2,817 tracks"); });
T("a plural with only 'other' keeps the English quirk (1 tracks)", () => { I.setLang("en"); assert.equal(I.t("a.quirk", { n: 1 }), "1 tracks"); });
T("spanish plurals and terms", () => { I.setLang("es"); assert.equal(I.t("a.plural", { n: 1 }), "1 tema"); assert.equal(I.t("a.plural", { n: 5 }), "5 temas"); assert.equal(I.t("a.plural", { n: 1204 }), "1,204 temas"); assert.equal(I.t("a.quirk", { n: 1 }), "1 tema"); });
T("capitalised term", () => { I.setLang("es"); assert.equal(I.t("a.term"), "Temas y Key"); });
T("an english plural falls back using English rules", () => { I.setLang("es"); I.load("en", Object.assign({}, I.tables.en, { "b.only_en_plural": { "one": "{n} file", "other": "{n} files" } })); assert.equal(I.t("b.only_en_plural", { n: 1 }), "1 file"); assert.equal(I.t("b.only_en_plural", { n: 4 }), "4 files"); });
T("th escapes vars except *_html and numbers", () => { I.setLang("en"); assert.equal(I.th("a.html", { x: "<i>&", y_html: "<u>" }), "<b>&lt;i&gt;&amp;</b> <u>"); });
T("engine message with a code is translated, without a code the English text stays", () => {
  I.load("en", Object.assign({}, I.tables.en, { "msg.x.done": { "one": "Wrote {n} file", "other": "Wrote {n} files" } }));
  I.load("es", Object.assign({}, I.tables.es, { "msg.x.done": { "one": "Se escribió {n} archivo", "other": "Se escribieron {n} archivos" } }));
  I.setLang("es");
  assert.equal(I.ts({ message: "Wrote 3 files", message_code: "x.done", message_params: { n: 3 } }, "message"), "Se escribieron 3 archivos");
  assert.equal(I.ts({ message: "Plain text" }, "message"), "Plain text");
  assert.equal(I.ts({ message: "Old code", message_code: "unknown.code" }, "message"), "Old code");
  I.setLang("en");
  assert.equal(I.ts({ message: "Wrote 1 file", message_code: "x.done", message_params: { n: 1 } }, "message"), "Wrote 1 file");
  I.setLang("es");
  assert.deepEqual(I.tsl({ w: ["a b", "plain"], w_msgs: [{ code: "x.done", params: { n: 1 } }, {}] }, "w"), ["Se escribió 1 archivo", "plain"]);
  assert.deepEqual(I.tsl({ w: ["only"] }, "w"), ["only"]);
  assert.equal(I.tcode("nope", {}, "fallback"), "fallback");
});
T("system language picks Spanish for any es-*", () => { for (const l of ["es", "es-MX", "es-419", "es_AR", "ES-us"]) assert.equal(I.resolve("auto", [l, "en"]), "es"); assert.equal(I.resolve("auto", ["en-US", "es"]), "en"); assert.equal(I.resolve("auto", ["fr-FR", "es-ES"]), "es"); assert.equal(I.resolve("auto", ["fr"]), "en"); assert.equal(I.resolve("auto", []), "en"); });
T("a saved choice wins over the system language", () => { assert.equal(I.resolve("en", ["es-MX"]), "en"); assert.equal(I.resolve("es", ["en-US"]), "es"); });
T("numbers and dates follow the chosen language", () => {
  I.setLang("en"); assert.equal(I.nf(1234567.891), "1,234,567.89"); assert.equal(I.nf(2817), "2,817"); assert.equal(I.nf(""), ""); assert.equal(I.nf(null), "");
  assert.equal(I.date("2026-10-19T12:00:00"), "Oct 19, 2026");
  I.setLang("es"); assert.equal(I.nf(2817), "2,817"); assert.equal(I.nf(1234.5), "1,234.5"); assert.match(I.date("2026-10-19T12:00:00"), /^19 oct\.? 2026$/);
  assert.equal(I.list(["a", "b", "c"]), "a, b y c"); I.setLang("en"); assert.equal(I.list(["a", "b", "c"]), "a, b, and c");
});
T("the document language attribute follows", () => { I.setLang("es"); I.setLang("en"); assert.equal(I.lang, "en"); assert.equal(I.locale, "en-US"); });
T("Dutch: nl-* system languages pick Dutch, numbers and dates follow nl-NL, plurals use one/other", () => {
  for (const l of ["nl", "nl-NL", "nl-BE", "NL_nl"]) assert.equal(I.resolve("auto", [l, "en"]), "nl");
  assert.equal(I.resolve("nl", ["en-US"]), "nl"); assert.equal(I.resolve("auto", ["fr", "nl-NL"]), "nl");
  I.load("nl", { "a.plural": { one: "{n} track", other: "{n} tracks" }, "a.plain": "Hallo" });
  I.setLang("nl"); assert.equal(I.locale, "nl-NL"); assert.equal(I.t("a.plain"), "Hallo");
  assert.equal(I.nf(1234567.891), "1.234.567,89"); assert.equal(I.t("a.plural", { n: 1 }), "1 track"); assert.equal(I.t("a.plural", { n: 2817 }), "2.817 tracks");
  assert.match(I.date("2026-10-19T12:00:00"), /^19 okt\.? 2026$/); assert.equal(I.list(["a", "b", "c"]), "a, b en c");
  I.setLang("en"); assert.equal(I.nf(2817), "2,817");
});
T("Italian: it-* system languages pick Italian, numbers and dates follow it-IT, plurals use one/other", () => {
  for (const l of ["it", "it-IT", "it-CH", "IT_it"]) assert.equal(I.resolve("auto", [l, "en"]), "it");
  assert.equal(I.resolve("it", ["en-US"]), "it"); assert.equal(I.resolve("auto", ["fr", "it-IT"]), "it");
  I.load("it", { "a.plural": { one: "{n} brano", other: "{n} brani" }, "a.plain": "Ciao" });
  I.setLang("it"); assert.equal(I.locale, "it-IT"); assert.equal(I.t("a.plain"), "Ciao");
  assert.equal(I.nf(1234567.891), "1.234.567,89"); assert.equal(I.t("a.plural", { n: 1 }), "1 brano"); assert.equal(I.t("a.plural", { n: 28170 }), "28.170 brani"); assert.equal(I.nf(2817), "2817");   // CLDR it-IT: no thousands point in 4-digit numbers
  assert.match(I.date("2026-10-19T12:00:00"), /^19 ott\.? 2026$/); assert.equal(I.list(["a", "b", "c"]), "a, b e c");
  I.setLang("en"); assert.equal(I.nf(2817), "2,817");
});
console.log(n + " i18n unit checks passed" + (process.exitCode ? " (with failures)" : ""));
