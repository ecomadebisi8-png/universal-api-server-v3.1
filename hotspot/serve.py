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

OUI_VENDORS = [
    ("00:1b:63", "Apple"), ("00:1e:c2", "Apple"), ("00:23:df", "Apple"),
    ("00:25:00", "Apple"), ("00:26:bb", "Apple"), ("3c:07:54", "Apple"),
    ("40:cb:c0", "Apple"), ("54:26:96", "Apple"), ("a4:83:e7", "Apple"),
    ("00:12:fb", "Samsung"), ("00:16:6c", "Samsung"), ("00:1d:25", "Samsung"),
    ("34:23:ba", "Samsung"), ("78:1f:db", "Samsung"), ("b4:07:f9", "Samsung"),
    ("00:e0:4c", "Realtek"), ("52:54:00", "QEMU/VM"), ("ae:b4:fd", "Dell"),
    ("00:14:22", "Dell"), ("18:03:73", "Dell"), ("f8:bc:12", "Dell"),
    ("00:1e:10", "Intel"), ("00:24:d7", "Intel"), ("34:13:e8", "Intel"),
    ("3c:fd:fe", "Intel"), ("94:65:9c", "Intel"), ("a0:ce:c8", "Intel"),
    ("00:19:c5", "Sony"), ("00:1c:bf", "Intel"), ("30:52:cb", "Liteon"),
    ("00:0c:29", "VMware"), ("08:00:27", "VirtualBox"), ("00:50:56", "VMware"),
    ("00:1a:11", "Google"), ("f4:f5:d8", "Google"), ("3c:5a:b4", "Google"),
    ("00:9a:cd", "Huawei"), ("00:e0:fc", "Huawei"), ("28:6e:d4", "Huawei"),
    ("48:db:50", "Huawei"), ("e0:24:7f", "Huawei"), ("30:d1:7e", "Huawei"),
    ("00:ec:0a", "Xiaomi"), ("34:ce:00", "Xiaomi"), ("78:11:dc", "Xiaomi"),
    ("8c:be:be", "Xiaomi"), ("f0:b4:29", "Xiaomi"), ("50:8f:4c", "Xiaomi"),
    ("00:0e:8f", "Sercomm"), ("00:23:cd", "Tecno"), ("98:59:49", "Tecno"),
    ("00:66:4b", "Huawei"), ("9c:e6:5e", "Huawei"), ("68:a0:f6", "Huawei"),
    ("00:15:ff", "Nokia"), ("00:1f:5c", "Nokia"), ("c8:d7:19", "Vivo"),
    ("00:0e:58", "Sonos"), ("00:04:20", "Slim Devices"), ("b8:27:eb", "Raspberry Pi"),
    ("dc:a6:32", "Raspberry Pi"), ("00:1d:0f", "TP-Link"), ("50:c7:bf", "TP-Link"),
    ("a4:2b:b0", "TP-Link"), ("00:0a:f5", "Airgo"), ("20:47:da", "Infinix"),
    ("00:07:61", "Micro-star"), ("ac:89:f6", "Amazon"), ("44:65:0d", "Amazon"),
    ("00:24:e4", "Withings"), ("5c:cf:7f", "Espressif"), ("24:0a:c4", "Espressif"),
]

def oui_vendor(mac):
    p = (mac or "").strip().lower()[:8]
    for pre, name in OUI_VENDORS:
        if p.startswith(pre):
            return name
    return "Unknown device"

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
                                        "online": True, "vendor": oui_vendor(mac),
                                        "readable": time.strftime("%H:%M:%S", time.localtime(now))}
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
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

if __name__ == "__main__":
    threading.Thread(target=watcher, daemon=True).start()
    ip = socket.gethostbyname(socket.gethostname())
    print(f"Dashboard: http://{ip}:{PORT}/  (on your phone browser)")
    print(f"Or local: http://127.0.0.1:{PORT}/")
    os.chdir(DIR)
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()