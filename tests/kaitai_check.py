"""Second-opinion validation: parse a PDB with the canonical Deep Symmetry Kaitai spec parser."""
import sys, collections
sys.path.insert(0, 'tests')
from rekordbox_pdb import RekordboxPdb
from kaitaistruct import KaitaiStream

def check(path):
    d = RekordboxPdb(False, KaitaiStream(open(path, "rb")))
    out, errs = collections.Counter(), []
    for t in d.tables:
        tn = t.type.name if hasattr(t.type, 'name') else str(t.type)
        ref, seen, n = t.first_page, set(), 0
        while True:
            pg = ref.body
            if ref.index in seen:
                errs.append(f"{tn}: page loop at {ref.index}")
                break
            seen.add(ref.index)
            for grp in (pg.row_groups or []):
                for r in grp.rows:
                    if r.present:
                        try:
                            _ = r.body
                            n += 1
                        except Exception as e:
                            errs.append(f"{tn} p{ref.index}: {e}")
            if ref.index == t.last_page.index:
                break
            ref = pg.next_page
        out[tn] = n
    return dict(out), errs[:5], len(errs)

for p in sys.argv[1:]:
    print(p); print("  ", check(p))
