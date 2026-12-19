"""Pro DJ Link UDP packets for a rekordbox-type ("Link Export") source: ports 50000 (claim / keep-alive) and 50002 (hello,
media, link). Pure byte functions, no sockets.

Layouts come from public protocol analysis (Deep Symmetry's DJ Link packet analysis) and from packets rekordbox 7 sent to
CDJ-3000s, published as test fixtures by other interoperability projects. Nothing here is copied code. tests/prolink_test.py
checks every encoder against those rekordbox 7 bytes."""
import ipaddress
import struct

MAGIC = b"Qspt1WmJOL"
PORT_ANNOUNCE, PORT_BEAT, PORT_STATUS = 50000, 50001, 50002

DEVICE_NUMBER = 17                       # rekordbox's own number on the link
SLOT_REKORDBOX = 4
CLAIM_SLOTS = (17, 18, 41, 42, 43, 44)   # rekordbox 7 sends second-stage claims for all of these

# 50000 packet kinds
K_CLAIM1, K_CLAIM2, K_CLAIM3, K_KEEPALIVE, K_LEAVE, K_ANNOUNCE = 0x00, 0x02, 0x04, 0x06, 0x08, 0x0A
# 50002 packet kinds
K_MEDIA_QUERY, K_MEDIA_RESPONSE, K_CDJ_STATUS, K_HELLO, K_HELLO_REPLY = 0x05, 0x06, 0x0A, 0x10, 0x11
K_EXPORT_CHANGED, K_LOAD, K_LOAD_ACK, K_MIXER_STATUS, K_LINK_PING, K_LINK_REPLY = 0x16, 0x19, 0x1A, 0x29, 0x46, 0x47

DEV_CDJ, DEV_MIXER, DEV_REKORDBOX = 1, 2, 4   # keep-alive byte 0x34


def _name20(name):
    return name.encode("ascii", "replace")[:20].ljust(20, b"\0")


def _ip(ip):
    return ipaddress.IPv4Address(ip).packed


def _a50000(kind, name, payload):
    """50000 header: magic, kind, 0, name[20], 01, 03 (structure version, rekordbox 7 and CDJ-3000), total length."""
    body = MAGIC + bytes([kind, 0]) + _name20(name) + b"\x01\x03"
    return body + struct.pack(">H", len(body) + 2 + len(payload)) + payload


def claim1(name, mac, counter):
    return _a50000(K_CLAIM1, name, bytes([counter, DEV_REKORDBOX]) + mac)


def claim2(name, ip, mac, number, counter):
    return _a50000(K_CLAIM2, name, _ip(ip) + mac + bytes([number, counter, DEV_REKORDBOX, 1]))


def keepalive(name, number, mac, ip, peers):
    return _a50000(K_KEEPALIVE, name, bytes([number, 1]) + mac + _ip(ip) + bytes([peers & 0xFF, 1, 0, 0, DEV_REKORDBOX, 8]))


def leave(name, number, ip):
    return _a50000(K_LEAVE, name, bytes([number]) + _ip(ip))


def _s50002(kind, name, number, payload, version=1):
    """50002 header: magic, kind, name[20], 01, version, device number, length of what follows."""
    return MAGIC + bytes([kind]) + _name20(name) + bytes([1, version, number]) + struct.pack(">H", len(payload)) + payload


def _utf16(s, size):
    return s.encode("utf-16-be")[:size - 2].ljust(size, b"\0")


def hello_reply(name, number, host):
    """0x11: who we are, sent to a player that asked with 0x10. The host name is what the player lists under SOURCE."""
    return _s50002(K_HELLO_REPLY, name, number, bytes([number, 1, 0, 0]) + _utf16(host, 256))


def export_changed(name, number):
    """0x16: makes players re-read our NFS export list (sent when we stop, so they unmount)."""
    return _s50002(K_EXPORT_CHANGED, name, number, b"", version=1) + b"\0" * 12


def mixer_status(name, number):
    """0x29: the status rekordbox broadcasts about ten times a second."""
    b = bytearray(_s50002(K_MIXER_STATUS, name, number, bytes([number, 0, 0, 0xC0, 0, 0x10, 0, 0, 0, 0, 0, 0, 0, 0x10, 0, 0, 0, 0x09, 0xFF, 0])))
    struct.pack_into(">H", b, 0x22, len(b))           # this one carries the whole packet's length
    return bytes(b)


def media_response(name, number, slot, media_name, tracks, playlists, settings=True):
    """0x06: answer to a player's media query for our slot."""
    p = struct.pack(">II", number, slot) + _utf16(media_name, 64) + b"\0" * 24 + b"\0" * 32
    p += struct.pack(">IHHIQQ", tracks, 0, 0x0101 if settings else 0x0100, playlists, 0, 0)
    return _s50002(K_MEDIA_RESPONSE, name, number, p)


def link_reply(name, number, slot):
    """0x47: answer to a player's 0x46 link ping."""
    p = bytes([number, slot, 0, 0]) + bytes.fromhex("12345678") + struct.pack(">I", 1) + b"\x01" * 9 + b"\0" * 15
    return _s50002(K_LINK_REPLY, name, number, p)


def parse(data):
    """Decode enough of any Pro DJ Link UDP packet to act on it. Returns a dict or None (never raises)."""
    try:
        if len(data) < 0x24 or not data.startswith(MAGIC):
            return None
        kind = data[0x0A]
        out = dict(kind=kind, raw=data)
        if data[0x0B] == 0 and len(data) >= 0x24 and data[0x20] == 1 and kind in (0, 2, 4, 6, 8, 0x0A):
            out["port"] = PORT_ANNOUNCE
            out["name"] = data[0x0C:0x20].split(b"\0")[0].decode("ascii", "replace")
            if kind == K_KEEPALIVE and len(data) >= 0x36:
                out.update(number=data[0x24], mac=data[0x26:0x2C], ip=str(ipaddress.IPv4Address(data[0x2C:0x30])),
                           peers=data[0x30], device_type=data[0x34])
            elif kind == K_CLAIM2 and len(data) >= 0x32:
                out.update(ip=str(ipaddress.IPv4Address(data[0x24:0x28])), number=data[0x2E], device_type=data[0x30])
            elif kind == K_CLAIM3 and len(data) >= 0x26:
                out.update(number=data[0x24])
            elif kind == K_LEAVE and len(data) >= 0x29:
                out.update(number=data[0x24], ip=str(ipaddress.IPv4Address(data[0x25:0x29])))
            return out
        out["port"] = PORT_STATUS
        out["name"] = data[0x0B:0x1F].split(b"\0")[0].decode("ascii", "replace")
        out["number"] = data[0x21]
        p = data[0x24:]
        if kind == K_MEDIA_QUERY and len(data) >= 0x30:
            out.update(ip=str(ipaddress.IPv4Address(data[0x24:0x28])), target=data[0x2B], slot=data[0x2F])
        elif kind == K_LINK_PING and len(p) >= 2:
            out.update(slot=p[1])
        elif kind == K_CDJ_STATUS and len(data) >= 0x30:
            out.update(loaded_from=data[0x28], loaded_slot=data[0x29], track_id=struct.unpack(">I", data[0x2C:0x30])[0])
        return out
    except Exception:
        return None
