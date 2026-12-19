"""dbserver ("remote database") wire format: the TCP protocol players use to browse a source and fetch track data.

A stream of typed fields: 0f/10/11 = 1/2/4-byte big-endian number, 14 = blob (4-byte length + bytes), 26 = UTF-16BE string
(4-byte length in UTF-16 units including the NUL, then the units, then 00 00). A message is: number magic 0x872349ae,
number transaction id, 2-byte type, 1-byte argument count, a blob with one tag per argument (02 string, 03 blob, 06 number),
then the arguments. A blob whose preceding number argument (its length) is 0 is left out of the stream entirely.
Source: Deep Symmetry's DJ Link analysis, plus rekordbox 7 captures (one tag per argument, no 12-byte padding)."""
import struct

MAGIC = 0x872349AE
SETUP_TXID = 0xFFFFFFFE
F1, F2, F4, FBLOB, FSTR = 0x0F, 0x10, 0x11, 0x14, 0x26
TAG_STR, TAG_BLOB, TAG_NUM = 0x02, 0x03, 0x06

DISCOVERY_QUERY = b"\x00\x00\x00\x0fRemoteDBServer\x00"


class Closed(Exception):
    pass


class Bad(Exception):
    pass


class Str(str):
    """A string argument (plain ints are numbers, bytes are blobs)."""


def num4(v):
    return bytes([F4]) + struct.pack(">I", v & 0xFFFFFFFF)


def blob(b):
    return bytes([FBLOB]) + struct.pack(">I", len(b)) + b


def string(s):
    u = s.encode("utf-16-be")
    return bytes([FSTR]) + struct.pack(">I", len(u) // 2 + 1) + u + b"\0\0"


def encode(txid, mtype, args):
    tags = bytes(TAG_STR if isinstance(a, Str) else TAG_BLOB if isinstance(a, (bytes, bytearray)) else TAG_NUM for a in args)
    out = [num4(MAGIC), num4(txid), bytes([F2]) + struct.pack(">H", mtype), bytes([F1, len(args)]), blob(tags)]
    for i, a in enumerate(args):
        if isinstance(a, Str):
            out.append(string(a))
        elif isinstance(a, (bytes, bytearray)):
            if not a and i > 0 and not isinstance(args[i - 1], (Str, bytes, bytearray)) and args[i - 1] == 0:
                continue                                   # empty blob after a zero length: not sent
            out.append(blob(bytes(a)))
        else:
            out.append(num4(int(a)))
    return b"".join(out)


def item(parent=0, id=0, label1="", label2="", type=0, flags=0, artwork=0, position=0, a10=0, a11=0, a12=0, label3="", a15=0):
    """A menu item: rekordbox 7's 16 arguments. String lengths are UTF-16 bytes including the NUL."""
    ln = lambda s: (len(s.encode("utf-16-be")) // 2 + 1) * 2
    return [parent, id, ln(label1), Str(label1), ln(label2), Str(label2), type, flags, artwork, position, a10, a11, a12,
            ln(label3), Str(label3), a15]


class Reader:
    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def take(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise Closed()
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def field(self):
        t = self.take(1)[0]
        if t == F1:
            return t, self.take(1)[0]
        if t == F2:
            return t, struct.unpack(">H", self.take(2))[0]
        if t == F4:
            return t, struct.unpack(">I", self.take(4))[0]
        if t == FBLOB:
            n = struct.unpack(">I", self.take(4))[0]
            if n > 16 << 20:
                raise Bad("blob too big")
            return t, self.take(n)
        if t == FSTR:
            n = struct.unpack(">I", self.take(4))[0]
            if n > 1 << 16:
                raise Bad("string too long")
            return t, self.take(n * 2).decode("utf-16-be", "replace").rstrip("\0")
        raise Bad(f"unknown field type {t:#04x}")

    def number(self):
        t, v = self.field()
        if t not in (F1, F2, F4):
            raise Bad("expected a number")
        return v

    def message(self):
        if self.number() != MAGIC:
            raise Bad("bad magic")
        txid = self.number()
        mtype = self.number()
        argc = self.number()
        t, tags = self.field()
        if t != FBLOB or argc > len(tags):
            raise Bad("bad argument tags")
        args = []
        for i in range(argc):
            tag = tags[i]
            if tag == TAG_BLOB and args and isinstance(args[-1], int) and args[-1] == 0:
                args.append(b"")                           # its zero length came first: nothing on the wire
                continue
            t, v = self.field()
            args.append(Str(v) if t == FSTR else v)
        return txid, mtype, args
