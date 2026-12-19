"""Which network interface LINK EXPORT talks on: wired IPv4 interfaces only (Ethernet, USB/Thunderbolt LAN adapters), never
Wi-Fi. Sockets are pinned to the chosen interface so nothing is announced or served anywhere else."""
import ipaddress
import re
import socket
import subprocess

IP_BOUND_IF = 25                       # macOS <netinet/in.h>: pin a socket to one interface
_SKIP = re.compile(r"^(lo|gif|stf|utun|awdl|llw|bridge|ap|anpi|vmenet|p2p)\d*")


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return ""


def hardware_ports():
    """{"en7": "USB 10/100/1G/2.5G LAN", "en0": "Wi-Fi", ...}"""
    out, port = {}, None
    for line in _run(["networksetup", "-listallhardwareports"]).splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port:
            out[line.split(":", 1)[1].strip()] = port
    return out


def interfaces():
    """Wired IPv4 interfaces that are up: [{name, label, ip, netmask, broadcast, mac}]."""
    ports = hardware_ports()
    found, cur = [], None
    for line in _run(["ifconfig"]).splitlines():
        m = re.match(r"^([a-z0-9]+): flags=\d+<([^>]*)>", line)
        if m:
            cur = dict(name=m.group(1), up="UP" in m.group(2).split(",") and "RUNNING" in m.group(2).split(","), mac=None, addrs=[])
            found.append(cur)
            continue
        if not cur:
            continue
        s = line.strip()
        if s.startswith("ether "):
            cur["mac"] = s.split()[1]
        elif s.startswith("inet "):
            p = s.split()
            ip = p[1]
            mask = p[p.index("netmask") + 1] if "netmask" in p else "0xffff0000"
            mask = str(ipaddress.IPv4Address(int(mask, 16))) if mask.startswith("0x") else mask
            bc = p[p.index("broadcast") + 1] if "broadcast" in p else str(ipaddress.IPv4Network(f"{ip}/{mask}", strict=False).broadcast_address)
            cur["addrs"].append((ip, mask, bc))
    out = []
    for i in found:
        label = ports.get(i["name"], "")
        if _SKIP.match(i["name"]) or not i["up"] or not i["addrs"] or not i["mac"] or label == "Wi-Fi":
            continue
        ip, mask, bc = i["addrs"][0]
        out.append(dict(name=i["name"], label=label or i["name"], ip=ip, netmask=mask, broadcast=bc, mac=i["mac"],
                        link_local=ip.startswith("169.254.")))
    return out


def mac_bytes(mac):
    return bytes(int(x, 16) for x in mac.split(":"))


def in_subnet(iface, ip):
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(f"{iface['ip']}/{iface['netmask']}", strict=False)
    except ValueError:
        return False


def pin(sock, iface):
    """Bind a socket's traffic to one interface (macOS IP_BOUND_IF)."""
    try:
        sock.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, socket.if_nametoindex(iface["name"]))
    except OSError:
        pass
