#!/usr/bin/env python3
"""Hotspot Control Center - watches connected clients via ADB and serves a live dashboard."""
import subprocess, threading, json, time, os, sys, socket
from http.server import HTTPServer, SimpleHTTPRequestHandler

ADB = r"C:/Users/Temiloluwa/Downloads/platform-tools-latest-windows/platform-tools/adb.exe"
DIR = os.path.dirname(os.path.abspath(__file__))
PORT = 8765
clients = {}   # mac -> {ip, vendor_guess, first_seen, last_seen}
lock = threading.Lock()

def adb_neigh():
    # /proc/net/arp is fast; "ip neigh" hangs on this Infinix (MediaTek)
    out = sh(["shell", "cat", "/proc/net/arp"], timeout=15)
    rows = []
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) >= 6 and f[5] in ("ap0", "ap1", "wlan1", "wlan2") and f[1] == "0x1" and f[2] == "0x2":
            rows.append((f[0], f[5], f[3]))  # ip, iface, mac
    return rows

def sh(args, timeout=25):
    try:
        return subprocess.run([ADB] + args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""

def bad_mac(mac):
    m = (mac or "").strip().lower()
    return not m or ":" not in m or m == "00:00:00:00:00:00" or m.endswith((":ff", "ff:ff"))

def scan():
    rows = adb_neigh()
    if not rows:
        return []
    out = sh(["shell", "ip", "route"])
    routes_sn = []
    for line in out.splitlines():
        p = line.split()
        if len(p) >= 3 and (p[2].startswith(("ap", "soft")) or p[2] == "wlan1"):
            routes_sn.append(p[0])
    active = []
    for ip, iface, mac in rows:
        if bad_mac(mac):
            continue
        mac = mac.strip().lower()
        is_ap_iface = iface.startswith(("ap", "soft")) or iface in ("wlan1", "wlan2")
        if not is_ap_iface:
            for sn in routes_sn:
                prefix = ".".join(sn.split(".")[:3])
                if prefix and ip.startswith(prefix + "."):
                    is_ap_iface = True
                    break
        if is_ap_iface:
            active.append((ip, iface, mac))
    return active

def watcher():
    while True:
        now = time.time()
        try:
            active = scan()
            with lock:
                for ip, iface, mac in active:
                    c = clients.get(mac)
                    if c:
                        c["ip"] = ip
                        c["last_seen"] = now
                        c["online"] = True
                    else:
                        clients[mac] = {"mac": mac, "ip": ip, "first_seen": now, "last_seen": now,
                                        "online": True, "readable": time.strftime("%H:%M:%S", time.localtime(now))}
                for mac, c in clients.items():
                    if now - c["last_seen"] > 25:
                        c["online"] = False
                data = sorted(clients.values(), key=lambda c: c["first_seen"])
                online_count = sum(1 for c in data if c["online"])
            payload = {"updated": now, "online": online_count, "total": len(data), "clients": data}
        except Exception as e:
            payload = {"updated": now, "error": str(e), "online": 0, "total": 0, "clients": []}
        with open(os.path.join(DIR, "data.json"), "w") as f:
            json.dump(payload, f)
        time.sleep(4)

class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    threading.Thread(target=watcher, daemon=True).start()
    ip = socket.gethostbyname(socket.gethostname())
    print(f"Dashboard: http://{ip}:{PORT}/  (on your phone browser)")
    print(f"Or local: http://127.0.0.1:{PORT}/")
    os.chdir(DIR)
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()