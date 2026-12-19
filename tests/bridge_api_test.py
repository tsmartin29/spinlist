"""Bridge API backend (cratedeck/routes_bridge.py, probe.detect_known_locations, bridge.export_preview).

Covers library auto-detection over a temp tree, the pre-write export preview (what will / won't transfer), and the
feature-flag gate (endpoints answer {disabled:true} when SERATO_BRIDGE is off). Read-only; no stick is written.
Run: SPINLIST_SERATO_BRIDGE=1 .venv/bin/python tests/bridge_api_test.py"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home

TMP = safe_home.use_temp_home("sl_bridgeapi_")
from cratedeck import db, bridge, probe, routes_bridge, features
safe_home.verify(db)

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("FAIL:", name, extra)


# ---------------------------------------------------------------- detection over a temp tree
root = pathlib.Path(TMP) / "libs"
(root / "ser" / "_Serato_" / "Subcrates").mkdir(parents=True)
(root / "rb" / "PIONEER" / "rekordbox").mkdir(parents=True)
(root / "rb" / "PIONEER" / "rekordbox" / "export.pdb").write_bytes(b"\0")
(root / "tk").mkdir(parents=True)
(root / "tk" / "collection.nml").write_bytes(b"<NML/>")
found = probe.detect_known_locations(home=pathlib.Path(TMP) / "nohome", volumes=pathlib.Path(TMP) / "novol",
                                     extra_roots=[root / "ser", root / "rb", root / "tk"])
eco = {f["ecosystem"] for f in found}
check("detect: Serato recognised", "serato" in eco, found)
check("detect: rekordbox recognised", "rekordbox" in eco, found)
check("detect: Traktor recognised (stub)", "traktor" in eco, found)
check("detect: real adapters sorted before stubs", found[0]["reads"] and not found[-1]["reads"], [(f["ecosystem"], f["reads"]) for f in found])
check("detect: each carries what it maps", all(f["maps"] for f in found), found)

# ---------------------------------------------------------------- export preview (what will / won't transfer)
con = db.connect()
anlzd = pathlib.Path(TMP) / "anlz"
anlzd.mkdir()
(anlzd / "ANLZ0000.DAT").write_bytes(b"PMAI")           # a track WITH analysis -> its cues transfer
t_ok = con.execute("insert into tracks(path,title,anlz) values('/m/a.wav','Ready',?)", (str(anlzd),)).lastrowid
t_raw = con.execute("insert into tracks(path,title) values('/m/b.wav','NoAnalysis')").lastrowid
t_missing = con.execute("insert into tracks(path,title,missing) values('/m/c.wav','Gone',1)").lastrowid
for tid in (t_ok, t_raw, t_missing):
    con.execute("insert into cues(track_id,kind,num,start_ms,end_ms,color,comment) values(?,'hot',1,1000,-1,255,'Intro')", (tid,))
con.commit()

prev = bridge.export_preview(con, [t_ok, t_raw, t_missing])
s = prev["summary"]
check("preview: counts ready / unanalyzed / missing", (s["ready"], s["unanalyzed"], s["missing"]) == (1, 1, 1), s)
check("preview: cues that will transfer vs at risk", (s["cues_transfer"], s["cues_at_risk"]) == (1, 2), s)
check("preview: not ok while some tracks won't transfer", s["ok"] is False, s)
reasons = {r["title"]: r["reason"] for r in prev["at_risk"]}
check("preview: an unanalyzed track is flagged", reasons.get("NoAnalysis") == "unanalyzed", prev["at_risk"])
check("preview: a missing file is flagged", reasons.get("Gone") == "missing", prev["at_risk"])
check("preview: a ready track is not in at-risk", "Ready" not in reasons, prev["at_risk"])
# all ready -> ok
prev2 = bridge.export_preview(con, [t_ok])
check("preview: all-ready export reports ok", prev2["summary"]["ok"] and not prev2["at_risk"], prev2)

# ---------------------------------------------------------------- the flag gate
check("gate: forward flag is on for this run", features.BRIDGE_EXPORT, "run with SPINLIST_SERATO_BRIDGE=1 or SPINLIST_BRIDGE_EXPORT=1")
st = routes_bridge.get(con, ["api", "bridge", "state"], {})
check("route: /state reports enabled with no write-back", st["enabled"] and st["can_write_back"] is False, st)
det = routes_bridge.get(con, ["api", "bridge", "detect"], {})
check("route: /detect returns a found list", det["enabled"] and "found" in det, det)
mp = routes_bridge.mutate(con, "POST", ["api", "bridge", "export-preview"], {"track_ids": [t_ok, t_raw]})
check("route: /export-preview returns a summary", mp["enabled"] and mp["summary"]["tracks"] == 2, mp)
check("route: a non-bridge path is ignored (None)", routes_bridge.get(con, ["api", "library"], {}) is None)

# forward flag OFF -> disabled
features.BRIDGE_EXPORT = False
try:
    check("gate: /detect disabled when flag off", routes_bridge.get(con, ["api", "bridge", "detect"], {}) == dict(disabled=True, enabled=False))
    check("gate: /export-preview disabled when flag off",
          routes_bridge.mutate(con, "POST", ["api", "bridge", "export-preview"], {"track_ids": [t_ok]}) == dict(disabled=True, enabled=False))
finally:
    features.BRIDGE_EXPORT = True

print(f"bridge API tests: {ok} ok, {fail} failed")
sys.exit(1 if fail else 0)
