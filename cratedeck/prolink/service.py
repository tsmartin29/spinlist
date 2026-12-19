"""LINK EXPORT: SpinList on the Pro DJ Link network as a rekordbox-type source, so players on Ethernet browse the library and
load tracks from the Mac with no USB stick.

Sequence (rekordbox 7 with CDJ-3000s): listen ~2 s (refuse if a real rekordbox is already on the link), first-stage claims
x3, second-stage claims for numbers 17, 18, 41-44 x6 rounds (100 ms apart), then a keep-alive every 2 s and a 0x29 status
every 100 ms. Players answer the first keep-alive with 0x10; we reply 0x11 (our name, shown under SOURCE). They then query
the portmapper / MOUNT export, MNT "/", ask 0x05 media info (answered 0x06) and send one 0x46 link ping (answered 0x47).
Browsing is the dbserver (TCP 12523), loading reads the file over NFS. Stopping sends 0x16 to each player (they re-read the
now empty export and unmount), then a leave packet."""
import collections
import socket
import threading
import time

from . import netif, packets as P
from .. import msgs
from ..msgs import Msg
from .dbserver import DBServer
from .library import Source
from .nfs import RpcServers

NAME = "SpinList"


class LinkExport:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.state = "off"                 # off | listening | claiming | on | error
        self.error = None
        self._err_msg = None
        self.iface = None
        self.players = {}                  # ip -> dict
        self.log_lines = collections.deque(maxlen=60)
        self.stop_evt = threading.Event()
        self.socks, self.servers = [], []
        self.source = None

    # ------------------------------------------------------------------ public
    def status(self):
        with self.lock:
            now = time.monotonic()
            rpc = getattr(self, "rpc", None)
            players = [dict(number=p["number"], name=p["name"], ip=ip, linked=p.get("linked", False), mounted=ip in (rpc.mounted if rpc else ()),
                            loading=p.get("loading"), seen=round(now - p["seen"], 1))
                       for ip, p in sorted(self.players.items(), key=lambda kv: kv[1]["number"]) if now - p["seen"] < 10]
            out = dict(state=self.state, running=self.running, error=self.error, name=NAME, number=P.DEVICE_NUMBER,
                       interface=self.iface and dict(name=self.iface["name"], label=self.iface["label"], ip=self.iface["ip"]),
                       interfaces=netif.interfaces(), players=players, log=list(self.log_lines)[-20:],
                       reads=getattr(getattr(self, "rpc", None), "reads", 0))
            if self._err_msg is not None and self.error:
                out.update(msgs.fields("error", self._err_msg))
            return out

    def log(self, msg):
        with self.lock:
            self.log_lines.append(time.strftime("%H:%M:%S ") + msg)

    def start(self, iface_name=None, library_path=None, _test_iface=None):
        with self.lock:
            if self.running:
                return
            self.running, self.state, self.error, self._err_msg, self.players = True, "listening", None, None, {}
            self.stop_evt = threading.Event()
        try:
            ifs = [_test_iface] if _test_iface else netif.interfaces()
            if iface_name:
                ifs = [i for i in ifs if i["name"] == iface_name] or ifs
            if not ifs:
                raise RuntimeError(Msg("No wired network connection. Connect the Mac to the players (or their switch) with an Ethernet cable.", "prolink.err.no_network"))
            self.iface = ifs[0]
            self.source = Source(library_path)
            self.source.get()
            self._open_sockets()
            threading.Thread(target=self._run, args=(ifs,), daemon=True, name="prolink-main").start()
        except Exception as e:
            self._fail(e)
            raise

    def stop(self):
        with self.lock:
            if not self.running:
                return
        try:
            # players drop the source cleanly: told the export changed, they re-read the (now empty) export list and unmount
            if getattr(self, "rpc", None):
                self.rpc.closing = True                      # the export list is empty from now on
            for ip, p in list(self.players.items()):
                self._send(P.export_changed(NAME, P.DEVICE_NUMBER), (ip, P.PORT_STATUS))
            time.sleep(1.0)
            self._broadcast(P.leave(NAME, P.DEVICE_NUMBER, self.iface["ip"]), P.PORT_ANNOUNCE)
        except Exception:
            pass
        self._shutdown("off")
        self.log("LINK EXPORT off")

    # ------------------------------------------------------------------ internals
    def _fail(self, e):
        self.error = str(e)
        self._err_msg = msgs.of(e)
        self.log(f"stopped: {e}")
        self._shutdown("error")

    def _shutdown(self, state):
        self.stop_evt.set()
        for s in self.servers:
            s.close()
        for s in self.socks:
            try:
                s.close()
            except OSError:
                pass
        with self.lock:
            self.servers, self.socks = [], []
            self.running, self.state = False, state

    def _udp(self, port, bind="0.0.0.0"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        netif.pin(s, self.iface)
        s.bind((bind, port))
        s.settimeout(0.3)
        self.socks.append(s)
        return s

    def _open_sockets(self):
        self.s_announce = self._udp(P.PORT_ANNOUNCE)
        self.s_status = self._udp(P.PORT_STATUS)
        self.s_send = self._udp(0, self.iface["ip"])
        try:
            self.s_beat = self._udp(P.PORT_BEAT)          # listened to only so the port shows as taken by us
        except OSError:
            self.s_beat = None

    def _send(self, data, addr):
        try:
            self.s_send.sendto(data, addr)
        except OSError as e:
            self.log(f"send to {addr[0]} failed ({e})")

    def _broadcast(self, data, port):
        self._send(data, (self.iface["broadcast"], port))

    def _run(self, ifs):
        try:
            threading.Thread(target=self._recv_loop, args=(self.s_announce,), daemon=True, name="prolink-50000").start()
            threading.Thread(target=self._recv_loop, args=(self.s_status,), daemon=True, name="prolink-50002").start()
            if self.stop_evt.wait(2.0):                       # listen first: is a rekordbox already serving this link?
                return
            rb = [p for p in self.players.values() if p.get("device_type") == P.DEV_REKORDBOX]
            if rb:
                raise RuntimeError(Msg(f"rekordbox is already on this network ({rb[0]['name']} at {rb[0]['ip']}). Players stop loading "
                                       "when two rekordbox-type sources share a link: close LINK EXPORT in rekordbox first.", "prolink.err.rekordbox_present",
                                       name=str(rb[0]["name"]), ip=str(rb[0]["ip"])))
            ip, mac = self.iface["ip"], netif.mac_bytes(self.iface["mac"])
            self.source_servers(ip)
            with self.lock:
                self.state = "claiming"
            for n in (1, 2, 3):
                self._broadcast(P.claim1(NAME, mac, n), P.PORT_ANNOUNCE)
                if self.stop_evt.wait(0.1):
                    return
            for rnd in range(1, 7):
                for slot in P.CLAIM_SLOTS:
                    self._broadcast(P.claim2(NAME, ip, mac, slot, rnd), P.PORT_ANNOUNCE)
                    if self.stop_evt.wait(0.1):
                        return
            with self.lock:
                self.state = "on"
            self.log(f"LINK EXPORT on {self.iface['label']} ({ip}): players can pick “{NAME}” under SOURCE / LINK")
            next_ka = 0
            while not self.stop_evt.is_set():
                now = time.monotonic()
                if now >= next_ka:
                    peers = 1 + len([p for p in self.players.values() if now - p["seen"] < 10])
                    self._broadcast(P.keepalive(NAME, P.DEVICE_NUMBER, mac, ip, peers), P.PORT_ANNOUNCE)
                    next_ka = now + 2.0
                self._broadcast(P.mixer_status(NAME, P.DEVICE_NUMBER), P.PORT_STATUS)
                self.stop_evt.wait(0.1)
        except Exception as e:
            if not self.stop_evt.is_set():
                self._fail(e)

    def source_servers(self, ip):
        db = DBServer(self.source, P.DEVICE_NUMBER, ip, self.log)
        self.rpc = RpcServers(self.source, ip, ip, self.iface["netmask"], self.log, iface=self.iface)
        self.servers = [db, self.rpc]
        db.start()
        self.rpc.start()

    def _player(self, ip, number, name):
        with self.lock:
            p = self.players.setdefault(ip, dict(number=number, name=name, seen=0))
            p.update(number=number or p["number"], name=name or p["name"], seen=time.monotonic())
            return p

    def _recv_loop(self, sock):
        while not self.stop_evt.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if addr[0] == self.iface["ip"]:
                continue                                     # our own broadcasts
            pkt = P.parse(data)
            if not pkt:
                continue
            try:
                self._on_packet(pkt, addr)
            except Exception as e:
                self.log(f"ignored a packet from {addr[0]} ({e!r})")

    def _on_packet(self, pkt, addr):
        ip, kind = addr[0], pkt["kind"]
        if pkt["port"] == P.PORT_ANNOUNCE:
            if kind == P.K_KEEPALIVE:
                p = self._player(pkt["ip"], pkt["number"], pkt["name"])
                p["device_type"] = pkt["device_type"]
                if pkt["device_type"] == P.DEV_REKORDBOX and self.state == "on":
                    self.log(f"warning: another rekordbox-type source appeared ({pkt['name']} at {pkt['ip']})")
            elif kind in (P.K_CLAIM2, P.K_CLAIM3) and pkt.get("number") == P.DEVICE_NUMBER and self.state in ("claiming", "on"):
                self.log(f"warning: {pkt['name']} is claiming device number {P.DEVICE_NUMBER}")
            elif kind == P.K_LEAVE:
                with self.lock:
                    self.players.pop(pkt.get("ip"), None)
            return
        if self.state != "on":
            return
        p = self._player(ip, pkt.get("number"), pkt.get("name"))
        dest = (ip, P.PORT_STATUS)
        if kind == P.K_HELLO:
            self._send(P.hello_reply(NAME, P.DEVICE_NUMBER, NAME), dest)
            if not p.get("helloed"):
                p["helloed"] = True
                self.log(f"{pkt['name']} (player {pkt['number']}) sees SpinList")
        elif kind == P.K_MEDIA_QUERY and pkt.get("target") == P.DEVICE_NUMBER:
            lib = self.source.get()
            self._send(P.media_response(NAME, P.DEVICE_NUMBER, pkt.get("slot", P.SLOT_REKORDBOX), NAME, len(lib.tracks),
                                        len(lib.playlists)), dest)
        elif kind == P.K_LINK_PING:
            self._send(P.link_reply(NAME, P.DEVICE_NUMBER, P.SLOT_REKORDBOX), dest)
            if not p.get("linked"):
                p["linked"] = True
                self.log(f"{pkt['name']} (player {pkt['number']}) linked to SpinList")


SERVICE = LinkExport()
