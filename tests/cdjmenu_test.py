"""Player menu (9 Oct 2026 request: "Sort Options for sorting by Genre, Artist, etc.") and the DJ name on the stick.
Synthetic library, exported to a throwaway folder:
  - with no setting, export.pdb is byte for byte what the writer made before this feature, and the menu rows are Rekordbox's,
  - a custom menu changes only export.pdb tables 17/18 (every other page identical) and OneLibrary's category/sort rows,
    with the chosen categories in the chosen order and only the ticked sort options shown,
  - the custom export still parses with the independent Kaitai spec,
  - unusable choices are refused, "Rekordbox default" puts the fixed rows back,
  - a DJ name is written to PIONEER/djprofile.nxs (a Rekordbox-written header is kept, the stick's own file goes to the backup).
Run: .venv/bin/python tests/cdjmenu_test.py"""
import importlib.util, json, pathlib, struct, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_cdjmenu_")
from cratedeck import db, exporter, onelib, pdb_write, cdjmenu
safe_home.verify(db)
from cratedeck.pdb import parse_pages, table_rows, PAGE
import kaitai_check

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

con = db.connect()
audio = TMP / "audio"; audio.mkdir()
for i in range(1, 21):
    f = audio / f"x{i}.wav"; f.write_bytes(b"RIFF")
    con.execute("insert into tracks(path,title,artist,album,genre,bpm,key,duration,sample_rate,bit_depth,file_type,size,bitrate,date_added,analyzed,created,updated) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(f), f"Title {i}", f"Artist {i % 4}", f"Album {i % 3}", "House", 120 + i % 10, f"{i % 12 + 1}A", 300 + i, 44100, 16, 11, 1000, 1411, "2026-01-01", 0, 0, 0))
con.execute("insert into playlists(name,seq) values('Test',1)")
for i in range(1, 21): con.execute("insert into playlist_tracks values(1,?,?)", (i, i))
con.commit()
STATIC = {int(k): [bytes.fromhex(h) for h in v] for k, v in
          json.loads((pathlib.Path(cdjmenu.__file__).parent / "resources" / "pdb_static_rows.json").read_text()).items()}
OL = json.loads((pathlib.Path(cdjmenu.__file__).parent / "resources" / "onelib_static.json").read_text())

def export(name):
    stick = TMP / name; stick.mkdir()
    exporter.export(con, stick, playlist_ids=[1], copy_audio=False, artwork=False)
    return stick, (stick / "PIONEER/rekordbox/export.pdb").read_bytes(), onelib.read_all(stick / "PIONEER/rekordbox/exportLibrary.db")

def rows_of(data, tt):
    tables, pages = parse_pages(data)
    return [p.raw[o:o + 8] for p, o in table_rows(tables, pages, tt)]

def pages_by_type(data):
    tables, pages = parse_pages(data)
    return {(p.type, i): p.raw for i, p in pages.items()}

# ---- 1. no setting: nothing changes
stick0, pdb0, ol0 = export("stick_default")
check("default: table 17 rows are Rekordbox's", rows_of(pdb0, 17) == STATIC[17])
check("default: table 18 rows are Rekordbox's", rows_of(pdb0, 18) == STATIC[18])
check("default: OneLibrary category rows are Rekordbox's", [list(r.values()) for r in ol0["category"]] == OL["category"]["rows"])
check("default: OneLibrary sort rows are Rekordbox's", [list(r.values()) for r in ol0["sort"]] == OL["sort"]["rows"])
bak = pathlib.Path(pdb_write.__file__).with_name("pdb_write.py.2026-10-09_before_menu.bak")
if bak.exists():
    from importlib.machinery import SourceFileLoader
    spec = importlib.util.spec_from_file_location("cratedeck.pdb_write_before_menu", bak, loader=SourceFileLoader("cratedeck.pdb_write_before_menu", str(bak)))
    old = importlib.util.module_from_spec(spec); spec.loader.exec_module(old)
    rows = [dict(r) for r in con.execute("select * from tracks where missing=0 order by id")]
    pm, _om, _plan = exporter.build_model(con, rows, [1], "copy", str(stick0), "x")
    check("default: export.pdb byte for byte as before the feature", old.assemble_pdb(pm) == pdb_write.assemble_pdb(dict(pm, menu_rows=None)))
check("no setting reads as default", cdjmenu.get(con) is None and cdjmenu.state(con)["custom"] is False)

# ---- 2. custom menu
cats = [1, 6, 12, 5, 27]           # Genre, BPM, Key, Playlist, Date added
sorts = [4, 1, 17]                 # BPM, Alphabet, Date added (stored in the fixed checklist order)
st = cdjmenu.save(con, dict(categories=cats, sorts=sorts))
check("saved setting is custom", st["custom"] and st["chosen"]["categories"] == cats, str(st["chosen"]))
check("sort options kept in checklist order", st["chosen"]["sorts"] == [s for s in cdjmenu.SORT_ORDER if s in sorts])
stick1, pdb1, ol1 = export("stick_custom")
r17 = [struct.unpack("<HHBBH", r) for r in rows_of(pdb1, 17)]
shown = sorted((r for r in r17 if r[3] == 0), key=lambda r: r[4])
check("pdb 17: shown categories in the chosen order", [r[1] for r in shown] == cats, str(shown))
check("pdb 17: positions 1..n", [r[4] for r in shown] == list(range(1, len(cats) + 1)))
check("pdb 17: everything else hidden at position 0", all(r[3] == 1 and r[4] == 0 for r in r17 if r[1] not in cats))
check("pdb 17: same rows, same order, labels and info bytes kept",
      [(r[0], r[1], r[2]) for r in r17] == [struct.unpack("<HHBBH", r)[:3] for r in STATIC[17]])
r18 = [struct.unpack("<HHBBH", r) for r in rows_of(pdb1, 18)]
want = [s for s in cdjmenu.SORT_ORDER if s in sorts]
shown18 = sorted((r for r in r18 if r[2] in (0, 2)), key=lambda r: r[3])
check("pdb 18: ticked sort options shown in order", [r[1] for r in shown18] == want, str(shown18))
check("pdb 18: BPM keeps its sub-column flag", next(r for r in r18 if r[1] == 4)[2] == 2)
check("pdb 18: unticked hidden", all(r[2] == 1 and r[3] == 0 for r in r18 if r[1] not in sorts))
p0, p1 = pages_by_type(pdb0), pages_by_type(pdb1)
diff = {k[0] for k in set(p0) | set(p1) if p0.get(k) != p1.get(k)}
check("only tables 17 and 18 differ from the default export", diff <= {17, 18} and diff, str(diff))
check("file size unchanged", len(pdb0) == len(pdb1))
counts, errs, n = kaitai_check.check(str(stick1 / "PIONEER/rekordbox/export.pdb"))
check("custom export.pdb parses with the Kaitai spec", n == 0, str(errs))
oc = {r["category_id"]: r for r in ol1["category"]}
check("OneLibrary categories: chosen order", [c for c in sorted(oc, key=lambda c: oc[c]["sequenceNo"]) if oc[c]["isVisible"]] == cats)
check("OneLibrary categories: others hidden", all(not oc[c]["isVisible"] and oc[c]["sequenceNo"] == 0 for c in oc if c not in cats))
os_ = {r["sort_id"]: r for r in ol1["sort"]}
check("OneLibrary sorts: ticked shown in order", [s for s in sorted(os_, key=lambda s: os_[s]["sequenceNo"]) if os_[s]["isVisible"]] == want)
check("OneLibrary sorts: sub column kept", os_[4]["isSelectedAsSubColumn"] == 1)
check("OneLibrary menu labels unchanged", ol1["menuItem"] == ol0["menuItem"])

# ---- 3. refusals and reset
for bad in (dict(categories=[], sorts=[1]), dict(categories=[1], sorts=[]), dict(categories=[999], sorts=[1])):
    try:
        cdjmenu.save(con, bad); check(f"refused {bad}", False)
    except ValueError:
        check(f"refused {bad}", True)
check("refusal left the saved menu alone", cdjmenu.get(con)["categories"] == cats)
cdjmenu.save(con, dict(reset=True))
check("reset: back to default", cdjmenu.get(con) is None)
stick2, pdb2, ol2 = export("stick_reset")
check("reset: menu rows Rekordbox's again", rows_of(pdb2, 17) == STATIC[17] and rows_of(pdb2, 18) == STATIC[18])

# ---- 4. DJ name
check("no DJ name: no djprofile.nxs written", not (stick2 / "PIONEER/djprofile.nxs").exists())
for bad in ("x" * 33, "Café"):
    try:
        cdjmenu.save(con, dict(dj_name=bad)); check(f"name refused {bad!r}", False)
    except ValueError:
        check(f"name refused {bad!r}", True)
cdjmenu.save(con, dict(dj_name="  DJ   Test  "))
check("name tidied", db.get_setting(con, cdjmenu.NAME_KEY) == "DJ Test")
stick3, _p, _o = export("stick_name")
prof = (stick3 / "PIONEER/djprofile.nxs").read_bytes()
check("djprofile.nxs written, 160 bytes, holds the name", len(prof) == 160 and cdjmenu.read_profile_name(prof) == "DJ Test")
check("new file: header magic, no copied bytes", prof[:4] == bytes.fromhex("004500c8") and prof[0x1c:0x20] == b"\0" * 4)
rb_like = bytes.fromhex("004500c80000018d159f9a73") + b"\0" * 16 + bytes.fromhex("01020304") + b"Someone".ljust(128, b"\0")
(stick3 / "PIONEER/djprofile.nxs").write_bytes(rb_like)
exporter.export(con, stick3, playlist_ids=[1], copy_audio=False, artwork=False)
prof = (stick3 / "PIONEER/djprofile.nxs").read_bytes()
check("Rekordbox header kept, only the name changes", prof[:0x20] == rb_like[:0x20] and cdjmenu.read_profile_name(prof) == "DJ Test")
backs = sorted((stick3 / "PIONEER").glob("rekordbox.backup-*/djprofile.nxs"))
check("the stick's own djprofile.nxs is in the backup", backs and backs[-1].read_bytes() == rb_like)
cdjmenu.save(con, dict(dj_name=""))
exporter.export(con, stick3, playlist_ids=[1], copy_audio=False, artwork=False)
check("empty name leaves the stick's file alone", (stick3 / "PIONEER/djprofile.nxs").read_bytes() == prof)

# ---- 5. own menu words (experiment): table 16 and OneLibrary menuItem only
from cratedeck.pdb import read_str
cdjmenu.save(con, dict(labels={"5": " crates ", "1": "Vibes", "2": "artist", "999": "X"}))
check("labels tidied, unknown and unchanged dropped", cdjmenu.get_labels(con) == {5: "CRATES", 1: "VIBES"}, str(cdjmenu.get_labels(con)))
for bad in ({"5": "X" * 17}, {"5": "CRÅTES"}):
    try:
        cdjmenu.save(con, dict(labels=bad)); check(f"label refused {bad}", False)
    except ValueError:
        check(f"label refused {bad}", True)
stick4, pdb4, ol4 = export("stick_words")
tables, pages = parse_pages(pdb4)
w = {}
for p, o in table_rows(tables, pages, 16):
    w[struct.unpack_from("<H", p.raw, o)[0]] = read_str(p.raw, o + 4)
check("pdb 16: Playlist reads CRATES", w.get(17) == "\ufffaCRATES\ufffb", repr(w.get(17)))
check("pdb 16: Genre reads VIBES", w.get(1) == "\ufffaVIBES\ufffb", repr(w.get(1)))
check("pdb 16: other words untouched", w.get(2) == "\ufffaARTIST\ufffb" and len(w) == 27)
check("labels alone keep Rekordbox's menu order rows", rows_of(pdb4, 17) == STATIC[17] and rows_of(pdb4, 18) == STATIC[18])
mi = {r["menuItem_id"]: r["name"] for r in ol4["menuItem"]}
check("OneLibrary menuItem: CRATES / VIBES", mi[17] == "\ufffaCRATES\ufffb" and mi[1] == "\ufffaVIBES\ufffb" and mi[2] == "\ufffaARTIST\ufffb")
counts, errs, n = kaitai_check.check(str(stick4 / "PIONEER/rekordbox/export.pdb"))
check("export with own words parses with the Kaitai spec", n == 0, str(errs))
bare = cdjmenu.column_rows({5: "CRATES"}, markers=False)
check("bare-word variant encodes", any(b"C\x00R\x00A\x00T\x00E\x00S\x00" in r and b"\xfa\xff" not in r for r in bare))
cdjmenu.save(con, dict(reset=True))
check("reset clears own words", cdjmenu.get_labels(con) == {})

print(f"cdjmenu_test: {ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
