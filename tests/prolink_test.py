"""LINK EXPORT (cratedeck/prolink) tests: packets vs rekordbox 7's own bytes, a real dbserver session over loopback (browse,
metadata, track info, analysis), and NFS reads of a track compared with the file. Run: .venv/bin/python tests/prolink_test.py
Optional: PROLINK_DEMO_DB=<library.db with analysed tracks> also checks beat grid / waveform / tag blobs."""
import os
import pathlib
import socket
import sqlite3
import struct
import sys
import tempfile
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cratedeck import db  # noqa: E402
from cratedeck.prolink import dbmsg, dbserver, library, nfs, packets as P  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({info})" if info else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------------------------------------- 1. packets
# Packets rekordbox 7 sent to two CDJ-3000s (fw 3.22), MAC/host name anonymised; published as interoperability test data.
RB7 = {
    "claim1": "5173707431576d4a4f4c000072656b6f7264626f7800000000000000000000000103002c0104020000000067",
    "claim2": "5173707431576d4a4f4c020072656b6f7264626f78000000000000000000000001030032c0a8016702000000006711010401",
    "keepalive": "5173707431576d4a4f4c060072656b6f7264626f780000000000000000000000010300361101020000000067c0a80167010100000408",
    "leave": "5173707431576d4a4f4c080072656b6f7264626f7800000000000000000000000103002911c0a80167",
    "status29": "5173707431576d4a4f4c2972656b6f7264626f7800000000000000000000000101110038110000c00010000000000000001000000009ff00",
    "link47": "5173707431576d4a4f4c4772656b6f7264626f7800000000000000000000000101110024110400001234567800000001010101010101010101000000000000000000000000000000",
    "export16": "5173707431576d4a4f4c1672656b6f7264626f7800000000000000000000000101110000000000000000000000000000",
}
mac, ip = bytes([2, 0, 0, 0, 0, 0x67]), "192.168.1.103"
got = {"claim1": P.claim1("rekordbox", mac, 1), "claim2": P.claim2("rekordbox", ip, mac, 17, 1),
       "keepalive": P.keepalive("rekordbox", 17, mac, ip, 1), "leave": P.leave("rekordbox", 17, ip),
       "status29": P.mixer_status("rekordbox", 17), "link47": P.link_reply("rekordbox", 17, 4), "export16": P.export_changed("rekordbox", 17)}
for k, hx in RB7.items():
    check(f"packet {k} = rekordbox 7 bytes", got[k] == bytes.fromhex(hx))
hr = P.hello_reply("rekordbox", 17, "Slip-test-hst")
check("packet 0x11 hello reply layout", len(hr) == 296 and hr[0x24:0x28] == bytes([17, 1, 0, 0]) and
      hr[0x28:0x28 + 26].decode("utf-16-be") == "Slip-test-hst")
mr = P.media_response("rekordbox", 17, 4, "rekordbox", 36, 1)
check("packet 0x06 media response layout", len(mr) == 192 and struct.unpack_from(">I", mr, 0xA4)[0] == 36 and mr[0xAA:0xAC] == b"\x01\x01")
q = P.parse(bytes.fromhex("5173707431576d4a4f4c0543444a2d33303030000000000000000000000000010002000cc0a801660000001100000004"))
check("parse CDJ-3000 media query", q and q["kind"] == 5 and q["target"] == 17 and q["slot"] == 4 and q["number"] == 2)
k = P.parse(bytes.fromhex("5173707431576d4a4f4c060043444a2d33303030000000000000000000000000010300360101020000000065c0a80165020000000164"))
check("parse CDJ-3000 keep-alive", k and k["number"] == 1 and k["ip"] == "192.168.1.101" and k["device_type"] == 1 and k["name"] == "CDJ-3000")
check("parse never raises on junk", P.parse(b"Qspt1WmJOL" + b"\xff" * 3) is None and P.parse(os.urandom(300)) is None)

# ---------------------------------------------------------------------------------------------- 2. a small library
tmp = pathlib.Path(tempfile.mkdtemp(prefix="prolink_test_"))
music = tmp / "Music Folder"
music.mkdir()
wav = music / "Test Track (Club Mix).wav"
with wave.open(str(wav), "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100)
    w.writeframes(os.urandom(44100 * 4 * 3))                   # 3 s of noise: content only has to round-trip
other = music / "Second.mp3"
other.write_bytes(os.urandom(200_000))
dbp = tmp / "library.db"
con = sqlite3.connect(dbp)
con.executescript(db.SCHEMA)
con.execute("insert into tracks(id, path, title, artist, album, genre, bpm, key, duration, rating, date_added) values(7,?,?,?,?,?,?,?,?,?,?)",
            (str(wav), "Test Track", "Rowan Vega", "Nights", "House", 126.0, "8A", 3.0, 4, "2026-10-18"))
con.execute("insert into tracks(id, path, title, artist, bpm, key, duration) values(9,?,?,?,?,?,?)", (str(other), "Ä Second", "Ola Brandt", 128.0, "Am", 200.0))
con.execute("insert into tracks(id, path, title) values(11,?,?)", (str(music / "notes.txt"), "not audio"))
con.execute("insert into playlists(id, parent_id, name, is_folder) values(1, 0, 'Warehouse', 0)")
con.execute("insert into playlists(id, parent_id, name, is_folder) values(2, 0, 'Sets', 1)")
con.execute("insert into playlists(id, parent_id, name, is_folder) values(3, 2, 'Peak', 0)")
con.executemany("insert into playlist_tracks values(?,?,?)", [(1, 9, 0), (1, 7, 1), (3, 7, 0)])
con.execute("insert into cues(track_id, kind, num, start_ms) values(7,'hot',1,1000)")
con.commit(); con.close()
src = library.Source(dbp)
lib = src.get()
check("library: playable tracks only", sorted(lib.tracks) == [7, 9])
check("library: camelot key labels", lib.tracks[9]["key_label"] == "8A" and lib.tracks[7]["key_label"] == "8A")

# ---------------------------------------------------------------------------------------------- 3. dbserver over loopback
logs = []
srv = dbserver.DBServer(src, 17, "127.0.0.1", logs.append)
srv.start()
d = socket.create_connection(("127.0.0.1", dbserver.DISCOVERY_PORT), timeout=3)
d.sendall(dbmsg.DISCOVERY_QUERY[:2]); d.sendall(dbmsg.DISCOVERY_QUERY[2:])           # players split it like this
port = struct.unpack(">H", dbmsg.Reader(d).take(2))[0]
check("discovery answers the dbserver port", port == srv.port)
c = socket.create_connection(("127.0.0.1", port), timeout=3)
c.sendall(dbmsg.num4(1))
check("greeting echoed", dbmsg.Reader(c).take(5) == dbmsg.num4(1))
r = dbmsg.Reader(c)
tx = [0]


def ask(req, args):
    tx[0] += 1
    c.sendall(dbmsg.encode(tx[0], req, args))
    return r.message()


def render(dmst, n):
    tx[0] += 1
    c.sendall(dbmsg.encode(tx[0], dbserver.R_RENDER, [dmst, 0, n, 0, n, 0]))
    out = []
    while True:
        m = r.message()
        if m[1] == dbserver.MENU_FOOTER:
            return out
        if m[1] == dbserver.MENU_ITEM:
            out.append(m[2])


c.sendall(dbmsg.encode(dbmsg.SETUP_TXID, 0, [2]))
m = r.message()
check("setup answered with our device number", m[1] == 0 and m[2][0] == 17)
DM = (2 << 24) | (1 << 16) | (4 << 8) | 1                    # player 2, main menu, slot 4 (rekordbox), rekordbox track
_, t, a = ask(dbserver.R_ROOT, [DM, 0])
items = render(DM, a[1])
check("root menu: PLAYLIST, ARTIST, ALBUM, TRACK", t == dbserver.OK and [i[3].strip("￺￻") for i in items] == ["PLAYLIST", "ARTIST", "ALBUM", "TRACK"])
check("menu items have rekordbox 7's 16 arguments", all(len(i) == 16 for i in items))
_, t, a = ask(dbserver.R_PLAYLIST, [DM, 0, 0, 1])
pls = render(DM, a[1])
check("playlist root: Warehouse + Sets folder", [(i[3], i[6]) for i in pls] == [("Warehouse", 0x08), ("Sets", 0x01)])
_, t, a = ask(dbserver.R_PLAYLIST, [DM, 0, 2, 1])
check("folder contents", [i[3] for i in render(DM, a[1])] == ["Peak"])
_, t, a = ask(dbserver.R_PLAYLIST, [DM, 0, 1, 0])
rows = render(DM, a[1])
check("playlist tracks in order, numbered, BPM x100", [(i[1], i[9], i[15]) for i in rows] == [(9, 1, 12800), (7, 2, 12600)])
check("unicode titles survive", rows[0][3] == "Ä Second")
_, t, a = ask(dbserver.R_TRACKS, [DM, 0])
check("all tracks", a[1] == 2)
_, t, a = ask(dbserver.R_METADATA, [DM, 7])
md = render(DM, a[1])
kinds = {i[6]: i for i in md}
check("metadata: title, artist, BPM, key, rating, duration", kinds[library.I_TITLE][3] == "Test Track" and kinds[library.I_ARTIST][3] == "Rowan Vega"
      and kinds[library.I_TEMPO][1] == 12600 and kinds[library.I_KEY][3] == "8A" and kinds[library.I_RATING][1] == 4 and kinds[library.I_DURATION][1] == 3)
_, t, a = ask(dbserver.R_METADATA, [DM, 999])
check("unknown track: 0xffffffff", a[1] == 0xFFFFFFFF)
_, t, a = ask(dbserver.R_TRACK_INFO, [DM, 7])
ti = {i[6]: i for i in render(DM, a[1])}
path_item = ti[library.I_PATH]
check("track info: WAV decoder 0x0b, NFS path, file size", ti[library.I_TITLE][1] == 0x0B and path_item[3] == "/7.wav" and path_item[0] == wav.stat().st_size)
DM8 = (2 << 24) | (8 << 16) | (4 << 8) | 1
_, t, a = ask(dbserver.R_BEATGRID, [DM8, 7])
check("no analysis: beat grid not found (player analyses itself)", t == dbserver.A_BEATGRID and a[1] == dbserver.NOT_FOUND)
_, t, a = ask(dbserver.R_CUES_EXT, [DM8, 7, 0])
check("extended cues: one hot cue A at 1000 ms", t == dbserver.A_CUES_EXT and a[4] == 1 and a[3][4] == 1 and struct.unpack_from("<I", a[3], 0x0C)[0] == 1000)
_, t, a = ask(0x7777, [DM, 1])
check("unknown request answered empty, connection stays up", t == dbserver.OK and a[1] == 0)

demo = os.environ.get("PROLINK_DEMO_DB")
if demo:
    dsrc = library.Source(demo)
    dlib = dsrc.get()
    tid = next(i for i, t in dlib.tracks.items() if t.get("anlz"))
    an = dsrc.analysis(tid)
    s = dbserver.Session(dsrc, 17, logs.append)
    def one(req, args):
        return s.handle(1, req, args)[0]
    _, t, a = one(dbserver.R_BEATGRID, [DM8, tid])
    n = struct.unpack_from("<I", a[3], 4)[0] if t == dbserver.A_BEATGRID and a[1] == 0 else 0
    check("demo: beat grid blob (20-byte header + 16 per beat)", n > 16 and len(a[3]) == 20 + 16 * n and a[3][28:36] == b"\xff" * 8, f"{n} beats")
    _, t, a = one(dbserver.R_PREVIEW, [DM8, 0, tid, 0, b""])
    check("demo: preview blob is 904 bytes", t == dbserver.A_PREVIEW and len(a[3]) == 904)
    _, t, a = one(dbserver.R_DETAIL, [DM8, tid])
    check("demo: detail waveform blob", t == dbserver.A_DETAIL and a[1] == 0 and len(a[3]) > 1000)
    for tag, ext in (("PWV4", "EXT"), ("PWV5", "EXT"), ("PWV6", "2EX"), ("PWV7", "2EX"), ("PSSI", "EXT")):
        req = dbserver.R_TAG if ext != "2EX" else dbserver.R_TAG_2EX
        _, t, a = one(req, [DM, tid, struct.unpack("<I", tag.encode())[0], struct.unpack("<I", ext.encode().ljust(4, b"\0"))[0]])
        okb = t == dbserver.A_TAG and a[1] == 0 and a[3][4:8] == tag.encode() and len(a[3]) % 4 == 0
        check(f"demo: {tag} tag blob", okb or (a[1] == dbserver.NOT_FOUND and tag not in an.get(ext, {})))

# ---------------------------------------------------------------------------------------------- 4. portmap, MOUNT, NFS
rpc = nfs.RpcServers(src, "127.0.0.1", "127.0.0.1", "255.0.0.0", logs.append, portmap_port=0, nfs_port=0)
rpc.start()
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
u.settimeout(3)
xid = [100]


def call(port, prog, vers, proc, args=b""):
    xid[0] += 1
    cred = struct.pack(">II", 1, 20) + struct.pack(">IIIII", 0, 0, 0, 0, 0)
    u.sendto(struct.pack(">IIIIII", xid[0], 0, 2, prog, vers, proc) + cred + struct.pack(">II", 0, 0) + args, ("127.0.0.1", port))
    data, _ = u.recvfrom(70000)
    rx = nfs.Xdr(data)
    assert rx.u32() == xid[0] and rx.u32() == 1 and rx.u32() == 0
    rx.u32(); rx.opaque()
    assert rx.u32() == 0
    return rx


def s16(s):
    b = s.encode("utf-16-le")
    return struct.pack(">I", len(b)) + b + b"\0" * ((-len(b)) % 4)


mport = call(rpc.ports["portmap"], nfs.P_PORTMAP, 2, 3, struct.pack(">IIII", nfs.P_MOUNT, 1, 17, 0)).u32()
nport = call(rpc.ports["portmap"], nfs.P_PORTMAP, 2, 3, struct.pack(">IIII", nfs.P_NFS, 2, 17, 0)).u32()
check("portmap: mount + nfs ports", mport == rpc.ports["mount"] and nport == rpc.ports["nfs"])
ex = call(mport, nfs.P_MOUNT, 1, 5)
check("export list: / for our subnet", ex.u32() == 1 and ex.opaque().decode("utf-16-le") == "/" and ex.u32() == 1 and ex.opaque() == b"127.0.0.1/255.0.0.0")
mr = call(mport, nfs.P_MOUNT, 1, 1, s16("/"))
check("MNT / gives the all-zero root handle", mr.u32() == 0 and mr.opaque(32) == b"\0" * 32)
check("MNT of anything else fails", call(mport, nfs.P_MOUNT, 1, 1, s16("/Users")).u32() != 0)
lk = call(nport, nfs.P_NFS, 2, 4, b"\0" * 32 + s16("7.wav"))
st, fh = lk.u32(), lk.opaque(32)
lk.u32(); lk.u32(); lk.u32(); lk.u32(); lk.u32()
size = lk.u32()
check("LOOKUP 7.wav (UTF-16LE name)", st == 0 and size == wav.stat().st_size)
check("LOOKUP of a path outside the export fails", call(nport, nfs.P_NFS, 2, 4, b"\0" * 32 + s16("..")).u32() != 0
      and call(nport, nfs.P_NFS, 2, 4, b"\0" * 32 + s16("11.txt")).u32() != 0)
got_bytes = bytearray()
while len(got_bytes) < size:
    rd = call(nport, nfs.P_NFS, 2, 6, fh + struct.pack(">III", len(got_bytes), 32768, 0))
    assert rd.u32() == 0
    rd.opaque(68)
    chunk = rd.opaque()
    if not chunk:
        break
    got_bytes += chunk
check("READ 32 KiB chunks reproduce the file exactly", bytes(got_bytes) == wav.read_bytes(), f"{len(got_bytes)} bytes")
check("writes refused (read-only)", call(nport, nfs.P_NFS, 2, 8, fh + struct.pack(">IIII", 0, 0, 0, 0)).u32() == nfs.ERR_ROFS)
rpc.closing = True
check("stopping: export list empty, MNT refused", call(mport, nfs.P_MOUNT, 1, 5).u32() == 0 and call(mport, nfs.P_MOUNT, 1, 1, s16("/")).u32() != 0)

srv.close(); rpc.close()
print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
sys.exit(1 if FAILS else 0)
