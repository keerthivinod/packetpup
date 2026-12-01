"""PacketPup professional tools (Phase 1). Standard library only, no admin rights needed.

  watch    uptime monitor for important devices and sites   (ideas: Uptime Kuma, Gatus)
  trace    live route tracer with per-hop loss and ISP names  (ideas: trippy, mtr, NextTrace)
  lan      subnet scanner + device inventory + new-device alerts (ideas: Angry IP, NETworkManager, WatchYourLAN)
  apps     which app is using the bandwidth                    (ideas: Sniffnet, bandwhich; macOS nettop)
  checkup  DHCP / DNS race / captive portal / MTU / proxy / IPv6 / public IP and ISP (ideas: NETworkManager, namebench)
  apinfo   access point details from beacons: load, clients, roaming support, security, AP name/model, Wi-Fi generation
  linkq    Wi-Fi link quality from the macOS system log: failed transmissions, SNR, Bluetooth airtime
  sla      monthly provider SLA report

All code here is original (MIT). Projects above were studied for ideas only.
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import datetime as dt
import html
import ipaddress
import json
import re
import socket
import ssl
import statistics
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import core as C

SCHEMA = """
CREATE TABLE IF NOT EXISTS watch_checks(id INTEGER PRIMARY KEY, ts REAL, name TEXT, ok INTEGER, ms REAL, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_watch_checks ON watch_checks(name, ts);
CREATE TABLE IF NOT EXISTS incidents(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, start REAL, end REAL, cause TEXT);
CREATE TABLE IF NOT EXISTS lan_hosts(key TEXT, subnet TEXT, ip TEXT, mac TEXT, vendor TEXT, name TEXT, ports TEXT,
  kind TEXT, label TEXT, known INTEGER DEFAULT 0, first_seen REAL, last_seen REAL, PRIMARY KEY(key, subnet));
CREATE TABLE IF NOT EXISTS lan_scans(id INTEGER PRIMARY KEY, ts REAL, subnet TEXT, ssid TEXT, alive INTEGER, new INTEGER, secs REAL);
CREATE TABLE IF NOT EXISTS traces(id INTEGER PRIMARY KEY, ts REAL, target TEXT, verdict TEXT, hops TEXT);
CREATE TABLE IF NOT EXISTS public_ip(ts REAL, ip TEXT, asn TEXT, org TEXT, city TEXT);
CREATE TABLE IF NOT EXISTS dhcp_seen(ts REAL, ssid TEXT, server TEXT, router TEXT, dns TEXT, lease_s INTEGER);
CREATE TABLE IF NOT EXISTS ap_info(bssid TEXT PRIMARY KEY, ssid TEXT, last_seen REAL, rssi INTEGER, channel INTEGER,
  stations INTEGER, util_pct REAL, k INTEGER, v INTEGER, r INTEGER, security TEXT, ap_name TEXT, model TEXT,
  tx_power_dbm INTEGER, gen TEXT, country TEXT);
CREATE TABLE IF NOT EXISTS ap_load(ts REAL, bssid TEXT, stations INTEGER, util_pct REAL);
CREATE INDEX IF NOT EXISTS ix_ap_load ON ap_load(bssid, ts);
CREATE TABLE IF NOT EXISTS link_quality(ts REAL, bssid TEXT, rssi INTEGER, snr INTEGER, tx_kbps INTEGER, rx_kbps INTEGER,
  rx_per REAL, tx_ok INTEGER, tx_bad INTEGER, tx_fail_pct REAL, bt_air_pct REAL);
"""

WATCH_JSON = C.DATA / "watch.json"        # live watch-list status for the app
REPORTS = C.DATA / "reports"


def db():
    con = C.db()
    con.executescript(SCHEMA)
    return con


def _pool(n):
    return cf.ThreadPoolExecutor(max_workers=n)


def _iface():
    out = C.run(["route", "-n", "get", "default"])
    m = re.search(r"interface:\s*(\S+)", out)
    return m.group(1) if m else "en0"


def _is_private(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def _cgnat(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


# =================================================================== ASN lookup (Team Cymru, free whois)

_asn_cache: dict = {}


def asn_lookup(ips: list) -> dict:
    """{ip: {"asn": "AS15169", "name": "GOOGLE", "cc": "US"}} for public IPs. One TCP query for the whole batch."""
    want = [ip for ip in dict.fromkeys(ips) if ip and not _is_private(ip) and ip not in _asn_cache]
    if want:
        try:
            with socket.create_connection(("whois.cymru.com", 43), timeout=6) as s:
                s.sendall(("begin\nverbose\n" + "\n".join(want) + "\nend\n").encode())
                s.settimeout(6)
                buf = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            for line in buf.decode("utf-8", "replace").splitlines():
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 7 and parts[0].isdigit():
                    name = parts[6].split(",")[0]
                    _asn_cache[parts[1]] = {"asn": "AS" + parts[0], "name": name, "cc": parts[3]}
        except Exception:
            pass
        for ip in want:
            _asn_cache.setdefault(ip, {})
    return {ip: _asn_cache.get(ip, {}) for ip in ips}


# =================================================================== 1. WATCH LIST

WATCH_TYPES = ("ping", "tcp", "http", "dns", "tls")


def watch_items(cfg=None) -> list:
    cfg = cfg or C.load_config()
    return [w for w in cfg.get("watch", []) if w.get("name") and w.get("target")]


def _save_watch(items: list) -> None:
    user = C.read_json(C.CONFIG_PATH, {}) or {}
    user["watch"] = items
    C.write_json(C.CONFIG_PATH, user)


def guess_kind(target: str, port=None) -> tuple:
    """URL -> web check, host:port -> port check, anything else -> ping. Returns (kind, target, port)."""
    t = target.strip()
    if re.match(r"(?i)^https?://", t):
        return "http", t, port
    m = re.match(r"^\[?([^\[\]/]+?)\]?:(\d{1,5})$", t)
    if m and t.count(":") == 1:
        return "tcp", m.group(1), port or int(m.group(2))
    if port:
        return "tcp", t, port
    return "ping", t, None


def watch_add(name, target, kind=None, port=None, interval_s=60, insecure=False) -> dict:
    if not kind or kind == "auto":
        kind, target, port = guess_kind(target, port)
    if kind not in WATCH_TYPES:
        raise ValueError("type must be one of %s" % ", ".join(WATCH_TYPES))
    items = [w for w in watch_items() if w["name"].lower() != name.lower()]
    item = {"name": name, "target": target, "type": kind, "interval_s": int(interval_s)}
    if port:
        item["port"] = int(port)
    if insecure:
        item["insecure"] = True
    items.append(item)
    _save_watch(items)
    return item


def watch_remove(name) -> bool:
    items = watch_items()
    keep = [w for w in items if w["name"].lower() != name.lower()]
    _save_watch(keep)
    return len(keep) != len(items)


def run_check(w: dict) -> tuple:
    """Returns (ok, ms, detail)."""
    kind, target = w.get("type", "ping"), w["target"]
    try:
        if kind == "ping":
            p = C.ping(target, count=3, timeout_s=3)
            ok = p["recv"] > 0
            return ok, p["avg_ms"], ("loss %s%%" % p["loss_pct"]) if ok else "no reply"
        if kind == "tcp":
            port = int(w.get("port") or 443)
            ms = C.tcp_probe(target, port, timeout=3)
            return ms is not None, ms, ("port %d open" % port) if ms is not None else ("port %d closed or unreachable" % port)
        if kind == "http":
            url = target if "://" in target else "http://" + target
            ctx = ssl._create_unverified_context() if w.get("insecure") else ssl.create_default_context()
            req = urllib.request.Request(url, headers={"User-Agent": "PacketPup/%s" % C.APP_VERSION})
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=8, context=ctx) as r:
                    code = r.status
            except urllib.error.HTTPError as e:
                code = e.code
            ms = round((time.perf_counter() - t0) * 1000, 1)
            ok = code < 400 or code in (401, 403)   # a login page still means the device is up
            return ok, ms, "HTTP %d" % code
        if kind == "dns":
            server = w.get("server") or (C.system_dns_servers() or ["1.1.1.1"])[0]
            ms = C.dns_query(server, target, timeout=3)
            return ms is not None, ms, ("resolved via %s" % server) if ms is not None else ("no answer from %s" % server)
        if kind == "tls":
            host = re.sub(r"^https?://", "", target).split("/")[0]
            port = int(w.get("port") or 443)
            t0 = time.perf_counter()
            ctx = ssl.create_default_context()
            with socket.create_connection((host, port), timeout=6) as s:
                with ctx.wrap_socket(s, server_hostname=host) as ss:
                    cert = ss.getpeercert()
            ms = round((time.perf_counter() - t0) * 1000, 1)
            exp = dt.datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z")
            days = (exp - dt.datetime.utcnow()).days
            return days >= int(w.get("warn_days", 14)), ms, "certificate expires in %d days" % days
    except ssl.SSLCertVerificationError as e:
        return False, None, "certificate problem: %s" % (e.verify_message or e)
    except Exception as e:
        return False, None, (str(e) or e.__class__.__name__)[:120]
    return False, None, "unknown check type"


class WatchRunner:
    """Called from the daemon every cycle. Runs due checks in a background thread so the 15 s cycle never waits."""

    def __init__(self):
        self.state = {}          # name -> {last, fails, down, since, ms, detail}
        self.busy = False
        self.lock = threading.Lock()
        prev = C.read_json(WATCH_JSON, {}) or {}
        for it in prev.get("items", []):
            self.state[it["name"]] = {"last": 0, "fails": 0, "down": it.get("down", False),
                                      "since": it.get("since"), "ms": it.get("ms"), "detail": it.get("detail")}

    def tick(self, cfg, net_ok: bool, wan_ok: bool):
        if self.busy:
            return
        items = watch_items(cfg)
        now = time.time()
        due = [w for w in items if now - self.state.get(w["name"], {}).get("last", 0) >= max(20, int(w.get("interval_s", 60)))]
        if not due:
            return
        self.busy = True
        threading.Thread(target=self._run, args=(cfg, items, due, net_ok, wan_ok), daemon=True).start()

    def _run(self, cfg, items, due, net_ok, wan_ok):
        try:
            con = db()
            with _pool(8) as ex:
                results = list(zip(due, ex.map(run_check, due)))
            now = time.time()
            for w, (ok, ms, detail) in results:
                st = self.state.setdefault(w["name"], {"last": 0, "fails": 0, "down": False, "since": now})
                st.update(last=now, ms=ms, detail=detail)
                con.execute("INSERT INTO watch_checks(ts, name, ok, ms, detail) VALUES(?,?,?,?,?)",
                            (now, w["name"], 1 if ok else 0, ms, detail))
                if ok:
                    st["fails"] = 0
                    if st["down"]:
                        st["down"] = False
                        mins = (now - (st.get("since") or now)) / 60
                        st["since"] = now
                        con.execute("UPDATE incidents SET end=? WHERE name=? AND end IS NULL", (now, w["name"]))
                        C.log_event(con, "watch_up", "INFO", "%s is back after %.0f min" % (w["name"], mins))
                        if cfg.get("notifications"):
                            C.notify("%s is back" % w["name"], "Down for %.0f minutes." % mins, "recovered")
                        C.speak("%s is back online." % w["name"], cfg)
                else:
                    st["fails"] += 1
                    if not st["down"] and st["fails"] >= 2:     # two failures in a row = down (no flapping)
                        st["down"] = True
                        st["since"] = now
                        cause = ("whole network is down, not just this device" if not net_ok
                                 else "internet is down" if (not wan_ok and not _is_private(w["target"].split(":")[0]))
                                 else detail)
                        con.execute("INSERT INTO incidents(name, kind, start, end, cause) VALUES(?,?,?,?,?)",
                                    (w["name"], w.get("type"), now, None, cause))
                        C.log_event(con, "watch_down", "CRITICAL", "%s is DOWN: %s" % (w["name"], cause),
                                    {"target": w["target"], "type": w.get("type")})
                        if cfg.get("notifications"):
                            C.notify("%s is down" % w["name"], cause, "critical")
                        C.speak("Heads up. %s is down." % w["name"], cfg)
            con.commit()
            self.write_status(con, items)
        except Exception:
            import traceback
            with open(C.DATA / "daemon_errors.log", "a") as f:
                f.write("%s watch\n%s\n" % (C.now_iso(), traceback.format_exc()))
        finally:
            self.busy = False

    def write_status(self, con, items):
        C.write_json(WATCH_JSON, {"ts": time.time(), "items": watch_status(con, items, self.state)})


def uptime(con, name, hours) -> float | None:
    r = con.execute("SELECT COUNT(*) n, SUM(ok) up FROM watch_checks WHERE name=? AND ts>=?",
                    (name, time.time() - hours * 3600)).fetchone()
    return round(100.0 * (r["up"] or 0) / r["n"], 2) if r["n"] else None


def watch_status(con=None, items=None, live=None) -> list:
    con = con or db()
    items = items if items is not None else watch_items()
    out = []
    for w in items:
        last = con.execute("SELECT ts, ok, ms, detail FROM watch_checks WHERE name=? ORDER BY ts DESC LIMIT 1",
                           (w["name"],)).fetchone()
        spark = [r["ms"] if r["ok"] else -1 for r in con.execute(
            "SELECT ok, ms FROM watch_checks WHERE name=? ORDER BY ts DESC LIMIT 30", (w["name"],))][::-1]
        inc = con.execute("SELECT COUNT(*) n FROM incidents WHERE name=? AND start>=?",
                          (w["name"], time.time() - 7 * 86400)).fetchone()["n"]
        st = (live or {}).get(w["name"], {})
        down = st.get("down") if st else (last is not None and not last["ok"])
        out.append(dict(w, ok=bool(last["ok"]) if last else None, down=bool(down), ms=last["ms"] if last else None,
                        detail=last["detail"] if last else "not checked yet", checked=last["ts"] if last else None,
                        since=st.get("since"), up_24h=uptime(con, w["name"], 24), up_7d=uptime(con, w["name"], 168),
                        incidents_7d=inc, spark=spark))
    return out


def watch_check_now() -> list:
    con = db()
    items = watch_items()
    with _pool(8) as ex:
        res = list(zip(items, ex.map(run_check, items)))
    now = time.time()
    for w, (ok, ms, detail) in res:
        con.execute("INSERT INTO watch_checks(ts, name, ok, ms, detail) VALUES(?,?,?,?,?)", (now, w["name"], 1 if ok else 0, ms, detail))
    con.commit()
    st = watch_status(con, items)
    C.write_json(WATCH_JSON, {"ts": now, "items": st})
    return st


def watch_sentence(items: list) -> str:
    if not items:
        return "The watch list is empty. Add your important devices in the Toolbox."
    down = [i for i in items if i.get("down") or i.get("ok") is False]
    if not down:
        return "All %d watched devices are up." % len(items)
    return "%d of %d are down: %s." % (len(down), len(items), ", ".join(i["name"] for i in down[:4]))


# =================================================================== 2. ROUTE TRACER

def trace(target: str = "1.1.1.1", probes: int = 10, max_hops: int = 20) -> dict:
    t0 = time.time()
    if C.IS_WIN:
        out = C.run(["tracert", "-d", "-h", str(max_hops), "-w", "1000", target], timeout=max_hops * 4 + 10)
        pat = re.compile(r"^\s*(\d+)\s+.*?(\d+\.\d+\.\d+\.\d+)\s*$")
    else:
        out = C.run(["traceroute", "-n", "-q", "1", "-w", "1", "-m", str(max_hops), target], timeout=max_hops * 2 + 10)
        pat = re.compile(r"^\s*(\d+)\s+(\d+\.\d+\.\d+\.\d+)")
    hops = []
    for line in out.splitlines():
        m = pat.match(line)
        if m:
            hops.append({"hop": int(m.group(1)), "ip": m.group(2)})
        else:
            m2 = re.match(r"^\s*(\d+)\s+\*", line)
            if m2:
                hops.append({"hop": int(m2.group(1)), "ip": None})
    try:
        dest_ip = socket.gethostbyname(target)
    except Exception:
        dest_ip = target
    if not hops or hops[-1].get("ip") != dest_ip:
        hops.append({"hop": (hops[-1]["hop"] + 1) if hops else 1, "ip": dest_ip, "dest_only": True})
    # mtr-style: probe every responding hop in parallel
    ips = [h["ip"] for h in hops if h["ip"]]
    with _pool(16) as ex:
        stats = dict(zip(ips, ex.map(lambda ip: C.ping(ip, count=probes, timeout_s=max(4, probes // 2 + 2)), ips)))
    asn = asn_lookup(ips)
    names = {}

    def rdns(ip):
        try:
            return socket.gethostbyaddr(ip)[0]
        except Exception:
            return None
    with _pool(16) as ex:
        futs = {ex.submit(rdns, ip): ip for ip in ips}
        done, _ = cf.wait(futs, timeout=4)
        for f in done:
            names[futs[f]] = f.result()
    gw = C.default_gateway()
    isp_asn = None
    for h in hops:
        ip = h["ip"]
        if not ip:
            h.update(segment="silent", loss_pct=None, avg_ms=None)
            continue
        s = stats.get(ip, {})
        a = asn.get(ip, {})
        if ip == gw or h["hop"] == 1:
            seg = "Your Wi-Fi and gateway"
        elif _cgnat(ip):
            seg = "ISP (carrier NAT)"
        elif _is_private(ip):
            seg = "Site network"
        else:
            if isp_asn is None:
                isp_asn = a.get("asn")
            seg = "ISP" if a.get("asn") and a.get("asn") == isp_asn else "Internet"
        if ip == dest_ip:
            seg = "Destination"
        h.update(segment=seg, loss_pct=s.get("loss_pct"), avg_ms=round(s["avg_ms"], 1) if s.get("avg_ms") is not None else None, max_ms=s.get("max_ms"),
                 asn=a.get("asn"), org=a.get("name"), host=names.get(ip))
    verdict, where = _trace_verdict(hops)
    res = {"target": target, "dest_ip": dest_ip, "hops": hops, "verdict": verdict, "fault_segment": where,
           "isp": next((h["org"] for h in hops if h.get("segment") == "ISP" and h.get("org")), None),
           "secs": round(time.time() - t0, 1), "ts": time.time()}
    con = db()
    con.execute("INSERT INTO traces(ts, target, verdict, hops) VALUES(?,?,?,?)", (res["ts"], target, verdict, json.dumps(hops)))
    con.commit()
    return res


def _trace_verdict(hops) -> tuple:
    real = [h for h in hops if h.get("ip") and h.get("loss_pct") is not None]
    if not real:
        return "No route found. Nothing answered, not even the gateway.", "Your Wi-Fi and gateway"
    dest = real[-1]
    if dest.get("loss_pct") == 100:
        reach = [h for h in real if h["loss_pct"] < 100]
        last = reach[-1] if reach else None
        if not last:
            return "Even the gateway does not answer. The problem is your Wi-Fi or the local network.", "Your Wi-Fi and gateway"
        return ("Traffic stops after hop %d (%s, %s). The break is in: %s." %
                (last["hop"], last["ip"], last.get("org") or last["segment"], last["segment"])), last["segment"]
    # loss or latency that persists all the way to the destination is real (mtr rule)
    for i, h in enumerate(real):
        rest = real[i:]
        if h["loss_pct"] >= 5 and all((r["loss_pct"] or 0) >= h["loss_pct"] * 0.6 for r in rest):
            return ("Real packet loss starts at hop %d (%s): %s%% and continues to the destination. Fault is in: %s." %
                    (h["hop"], h.get("org") or h["ip"], h["loss_pct"], h["segment"])), h["segment"]
    prev = 0.0
    for i, h in enumerate(real):
        a = h.get("avg_ms") or 0
        rest = real[i:]
        if a - prev > 40 and all((r.get("avg_ms") or 0) >= a * 0.8 for r in rest):
            return ("Delay jumps by %.0f ms at hop %d (%s) and stays high. Slow segment: %s." %
                    (a - prev, h["hop"], h.get("org") or h["ip"], h["segment"])), h["segment"]
        prev = max(prev, a)
    noisy = [h for h in real[:-1] if (h["loss_pct"] or 0) >= 20]
    tail = (" Hops %s drop some probes but the destination is fine, so that is just routers ignoring pings, not a fault." %
            ", ".join(str(h["hop"]) for h in noisy)) if noisy else ""
    return ("Path is clean: %.0f%% loss and %.0f ms to %s.%s" % (dest["loss_pct"] or 0, dest.get("avg_ms") or 0, dest["ip"], tail)), None


# =================================================================== 3. LAN SCANNER

PORTS = {22: "SSH", 23: "Telnet", 53: "DNS", 80: "Web", 139: "NetBIOS", 443: "HTTPS", 445: "Windows share", 515: "LPD",
         554: "RTSP camera", 631: "Printer (IPP)", 3389: "Remote Desktop", 5000: "NAS/UPnP", 8000: "Hikvision",
         8080: "Web alt", 8443: "HTTPS alt", 9100: "Printer", 37777: "Dahua DVR", 62078: "iPhone/iPad", 7000: "AirPlay"}


def local_subnet(max_hosts: int = 2048):
    iface = _iface()
    ip = C.run(["ipconfig", "getifaddr", iface]).strip() if C.IS_MAC else ""
    mask = C.run(["ipconfig", "getoption", iface, "subnet_mask"]).strip() if C.IS_MAC else ""
    if not ip:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("1.1.1.1", 53))
            ip = s.getsockname()[0]
            s.close()
        except Exception:
            return None, None, None
    try:
        net = ipaddress.ip_network("%s/%s" % (ip, mask or "255.255.255.0"), strict=False)
    except ValueError:
        net = ipaddress.ip_network("%s/24" % ip, strict=False)
    full = net
    if net.num_addresses > max_hosts:   # big campus subnets: scan the block around us
        plen = 32 - max(8, (max_hosts - 1).bit_length())
        net = ipaddress.ip_network("%s/%d" % (ip, plen), strict=False)
    return ip, net, full


def _ping1(ip: str) -> bool:
    cmd = ["ping", "-n", "1", "-w", "800", ip] if C.IS_WIN else ["ping", "-c", "1", "-t", "1", ip]
    out = C.run(cmd, timeout=3)
    return ("TTL=" in out) if C.IS_WIN else (" 0.0% packet loss" in out or "1 packets received" in out)


def _ports(ip: str, ports=PORTS) -> list:
    res = []
    for p in ports:
        try:
            with socket.create_connection((ip, p), timeout=0.35):
                res.append(p)
        except Exception:
            pass
    return res


def netbios_name(ip: str) -> str | None:
    """NetBIOS node-status query (UDP 137): Windows PCs, NAS boxes and many printers answer with their name."""
    pkt = (b"\x13\x37\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00" + b"\x20" + b"CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" + b"\x00"
           + b"\x00\x21\x00\x01")
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.8)
        s.sendto(pkt, (ip, 137))
        data = s.recv(1024)
        s.close()
        n = data[56]
        for i in range(n):
            ent = data[57 + i * 18: 57 + (i + 1) * 18]
            name, suffix, flags = ent[:15].decode("ascii", "ignore").strip(), ent[15], ent[16]
            if suffix == 0x00 and not flags & 0x80:      # unique workstation name
                return name
    except Exception:
        return None
    return None


def http_title(ip: str, ports: list) -> str | None:
    """Title or Server header of a device's web page: cameras, printers, routers, NVRs say what they are."""
    for p in [x for x in (80, 8080, 443, 8443, 8000) if x in ports]:
        scheme = "https" if p in (443, 8443) else "http"
        try:
            req = urllib.request.Request("%s://%s:%d/" % (scheme, ip, p), headers={"User-Agent": "Mozilla/5.0 PacketPup"})
            with urllib.request.urlopen(req, timeout=2, context=ssl._create_unverified_context()) as r:
                body = r.read(6000).decode("utf-8", "ignore")
                srv = r.headers.get("Server") or ""
        except urllib.error.HTTPError as e:
            body, srv = "", e.headers.get("Server") or "" if e.headers else ""
        except Exception:
            continue
        m = re.search(r"<title[^>]*>([^<]{2,80})</title>", body, re.I)
        t = (m.group(1).strip() if m else "") or srv.strip()
        if t and t.lower() not in ("index", "login", "home", "document", "web", "loading"):
            return html.unescape(t)[:60]
        if t:
            return (srv or t)[:60]
    return None


def ssdp_discover(seconds: float = 2.0) -> dict:
    """UPnP M-SEARCH: TVs, routers, NVRs, media boxes and printers describe themselves. {ip: {name, maker, model}}"""
    found, locs = {}, {}
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n").encode()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.3)
        s.sendto(msg, ("239.255.255.250", 1900))
        s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + seconds
        while time.time() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m and addr[0] not in locs:
                locs[addr[0]] = m.group(1).decode("ascii", "ignore")
        s.close()
    except Exception:
        return {}

    def desc(item):
        ip, url = item
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                x = r.read(20000).decode("utf-8", "ignore")
            g = lambda tag: (re.search(r"<%s>([^<]+)</%s>" % (tag, tag), x) or [None, None])[1]
            return ip, {"name": g("friendlyName"), "maker": g("manufacturer"), "model": g("modelName")}
        except Exception:
            return ip, None
    with _pool(12) as ex:
        for ip, d in ex.map(desc, locs.items()):
            if d and (d["name"] or d["maker"]):
                found[ip] = {k: html.unescape(v.strip()) for k, v in d.items() if v}
    return found


def _private_mac(mac: str | None) -> bool:
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except Exception:
        return False


def _kind(ports, vendor, name, mac, ip, gw) -> str:
    v = (vendor or "").lower() + " " + (name or "").lower()
    ps = set(ports or [])
    if ip == gw:
        return "Router / gateway"
    if ps & {554, 8000, 37777} or any(k in v for k in ("hikvision", "dahua", "cp plus", "camera", "nvr", "dvr", "uniview")):
        return "Camera / recorder"
    if ps & {9100, 631, 515} or any(k in v for k in ("printer", "epson", "canon", "brother", "hp inc", "hewlett", "kyocera", "ricoh", "xerox")):
        return "Printer"
    if any(k in v for k in ("tp-link", "ubiquiti", "cisco", "aruba", "ruckus", "mikrotik", "d-link", "netgear", "juniper", "cambium", "huawei tech", "zte")):
        return "Network gear"
    if 62078 in ps or "apple" in v and 7000 in ps:
        return "Apple device"
    if 3389 in ps or (445 in ps and 139 in ps):
        return "Windows PC"
    if "apple" in v:
        return "Apple device"
    if 22 in ps and (80 in ps or 443 in ps):
        return "Server / network gear"
    if _private_mac(mac):
        return "Phone / laptop (private MAC)"
    if any(k in v for k in ("tv", "bravia", "chromecast", "fire tv", "roku", "android tv", "webos", "tizen")):
        return "TV / media"
    if ps & {80, 443, 8080}:
        return "Device with web page"
    return "Device"


def lan_scan(with_ports: bool = True, max_hosts: int = 2048, notify_new: bool = True) -> dict:
    t0 = time.time()
    my_ip, net, full = local_subnet(max_hosts)
    if not net:
        return {"error": "Not connected to a network.", "hosts": []}
    gw = C.default_gateway()
    hosts = [str(h) for h in net.hosts()]
    with _pool(4) as bg:
        f_ssdp = bg.submit(ssdp_discover, 2.5)
        with _pool(96) as ex:
            alive = {ip for ip, ok in zip(hosts, ex.map(_ping1, hosts)) if ok}
        upnp = f_ssdp.result()
    alive |= {ip for ip in upnp if ipaddress.ip_address(ip) in net}
    arp = {d["ip"]: d["mac"] for d in __import__("extras").arp_table()}
    in_net = {ip for ip in arp if ipaddress.ip_address(ip) in net}
    found = sorted(alive | in_net | ({my_ip} if my_ip else set()), key=lambda s: ipaddress.ip_address(s))
    ports = {}
    if with_ports and found:
        with _pool(48) as ex:
            ports = dict(zip(found, ex.map(_ports, found)))
    names, titles = {}, {}

    def ident(ip):
        if ip == my_ip:
            return ip, None, None
        nm = None
        try:
            nm = socket.gethostbyaddr(ip)[0]
        except Exception:
            pass
        nm = netbios_name(ip) or nm
        return ip, nm, http_title(ip, ports.get(ip, []))
    with _pool(32) as ex:
        futs = [ex.submit(ident, ip) for ip in found]
        done, _ = cf.wait(futs, timeout=8)
        for f in done:
            ip, nm, ti = f.result()
            if nm:
                names[ip] = nm
            if ti:
                titles[ip] = ti
    for ip, u in upnp.items():
        if u.get("name"):
            names[ip] = u["name"]
        if u.get("maker") or u.get("model"):
            titles[ip] = " ".join(x for x in (u.get("maker"), u.get("model")) if x)[:60]
    con = db()
    bon = {r["ip"]: r["name"] for r in con.execute("SELECT ip, name FROM devices WHERE ip IS NOT NULL AND name IS NOT NULL")}
    subnet = str(full)
    first_scan = con.execute("SELECT COUNT(*) n FROM lan_scans WHERE subnet=?", (subnet,)).fetchone()["n"] == 0
    now = time.time()
    out, new = [], []
    for ip in found:
        mac = arp.get(ip)
        if ip == my_ip:
            mac = mac or "this-mac"
        key = mac or ("ip:" + ip)
        vendor = C.oui_vendor(mac) if mac and mac != "this-mac" else None
        if _private_mac(mac) and not vendor:
            vendor = "Private address"
        vendor = vendor or titles.get(ip)
        name = bon.get(ip) or names.get(ip)
        kind = "This Mac" if ip == my_ip else _kind(ports.get(ip), (vendor or "") + " " + (titles.get(ip) or ""), name, mac, ip, gw)
        if kind == "Device" and not ports.get(ip) and ip not in upnp:
            kind = "Phone / laptop (no open services)"
        row = con.execute("SELECT * FROM lan_hosts WHERE key=? AND subnet=?", (key, subnet)).fetchone()
        if row:
            con.execute("UPDATE lan_hosts SET ip=?, vendor=COALESCE(?, vendor), name=COALESCE(?, name), ports=?, kind=?, last_seen=? "
                        "WHERE key=? AND subnet=?", (ip, vendor, name, json.dumps(ports.get(ip, json.loads(row["ports"] or "[]"))),
                                                      kind, now, key, subnet))
            is_new, label, known, first = False, row["label"], row["known"], row["first_seen"]
        else:
            con.execute("INSERT INTO lan_hosts(key, subnet, ip, mac, vendor, name, ports, kind, label, known, first_seen, last_seen) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (key, subnet, ip, mac, vendor, name, json.dumps(ports.get(ip, [])),
                                                             kind, None, 1 if first_scan else 0, now, now))
            is_new, label, known, first = not first_scan, None, 1 if first_scan else 0, now
        h = {"ip": ip, "mac": mac, "vendor": vendor, "name": name, "label": label, "kind": kind, "known": bool(known),
             "ports": [{"port": p, "what": PORTS.get(p, "")} for p in ports.get(ip, [])], "new": is_new, "first_seen": first}
        out.append(h)
        if is_new:
            new.append(h)
    st = C.read_json(C.STATE_PATH) or {}
    secs = round(time.time() - t0, 1)
    con.execute("INSERT INTO lan_scans(ts, subnet, ssid, alive, new, secs) VALUES(?,?,?,?,?,?)",
                (now, subnet, st.get("ssid"), len(out), len(new), secs))
    for h in new:
        C.log_event(con, "lan_new", "INFO", "New device on %s: %s %s (%s)" % (subnet, h["ip"], h["vendor"] or "", h["kind"]), h)
    con.commit()
    cfg = C.load_config()
    alert = [h for h in new if not _private_mac(h["mac"])]
    if notify_new and alert and cfg.get("lan", {}).get("alert_new", True) and cfg.get("notifications"):
        C.notify("New device on the network", ", ".join("%s (%s)" % (h["ip"], h["vendor"] or h["kind"]) for h in alert[:3]), "device")
    isolated = len(out) <= 2 and net.num_addresses > 8
    return {"subnet": subnet, "scanned": str(net), "my_ip": my_ip, "gateway": gw, "hosts": out, "alive": len(out),
            "new": len(new), "first_scan": first_scan, "secs": secs, "isolated": isolated,
            "note": ("Only your Mac and the gateway answered. This network likely blocks devices from seeing each other "
                     "(client isolation), which is normal on guest and campus Wi-Fi.") if isolated else None}


def lan_list(subnet=None) -> list:
    con = db()
    if not subnet:
        _, _, full = local_subnet()
        subnet = str(full) if full else None
    rows = con.execute("SELECT * FROM lan_hosts WHERE subnet=? ORDER BY last_seen DESC", (subnet,)).fetchall()
    return [dict(r, ports=json.loads(r["ports"] or "[]")) for r in rows]


def lan_label(who: str, label: str, known: bool = True) -> int:
    con = db()
    n = con.execute("UPDATE lan_hosts SET label=?, known=? WHERE ip=? OR mac=? OR key=?",
                    (label, 1 if known else 0, who, who.lower(), who.lower())).rowcount
    con.commit()
    return n


# =================================================================== 4. PER-APP TRAFFIC

def app_traffic(seconds: int = 3, top: int = 12) -> dict:
    if not C.IS_MAC:
        return {"error": "Per-app traffic needs admin rights on Windows.", "apps": []}
    out = C.run(["nettop", "-P", "-d", "-L", "2", "-s", str(seconds), "-J", "bytes_in,bytes_out", "-x"], timeout=seconds * 2 + 10)
    blocks, cur = [], None
    for line in out.splitlines():
        if line.startswith(",bytes_in"):
            cur = []
            blocks.append(cur)
        elif cur is not None and line.strip():
            cur.append(line)
    if not blocks:
        return {"error": "nettop returned nothing.", "apps": []}
    agg, rows = {}, []
    for line in blocks[-1]:
        parts = line.split(",")
        if len(parts) >= 3:
            m = re.match(r"^(.*)\.(\d+)$", parts[0].strip())
            rows.append((m.group(1) if m else parts[0].strip(), m.group(2) if m else None, parts))
    # nettop cuts names at 15 characters; ask ps for the real ones
    full = {}
    pids = [p for _, p, _ in rows if p]
    if pids:
        for l in C.run(["ps", "-o", "pid=,comm=", "-p", ",".join(pids)], timeout=5).splitlines():
            m = re.match(r"^\s*(\d+)\s+(.+)$", l)
            if m:
                comm = m.group(2).strip()
                app = re.search(r"/([^/]+)\.app/", comm)
                full[m.group(1)] = app.group(1) if app else comm.rsplit("/", 1)[-1]
    for short, pid, parts in rows:
        name = full.get(pid) or short
        try:
            bi, bo = int(parts[1] or 0), int(parts[2] or 0)
        except ValueError:
            continue
        a = agg.setdefault(name, [0, 0])
        a[0] += bi
        a[1] += bo
    apps = [{"app": k, "down_kbps": round(v[0] * 8 / 1000 / seconds, 1), "up_kbps": round(v[1] * 8 / 1000 / seconds, 1)}
            for k, v in agg.items() if v[0] + v[1] > 0]
    apps.sort(key=lambda a: -(a["down_kbps"] + a["up_kbps"]))
    tot_d = round(sum(a["down_kbps"] for a in apps), 1)
    tot_u = round(sum(a["up_kbps"] for a in apps), 1)
    return {"seconds": seconds, "apps": apps[:top], "total_down_kbps": tot_d, "total_up_kbps": tot_u, "ts": time.time()}


def apps_sentence(r: dict) -> str:
    apps = r.get("apps") or []
    if not apps:
        return "Nothing is using the network right now."
    a = apps[0]
    tot = r["total_down_kbps"] + r["total_up_kbps"]
    share = 100 * (a["down_kbps"] + a["up_kbps"]) / tot if tot else 0
    return "%s is the top user: %s down, %s up, %.0f percent of this Mac's traffic." % (
        a["app"], _rate(a["down_kbps"]), _rate(a["up_kbps"]), share)


def _rate(kbps):
    return ("%.1f megabits" % (kbps / 1000)) if kbps >= 1000 else ("%.0f kilobits" % kbps)


# =================================================================== 5. CONNECTION CHECKUP

DNS_RACE = {"Cloudflare": "1.1.1.1", "Google": "8.8.8.8", "Quad9": "9.9.9.9", "OpenDNS": "208.67.222.222"}
DNS_NAMES = ["google.com", "youtube.com", "whatsapp.net", "microsoft.com", "amazon.in", "wikipedia.org"]


def dhcp_info() -> dict:
    if not C.IS_MAC:
        return {}
    out = C.run(["ipconfig", "getpacket", _iface()])
    g = lambda k: (re.search(r"^%s\s*(?:\([^)]*\))?\s*[:=]\s*(.+)$" % k, out, re.M) or [None, None])[1]
    lease = g("lease_time")
    return {"server": g("server_identifier"), "router": (g("router") or "").strip("{}"), "dns": (g("domain_name_server") or "").strip("{}"),
            "lease_s": int(lease, 16) if lease and lease.startswith("0x") else None, "ip": g("yiaddr"),
            "mask": g("subnet_mask"), "domain": g("domain_name")}


def public_ip() -> dict:
    try:
        req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "PacketPup", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=6) as r:
            d = json.loads(r.read().decode())
        org = d.get("org") or ""
        m = re.match(r"(AS\d+)\s+(.*)", org)
        name = m.group(2) if m else org
        try:   # registry names like "AS Number for Interdomain Routing" say nothing; Team Cymru has the short handle
            short = (asn_lookup([d.get("ip")]).get(d.get("ip"), {}).get("name") or "").split(" - ")[0].strip()
            if short and (not name or "AS Number" in name or len(name) > 40):
                name = short
        except Exception:
            pass
        return {"ip": d.get("ip"), "asn": m.group(1) if m else None, "org": name,
                "city": ", ".join(x for x in (d.get("city"), d.get("region")) if x)}
    except Exception:
        pass
    try:   # fallback: plain IP + Team Cymru
        with urllib.request.urlopen("https://api.ipify.org", timeout=6) as r:
            ip = r.read().decode().strip()
        a = asn_lookup([ip]).get(ip, {})
        return {"ip": ip, "asn": a.get("asn"), "org": a.get("name"), "city": a.get("cc")}
    except Exception:
        return {}


def public_ip_tick(con, cfg) -> dict | None:
    """Daemon, every 10 min: detects ISP failover / change of public IP."""
    p = public_ip()
    if not p.get("ip"):
        return None
    last = con.execute("SELECT * FROM public_ip ORDER BY ts DESC LIMIT 1").fetchone()
    con.execute("INSERT INTO public_ip(ts, ip, asn, org, city) VALUES(?,?,?,?,?)", (time.time(), p["ip"], p.get("asn"), p.get("org"), p.get("city")))
    if last and last["asn"] and p.get("asn") and last["asn"] != p["asn"]:
        msg = "Internet now goes through %s (was %s). Usually an ISP failover." % (p.get("org"), last["org"])
        C.log_event(con, "isp_change", "WARN", msg, {"from": dict(last), "to": p})
        if cfg.get("notifications"):
            C.notify("Internet provider changed", msg, "info")
    elif last and last["ip"] != p["ip"]:
        C.log_event(con, "public_ip_change", "INFO", "Public IP changed %s -> %s (same provider %s)" % (last["ip"], p["ip"], p.get("org")))
    con.commit()
    return p


def _mtu(host: str) -> int | None:
    if C.IS_WIN:
        return None
    def ok(size):
        return " 0.0% packet loss" in C.run(["ping", "-c", "1", "-t", "2", "-D", "-s", str(size), host], timeout=4)
    if ok(1472):
        return 1500
    lo, hi = 1172, 1472
    if not ok(lo):
        return None
    while hi - lo > 4:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if ok(mid) else (lo, mid)
    return lo + 28


def dns_race(extra: list | None = None) -> list:
    servers = {}
    public = {ip: n for n, ip in DNS_RACE.items()}
    for i, s in enumerate(C.system_dns_servers()[:2]):
        label = "Your network DNS" + (" %d" % (i + 1) if i else "")
        servers[label + (" (%s)" % public[s] if s in public else "")] = s
    for n, ip in DNS_RACE.items():
        if ip not in servers.values():   # never race the same server twice
            servers[n] = ip
    for s in extra or []:
        servers[s] = s

    def bench(item):
        label, ip = item
        times, fails = [], 0
        for n in DNS_NAMES:
            ms = C.dns_query(ip, n, timeout=2)
            if ms is None:
                fails += 1
            else:
                times.append(ms)
        return {"name": label, "server": ip, "median_ms": round(statistics.median(times), 1) if times else None,
                "fails": fails, "queries": len(DNS_NAMES)}
    with _pool(8) as ex:
        res = list(ex.map(bench, servers.items()))
    res.sort(key=lambda r: (r["median_ms"] is None, r["median_ms"] or 9e9))
    return res


def checkup(cfg=None) -> dict:
    cfg = cfg or C.load_config()
    t0 = time.time()
    checks = []

    def add(name, status, value, explain=""):
        checks.append({"check": name, "status": status, "value": value, "explain": explain})

    con = db()
    live = C.read_json(C.WIFI_LIVE) or {}
    st = C.read_json(C.STATE_PATH) or {}
    gw = C.default_gateway()
    with _pool(6) as ex:
        f_dns = ex.submit(dns_race)
        f_pub = ex.submit(public_ip)
        f_mtu = ex.submit(_mtu, "1.1.1.1")
        f_gw = ex.submit(C.ping, gw, 20, 8) if gw else None
        f_v6 = ex.submit(C.tcp_probe, "2606:4700:4700::1111", 443, 3)
        f_cap = ex.submit(_captive)

    # Wi-Fi security of the connected network
    ap = con.execute("SELECT * FROM ap_info WHERE bssid=?", (live.get("bssid"),)).fetchone() if live.get("bssid") else None
    if ap and ap["security"]:
        sec = ap["security"]
        if sec == "Open":
            add("Wi-Fi security", "warn", "Open (no password)",
                "Anyone nearby can read unencrypted traffic on this network. Ask for WPA2/WPA3 or at least OWE (Enhanced Open).")
        elif "WPA (old)" in sec or "TKIP" in sec:
            add("Wi-Fi security", "warn", sec, "Outdated security. Ask for WPA2 or WPA3.")
        else:
            add("Wi-Fi security", "ok", sec, "")
    elif live.get("connected"):
        add("Wi-Fi security", "info", "unknown", "Run a Wi-Fi scan first.")

    # DHCP and rogue-router detection
    d = dhcp_info()
    if d.get("server"):
        prev = con.execute("SELECT server FROM dhcp_seen WHERE ssid IS ? ORDER BY ts DESC LIMIT 1", (live.get("ssid"),)).fetchone()
        con.execute("INSERT INTO dhcp_seen(ts, ssid, server, router, dns, lease_s) VALUES(?,?,?,?,?,?)",
                    (time.time(), live.get("ssid"), d["server"], d.get("router"), d.get("dns"), d.get("lease_s")))
        con.commit()
        lease = ("%.0f h" % (d["lease_s"] / 3600)) if d.get("lease_s") else "?"
        if prev and prev["server"] != d["server"]:
            add("DHCP server", "fail", "%s (was %s)" % (d["server"], prev["server"]),
                "A different device is handing out addresses on this network. Could be a rogue router someone plugged in.")
        else:
            add("DHCP server", "ok", "%s, lease %s, gateway %s" % (d["server"], lease, d.get("router")),
                "" if d.get("router") == d["server"] else "Addresses come from a separate DHCP server, normal on bigger networks.")
        if d.get("lease_s") and d["lease_s"] < 1800:
            add("DHCP lease", "warn", lease, "Very short lease. Devices renew often; can cause brief drops on busy networks.")
    # gateway
    if f_gw:
        p = f_gw.result()
        status = "ok" if p["loss_pct"] == 0 and (p["avg_ms"] or 0) < 15 else "warn" if p["recv"] else "fail"
        add("Gateway", status, "%s: %.0f%% loss, %.1f ms average, %.0f ms worst" % (gw, p["loss_pct"], p["avg_ms"] or 0, p["max_ms"] or 0),
            "" if status == "ok" else "The first hop should be under 15 ms with no loss. Weak Wi-Fi or a busy AP.")
    # DNS race
    race = f_dns.result()
    mine = [r for r in race if r["name"].startswith("Your network")]
    best = next((r for r in race if r["median_ms"] is not None), None)
    if mine and best:
        m = mine[0]
        if m["median_ms"] is None:
            add("DNS", "fail", "your DNS %s does not answer" % m["server"], "Name lookups fail. Websites will not open even if the internet is up.")
        elif m["median_ms"] > max(40, 2 * best["median_ms"]) and best is not m:
            add("DNS", "warn", "yours %s ms vs %s %s ms" % (m["median_ms"], best["name"], best["median_ms"]),
                "Your network's DNS is slow. Every new website waits on it. Ask to forward to %s (%s)." % (best["name"], best["server"]))
        else:
            add("DNS", "ok", "yours %s ms (fastest: %s %s ms)" % (m["median_ms"], best["name"], best["median_ms"]), "")
    # captive portal
    cap = f_cap.result()
    add("Login page (captive portal)", "ok" if cap else "warn", "none" if cap else "web traffic is intercepted",
        "" if cap else "A login or block page is in the way. Open any website to sign in.")
    # MTU
    mtu = f_mtu.result()
    if mtu:
        add("Packet size (MTU)", "ok" if mtu >= 1492 else "warn", "%d bytes" % mtu,
            "" if mtu >= 1492 else "Smaller than normal (1500). Some sites and VPNs may stall. Usually PPPoE or a tunnel.")
    # proxy
    if C.IS_MAC:
        px = C.run(["scutil", "--proxy"])
        on = [k for k in ("HTTPEnable", "HTTPSEnable", "ProxyAutoConfigEnable", "SOCKSEnable") if re.search(r"%s : 1" % k, px)]
        add("Proxy", "info" if on else "ok", ", ".join(on) if on else "none", "Traffic goes through a proxy." if on else "")
    # IPv6
    v6 = f_v6.result()
    add("IPv6", "ok" if v6 else "info", "%s ms to Cloudflare" % v6 if v6 else "not available",
        "" if v6 else "Not a fault. Many networks are IPv4 only.")
    # public IP / ISP
    pub = f_pub.result()
    if pub.get("ip"):
        last = con.execute("SELECT * FROM public_ip ORDER BY ts DESC LIMIT 1").fetchone()
        con.execute("INSERT INTO public_ip(ts, ip, asn, org, city) VALUES(?,?,?,?,?)", (time.time(), pub["ip"], pub.get("asn"), pub.get("org"), pub.get("city")))
        con.commit()
        changed = last and last["asn"] and pub.get("asn") and last["asn"] != pub["asn"]
        add("Internet provider", "info" if changed else "ok", "%s (%s), %s, public IP %s" % (pub.get("org"), pub.get("asn"), pub.get("city"), pub["ip"]),
            ("Changed from %s since the last check: likely an ISP failover." % last["org"]) if changed else "")
    else:
        add("Internet provider", "fail", "unreachable", "Could not reach the internet to identify the provider.")
    # link quality
    lq = con.execute("SELECT AVG(tx_fail_pct) f, AVG(snr) snr, AVG(bt_air_pct) bt, COUNT(*) n FROM link_quality WHERE ts>=?",
                     (time.time() - 900,)).fetchone()
    if lq["n"]:
        f = lq["f"] or 0
        add("Wi-Fi link quality", "ok" if f < 10 else "warn" if f < 25 else "fail",
            "%.0f%% failed transmissions, SNR %.0f dB" % (f, lq["snr"] or 0),
            "" if f < 10 else "Many frames need resending: interference, a crowded channel or an overloaded access point.")
        if (lq["bt"] or 0) >= 15:
            add("Bluetooth interference", "warn", "%.0f%% of 2.4 GHz airtime" % lq["bt"],
                "Bluetooth headphones or devices are taking airtime. Prefer 5 GHz Wi-Fi.")
    if ap and ap["stations"] is not None:
        busy = (ap["util_pct"] or 0) >= 70 or (ap["stations"] or 0) >= 40
        add("Your access point load", "warn" if busy else "ok",
            "%s devices, channel %s%% busy" % (ap["stations"], ap["util_pct"]),
            "This AP is overloaded. Ask for another AP or load balancing here." if busy else "")
    order = {"fail": 0, "warn": 1, "ok": 2, "info": 3}
    checks.sort(key=lambda c: order.get(c["status"], 9))
    bad = [c for c in checks if c["status"] in ("fail", "warn")]
    summary = ("All %d checks passed." % len(checks)) if not bad else \
        ("%d problem%s: %s." % (len(bad), "" if len(bad) == 1 else "s", "; ".join("%s %s" % (c["check"], c["value"]) for c in bad[:3])))
    return {"checks": checks, "dns_race": race, "dhcp": d, "public": pub, "summary": summary, "secs": round(time.time() - t0, 1)}


def _captive() -> bool:
    try:
        req = urllib.request.Request("http://captive.apple.com/hotspot-detect.html", headers={"User-Agent": "CaptiveNetworkSupport"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return b"Success" in r.read(2000)
    except Exception:
        return False


# =================================================================== 6. ACCESS POINT DETAILS (beacon information elements)

AKM = {1: "802.1X", 2: "PSK", 3: "FT-802.1X", 4: "FT-PSK", 5: "802.1X-SHA256", 6: "PSK-SHA256", 8: "SAE", 9: "FT-SAE",
       11: "802.1X-SuiteB", 12: "802.1X-SuiteB-192", 13: "FT-802.1X-SHA384", 18: "OWE", 24: "SAE-EXT", 25: "FT-SAE-EXT"}


def parse_ies(b: bytes) -> dict:
    out = {"k": 0, "v": 0, "r": 0}
    akms, wpa1, flags = [], False, set()
    i = 0
    while i + 2 <= len(b):
        eid, ln = b[i], b[i + 1]
        body = b[i + 2:i + 2 + ln]
        i += 2 + ln
        if len(body) < ln:
            break
        try:
            if eid == 11 and ln >= 5:          # BSS Load
                out["stations"] = int.from_bytes(body[0:2], "little")
                out["util_pct"] = round(body[2] * 100 / 255, 1)
            elif eid == 70:                    # RM Enabled Capabilities = 802.11k
                out["k"] = 1
            elif eid == 54:                    # Mobility Domain = 802.11r
                out["r"] = 1
            elif eid == 127 and ln >= 3:       # Extended Capabilities bit 19 = BSS Transition (802.11v)
                out["v"] = 1 if body[2] & 0x08 else 0
            elif eid == 48 and ln >= 8:        # RSN
                j = 2 + 4
                pc = int.from_bytes(body[j:j + 2], "little")
                j += 2 + 4 * pc
                if j + 2 <= ln:
                    ac = int.from_bytes(body[j:j + 2], "little")
                    j += 2
                    for k in range(ac):
                        s = body[j + 4 * k:j + 4 * k + 4]
                        if len(s) == 4 and s[:3] == b"\x00\x0f\xac":
                            akms.append(s[3])
            elif eid == 35 and ln >= 1:        # TPC Report: transmit power
                out["tx_power_dbm"] = int.from_bytes(body[0:1], "little", signed=True)
            elif eid == 7 and ln >= 2:
                out["country"] = body[0:2].decode("ascii", "replace")
            elif eid == 45:
                flags.add("ht")
            elif eid == 191:
                flags.add("vht")
            elif eid == 255 and ln >= 1:
                if body[0] == 35:
                    flags.add("he")
                elif body[0] == 108:
                    flags.add("eht")
            elif eid == 133 and ln >= 26:      # Cisco CCX: AP name
                nm = body[10:26].split(b"\x00")[0].decode("ascii", "ignore").strip()
                if nm:
                    out["ap_name"] = nm
            elif eid == 221 and ln >= 4:
                oui, typ = body[0:3], body[3]
                if oui == b"\x00\x50\xf2" and typ == 1:
                    wpa1 = True
                elif oui == b"\x00\x50\xf2" and typ == 4:          # WPS: device name / model
                    j = 4
                    wps = {}
                    while j + 4 <= len(body):
                        t = int.from_bytes(body[j:j + 2], "big")
                        l2 = int.from_bytes(body[j + 2:j + 4], "big")
                        v = body[j + 4:j + 4 + l2]
                        j += 4 + l2
                        if t in (0x1011, 0x1021, 0x1023, 0x1024):
                            wps[t] = v.decode("utf-8", "ignore").strip("\x00 ")
                    model = " ".join(x for x in (wps.get(0x1021), wps.get(0x1023), wps.get(0x1024)) if x)
                    if model:
                        out["model"] = model[:60]
                    if wps.get(0x1011) and "ap_name" not in out:
                        out["ap_name"] = wps[0x1011][:40]
                elif oui == b"\x00\x0b\x86" and ln > 6 and typ == 1 and body[4] == 3:   # Aruba AP name
                    nm = body[6:].split(b"\x00")[0].decode("ascii", "ignore").strip()
                    if nm:
                        out["ap_name"] = nm[:40]
        except Exception:
            continue
    if any(a in (3, 4, 9, 13, 25) for a in akms):
        out["r"] = 1
    names = {AKM.get(a, str(a)) for a in akms}
    if not akms:
        out["security"] = "WPA (old)" if wpa1 else "Open"
    elif "OWE" in names:
        out["security"] = "OWE (Enhanced Open)"
    elif names & {"802.1X", "FT-802.1X", "802.1X-SHA256", "802.1X-SuiteB", "802.1X-SuiteB-192", "FT-802.1X-SHA384"}:
        out["security"] = "Enterprise (802.1X)"
    elif names & {"SAE", "FT-SAE", "SAE-EXT", "FT-SAE-EXT"}:
        out["security"] = "WPA2/WPA3" if names & {"PSK", "FT-PSK", "PSK-SHA256"} else "WPA3"
    else:
        out["security"] = "WPA2"
    out["gen"] = ("Wi-Fi 7" if "eht" in flags else "Wi-Fi 6" if "he" in flags else "Wi-Fi 5" if "vht" in flags
                  else "Wi-Fi 4" if "ht" in flags else "Legacy (a/b/g)")
    return out


def ap_info_tick(con, live: dict) -> int:
    """Daemon: parse beacons from the latest scan. Returns how many APs had details."""
    n = 0
    now = time.time()
    for net in live.get("networks") or []:
        ie, bssid = net.get("ie"), C.norm_mac(net.get("bssid"))
        if not ie or not bssid:
            continue
        try:
            p = parse_ies(base64.b64decode(ie))
        except Exception:
            continue
        con.execute("INSERT OR REPLACE INTO ap_info(bssid, ssid, last_seen, rssi, channel, stations, util_pct, k, v, r, security, ap_name, "
                    "model, tx_power_dbm, gen, country) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (bssid, net.get("ssid"), now, net.get("rssi"), net.get("channel"), p.get("stations"), p.get("util_pct"),
                     p["k"], p["v"], p["r"], p.get("security"), p.get("ap_name"), p.get("model"), p.get("tx_power_dbm"), p["gen"], p.get("country")))
        if p.get("stations") is not None:
            con.execute("INSERT INTO ap_load(ts, bssid, stations, util_pct) VALUES(?,?,?,?)", (now, bssid, p["stations"], p.get("util_pct")))
        n += 1
    con.commit()
    return n


def ap_details(hours: float = 1) -> list:
    con = db()
    rf = C.load_map()
    tags = {b: (v.get("home_zone") or "") for b, v in (rf.get("bssids") or {}).items()}
    live = C.read_json(C.WIFI_LIVE) or {}
    rows = con.execute("SELECT * FROM ap_info WHERE last_seen>=? ORDER BY rssi DESC", (time.time() - hours * 3600,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        peak = con.execute("SELECT MAX(stations) s, AVG(util_pct) u FROM ap_load WHERE bssid=? AND ts>=?",
                           (r["bssid"], time.time() - 86400)).fetchone()
        d.update(vendor=C.oui_vendor(r["bssid"]), connected=r["bssid"] == C.norm_mac(live.get("bssid")),
                 zone=tags.get(r["bssid"]), peak_stations_24h=peak["s"], avg_util_24h=round(peak["u"], 1) if peak["u"] is not None else None,
                 roaming=" ".join(x for x, f in (("k", r["k"]), ("v", r["v"]), ("r", r["r"])) if f) or "none")
        out.append(d)
    return out


# =================================================================== 7. LINK QUALITY (macOS unified log)

def link_quality(seconds: int = 60) -> dict | None:
    if not C.IS_MAC:
        return None
    out = C.run(["log", "show", "--last", "%ds" % seconds, "--style", "compact", "--predicate",
                 'process == "airportd" AND eventMessage CONTAINS "LQM-WiFi"'], timeout=40)
    if "LQM-WiFi" not in out:
        return None
    res = {"tx_ok": 0, "tx_bad": 0}
    for line in out.splitlines():
        m = re.search(r"WeightAvgLQM rssi=(-?\d+) snr=(-?\d+) txRate=(\d+) rxRate=(\d+)", line)
        if m:
            res.update(rssi=int(m.group(1)), snr=int(m.group(2)), tx_kbps=int(m.group(3)), rx_kbps=int(m.group(4)))
        m = re.search(r"rxPER (\d+) %", line)
        if m:
            res["rx_per"] = float(m.group(1))
        m = re.search(r"btDurAir=\d+ms\((\d+)%\)", line)
        if m:
            res["bt_air_pct"] = float(m.group(1))
        # TX(..) AC<SU MS NB NRS NA CM EX TF FFP MRET FLE> BE<35 0 0 0 0 0 0 0 0 0 0> BK<..> VI<..> VO<..>
        for ac in re.findall(r"\b(?:BE|BK|VI|VO)<([\d ]+)>", line):
            v = [int(x) for x in ac.split()]
            if len(v) >= 10:
                res["tx_ok"] += v[0]
                res["tx_bad"] += v[4] + v[6] + v[7] + v[9]    # no-ack + expired + tx-fail + max-retries
    tot = res["tx_ok"] + res["tx_bad"]
    res["tx_fail_pct"] = round(100.0 * res["tx_bad"] / tot, 1) if tot >= 20 else None
    return res


def link_quality_tick(con) -> dict | None:
    lq = link_quality(60)
    if not lq or lq.get("rssi") is None:
        return None
    live = C.read_json(C.WIFI_LIVE) or {}
    con.execute("INSERT INTO link_quality(ts, bssid, rssi, snr, tx_kbps, rx_kbps, rx_per, tx_ok, tx_bad, tx_fail_pct, bt_air_pct) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (time.time(), C.norm_mac(live.get("bssid")), lq.get("rssi"), lq.get("snr"),
                                                  lq.get("tx_kbps"), lq.get("rx_kbps"), lq.get("rx_per"), lq["tx_ok"], lq["tx_bad"],
                                                  lq.get("tx_fail_pct"), lq.get("bt_air_pct")))
    con.commit()
    return lq


def link_notes(con, bssid) -> list:
    """Short INFO notes for the pet state: AP load and link quality explain *why* a connection is slow."""
    notes = []
    if bssid:
        ap = con.execute("SELECT stations, util_pct FROM ap_info WHERE bssid=?", (C.norm_mac(bssid),)).fetchone()
        if ap and ap["stations"] is not None and ((ap["util_pct"] or 0) >= 70 or ap["stations"] >= 40):
            notes.append("Your AP is busy: %d devices, channel %s%% busy" % (ap["stations"], ap["util_pct"]))
    lq = con.execute("SELECT tx_fail_pct, bt_air_pct FROM link_quality WHERE ts>=? ORDER BY ts DESC LIMIT 1", (time.time() - 180,)).fetchone()
    if lq and (lq["tx_fail_pct"] or 0) >= 20:
        notes.append("%.0f%% of transmissions fail: interference or a crowded channel" % lq["tx_fail_pct"])
    if lq and (lq["bt_air_pct"] or 0) >= 20:
        notes.append("Bluetooth is using %.0f%% of 2.4 GHz airtime" % lq["bt_air_pct"])
    return notes


# =================================================================== 8. MONTHLY SLA REPORT

def _month_bounds(month: str | None):
    if month:
        y, m = [int(x) for x in month.split("-")]
    else:
        n = dt.date.today()
        y, m = n.year, n.month
    start = dt.datetime(y, m, 1)
    end = dt.datetime(y + (m == 12), (m % 12) + 1, 1)
    return start.timestamp(), min(end.timestamp(), time.time()), start.strftime("%B %Y")


def _fmt_dur(s):
    s = int(s)
    return ("%dh %02dm" % (s // 3600, s % 3600 // 60)) if s >= 3600 else ("%dm %02ds" % (s // 60, s % 60))


def sla_data(month: str | None = None, cfg=None) -> dict:
    cfg = cfg or C.load_config()
    t0, t1, label = _month_bounds(month)
    con = db()
    site = set(cfg.get("home_ssids") or [])
    rows = con.execute("SELECT ts, ssid, connected, wan_ok, gw_loss, gw_avg, rssi, fault, mood FROM samples WHERE ts>=? AND ts<? ORDER BY ts",
                       (t0, t1)).fetchall()
    if site:
        rows = [r for r in rows if r["ssid"] in site or not r["connected"]]
    gap = 120
    covered = 0.0
    outages, cur = [], None
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["ts"] if i + 1 < len(rows) else r["ts"] + 15
        dtv = min(nxt - r["ts"], gap)
        covered += dtv
        down = r["connected"] and not r["wan_ok"]
        if down and cur is None:
            cur = {"start": r["ts"], "end": r["ts"] + dtv, "kind": "Internet down"}
        elif down:
            cur["end"] = r["ts"] + dtv
        elif cur:
            outages.append(cur)
            cur = None
    if cur:
        outages.append(cur)
    outages = [o for o in outages if o["end"] - o["start"] >= 30]
    down_s = sum(o["end"] - o["start"] for o in outages)
    conn = [r for r in rows if r["connected"]]
    gwl = [r["gw_loss"] for r in conn if r["gw_loss"] is not None]
    gwa = [r["gw_avg"] for r in conn if r["gw_avg"] is not None]
    weak = [r for r in conn if r["rssi"] is not None and r["rssi"] < cfg["thresholds"]["weak_rssi"]]
    faults = {}
    for r in conn:
        if r["fault"]:
            faults[r["fault"]] = faults.get(r["fault"], 0) + 1
    disc = con.execute("SELECT COUNT(*) n FROM events WHERE kind='disconnect' AND ts>=? AND ts<?", (t0, t1)).fetchone()["n"]
    isp = [dict(r) for r in con.execute("SELECT iso, summary FROM events WHERE kind='isp_change' AND ts>=? AND ts<?", (t0, t1))]
    watch = []
    for w in watch_items(cfg):
        r = con.execute("SELECT COUNT(*) n, SUM(ok) up FROM watch_checks WHERE name=? AND ts>=? AND ts<?", (w["name"], t0, t1)).fetchone()
        incs = con.execute("SELECT start, end, cause FROM incidents WHERE name=? AND start>=? AND start<?", (w["name"], t0, t1)).fetchall()
        watch.append({"name": w["name"], "target": w["target"], "checks": r["n"],
                      "uptime": round(100.0 * (r["up"] or 0) / r["n"], 2) if r["n"] else None, "incidents": len(incs),
                      "down_s": sum(((i["end"] or time.time()) - i["start"]) for i in incs)})
    sp = con.execute("SELECT down_mbps, up_mbps, rpm FROM speedtests WHERE ts>=? AND ts<?", (t0, t1)).fetchall() \
        if con.execute("SELECT name FROM sqlite_master WHERE name='speedtests'").fetchone() else []
    tk = C.read_json(C.TICKETS, {"tickets": []}) or {"tickets": []}
    tickets = []
    for k in tk.get("tickets", []):
        created = k.get("opened_ts") or 0
        if t0 <= created < t1 or k.get("status") not in ("verified",):
            v = (k.get("verifications") or [{}])[-1]
            tickets.append({"id": k.get("id"), "summary": k.get("summary"), "status": k.get("status"), "ref": k.get("ref"),
                            "verdict": v.get("verdict")})
    med = lambda xs: round(statistics.median(xs), 1) if xs else None
    return {
        "month": label, "site": cfg.get("site_name"), "provider": cfg.get("provider_name"),
        "from": C.now_iso(t0), "to": C.now_iso(t1), "covered_h": round(covered / 3600, 1),
        "period_h": round((t1 - t0) / 3600, 1),
        "internet_uptime": round(100 * (1 - down_s / covered), 2) if covered else None,
        "outages": [{"start": C.now_iso(o["start"]), "duration": _fmt_dur(o["end"] - o["start"]), "secs": o["end"] - o["start"]} for o in outages],
        "downtime": _fmt_dur(down_s), "disconnects": disc,
        "gw_loss_avg": round(statistics.mean(gwl), 2) if gwl else None, "gw_ms_median": med(gwa),
        "weak_signal_pct": round(100 * len(weak) / len(conn), 1) if conn else None,
        "faults": sorted(({"fault": k, "minutes": max(1, round(v * cfg["ping_interval_s"] / 60))} for k, v in faults.items()), key=lambda x: -x["minutes"]),
        "watch": watch, "speed": {"tests": len(sp), "down_median": med([r["down_mbps"] for r in sp if r["down_mbps"]]),
                                  "up_median": med([r["up_mbps"] for r in sp if r["up_mbps"]])},
        "isp_changes": isp, "tickets": tickets,
    }


def sla_html(d: dict) -> Path:
    e = html.escape
    REPORTS.mkdir(parents=True, exist_ok=True)
    pct = lambda v: "n/a" if v is None else "%s%%" % v
    rows_w = "".join("<tr><td>%s</td><td>%s</td><td><b>%s</b></td><td>%d</td><td>%s</td></tr>" % (
        e(w["name"]), e(w["target"]), pct(w["uptime"]), w["incidents"], _fmt_dur(w["down_s"])) for w in d["watch"]) \
        or "<tr><td colspan=5>No watch list yet.</td></tr>"
    rows_o = "".join("<tr><td>%s</td><td>%s</td></tr>" % (e(o["start"][:16].replace("T", " ")), o["duration"]) for o in d["outages"][:40]) \
        or "<tr><td colspan=2>No internet outages measured.</td></tr>"
    rows_f = "".join("<tr><td>%s</td><td>%d min</td></tr>" % (e(f["fault"]), f["minutes"]) for f in d["faults"]) \
        or "<tr><td colspan=2>None</td></tr>"
    rows_t = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        e(t["id"] or ""), e(t["summary"] or ""), e(t["status"] or ""), e(t["verdict"] or "")) for t in d["tickets"]) \
        or "<tr><td colspan=4>No tickets.</td></tr>"
    up = d["internet_uptime"]
    color = "#1a7f37" if (up or 0) >= 99.5 else "#bf8700" if (up or 0) >= 98 else "#cf222e"
    doc = """<!doctype html><html><head><meta charset="utf-8"><title>%(title)s</title><style>
body{font:14px -apple-system,Helvetica,Arial,sans-serif;color:#1f2328;max-width:820px;margin:28px auto;padding:0 20px}
h1{font-size:22px;margin:0}h2{font-size:15px;margin:26px 0 8px;border-bottom:1px solid #d0d7de;padding-bottom:4px}
.sub{color:#59636e;margin:4px 0 18px}.kpis{display:flex;gap:12px;flex-wrap:wrap}
.k{border:1px solid #d0d7de;border-radius:8px;padding:10px 14px;min-width:140px}.k b{display:block;font-size:22px}
table{border-collapse:collapse;width:100%%}td,th{border-bottom:1px solid #eaeef2;padding:5px 6px;text-align:left;font-size:13px}
th{color:#59636e;font-weight:600}.note{color:#59636e;font-size:12px;margin-top:22px}
@media print{body{margin:0}.noprint{display:none}}</style></head><body>
<h1>%(site)s network service report: %(month)s</h1>
<div class="sub">Provider: %(provider)s. Measured by PacketPup from %(frm)s to %(to)s.</div>
<div class="kpis"><div class="k">Internet uptime<b style="color:%(color)s">%(uptime)s</b></div>
<div class="k">Total downtime<b>%(downtime)s</b></div><div class="k">Outages<b>%(n_out)d</b></div>
<div class="k">Wi-Fi disconnects<b>%(disc)d</b></div><div class="k">Gateway delay (median)<b>%(gwms)s ms</b></div>
<div class="k">Weak signal time<b>%(weak)s</b></div></div>
<h2>Important devices (watch list)</h2><table><tr><th>Device</th><th>Address</th><th>Uptime</th><th>Incidents</th><th>Down for</th></tr>%(rows_w)s</table>
<h2>Internet outages</h2><table><tr><th>Started</th><th>Lasted</th></tr>%(rows_o)s</table>
<h2>Fault time by type</h2><table><tr><th>Fault</th><th>Time</th></tr>%(rows_f)s</table>
<h2>Speed tests</h2><p>%(sp)s</p>
<h2>Provider changes (failover)</h2><p>%(isp)s</p>
<h2>Tickets</h2><table><tr><th>Ticket</th><th>Issue</th><th>Status</th><th>Verification</th></tr>%(rows_t)s</table>
<p class="note">Coverage: measurements exist for %(cov)s of %(per)s hours this period (only while this computer was on and on site).
Uptime is calculated over the covered time only. Gateway loss average: %(gwl)s%%.</p>
</body></html>""" % {
        "title": e("%s %s report" % (d["site"], d["month"])), "site": e(d["site"] or "Site"), "month": e(d["month"]),
        "provider": e(d["provider"] or "n/a"), "frm": d["from"][:10], "to": d["to"][:10], "color": color, "uptime": pct(up),
        "downtime": d["downtime"], "n_out": len(d["outages"]), "disc": d["disconnects"], "gwms": d["gw_ms_median"] or "n/a",
        "weak": pct(d["weak_signal_pct"]), "rows_w": rows_w, "rows_o": rows_o, "rows_f": rows_f, "rows_t": rows_t,
        "sp": ("%d tests, median %s Mbps down / %s Mbps up." % (d["speed"]["tests"], d["speed"]["down_median"], d["speed"]["up_median"]))
        if d["speed"]["tests"] else "No speed tests this period.",
        "isp": "<br>".join(e("%s: %s" % (x["iso"][:16], x["summary"])) for x in d["isp_changes"]) or "None detected.",
        "cov": d["covered_h"], "per": d["period_h"], "gwl": d["gw_loss_avg"] if d["gw_loss_avg"] is not None else "n/a"}
    path = REPORTS / ("sla-%s.html" % d["from"][:7])
    path.write_text(doc, encoding="utf-8")
    return path
