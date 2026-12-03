#!/usr/bin/env python3
"""PacketPup engine core: config, storage, OS collectors and analysis.

Standard library only. Python 3.9+. macOS (primary) and Windows (experimental).
Nothing in here calls an LLM. Everything works with the internet down.
MIT licence. https://github.com/ (see README)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import socket
import sqlite3
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path

APP_NAME = "PacketPup"
APP_VERSION = "1.0.0"
ENGINE_DIR = Path(__file__).resolve().parent


def _default_home() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME.lower()


HOME = Path(os.environ.get("PUP_HOME") or os.environ.get("NETPET_HOME") or _default_home())
DATA = HOME / "data"
MEM = HOME / "memory"
DB_PATH = DATA / "telemetry.db"
STATE_PATH = DATA / "pet_state.json"
WIFI_LIVE = DATA / "wifi_live.json"      # written every 15 s by PacketPup.app (macOS)
SCAN_REQ = DATA / "scan_request"         # touch -> PacketPup.app does a full scan now
WALK_FLAG = DATA / "walk_mode.json"
MUTE_FLAG = DATA / "mute"
ALERT_STATE = DATA / "alert_state.json"
CONFIG_PATH = HOME / "config.json"
RF_MAP = MEM / "campus_rf_map.json"
PATTERNS = MEM / "network_patterns.md"
PROVIDER_LOG = MEM / "provider_accountability_log.md"
TICKETS = MEM / "tickets.json"
HISTORY = DATA / "history.json"          # last 30 min for the dashboard charts
NOTIFY = DATA / "notify.jsonl"           # daemon -> app desktop notifications
PET_STATS = DATA / "pet_stats.json"      # pats, unlocked achievements
OUI_FILE = DATA / "manuf.txt"

IS_MAC = sys.platform == "darwin"
IS_WIN = os.name == "nt"

MOODS = ["CALM", "SNIFFING", "AGITATED", "SICK", "CRITICAL"]
RANK = {m: i for i, m in enumerate(MOODS)}

DEFAULT_CONFIG = {
    "onboarded": False,
    "pet_name": "Scout",
    "pet_species": "dog",
    "owner_name": "",
    "site_name": "My network",
    "provider_name": "your IT provider",
    "access_mode": "Client-Side Read-Only",
    "wander": True,
    "notifications": True,
    "devices": {"track": True, "alert_new": True, "interval_s": 300},
    "speedtest": {"auto_daily": False, "hour": 3},
    # problem reports by email (off until the user fills in Settings > Email)
    "email": {"enabled": False, "mode": "approve", "method": "mailapp", "to": "", "cc": "", "from_name": "",
              "smtp_preset": "gmail", "smtp_host": "", "smtp_port": 587, "smtp_user": "", "min_minutes": 10,
              "recovery_minutes": 5, "send_recovery": True, "cooldown_hours": 6, "daily_max": 4},
    "brain": {"provider": "auto", "base_url": "http://localhost:11434/v1", "model": "", "hermes_cmd": "", "timeout_s": 120},
    "ping_interval_s": 15,
    "wifi_interval_s": 30,
    "dns_interval_s": 60,
    "wan_interval_s": 30,
    "dns_test_name": "google.com",
    "public_resolvers": ["1.1.1.1", "8.8.8.8"],
    "wan_targets": ["1.1.1.1", "8.8.8.8"],
    "thresholds": {
        "calm_rssi": -65,
        "weak_rssi": -75,
        "sticky_delta_db": 10,
        "sticky_rssi": -70,
        "overlap_rssi": -75,
        "near_ap_rssi": -55,
        "sick_gw_latency_ms": 25,
        "sick_gw_loss_pct": 1.0,
        "backhaul_gw_latency_ms": 15,
        "backhaul_gw_loss_pct": 0.5,
        "strong_rssi": -67,
        "dns_stall_ms": 800,
    },
    "voice": {
        "alerts": True,
        "rate_limit_min": 15,
        "quiet_hours": ["22:00", "07:00"],
        "mac_voice": "",
    },
    "hermes": {
        "cmd": "hermes",
        "skill": "packetpup",
        "wake_on_anomaly": False,
        "min_fault_minutes": 2,
        "cooldown_min": 30,
        "max_wakes_per_day": 6,
        "timeout_s": 180,
    },
    "retention_days": {"samples": 120, "scans": 45, "events": 365},
    "speech_locale": "en-US",
    "home_ssids": [],
    "watch": [],
    "lan": {"alert_new": True, "auto_minutes": 0, "max_hosts": 2048},
    "tools": {"link_quality": True, "public_ip_min": 10},
}


# ----------------------------------------------------------------- basics

def now_iso(ts: float | None = None) -> str:
    t = dt.datetime.fromtimestamp(ts if ts is not None else time.time())
    return t.astimezone().isoformat(timespec="seconds")


def hhmmss(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def ensure_dirs() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    MEM.mkdir(parents=True, exist_ok=True)
    old = DATA / "netpet_telemetry.db"   # pre-1.0 name
    if old.exists() and not DB_PATH.exists():
        for suf in ("", "-wal", "-shm"):
            if Path(str(old) + suf).exists():
                os.replace(str(old) + suf, str(DB_PATH) + suf)


def load_config() -> dict:
    ensure_dirs()
    user = {}
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            user = {}
    else:
        write_json(CONFIG_PATH, {k: v for k, v in DEFAULT_CONFIG.items() if k != "python"})
    # legacy (pre-1.0 personal build) keys
    if "campus" in user and "site_name" not in user:
        user["site_name"] = user.pop("campus")
    if "vendor" in user and "provider_name" not in user:
        user["provider_name"] = user.pop("vendor")
    cfg = _merge(DEFAULT_CONFIG, user)
    cfg.pop("python", None)
    return cfg


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def run(cmd, timeout: float = 10) -> str:
    kw = {}
    if IS_WIN:
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, **kw)
        return p.stdout.decode("utf-8", errors="replace")
    except Exception:
        return ""


def norm_mac(m) -> str | None:
    if not m:
        return None
    m = str(m).strip().lower().replace("-", ":")
    parts = m.split(":")
    if len(parts) != 6:
        return None
    try:
        return ":".join("%02x" % int(p, 16) for p in parts)
    except ValueError:
        return None


def band_of(channel, band_hint=None) -> str | None:
    if band_hint:
        b = str(band_hint)
        if "2.4" in b or b.startswith("2"):
            return "2.4"
        if b.startswith("5"):
            return "5"
        if b.startswith("6"):
            return "6"
    try:
        c = int(channel)
    except (TypeError, ValueError):
        return None
    return "2.4" if c <= 14 else "5"


# ----------------------------------------------------------------- database

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples(
  id INTEGER PRIMARY KEY, ts REAL, iso TEXT,
  connected INT, ssid TEXT, bssid TEXT, rssi INT, noise INT,
  channel INT, band TEXT, width INT, tx_rate REAL, phy TEXT, wifi_src TEXT,
  gw TEXT, gw_loss REAL, gw_avg REAL, gw_max REAL,
  wan_ok INT, wan_loss REAL, wan_avg REAL,
  dns_sys_ms REAL, dns_pub_ms REAL, dns_detail TEXT,
  mood TEXT, fault TEXT, zone TEXT);
CREATE INDEX IF NOT EXISTS samples_ts ON samples(ts);
CREATE TABLE IF NOT EXISTS scans(
  ts REAL, ssid TEXT, bssid TEXT, rssi INT, noise INT,
  channel INT, band TEXT, width INT, connected INT);
CREATE INDEX IF NOT EXISTS scans_ts ON scans(ts);
CREATE INDEX IF NOT EXISTS scans_bssid ON scans(bssid);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, ts REAL, iso TEXT, kind TEXT,
  severity TEXT, summary TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
"""


def db() -> sqlite3.Connection:
    ensure_dirs()
    con = sqlite3.connect(str(DB_PATH), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def log_event(con, kind: str, severity: str, summary: str, detail=None, ts=None) -> None:
    ts = ts or time.time()
    con.execute(
        "INSERT INTO events(ts, iso, kind, severity, summary, detail) VALUES(?,?,?,?,?,?)",
        (ts, now_iso(ts), kind, severity, summary, json.dumps(detail or {})),
    )
    con.commit()


def prune(con, cfg) -> None:
    r = cfg["retention_days"]
    now = time.time()
    con.execute("DELETE FROM samples WHERE ts < ?", (now - r["samples"] * 86400,))
    con.execute("DELETE FROM scans WHERE ts < ?", (now - r["scans"] * 86400,))
    con.execute("DELETE FROM events WHERE ts < ?", (now - r["events"] * 86400,))
    con.commit()


# ----------------------------------------------------------------- probes

def ping(host: str, count: int = 5, timeout_s: int = 4) -> dict:
    if IS_WIN:
        cmd = ["ping", "-n", str(count), "-w", "1000", host]
    elif IS_MAC:
        cmd = ["ping", "-c", str(count), "-i", "0.2", "-W", "1000", "-t", str(timeout_s), host]
    else:
        cmd = ["ping", "-c", str(count), "-i", "0.2", "-W", "1", host]
    out = run(cmd, timeout=timeout_s + count + 3)
    sent, recv, avg, mx = count, 0, None, None
    if IS_WIN:
        recv = out.count("TTL=")  # "Destination host unreachable" is not a reply
        m = re.search(r"Maximum = (\d+)ms, Average = (\d+)ms", out)
        if m and recv:
            mx, avg = float(m.group(1)), float(m.group(2))
    else:
        m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", out)
        if m:
            sent, recv = int(m.group(1)), int(m.group(2))
        m = re.search(r"= [\d.]+/([\d.]+)/([\d.]+)", out)
        if m:
            avg, mx = float(m.group(1)), float(m.group(2))
    sent = max(sent, 1)
    return {"host": host, "sent": sent, "recv": recv,
            "loss_pct": round(100.0 * (sent - recv) / sent, 1),
            "avg_ms": avg, "max_ms": mx}


def default_gateway() -> str | None:
    if IS_WIN:
        out = run(["route", "print", "-4", "0.0.0.0"])
        m = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", out, re.M)
        return m.group(1) if m else None
    out = run(["route", "-n", "get", "default"])
    m = re.search(r"gateway:\s*(\S+)", out)
    if m:
        return m.group(1)
    out = run(["ip", "route", "show", "default"])
    m = re.search(r"via (\S+)", out)
    return m.group(1) if m else None


_dns_cache = {"ts": 0.0, "servers": []}


def system_dns_servers() -> list:
    if time.time() - _dns_cache["ts"] < 300 and _dns_cache["servers"]:
        return _dns_cache["servers"]
    servers = []
    if IS_WIN:
        out = run(["ipconfig", "/all"])
        grab = False
        for line in out.splitlines():
            if "DNS Servers" in line:
                grab = True
                line = line.split(":", 1)[-1]
            elif grab and not re.match(r"^\s+\d", line):
                grab = False
            if grab:
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
                if m:
                    servers.append(m.group(1))
    else:
        out = run(["scutil", "--dns"]) if IS_MAC else ""
        first = out.split("resolver #2")[0] if out else ""
        servers = re.findall(r"nameserver\[\d+\]\s*:\s*(\d+\.\d+\.\d+\.\d+)", first)
        if not servers and Path("/etc/resolv.conf").exists():
            servers = re.findall(r"^nameserver\s+(\d+\.\d+\.\d+\.\d+)",
                                 Path("/etc/resolv.conf").read_text(), re.M)
    seen = []
    for s in servers:
        if s not in seen:
            seen.append(s)
    _dns_cache.update(ts=time.time(), servers=seen[:3])
    return _dns_cache["servers"]


def dns_query(server: str, name: str, timeout: float = 2.0) -> float | None:
    """Raw UDP A-record lookup straight at one server. Returns ms or None."""
    qid = random.randint(0, 0xFFFF)
    pkt = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    for label in name.strip(".").split("."):
        pkt += bytes([len(label)]) + label.encode()
    pkt += b"\x00" + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    t0 = time.perf_counter()
    try:
        s.sendto(pkt, (server, 53))
        while True:
            data, _ = s.recvfrom(2048)
            if len(data) >= 4 and struct.unpack(">H", data[:2])[0] == qid:
                rcode = data[3] & 0x0F
                if rcode in (0, 3):
                    return round((time.perf_counter() - t0) * 1000, 1)
                return None
    except Exception:
        return None
    finally:
        s.close()


def dns_check(cfg, gateway=None) -> dict:
    name = cfg["dns_test_name"]
    res = {"system": {}, "public": {}}
    sys_servers = system_dns_servers()
    for srv in sys_servers:
        res["system"][srv] = dns_query(srv, name)
    for srv in cfg["public_resolvers"]:
        if srv not in res["system"]:
            res["public"][srv] = dns_query(srv, name)
        else:
            res["public"][srv] = res["system"][srv]
    if gateway and gateway not in sys_servers:
        res["gateway"] = {gateway: dns_query(gateway, name, timeout=1.0)}
    sys_ok = [v for v in res["system"].values() if v is not None]
    pub_ok = [v for v in res["public"].values() if v is not None]
    res["sys_ms"] = min(sys_ok) if sys_ok else None
    res["pub_ms"] = min(pub_ok) if pub_ok else None
    res["sys_servers"] = sys_servers
    return res


def tcp_probe(host: str, port: int = 443, timeout: float = 2.5) -> float | None:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return round((time.perf_counter() - t0) * 1000, 1)
    except Exception:
        return None


def wan_check(cfg) -> dict:
    targets = cfg["wan_targets"]
    p = ping(targets[0], count=3)
    tcp = {t: tcp_probe(t, 443) for t in targets}
    ok = p["recv"] > 0 or any(v is not None for v in tcp.values())
    return {"ok": ok, "loss_pct": p["loss_pct"], "avg_ms": p["avg_ms"], "tcp": tcp}


# ----------------------------------------------------------------- Wi-Fi

def wifi_mac(max_age_s: float = 60) -> dict:
    live = read_json(WIFI_LIVE)
    if live and time.time() - float(live.get("ts", 0)) <= max_age_s:
        live["source"] = "corewlan"
        for n in live.get("networks", []):
            n["bssid"] = norm_mac(n.get("bssid"))
            n["band"] = band_of(n.get("channel"), n.get("band"))
        live["bssid"] = norm_mac(live.get("bssid"))
        live["band"] = band_of(live.get("channel"), live.get("band"))
        return live
    return wifi_mac_fallback(live)


def _parse_chan(s):
    m = re.match(r"(\d+)\s*\((\d)GHz(?:,\s*(\d+)MHz)?", s or "")
    if not m:
        return None, None, None
    b = {"2": "2.4", "5": "5", "6": "6"}.get(m.group(2))
    return int(m.group(1)), b, int(m.group(3)) if m.group(3) else None


def _parse_sn(s):
    m = re.match(r"(-?\d+) dBm / (-?\d+) dBm", s or "")
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def wifi_mac_fallback(live=None) -> dict:
    """system_profiler: RSSI and channel are real, SSID/BSSID are redacted by macOS."""
    out = run(["system_profiler", "SPAirPortDataType", "-json"], timeout=20)
    res = {"ts": time.time(), "connected": False, "source": "system_profiler",
           "ssid": None, "bssid": None, "networks": [], "redacted": True,
           "note": "macOS hides SSID/BSSID. Open PacketPup and allow Location."}
    try:
        ifs = json.loads(out)["SPAirPortDataType"][0]["spairport_airport_interfaces"]
    except Exception:
        return res
    wifi = next((i for i in ifs if "spairport_current_network_information" in i
                 or i.get("_name") == "en0"), ifs[0] if ifs else {})
    cur = wifi.get("spairport_current_network_information")
    if cur:
        ch, band, width = _parse_chan(cur.get("spairport_network_channel"))
        rssi, noise = _parse_sn(cur.get("spairport_signal_noise"))
        name = cur.get("_name")
        res.update(connected=True, channel=ch, band=band, width=width, rssi=rssi,
                   noise=noise, tx_rate=cur.get("spairport_network_rate"),
                   phy=cur.get("spairport_network_phymode"),
                   ssid=None if name == "<redacted>" else name)
    for n in wifi.get("spairport_airport_other_local_wireless_networks", []):
        ch, band, width = _parse_chan(n.get("spairport_network_channel"))
        rssi, noise = _parse_sn(n.get("spairport_signal_noise"))
        name = n.get("_name")
        res["networks"].append({"ssid": None if name == "<redacted>" else name,
                                "bssid": None, "rssi": rssi, "noise": noise,
                                "channel": ch, "band": band, "width": width})
    if live:
        res["app_note"] = "PacketPup.app data stale or Location not granted"
    return res


def _pct_to_dbm(pct) -> int | None:
    try:
        return int(int(str(pct).strip().rstrip("%")) / 2 - 100)
    except Exception:
        return None


def wifi_windows(with_scan: bool = True) -> dict:
    out = run(["netsh", "wlan", "show", "interfaces"])
    res = {"ts": time.time(), "connected": False, "source": "netsh", "networks": []}
    kv = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            kv.setdefault(k.strip().lower(), v.strip())
    if kv.get("state", "").lower().startswith("connected"):
        res.update(connected=True, ssid=kv.get("ssid"), bssid=norm_mac(kv.get("bssid") or kv.get("ap bssid")),
                   rssi=_pct_to_dbm(kv.get("signal")), channel=int(kv["channel"]) if kv.get("channel", "").isdigit() else None,
                   phy=kv.get("radio type"), tx_rate=kv.get("transmit rate (mbps)"))
        res["band"] = band_of(res.get("channel"), kv.get("band"))
        # Windows 11 sometimes prints real RSSI
        if kv.get("rssi", "").lstrip("-").isdigit():
            res["rssi"] = int(kv["rssi"])
    if with_scan:
        out = run(["netsh", "wlan", "show", "networks", "mode=bssid"], timeout=15)
        ssid, cur = None, None
        for line in out.splitlines():
            s = line.strip()
            m = re.match(r"^SSID \d+ : ?(.*)$", s)
            if m:
                ssid = m.group(1) or None
                continue
            m = re.match(r"^BSSID \d+\s*: (\S+)", s)
            if m:
                cur = {"ssid": ssid, "bssid": norm_mac(m.group(1)), "rssi": None,
                       "channel": None, "band": None, "width": None}
                res["networks"].append(cur)
                continue
            if cur is None or ":" not in s:
                continue
            k, v = [x.strip() for x in s.split(":", 1)]
            k = k.lower()
            if k == "signal":
                cur["rssi"] = _pct_to_dbm(v)
            elif k == "channel" and v.isdigit():
                cur["channel"] = int(v)
                cur["band"] = band_of(v, cur.get("band"))
            elif k == "band":
                cur["band"] = band_of(cur.get("channel"), v)
        res["scan_ts"] = time.time()
    return res


def wifi_snapshot() -> dict:
    if IS_MAC:
        w = wifi_mac()
    elif IS_WIN:
        w = wifi_windows()
    else:
        w = {"ts": time.time(), "connected": False, "source": "unsupported", "networks": []}
    if w.get("connected") and w.get("bssid"):
        for n in w.get("networks", []):
            n["connected"] = 1 if n.get("bssid") == w["bssid"] else 0
    return w


# ----------------------------------------------------------------- OUI vendor

_oui = None


def oui_vendor(mac: str | None) -> str | None:
    global _oui
    mac = norm_mac(mac)
    if not mac:
        return None
    if _oui is None:
        _oui = {}
        src = OUI_FILE if OUI_FILE.exists() else ENGINE_DIR / "oui.tsv"   # bundled IEEE registry
        if src.exists():
            for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line or line.startswith("#"):
                    continue
                parts = [p.strip() for p in line.split("\t")]
                if len(parts) >= 2 and len(parts[0]) == 8:
                    _oui[parts[0].lower().replace("-", ":")] = parts[2] if len(parts) > 2 and parts[2] else parts[1]
    pref = mac[:8]
    if pref in _oui:
        return _oui[pref]
    # multi-SSID APs set the locally-administered bit on extra BSSIDs
    first = int(mac[:2], 16)
    if first & 0x02:
        alt = "%02x%s" % (first & ~0x02, mac[2:8])
        if alt in _oui:
            return _oui[alt] + " (virtual BSSID)"
        return "Locally administered (virtual BSSID)"
    return None


def ap_key(bssid: str | None) -> str | None:
    """Physical-AP guess. Many enterprise APs vary the FIRST octet per SSID (one BSSID per network name)
    and use neighbouring last octets for the 2.4 / 5 GHz radios (..:ae / ..:af). So ignore octet 1 and the
    lowest bit of the last octet. Heuristic: confirm with `tag-ap` while standing under the AP."""
    if not bssid:
        return None
    p = bssid.split(":")
    if len(p) != 6:
        return None
    return ":".join(p[1:5]) + ":%02x" % (int(p[5], 16) & 0xFE)


def building_of(zone: str | None) -> str | None:
    if zone and " / " in zone:
        return zone.split(" / ", 1)[0].strip()
    return None


def radio_key(bssid: str | None) -> str | None:
    """One physical radio: campus APs change only the first octet per SSID, so ignore it."""
    if not bssid:
        return None
    p = bssid.split(":")
    return ":".join(p[1:6])


# ----------------------------------------------------------------- RF map

def load_map() -> dict:
    m = read_json(RF_MAP) or {}
    m.setdefault("version", 1)
    m.setdefault("zones", {})
    m.setdefault("bssids", {})
    m.setdefault("aps", {})        # physical APs: ap_key -> {label, building, bssids, ...}
    m.setdefault("buildings", {})  # name -> {expected_aps, notes}
    return m


def zone_for(wifi: dict, rf=None) -> tuple:
    """Return (zone_name, confidence) by fingerprint match, else ('Unknown', 0)."""
    rf = rf or load_map()
    if not rf["zones"]:
        return "Unknown", 0
    vis = {n["bssid"]: n["rssi"] for n in wifi.get("networks", []) if n.get("bssid") and n.get("rssi") is not None}
    if wifi.get("bssid") and wifi.get("rssi") is not None:
        vis[wifi["bssid"]] = wifi["rssi"]
    if not vis:
        return "Unknown", 0
    best, best_score = None, 1e9
    for name, z in rf["zones"].items():
        base = z.get("baseline", {})
        if not base:
            continue
        keys = [k for k, v in base.items() if v.get("median_rssi", -100) > -85]
        keys = keys or list(base.keys())
        union = set(keys) | {k for k, v in vis.items() if v > -80}
        if not union:
            continue
        diffs = []
        for k in union:
            a = base.get(k, {}).get("median_rssi", -95)
            b = vis.get(k, -95)
            diffs.append(abs(a - b))
        score = statistics.mean(diffs)
        if score < best_score:
            best, best_score = name, score
    if best is not None and best_score <= 12:
        return best, max(0, round(100 - best_score * 6))
    # fallback: connected BSSID home zone
    b = rf["bssids"].get(wifi.get("bssid") or "")
    if b and b.get("home_zone"):
        return b["home_zone"] + "?", 30
    return "Unknown", 0


# ----------------------------------------------------------------- diagnosis

def rf_findings(wifi: dict, cfg: dict) -> list:
    """Layer 1-2 checks on one Wi-Fi snapshot. Each finding: dict(fault, severity, text, data)."""
    th = cfg["thresholds"]
    out = []
    if not wifi.get("connected"):
        return out
    rssi = wifi.get("rssi")
    nets = [n for n in wifi.get("networks", []) if n.get("rssi") is not None]
    # Sticky client
    if wifi.get("ssid") and rssi is not None:
        same = [n for n in nets if n.get("ssid") == wifi["ssid"] and n.get("bssid") and n["bssid"] != wifi.get("bssid")]
        if same:
            best = max(same, key=lambda n: n["rssi"])
            if best["rssi"] - rssi >= th["sticky_delta_db"] and rssi < th["sticky_rssi"]:
                out.append({"fault": "Sticky Client", "severity": "AGITATED",
                            "text": "Stuck on %s at %d dBm while %s is %d dBm (+%d dB)" % (
                                wifi.get("bssid"), rssi, best["bssid"], best["rssi"], best["rssi"] - rssi),
                            "data": {"connected": wifi.get("bssid"), "connected_rssi": rssi,
                                     "better": best["bssid"], "better_rssi": best["rssi"],
                                     "better_channel": best.get("channel")}})
    # Weak signal
    if rssi is not None and rssi < th["weak_rssi"]:
        out.append({"fault": "Weak Signal", "severity": "AGITATED",
                    "text": "Connected signal is weak at %d dBm" % rssi, "data": {"rssi": rssi}})
    # 2.4 GHz channel planning
    my_ch = wifi.get("channel")
    on24 = wifi.get("band") == "2.4"
    bad = []
    for n in nets:
        if n.get("band") != "2.4" or n["rssi"] <= th["overlap_rssi"]:
            continue
        reason = []
        if n.get("channel") not in (1, 6, 11):
            reason.append("off-plan channel %s" % n.get("channel"))
        if (n.get("width") or 20) >= 40:
            reason.append("40 MHz width on 2.4 GHz")
        if reason:
            bad.append({"ssid": n.get("ssid"), "bssid": n.get("bssid"), "rssi": n["rssi"],
                        "channel": n.get("channel"), "width": n.get("width"), "why": reason,
                        "hits_us": bool(on24 and my_ch and n.get("channel") and abs(int(n["channel"]) - int(my_ch)) <= 4)})
    if on24 and my_ch not in (1, 6, 11, None):
        bad.append({"ssid": wifi.get("ssid"), "bssid": wifi.get("bssid"), "rssi": rssi, "channel": my_ch,
                    "why": ["our own AP is off-plan"], "hits_us": True})
    if bad:
        hits = [b for b in bad if b["hits_us"]]
        out.append({"fault": "Channel Overlap", "severity": "AGITATED" if hits else "INFO",
                    "text": "%d strong 2.4 GHz radio(s) off the 1/6/11 plan or at 40 MHz%s" % (
                        len(bad), ", overlapping our channel" if hits else ""),
                    "data": {"offenders": bad}})
    # Co-channel contention (count distinct physical radios)
    if my_ch:
        radios = {}
        for n in nets:
            if n.get("channel") == my_ch and n.get("bssid") != wifi.get("bssid") and n["rssi"] > th["overlap_rssi"]:
                k = radio_key(n.get("bssid")) or ("anon%d" % len(radios))
                if radio_key(wifi.get("bssid")) == k:
                    continue
                radios[k] = max(radios.get(k, -100), n["rssi"])
        if len(radios) >= 2:
            out.append({"fault": "Co-Channel Contention", "severity": "AGITATED" if len(radios) >= 3 else "INFO",
                        "text": "%d other radios on our channel %s stronger than %d dBm" % (len(radios), my_ch, th["overlap_rssi"]),
                        "data": {"channel": my_ch, "radios": len(radios)}})
    return out


def window_stats(rows) -> dict:
    """Aggregate a list of sample rows."""
    gw_loss = [r["gw_loss"] for r in rows if r["gw_loss"] is not None]
    gw_avg = [r["gw_avg"] for r in rows if r["gw_avg"] is not None]
    rssi = [r["rssi"] for r in rows if r["rssi"] is not None]
    wan = [r["wan_ok"] for r in rows if r["wan_ok"] is not None]
    dns = [r["dns_sys_ms"] for r in rows if r["dns_sys_ms"] is not None]
    return {
        "n": len(rows),
        "gw_loss_pct": round(statistics.mean(gw_loss), 2) if gw_loss else None,
        "gw_avg_ms": round(statistics.median(gw_avg), 1) if gw_avg else None,
        "gw_p95_ms": round(sorted(gw_avg)[int(0.95 * (len(gw_avg) - 1))], 1) if gw_avg else None,
        "rssi_median": round(statistics.median(rssi)) if rssi else None,
        "rssi_min": min(rssi) if rssi else None,
        "wan_up_pct": round(100.0 * sum(wan) / len(wan), 1) if wan else None,
        "dns_median_ms": round(statistics.median(dns), 1) if dns else None,
        "disconnected_samples": sum(1 for r in rows if not r["connected"]),
    }


def l3_findings(recent: list, wifi: dict, dns: dict | None, cfg: dict) -> list:
    """Layer 3-4 checks over the last few ping rounds (newest last)."""
    th = cfg["thresholds"]
    out = []
    if not recent:
        return out
    last2 = recent[-2:]
    rssi = wifi.get("rssi")
    strong = rssi is not None and rssi >= th["strong_rssi"]
    if not wifi.get("connected") and all(not r.get("connected") for r in last2):
        wired = recent[-1].get("gw") and (recent[-1].get("gw_loss") or 100) < 100
        if not wired:
            out.append({"fault": "Wi-Fi Disconnected", "severity": "CRITICAL",
                        "text": "Laptop is not associated to any access point", "data": {}})
            return out
    if len(last2) == 2 and all((r.get("gw_loss") if r.get("gw_loss") is not None else 100) >= 100 for r in last2):
        fault = "LAN Backhaul" if strong else "Dead Local AP"
        out.append({"fault": fault, "severity": "CRITICAL",
                    "text": "Gateway %s not answering for %d rounds while Wi-Fi shows %s dBm" % (
                        recent[-1].get("gw"), len(last2), rssi),
                    "data": {"gw": recent[-1].get("gw"), "rssi": rssi}})
        return out
    if len(last2) == 2 and all(r.get("wan_ok") == 0 for r in last2) and (recent[-1].get("gw_loss") or 0) < 100:
        out.append({"fault": "WAN Outage", "severity": "CRITICAL",
                    "text": "Gateway answers in %s ms but internet targets are unreachable" % recent[-1].get("gw_avg"),
                    "data": {"gw_avg": recent[-1].get("gw_avg")}})
        return out
    st = window_stats([_Row(r) for r in recent])
    loss, lat = st["gw_loss_pct"] or 0, st["gw_avg_ms"] or 0
    if loss > th["sick_gw_loss_pct"] or lat > th["sick_gw_latency_ms"]:
        if strong or (rssi is not None and (loss > th["backhaul_gw_loss_pct"] or lat > th["backhaul_gw_latency_ms"]) and rssi >= th["strong_rssi"]):
            fault, why = "LAN Backhaul", "with strong signal, so this is uplink, switch, PoE or AP overload, not range"
        elif rssi is not None and rssi < th["weak_rssi"]:
            fault, why = "Weak Signal", "and signal is weak, so range or sticky roaming is the first suspect"
        else:
            fault, why = "LAN Backhaul", "with medium signal; needs a walk test to separate range from uplink"
        out.append({"fault": fault, "severity": "SICK",
                    "text": "Gateway loss %.1f%%, median latency %.0f ms %s" % (loss, lat, why),
                    "data": {"gw_loss_pct": loss, "gw_avg_ms": lat, "rssi": rssi}})
    if dns:
        sys_ms, pub_ms = dns.get("sys_ms"), dns.get("pub_ms")
        if (sys_ms is None or sys_ms > th["dns_stall_ms"]) and pub_ms is not None and dns.get("sys_servers"):
            out.append({"fault": "DNS Stall", "severity": "SICK",
                        "text": "System DNS %s is %s while public DNS answers in %.0f ms" % (
                            ",".join(dns["sys_servers"]), "failing" if sys_ms is None else "%.0f ms" % sys_ms, pub_ms),
                        "data": dns})
        elif sys_ms is None and pub_ms is None and all(r.get("wan_ok") for r in last2):
            out.append({"fault": "DNS Stall", "severity": "SICK",
                        "text": "No DNS server answers although internet ping works (DNS filtered or blocked)",
                        "data": dns})
    return out


class _Row(dict):
    """dict that also supports row['key'] for missing keys -> None."""
    def __getitem__(self, k):
        return self.get(k)


def decide_mood(findings: list, walk_active: bool, roamed_recently: bool) -> tuple:
    sev_order = {"CRITICAL": 4, "SICK": 3, "AGITATED": 2}
    real = [f for f in findings if f["severity"] in sev_order]
    real.sort(key=lambda f: -sev_order[f["severity"]])
    if real and real[0]["severity"] in ("CRITICAL", "SICK"):
        return real[0]["severity"], real[0]
    if walk_active or roamed_recently:
        return "SNIFFING", (real[0] if real else None)
    if real:
        return "AGITATED", real[0]
    return "CALM", None


def walk_active() -> bool:
    w = read_json(WALK_FLAG)
    return bool(w and w.get("until", 0) > time.time())


def set_walk(minutes: float, zone: str | None = None) -> None:
    write_json(WALK_FLAG, {"until": time.time() + minutes * 60, "zone": zone, "started": now_iso()})


def headline_for(mood: str, finding, wifi: dict, zone: str) -> str:
    rssi = wifi.get("rssi")
    if mood == "CALM":
        return "All quiet. %s dBm%s." % (rssi, "" if zone == "Unknown" else " in " + zone)
    if mood == "SNIFFING":
        return "Sniffing around %s" % (zone if zone != "Unknown" else "this spot")
    f = finding["fault"] if finding else "Unknown"
    return {
        "Sticky Client": "Stuck on a far access point",
        "Weak Signal": "Weak signal at %s dBm" % rssi,
        "Channel Overlap": "2.4 GHz channel overlap nearby",
        "Co-Channel Contention": "Too many APs on our channel",
        "LAN Backhaul": "Gateway lossy, uplink suspected",
        "Dead Local AP": "Local AP not reaching gateway",
        "DNS Stall": "DNS lookups stalling",
        "WAN Outage": "Internet down, LAN fine",
        "Wi-Fi Disconnected": "Wi-Fi link is down",
    }.get(f, f)


def spoken_for(mood: str, finding, wifi: dict, recent: list) -> str | None:
    if mood not in ("SICK", "CRITICAL") or not finding:
        return None
    f, d = finding["fault"], finding.get("data", {})
    rssi = wifi.get("rssi")
    gw = recent[-1].get("gw_avg") if recent else None
    if f == "Wi-Fi Disconnected":
        return "Critical. Wi-Fi link is down. Not connected to any access point."
    if f in ("LAN Backhaul", "Dead Local AP") and mood == "CRITICAL":
        return "Critical. Wi-Fi is up at %s dBm but the gateway is silent. That is the LAN side, not the internet." % rssi
    if f == "WAN Outage":
        return "Critical. Local network is fine, gateway answers in %s milliseconds. The internet link is down." % (int(gw) if gw else "a few")
    loss, lat = d.get("gw_loss_pct") or 0, d.get("gw_avg_ms") or 0
    sym = ("losing %.0f percent of pings" % loss) if loss > 0 else ("slow at %.0f milliseconds" % lat)
    if f == "LAN Backhaul":
        return "Gateway %s with %s dBm signal. Suspect the AP uplink, not range." % (sym, rssi)
    if f == "Weak Signal":
        return "Gateway %s and signal is weak at %s dBm. Move closer or check roaming." % (sym, rssi)
    if f == "DNS Stall":
        return "DNS is stalling. The network is up but name lookups are slow or failing."
    return finding["text"][:120]


def in_quiet_hours(cfg) -> bool:
    try:
        a, b = cfg["voice"]["quiet_hours"]
    except Exception:
        return False
    now = dt.datetime.now().strftime("%H:%M")
    return (a <= now < b) if a < b else (now >= a or now < b)


LISTEN_FLAG = DATA / "listening"   # the app holds this while the mic is open
SAY_PID = DATA / "say.pid"


def app_listening() -> bool:
    try:
        return time.time() - LISTEN_FLAG.stat().st_mtime < 20
    except OSError:
        return False


_say_proc = None


def pet_alive(max_age_s: float = 60) -> bool:
    """The pet app writes wifi_live.json every 15 s. No fresh heartbeat = no pet on screen."""
    if not IS_MAC:
        return True
    try:
        return time.time() - WIFI_LIVE.stat().st_mtime < max_age_s
    except OSError:
        return False


def stop_speech() -> None:
    global _say_proc
    try:
        if _say_proc is not None and _say_proc.poll() is None:
            _say_proc.terminate()
    except Exception:
        pass
    _say_proc = None


def speak(text: str, cfg: dict, force: bool = False) -> bool:
    """Alerts speak only while the pet is on screen: no pet, no voice (logging continues silently).
    force=True is for a command the user just asked for (e.g. `status --speak`)."""
    global _say_proc
    if not text:
        return False
    if app_listening():
        return False  # never talk over the user; the alert is retried next cycle
    if not force and not pet_alive():
        return False
    parent = os.environ.get("PUP_PARENT_PID")
    if parent and os.getppid() != int(parent):
        return False  # the pet app died (crash / force quit): stay silent until the engine exits
    if not force and (MUTE_FLAG.exists() or in_quiet_hours(cfg) or not cfg["voice"]["alerts"]):
        return False
    try:
        if IS_MAC:
            cmd = ["say"]
            if cfg["voice"].get("mac_voice"):
                cmd += ["-v", cfg["voice"]["mac_voice"]]
            stop_speech()
            proc = subprocess.Popen(cmd + [text])
            _say_proc = proc
            try:
                SAY_PID.write_text(str(proc.pid))
            except OSError:
                pass
        elif IS_WIN:
            safe = text.replace("'", "''")
            ps = "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('%s')" % safe
            subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000)
        else:
            subprocess.Popen(["espeak", text])
        return True
    except Exception:
        return False


def recent_samples(con, seconds: float) -> list:
    rows = con.execute("SELECT * FROM samples WHERE ts >= ? ORDER BY ts", (time.time() - seconds,)).fetchall()
    return [dict(r) for r in rows]


def latest_scan(con, max_age_s: float = 600) -> list:
    r = con.execute("SELECT MAX(ts) t FROM scans").fetchone()
    if not r or not r["t"] or time.time() - r["t"] > max_age_s:
        return []
    return [dict(x) for x in con.execute("SELECT * FROM scans WHERE ts = ?", (r["t"],)).fetchall()]


def notify(title: str, body: str, kind: str = "info") -> None:
    """Queue a desktop notification for the app (it tails data/notify.jsonl)."""
    try:
        with open(NOTIFY, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "title": title, "body": body, "kind": kind}) + "\n")
    except Exception:
        pass


def python_cmd() -> list:
    """How to call the engine CLI from inside the engine (works in the app bundle and in dev)."""
    return [sys.executable, str(ENGINE_DIR / "cli.py")]
