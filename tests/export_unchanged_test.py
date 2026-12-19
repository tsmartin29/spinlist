"""An export writes only what changed (2026-10-08, a user report: "every time I export a few songs every song updates").
On a copy of your real library (read only) and real songs, exported to a throwaway folder:
  - exporting the same songs again rewrites no analysis file and no artwork (their bytes and dates stay),
  - a hot cue added to one song rewrites only that song's analysis,
  - adding new songs to the export writes only the new songs' analysis,
  - the stick still reads back with every song.
Run: .venv/bin/python tests/export_unchanged_test.py"""
import os, pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import safe_home
TMP = safe_home.use_temp_home("sl_unchanged_")
from cratedeck import db, exporter
safe_home.verify(db)
from cratedeck.pdb import Pdb

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

lib = safe_home.copy_real_library(TMP)
if lib is None:
    print("no SpinList library on this Mac: nothing to test"); sys.exit(0)
con = db.connect(lib)
ids = []
for r in con.execute("select id, path from tracks where missing=0 and anlz is not null and anlz!='' order by id"):
    if os.path.exists(r["path"]) and os.path.getsize(r["path"]) < 120_000_000:
        ids.append(r["id"])
    if len(ids) == 8:
        break
check("real songs with analysis to export (4 or more)", len(ids) >= 4, str(len(ids)))
if len(ids) < 4:
    sys.exit(1)
safe_home.copy_analysis(con, ids, TMP / "anlz")
stick = pathlib.Path(tempfile.mkdtemp(prefix="sl_stick_"))
import atexit, shutil
atexit.register(shutil.rmtree, stick, True)      # the stick holds copied audio (~0.5 GB): never leave it behind (14 Oct 2026, disk ran full)

def anlz_state():
    out = {}
    for f in (stick / "PIONEER").rglob("*"):
        if f.is_file() and "rekordbox" not in f.parts[-2] and "backup" not in str(f) and f.name != ".spinlist_written.json":
            out[str(f.relative_to(stick))] = (f.stat().st_mtime_ns, f.read_bytes())
    return out

first, rest = ids[:max(2, len(ids) - 3)], ids[max(2, len(ids) - 3):]
N, M = len(first), len(rest)
r1 = exporter.export(con, stick, track_ids=first, mode="copy")
check("first export writes every song's analysis", r1.get("anlz_written", 0) == N, str(r1))
s1 = anlz_state()
check("analysis and artwork files are on the stick", any("ANLZ0000.DAT" in k for k in s1), str(len(s1)))

_reads = []                                  # 2026-10-13: an unchanged song's files are not even read back off the stick
_rb = pathlib.Path.read_bytes
def _counting(self):
    if str(self).startswith(str(stick)) and "rekordbox" not in str(self):
        _reads.append(self.name)
    return _rb(self)
pathlib.Path.read_bytes = _counting
r2 = exporter.export(con, stick, track_ids=first, mode="copy")
pathlib.Path.read_bytes = _rb
check("the same songs again: no analysis or artwork read back off the stick", not _reads, str(_reads[:5]))
s2 = anlz_state()
check("the same songs again: no analysis rewritten", r2.get("anlz_written", 0) == 0 and r2.get("anlz_unchanged", 0) == N, str(r2))
check("the same songs again: no analysis or artwork file touched (bytes and dates)", s1 == s2,
      str([k for k in s2 if s1.get(k) != s2[k]][:5]))
check("the same songs again: no audio copied", r2["copied"] == 0 and r2["skipped"] == N, str(r2))

con.execute("insert into cues(track_id,kind,num,start_ms) values(?,?,?,?)", (first[2], "hot", 8, 12345))
con.commit()
r3 = exporter.export(con, stick, track_ids=first, mode="copy")
s3 = anlz_state()
changed = {k for k in s3 if s2.get(k) != s3[k]}
check("a hot cue on one song rewrites only that song's analysis", r3.get("anlz_written", 0) == 1 and r3.get("anlz_unchanged", 0) == N - 1, str(r3))
check("only that song's analysis files changed", 1 <= len(changed) <= 3 and len({pathlib.Path(k).parent for k in changed}) == 1, str(sorted(changed)))

r4 = exporter.export(con, stick, track_ids=ids, mode="copy")
s4 = anlz_state()
check("new songs added: only their analysis is written", r4.get("anlz_written", 0) == M and r4.get("anlz_unchanged", 0) == N, str(r4))
check("the earlier songs' files untouched", all(s4.get(k) == v for k, v in s3.items() if "ANLZ" in k), "")
(stick / exporter.WRITTEN_INDEX).unlink()  # no index (e.g. a stick from an older SpinList): read back and compared, nothing written
r5 = exporter.export(con, stick, track_ids=ids, mode="copy")
check("without the index: nothing rewritten", r5.get("anlz_written", 0) == 0 and anlz_state() == s4, str(r5))
victim = next(pathlib.Path(stick / k) for k in s4 if k.endswith(".EXT"))   # a file changed behind SpinList's back is caught
_b = victim.read_bytes(); victim.write_bytes(_b[:-1] + bytes([_b[-1] ^ 0xFF]))
r6 = exporter.export(con, stick, track_ids=ids, mode="copy")
check("a file changed on the stick since is noticed and rewritten", r6.get("anlz_written", 0) == 1, str(r6))
check("the stick reads back with every song", len(Pdb(str(stick / "PIONEER/rekordbox/export.pdb")).tracks()) == len(ids))

print(f"\n{ok} checks passed, {fail} failed.")
sys.exit(1 if fail else 0)
