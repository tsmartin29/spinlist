"""Drive-format warnings (2026-10-13: warn about any format that could give problems in the booth).
Run: .venv/bin/python tests/drive_format_test.py"""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from cratedeck import usb

ok = fail = 0
def check(name, cond, extra=""):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL:", name, extra)

usb._partition_scheme = lambda d: {"diskG": "GUID_partition_scheme", "diskM": "FDisk_partition_scheme"}.get(d, "")
fc = usb.format_check
b, w = fc(dict(fs="apfs", fstype="apfs"));                          check("APFS is refused", len(b) == 1 and "APFS" in b[0], str(b))
b, w = fc(dict(fs="ntfs", fstype="ntfs", writable=False));          check("NTFS is refused once", len(b) == 1 and "NTFS" in b[0], str(b))
b, w = fc(dict(fs="ufsd_ntfs", fstype="ufsd_ntfs"));                check("other formats are refused", len(b) == 1, str(b))
b, w = fc(dict(fs="exfat", fstype="exfat", whole_disk="diskG"));    check("exFAT: one note about older players, not refused", not b and len(w) == 1 and "CDJ-2000NXS2" in w[0], str((b, w)))
b, w = fc(dict(fs="ms-dos fat32", fstype="msdos", whole_disk="diskM")); check("FAT32 with MBR: nothing to say", not b and not w, str((b, w)))
b, w = fc(dict(fs="ms-dos fat32", fstype="msdos", whole_disk="diskG")); check("FAT32 with GUID map: a note", not b and len(w) == 1 and "Master Boot Record" in w[0], str((b, w)))
b, w = fc(dict(fs="mac os extended (journaled)", fstype="hfs"));    check("HFS+: nothing to say", not b and not w, str((b, w)))
b, w = fc(dict(fs="ms-dos fat32", fstype="msdos", writable=False)); check("read-only drive is refused", len(b) == 1 and "read-only" in b[0], str(b))
b, w = fc({});                                                      check("unknown drive: no guesses", not b and not w)
print(f"{ok} checks passed, {fail} failed.")
sys.exit(1 if fail else 0)
