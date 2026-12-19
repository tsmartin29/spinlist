"""How a player reads the audio file of a track it loads from LINK EXPORT: ONC RPC over UDP. A portmapper on 50111 (where
rekordbox has it; no root needed), a MOUNT v1 daemon, and a read-only NFS v2 server on 2049.

Locked down on purpose: the export holds only the library's playable tracks, as flat names "<track id>.<ext>" that
map to files SpinList already knows about. No directory listing, no writes, no other file on the Mac can be named. Names
arrive as UTF-16LE (Pioneer's quirk). Standards: RFC 1057 (RPC), RFC 1094 (NFS v2 and MOUNT v1)."""
import socket
import struct
import threading
import time

PORTMAP_PORT, NFS_PORT = 50111, 2049
P_PORTMAP, P_NFS, P_MOUNT = 100000, 100003, 100005
ROOT = b"\0" * 32
OK, ERR_NOENT, ERR_IO, ERR_ACCES, ERR_NOTDIR, ERR_ISDIR, ERR_ROFS, ERR_STALE = 0, 2, 5, 13, 20, 21, 30, 70
MAX_READ = 60000


class Xdr:
    def __init__(self, data):
        self.d, self.o = data, 0

    def u32(self):
        v = struct.unpack_from(">I", self.d, self.o)[0]
        self.o += 4
        return v

    def opaque(self, fixed=None):
        n = fixed if fixed is not None else self.u32()
        if n > len(self.d) - self.o:
            raise ValueError("short opaque")
        v = self.d[self.o:self.o + n]
        self.o += n + ((-n) % 4)
        return v


def _opaque(b):
    return struct.pack(">I", len(b)) + b + b"\0" * ((-len(b)) % 4)


def _accepted(xid, body, stat=0):
    return struct.pack(">IIIIII", xid, 1, 0, 0, 0, stat) + body


def file_handle(tid):
    return b"SPLT" + struct.pack(">Q", tid) + b"\0" * 20


def handle_track(fh):
    return struct.unpack_from(">Q", fh, 4)[0] if len(fh) == 32 and fh[:4] == b"SPLT" else None


def fattr(is_dir, size=0, fileid=1, mtime=0):
    t = int(mtime)
    return struct.pack(">17I", 2 if is_dir else 1, 0o40555 if is_dir else 0o100444, 2 if is_dir else 1, 0, 0, size, 8192, 0,
                       (size + 511) // 512, 1, fileid, t, 0, t, 0, t, 0)


class RpcServers:
    """Portmapper, MOUNT and NFS on one IP. `source.get()` is the library snapshot (lib.by_name, lib.tracks)."""

    def __init__(self, source, bind_ip, server_ip, netmask, log, iface=None, portmap_port=PORTMAP_PORT, nfs_port=NFS_PORT):
        self.source, self.log, self.server_ip, self.netmask = source, log, server_ip, netmask
        self.stop = threading.Event()
        self.socks = {}
        for name, port in (("portmap", portmap_port), ("mount", 0), ("nfs", nfs_port)):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 21)   # one READ reply is one big datagram (macOS default is 9 KiB)
            if iface:
                from .netif import pin
                pin(s, iface)
            s.bind((bind_ip, port))
            s.settimeout(0.5)
            self.socks[name] = s
        self.ports = {k: s.getsockname()[1] for k, s in self.socks.items()}
        self.mounted = set()
        self.reads = 0
        self.closing = False                                     # stopping: empty export list, no new mounts
        self._files = {}
        self._flock = threading.Lock()

    def start(self):
        for name, s in self.socks.items():
            threading.Thread(target=self._loop, args=(name, s), daemon=True, name=f"prolink-{name}").start()

    def close(self):
        self.stop.set()
        for s in self.socks.values():
            try:
                s.close()
            except OSError:
                pass
        with self._flock:
            for f, _ in self._files.values():
                f.close()
            self._files.clear()

    def _loop(self, name, s):
        while not self.stop.is_set():
            try:
                data, addr = s.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                reply = self.dispatch(data, addr)
            except Exception as e:                       # malformed packet: no reply, never crash
                self.log(f"{name}: ignored a bad request from {addr[0]} ({e!r})")
                reply = None
            if reply:
                try:
                    s.sendto(reply, addr)
                except OSError as e:
                    self.log(f"{name}: reply to {addr[0]} failed ({e})")

    # ------------------------------------------------------------------ RPC
    def dispatch(self, data, addr):
        x = Xdr(data)
        xid, mtype = x.u32(), x.u32()
        if mtype != 0:
            return None
        if x.u32() != 2:
            return struct.pack(">IIIIII", xid, 1, 1, 0, 2, 2)          # denied: RPC version mismatch
        prog, vers, proc = x.u32(), x.u32(), x.u32()
        x.u32(); x.opaque()                                          # credentials (AUTH_UNIX from players; not used)
        x.u32(); x.opaque()                                          # verifier
        if prog == P_PORTMAP:
            return self.portmap(xid, proc, x)
        if prog == P_MOUNT:
            return self.mount(xid, proc, x, addr)
        if prog == P_NFS:
            return self.nfs(xid, proc, x, addr) if vers == 2 else _accepted(xid, struct.pack(">II", 2, 2), 2)
        return _accepted(xid, b"", 1)                               # program unavailable

    def portmap(self, xid, proc, x):
        if proc == 0:
            return _accepted(xid, b"")
        if proc == 3:                                               # GETPORT(prog, vers, prot, port)
            prog, vers, prot, _ = x.u32(), x.u32(), x.u32(), x.u32()
            port = {P_MOUNT: self.ports["mount"], P_NFS: self.ports["nfs"]}.get(prog, 0) if prot == 17 else 0
            return _accepted(xid, struct.pack(">I", port))
        return _accepted(xid, b"", 3)

    def mount(self, xid, proc, x, addr):
        if proc in (0, 3, 4):                                       # NULL, UMNT, UMNTALL
            if proc in (3, 4):
                self.mounted.discard(addr[0])
            return _accepted(xid, b"")
        if proc == 1:                                               # MNT(path): only "/" is exported
            path = x.opaque().decode("utf-16-le", "replace").rstrip("\0")
            if path != "/" or self.closing:
                return _accepted(xid, struct.pack(">I", ERR_NOENT if path != "/" else ERR_ACCES))
            if addr[0] not in self.mounted:
                self.mounted.add(addr[0])
                self.log(f"player at {addr[0]} connected to the music export")
            return _accepted(xid, struct.pack(">I", OK) + ROOT)
        if proc == 5:                                               # EXPORT: "/" for our own subnet
            if self.closing:
                return _accepted(xid, struct.pack(">I", 0))
            group = f"{self.server_ip}/{self.netmask}".encode()
            body = struct.pack(">I", 1) + _opaque("/".encode("utf-16-le")) + struct.pack(">I", 1) + _opaque(group) + struct.pack(">II", 0, 0)
            return _accepted(xid, body)
        return _accepted(xid, b"", 3)

    def _attr_for(self, fh):
        if fh == ROOT:
            return OK, fattr(True, 4096, 1)
        tid = handle_track(fh)
        lib = self.source.get()
        t = lib.tracks.get(tid) if tid is not None else None
        if not t:
            return ERR_STALE, None
        try:
            st = __import__("os").stat(t["path"])
        except OSError:
            return ERR_NOENT, None
        return OK, fattr(False, st.st_size, 1000 + tid, st.st_mtime)

    def _open(self, tid, path):
        with self._flock:
            if tid in self._files:
                f, _ = self._files[tid]
                self._files[tid] = (f, time.monotonic())
                return f
            if len(self._files) >= 8:
                old = min(self._files, key=lambda k: self._files[k][1])
                self._files.pop(old)[0].close()
            f = open(path, "rb")
            self._files[tid] = (f, time.monotonic())
            return f

    def nfs(self, xid, proc, x, addr):
        if proc == 0:
            return _accepted(xid, b"")
        if proc == 1:                                               # GETATTR
            st, attr = self._attr_for(x.opaque(32))
            return _accepted(xid, struct.pack(">I", st) + (attr or b""))
        if proc == 4:                                               # LOOKUP(dir, name)
            d = x.opaque(32)
            name = x.opaque().decode("utf-16-le", "replace").split("\0")[0]
            if d != ROOT:
                return _accepted(xid, struct.pack(">I", ERR_NOTDIR))
            if name in ("", "."):
                return _accepted(xid, struct.pack(">I", OK) + ROOT + fattr(True, 4096, 1))
            tid = self.source.get().by_name.get(name.lower())
            if tid is None:
                return _accepted(xid, struct.pack(">I", ERR_NOENT))
            fh = file_handle(tid)
            st, attr = self._attr_for(fh)
            return _accepted(xid, struct.pack(">I", st) + (fh + attr if st == OK else b""))
        if proc == 6:                                               # READ(file, offset, count, totalcount)
            fh = x.opaque(32)
            offset, count = x.u32(), x.u32()
            tid = handle_track(fh)
            if fh == ROOT:
                return _accepted(xid, struct.pack(">I", ERR_ISDIR))
            st, attr = self._attr_for(fh)
            if st != OK:
                return _accepted(xid, struct.pack(">I", st))
            t = self.source.get().tracks[tid]
            try:
                f = self._open(tid, t["path"])
                with self._flock:
                    f.seek(offset)
                    data = f.read(min(count, MAX_READ))
            except OSError:
                return _accepted(xid, struct.pack(">I", ERR_IO))
            self.reads += 1
            return _accepted(xid, struct.pack(">I", OK) + attr + _opaque(data))
        if proc == 17:                                              # STATFS
            return _accepted(xid, struct.pack(">6I", OK, 8192, 8192, 0, 0, 0))
        if proc in (2, 8, 9, 10, 11, 12, 13, 14, 15):                # anything that would write
            return _accepted(xid, struct.pack(">I", ERR_ROFS))
        return _accepted(xid, struct.pack(">I", ERR_ACCES))
