"""PacketPup extras: brain providers, speed test, LAN devices, XP/achievements, history, report, export.

Standard library only. Every feature degrades gracefully when its OS tool is missing.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import core as C

# ------------------------------------------------------------------ schema for extras

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS speedtests(
  id INTEGER PRIMARY KEY, ts REAL, iso TEXT, down_mbps REAL, up_mbps REAL,
  rpm REAL, base_rtt_ms REAL, ssid TEXT, bssid TEXT, zone TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS devices(
  mac TEXT PRIMARY KEY, ip TEXT, vendor TEXT, name TEXT, first_seen REAL, last_seen REAL, ssid TEXT);
"""


def db():
    con = C.db()
    con.executescript(EXTRA_SCHEMA)
    return con


# ------------------------------------------------------------------ brain (optional AI)

def find_hermes(cfg) -> str | None:
    cand = [cfg["brain"].get("hermes_cmd"), cfg["hermes"].get("cmd"), shutil.which("hermes"),
            str(Path.home() / ".hermes/hermes-agent/.hermes/bin/hermes"), "/opt/homebrew/bin/hermes", "/usr/local/bin/hermes"]
    for c in cand:
        if c and (os.path.isabs(c) and os.access(c, os.X_OK) or (not os.path.isabs(c) and shutil.which(c))):
            return shutil.which(c) or c
    return None


def ollama_models(base_url: str) -> list:
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    try:
        with urllib.request.urlopen(root + "/api/tags", timeout=1.5) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except Exception:
        return []


# Cloud presets. Each needs only an API key; the model is picked automatically (cheap, fast) unless the user sets one.
PRESETS = {
    "gemini": {"label": "Google Gemini", "style": "openai",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "key_url": "https://aistudio.google.com/apikey",
               "pick": [r"^(models/)?gemini-flash-lite-latest$", r"^(models/)?gemini-[\d.]+-flash-lite$",
                        r"^(models/)?gemini-flash-latest$", r"^(models/)?gemini-[\d.]+-flash$"]},
    "openai": {"label": "ChatGPT (OpenAI)", "style": "openai", "base_url": "https://api.openai.com/v1",
               "key_url": "https://platform.openai.com/api-keys",
               "pick": [r"^gpt-[\d.]+-mini$", r"^gpt-[\d.]+-nano$", r"^gpt-4o-mini$"]},
    "anthropic": {"label": "Claude (Anthropic)", "style": "anthropic", "base_url": "https://api.anthropic.com/v1",
                  "key_url": "https://console.anthropic.com/settings/keys",
                  "pick": [r"^claude-haiku", r"haiku", r"sonnet"]},
    "openrouter": {"label": "OpenRouter (any model, one key)", "style": "openai", "base_url": "https://openrouter.ai/api/v1",
                   "key_url": "https://openrouter.ai/keys",
                   "pick": [r"^google/gemini-[\d.]+-flash-lite$", r"^openai/gpt-[\d.]+-mini$", r"^google/gemini-[\d.]+-flash$",
                            r"^anthropic/claude-haiku-[\d.]+$"]},
}
LOCAL_URL = "http://localhost:11434/v1"


def _is_local(url: str) -> bool:
    return any(h in (url or "") for h in ("localhost", "127.0.0.1", ":11434"))


def _natkey(s: str):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


def _http(url, key="", style="openai", data=None, timeout=20):
    h = {"Content-Type": "application/json", "User-Agent": "PacketPup/%s" % C.APP_VERSION}
    if style == "anthropic":
        h.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif key:
        h["Authorization"] = "Bearer " + key
    if "openrouter.ai" in url:
        h.update({"HTTP-Referer": "https://github.com/keerthivinod/packetpup", "X-Title": "PacketPup"})
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def friendly_error(e) -> str:
    """Turn HTTP/network errors into a sentence a non-technical user can act on."""
    code = getattr(e, "code", None)
    body = ""
    try:
        body = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
    except Exception:
        pass
    if code in (401, 403):
        return "The API key was refused. Copy it again from the provider's key page."
    if code == 402:
        return "The account has no credit left. Add credit on the provider's website."
    if code == 429:
        return "Rate limit or free quota used up. Try again later or add billing."
    if code == 404:
        return "Model not found. Clear the Model box to let PacketPup pick one."
    if code in (500, 502, 503, 529):
        return "The AI service is overloaded right now (error %s). Try again in a minute." % code
    if code:
        return "The AI service answered with error %s. %s" % (code, re.sub(r"\s+", " ", body)[:160])
    r = str(getattr(e, "reason", e))
    if "timed out" in r or "Connection refused" in r or "nodename" in r or "not known" in r:
        return "Could not reach the AI service (%s). Check the internet, or for a local model start Ollama." % r[:60]
    return r[:200]


def list_models(provider: str, base_url: str, key: str) -> list:
    """Model ids the account can use (cached for a day per provider)."""
    cache = C.DATA / "brain_models.json"
    cached = C.read_json(cache, {}) or {}
    ck = "%s|%s" % (provider, base_url)
    if ck in cached and time.time() - cached[ck].get("ts", 0) < 86400 and cached[ck].get("ids"):
        return cached[ck]["ids"]
    style = PRESETS.get(provider, {}).get("style", "openai")
    j = _http(base_url.rstrip("/") + "/models", key, style, timeout=15)
    ids = [m.get("id") or m.get("name") for m in (j.get("data") or j.get("models") or [])]
    ids = [i for i in ids if i]
    cached[ck] = {"ts": time.time(), "ids": ids}
    C.write_json(cache, cached)
    return ids


def pick_models(provider: str, ids: list, n: int = 3) -> list:
    """Cheap, fast, generally-available models first; newest version within each family."""
    bad = re.compile(r"(embed|tts|audio|image|realtime|transcribe|search|moderation|instruct|exp|preview|:free$|:batch$|thinking|omni)")
    out = []
    for pat in PRESETS.get(provider, {}).get("pick", []):
        hits = [i for i in ids if re.search(pat, i) and not bad.search(i)]
        if provider != "anthropic":   # Anthropic lists newest first already
            hits = sorted(hits, key=_natkey, reverse=True)
        for h in hits:
            h = h.replace("models/", "")
            if h not in out:
                out.append(h)
    return out[:n]


def brain_status(cfg, probe=False) -> dict:
    """Which brain would answer right now, and why. probe=True also checks the key/model over the network."""
    b = cfg["brain"]
    p = b.get("provider", "auto")
    url = (b.get("base_url") or "").strip()
    key = os.environ.get("PUP_API_KEY", "").strip()
    model = (b.get("model") or "").strip()
    if p == "openai" and url and "api.openai.com" not in url:
        p = "custom"                       # settings from before the presets existed
    if p == "none":
        return {"provider": "none", "ready": False, "why": "AI brain switched off; local rules answer."}
    if p in ("auto", "hermes"):
        h = find_hermes(cfg)
        if h:
            return {"provider": "hermes", "ready": True, "cmd": h, "why": "Hermes Agent found at %s" % h}
        if p == "hermes":
            return {"provider": "hermes", "ready": False, "why": "Hermes not found. Install it or pick another brain."}
    if p in ("auto", "ollama"):
        u = url if (p == "ollama" and url) else LOCAL_URL
        models = ollama_models(u)
        if models:
            m = model if (p == "ollama" and model) else models[0]
            return {"provider": "ollama", "style": "openai", "ready": True, "base_url": u, "model": m, "local": True,
                    "why": "Local model %s (works offline)" % m}
        if p == "ollama":
            return {"provider": "ollama", "ready": False,
                    "why": "Ollama is not running. Install it from ollama.com, run one model, then test again."}
        return {"provider": "none", "ready": False,
                "why": "No AI brain set up. Local rules answer. Pick Gemini, ChatGPT, Claude or OpenRouter and paste a key."}
    if p in PRESETS:
        pr = PRESETS[p]
        base = pr["base_url"]
        if not key:
            return {"provider": p, "ready": False, "key_url": pr["key_url"],
                    "why": "Paste your %s API key (Get a key opens the page)." % pr["label"]}
        st = {"provider": p, "style": pr["style"], "base_url": base, "model": model, "local": False, "ready": True,
              "key_url": pr["key_url"]}
        if not model:
            cached = (C.read_json(C.DATA / "brain_models.json", {}) or {}).get("%s|%s" % (p, base), {})
            cands = pick_models(p, cached.get("ids") or [])
            if not cands or probe:
                try:
                    cands = pick_models(p, list_models(p, base, key))
                except Exception as e:
                    return {"provider": p, "ready": False, "key_url": pr["key_url"], "why": friendly_error(e)}
            if not cands:
                return {"provider": p, "ready": False, "why": "No suitable model found. Type a model name in Settings."}
            model = cands[0]
            st["model"], st["alts"] = model, cands[1:]
        st["why"] = "%s, model %s" % (pr["label"], model)
        return st
    # custom OpenAI-compatible endpoint (LM Studio, a company gateway, ...)
    if url and model and (key or _is_local(url)):
        return {"provider": "custom", "style": "openai", "ready": True, "base_url": url, "model": model,
                "local": _is_local(url), "why": "OpenAI-compatible API %s, model %s" % (url, model)}
    return {"provider": "custom", "ready": False, "why": "Set base URL, model and (for cloud) API key in Settings > Brain."}


def brain_test(cfg) -> dict:
    """A real round trip: proves the key, model and network all work."""
    s = brain_status(cfg, probe=True)
    if not s["ready"]:
        return s
    t0 = time.time()
    ans, prov, err = brain_answer("Reply with exactly one word: ready", cfg, _status=s, max_tokens=600)
    if err:
        return dict(s, ready=False, why=err)
    return dict(s, why="%s answered in %.1f s" % (s["why"], time.time() - t0), reply=(ans or "")[:40])


def persona(cfg) -> str:
    owner = cfg.get("owner_name") or "the owner"
    return ("You are %s, a %s desktop pet and sharp, honest network diagnostic engineer living on %s's computer. "
            "Site: %s. The network is run by %s. You only have client-side read-only telemetry. "
            "Never invent numbers: use only the telemetry given. Lead with the root cause, one decisive metric, then the next concrete action. "
            "Reply with at most 3 short spoken sentences, plain English, no MAC addresses, no markdown, no sound effects or stage directions." % (
                cfg["pet_name"], cfg.get("pet_species", "dog"), owner, cfg.get("site_name"), cfg.get("provider_name")))


def brain_context() -> str:
    st = C.read_json(C.STATE_PATH) or {}
    keep = {k: st.get(k) for k in ("mood", "headline", "primary_fault", "findings", "notes", "ssid", "zone_name", "rssi_dbm",
                                     "channel", "band_ghz", "gateway_ms", "gateway_loss_pct", "wan_ok", "dns_ms", "updated_at")}
    con = db()
    rows = [dict(r) for r in con.execute("SELECT iso, kind, summary FROM events WHERE ts > ? ORDER BY ts DESC LIMIT 12",
                                         (time.time() - 3 * 3600,))]
    sp = con.execute("SELECT iso, down_mbps, up_mbps, rpm FROM speedtests ORDER BY ts DESC LIMIT 1").fetchone()
    return json.dumps({"now": keep, "recent_events": rows, "last_speedtest": dict(sp) if sp else None}, default=str)


def brain_answer(question: str, cfg, _status=None, max_tokens=900) -> tuple:
    """Returns (answer or None, provider, error)."""
    s = _status or brain_status(cfg)
    if not s["ready"]:
        return None, s["provider"], s["why"]
    timeout = cfg["brain"].get("timeout_s", 120)
    if s["provider"] == "hermes":
        prompt = "%s\n\nTelemetry: %s\n\nQuestion: %s" % (persona(cfg), brain_context(), question)
        cmd = [s["cmd"], "chat", "-Q", "-q", prompt]
        if (cfg["hermes"].get("skill") or ""):
            cmd[2:2] = ["-s", cfg["hermes"]["skill"]]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(C.HOME))
            txt = p.stdout.decode("utf-8", errors="replace")
            if p.returncode != 0 and "-s" in cmd:  # skill not installed: retry without it
                cmd = [s["cmd"], "chat", "-Q", "-q", prompt]
                p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=str(C.HOME))
                txt = p.stdout.decode("utf-8", errors="replace")
        except Exception as e:
            return None, "hermes", str(e)
        lines = [l for l in txt.splitlines() if l.strip() and not re.match(r"^session[_ ]?id", l.strip(), re.I)]
        return (" ".join(lines).strip() or None), "hermes", None
    key = os.environ.get("PUP_API_KEY", "").strip()
    user = "Telemetry: %s\n\nQuestion: %s" % (brain_context(), question)
    err = None
    for model in [s["model"]] + list(s.get("alts") or []):
        try:
            txt = _ask_once(s, model, key, persona(cfg), user, max_tokens, timeout)
            if txt:
                return txt, s["provider"], None
            err = "The AI returned an empty answer."
        except Exception as e:
            err = friendly_error(e)
            if getattr(e, "code", None) not in (404, 429, 500, 502, 503, 529):
                break          # wrong key, no credit, bad request: another model will not help
    return None, s["provider"], err


def _ask_once(s, model, key, system, user, max_tokens, timeout) -> str:
    base = s["base_url"].rstrip("/")
    if s.get("style") == "anthropic":
        j = _http(base + "/messages", key, "anthropic", timeout=timeout,
                  data={"model": model, "max_tokens": max_tokens, "temperature": 0.3, "system": system,
                        "messages": [{"role": "user", "content": user}]})
        txt = " ".join(c.get("text", "") for c in j.get("content", []) if c.get("type") == "text")
    else:
        body = {"model": model, "temperature": 0.3, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        # short spoken answers: keep "thinking" models from spending the whole budget on reasoning
        if "openrouter.ai" in base:
            body["reasoning"] = {"effort": "low", "exclude": True}
        elif "generativelanguage" in base or "api.openai.com" in base:
            body["reasoning_effort"] = "low"
        try:
            j = _http(base + "/chat/completions", "" if s.get("local") and not key else key, "openai", data=body, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code != 400 or not ({"reasoning", "reasoning_effort"} & body.keys()):
                raise
            body.pop("reasoning", None); body.pop("reasoning_effort", None)   # model does not take the option
            j = _http(base + "/chat/completions", key, "openai", data=body, timeout=timeout)
        txt = (j["choices"][0]["message"].get("content") or "")
    return re.sub(r"[*_#`]+", "", txt).strip()


# ------------------------------------------------------------------ speed test

def speedtest(cfg) -> dict:
    """macOS built-in networkQuality (Apple's responsiveness test). ~15-20 s, uses roughly 100-500 MB."""
    if not shutil.which("networkQuality"):
        return {"ok": False, "speak": "Speed test needs macOS 12 or newer (networkQuality)."}
    try:
        p = subprocess.run(["networkQuality", "-c"], capture_output=True, timeout=90)
        j = json.loads(p.stdout.decode("utf-8", errors="replace") or "{}")
    except Exception as e:
        return {"ok": False, "speak": "Speed test failed: %s" % e}
    down = (j.get("dl_throughput") or 0) / 1e6
    up = (j.get("ul_throughput") or 0) / 1e6
    rpm = j.get("responsiveness") or j.get("dl_responsiveness")
    rtt = j.get("base_rtt")
    if not down and not up:
        return {"ok": False, "speak": "Speed test could not reach Apple's test servers. Is the internet up?", "raw": j}
    st = C.read_json(C.STATE_PATH) or {}
    con = db()
    con.execute("INSERT INTO speedtests(ts, iso, down_mbps, up_mbps, rpm, base_rtt_ms, ssid, bssid, zone, raw) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (time.time(), C.now_iso(), round(down, 1), round(up, 1), rpm, rtt, st.get("ssid"), st.get("connected_bssid"),
                 st.get("zone_name"), json.dumps(j)))
    con.commit()
    word = "great" if rpm and rpm >= 1000 else "okay" if rpm and rpm >= 300 else "poor" if rpm else "unknown"
    speak = "Download %.0f megabits, upload %.0f. Responsiveness is %s%s." % (
        down, up, word, (" at %d round trips per minute" % rpm) if rpm else "")
    return {"ok": True, "speak": speak, "down_mbps": round(down, 1), "up_mbps": round(up, 1), "rpm": rpm, "base_rtt_ms": rtt}


# ------------------------------------------------------------------ LAN devices (passive: reads the ARP cache)

def arp_table() -> list:
    out = C.run(["arp", "-an"], timeout=10) if not C.IS_WIN else C.run(["arp", "-a"], timeout=10)
    res = []
    for line in out.splitlines():
        if C.IS_WIN:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f-]{17})\s+dynamic", line, re.I)
        else:
            m = re.search(r"\((\d+\.\d+\.\d+\.\d+)\) at ([0-9a-f:]+) on (\w+)", line, re.I)
        if not m:
            continue
        mac = C.norm_mac(m.group(2))
        ip = m.group(1)
        if not mac or mac == "ff:ff:ff:ff:ff:ff" or ip.startswith(("224.", "239.", "169.254.")) or ip.endswith(".255"):
            continue
        res.append({"ip": ip, "mac": mac})
    return res


BONJOUR_TYPES = ["_airplay._tcp", "_raop._tcp", "_googlecast._tcp", "_ipp._tcp", "_printer._tcp", "_pdl-datastream._tcp",
                 "_smb._tcp", "_afpovertcp._tcp", "_companion-link._tcp", "_hap._tcp", "_homekit._tcp", "_spotify-connect._tcp",
                 "_sonos._tcp", "_ssh._tcp", "_http._tcp", "_device-info._tcp", "_sleep-proxy._udp", "_matter._tcp",
                 "_amzn-wplay._tcp", "_androidtvremote2._tcp", "_workstation._tcp", "_scanner._tcp", "_rdlink._tcp"]


def bonjour_devices(seconds: float = 3.0) -> list:
    """Devices that announce themselves on the LAN (AirPlay, printers, Chromecast, HomeKit, NAS ...).
    Recent macOS hides the ARP table from apps, so Bonjour is the reliable passive source. No scanning."""
    if not shutil.which("dns-sd"):
        return []
    procs = []
    for t in BONJOUR_TYPES:
        try:
            # perl alarm survives exec: dns-sd is killed after 8 s even if this engine dies mid-scan
            cmd = ["dns-sd", "-B", t, "local."]
            if os.path.exists("/usr/bin/perl"):
                cmd = ["/usr/bin/perl", "-e", "alarm shift; exec @ARGV", "8"] + cmd
            procs.append((t, subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)))
        except Exception:
            pass
    time.sleep(seconds)
    found = {}
    for t, p in procs:
        p.terminate()
        try:
            out = p.communicate(timeout=2)[0].decode("utf-8", errors="replace")
        except Exception:
            p.kill()
            continue
        for line in out.splitlines():
            m = re.match(r"^\S+\s+Add\s+\d+\s+\d+\s+local\.\s+\S+\s+(.+)$", line)
            if not m:
                continue
            name = m.group(1).strip()
            if t == "_raop._tcp" and "@" in name:
                name = name.split("@", 1)[1]
            key = "bonjour:" + name.lower()
            d = found.setdefault(key, {"mac": key, "ip": None, "name": name, "services": set()})
            d["services"].add(t.split(".")[0].lstrip("_"))
    res = []
    for d in found.values():
        svc = sorted(d["services"])
        kind = ("Speaker/TV" if {"airplay", "raop", "googlecast", "sonos", "spotify-connect", "amzn-wplay", "androidtvremote2"} & set(svc)
                else "Printer/Scanner" if {"ipp", "printer", "pdl-datastream", "scanner"} & set(svc)
                else "Smart home" if {"hap", "homekit", "matter"} & set(svc)
                else "Computer/NAS" if {"smb", "afpovertcp", "ssh", "workstation", "device-info", "companion-link"} & set(svc)
                else "Device")
        res.append({"mac": d["mac"], "ip": None, "name": d["name"], "vendor": "%s (%s)" % (kind, ", ".join(svc))})
    return res


def devices_tick(cfg, baseline_window_s: float = 900) -> list:
    """Record devices seen in the ARP cache. Returns newly seen devices (after the first 15 min baseline)."""
    if not cfg["devices"].get("track"):
        return []
    con = db()
    first = con.execute("SELECT MIN(first_seen) t FROM devices").fetchone()["t"]
    now = time.time()
    baseline = first is None or now - first < baseline_window_s
    st = C.read_json(C.STATE_PATH) or {}
    new = []
    seen = arp_table() + bonjour_devices()
    for d in seen:
        r = con.execute("SELECT mac FROM devices WHERE mac=?", (d["mac"],)).fetchone()
        if r:
            con.execute("UPDATE devices SET ip=COALESCE(?, ip), last_seen=? WHERE mac=?", (d["ip"], now, d["mac"]))
        else:
            v = d.get("vendor") or C.oui_vendor(d["mac"]) or "Unknown vendor"
            con.execute("INSERT INTO devices(mac, ip, vendor, name, first_seen, last_seen, ssid) VALUES(?,?,?,?,?,?,?)",
                        (d["mac"], d["ip"], v, d.get("name"), now, now, st.get("ssid")))
            if not baseline:
                new.append(dict(d, vendor=v))
                C.log_event(con, "new_device", "INFO", "New device %s (%s)" % (d.get("name") or d["mac"], v), d)
    con.commit()
    if new and cfg["devices"].get("alert_new"):
        C.notify("New device on your network", ", ".join(n.get("name") or n.get("ip") or n["mac"] for n in new[:3]), "device")
    return new


def devices_list(hours: float = 24) -> list:
    con = db()
    return [dict(r) for r in con.execute("SELECT * FROM devices WHERE last_seen >= ? ORDER BY last_seen DESC",
                                         (time.time() - hours * 3600,))]


# ------------------------------------------------------------------ history for charts

def write_history(con, minutes: int = 30) -> None:
    rows = con.execute("SELECT ts, rssi, gw_avg, gw_loss, mood FROM samples WHERE ts >= ? ORDER BY ts",
                       (time.time() - minutes * 60,)).fetchall()
    C.write_json(C.HISTORY, {"minutes": minutes, "points": [
        {"t": round(r["ts"]), "rssi": r["rssi"], "ms": round(r["gw_avg"], 1) if r["gw_avg"] is not None else None,
         "loss": r["gw_loss"], "mood": r["mood"]} for r in rows]})


# ------------------------------------------------------------------ XP, levels, achievements (AgentPet-style)

ACHIEVEMENTS = [
    ("first_sniff", "First Sniff", "Map your first room", lambda s: s["zones"] >= 1),
    ("cartographer", "Cartographer", "Map 10 rooms", lambda s: s["zones"] >= 10),
    ("ap_whisperer", "AP Whisperer", "Tag 5 access points", lambda s: s["aps"] >= 5),
    ("sticky_catcher", "Sticky Catcher", "Catch a sticky client", lambda s: s["sticky"] >= 1),
    ("iron_link", "Iron Link", "24 hours with no SICK or CRITICAL", lambda s: s["clean_24h"]),
    ("watchdog", "Watchdog", "7 days of telemetry", lambda s: s["days"] >= 7),
    ("speed_demon", "Speed Demon", "Speed test above 100 Mbps", lambda s: s["best_down"] >= 100),
    ("good_pup", "Good Pup", "Pat your pet 10 times", lambda s: s["pats"] >= 10),
    ("closer", "Case Closed", "Verify a provider fix", lambda s: s["verified"] >= 1),
    ("detective", "Detective", "Ask why it dropped 5 times", lambda s: s["why"] >= 5),
]


def pet_stats() -> dict:
    return C.read_json(C.PET_STATS, {}) or {}


def bump(stat: str, n: int = 1) -> dict:
    ps = pet_stats()
    ps[stat] = ps.get(stat, 0) + n
    C.write_json(C.PET_STATS, ps)
    return ps


def progress() -> dict:
    con = db()
    rf = C.load_map()
    ps = pet_stats()
    span = con.execute("SELECT MIN(ts) a, MAX(ts) b FROM samples").fetchone()
    days = ((span["b"] or 0) - (span["a"] or 0)) / 86400 if span["a"] else 0
    healthy = con.execute("SELECT COUNT(*) n FROM samples WHERE mood IN ('CALM','SNIFFING')").fetchone()["n"]
    bad24 = con.execute("SELECT COUNT(*) n FROM samples WHERE ts > ? AND mood IN ('SICK','CRITICAL')", (time.time() - 86400,)).fetchone()["n"]
    n24 = con.execute("SELECT COUNT(*) n FROM samples WHERE ts > ?", (time.time() - 86400,)).fetchone()["n"]
    t = C.read_json(C.TICKETS, {"tickets": []}) or {"tickets": []}
    s = {
        "zones": len(rf["zones"]), "aps": len(rf["aps"]),
        "sticky": con.execute("SELECT COUNT(*) n FROM events WHERE summary LIKE '%Sticky Client%'").fetchone()["n"],
        "clean_24h": n24 >= 4000 and bad24 == 0, "days": days,
        "best_down": con.execute("SELECT COALESCE(MAX(down_mbps),0) m FROM speedtests").fetchone()["m"],
        "pats": ps.get("pats", 0), "why": ps.get("why", 0), "asks": ps.get("asks", 0),
        "verified": sum(1 for k in t["tickets"] if k.get("status") == "verified"),
        "scans": con.execute("SELECT COUNT(*) n FROM events WHERE kind='scan_here'").fetchone()["n"],
        "speedtests": con.execute("SELECT COUNT(*) n FROM speedtests").fetchone()["n"],
    }
    xp = (s["zones"] * 20 + s["aps"] * 30 + s["scans"] * 5 + int(healthy * 15 / 3600) + s["verified"] * 50
          + s["speedtests"] * 5 + s["pats"] * 1 + s["why"] * 3 + s["asks"] * 2)
    level = int(math.sqrt(xp / 50.0)) + 1
    lo, hi = 50 * (level - 1) ** 2, 50 * level ** 2
    unlocked = [{"id": i, "title": t_, "desc": d} for i, t_, d, f in ACHIEVEMENTS if f(s)]
    locked = [{"id": i, "title": t_, "desc": d} for i, t_, d, f in ACHIEVEMENTS if not f(s)]
    return {"xp": xp, "level": level, "level_progress": round((xp - lo) / max(1, hi - lo), 3), "next_level_xp": hi,
            "unlocked": unlocked, "locked": locked, "stats": s}


def check_achievements() -> list:
    """Notify once for each newly unlocked achievement."""
    p = progress()
    ps = pet_stats()
    seen = set(ps.get("announced", []))
    new = [a for a in p["unlocked"] if a["id"] not in seen]
    for a in new:
        C.notify("Achievement unlocked: " + a["title"], a["desc"], "achievement")
    if new:
        ps["announced"] = sorted(seen | {a["id"] for a in new})
        C.write_json(C.PET_STATS, ps)
    return new


# ------------------------------------------------------------------ report (wifi-heatmapper-style coverage, no floor plan)

def _bar(rssi):
    if rssi is None:
        return ""
    pct = max(0, min(100, (rssi + 95) * 100 / 60))
    col = "#2e9e5b" if rssi >= -65 else "#e0a100" if rssi >= -75 else "#d64545"
    return '<div class="bar"><span style="width:%d%%;background:%s"></span></div>' % (pct, col)


def report_html(cfg, digest: dict) -> Path:
    rf = C.load_map()
    con = db()
    o = digest["overall"]
    esc = html.escape
    rooms = []
    for name, z in sorted(rf["zones"].items()):
        v = z["visits"][-1] if z.get("visits") else {}
        rooms.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s dBm %s</td><td>%s</td><td>%s</td><td>%d</td></tr>" % (
            esc(C.building_of(name) or "-"), esc(name.split(" / ", 1)[-1]), esc(v.get("ssid") or ""), v.get("connected_rssi"),
            _bar(v.get("connected_rssi")), v.get("gw_avg_ms") and "%.0f ms" % v["gw_avg_ms"] or "-",
            "%s%%" % v.get("gw_loss_pct") if v.get("gw_loss_pct") is not None else "-", len(z.get("visits", []))))
    sp = [dict(r) for r in con.execute("SELECT iso, down_mbps, up_mbps, rpm, zone FROM speedtests ORDER BY ts DESC LIMIT 10")]
    sp_rows = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        s["iso"][:16].replace("T", " "), s["down_mbps"], s["up_mbps"], s["rpm"] or "-", esc(s["zone"] or "")) for s in sp)
    ev = "".join("<li>%s %s</li>" % (esc(e["iso"][:19].replace("T", " ")), esc(e["summary"])) for e in digest.get("bad_events", []))
    worst = "".join("<tr><td>%s</td><td>%s%%</td><td>%s</td><td>%s</td></tr>" % (h["hour"], h["bad_pct"], h["gw_ms"], h["rssi"])
                    for h in digest.get("worst_hours", []))
    page = """<!doctype html><html><head><meta charset="utf-8"><title>%(app)s report</title>
<style>body{font:14px -apple-system,Segoe UI,sans-serif;max-width:980px;margin:32px auto;padding:0 16px;color:#222}
h1{margin-bottom:0}small{color:#777}table{border-collapse:collapse;width:100%%;margin:8px 0 24px}
td,th{border-bottom:1px solid #e5e5e5;padding:6px 8px;text-align:left}th{background:#f6f6f6}
.bar{display:inline-block;width:90px;height:8px;background:#eee;border-radius:4px;vertical-align:middle;margin-left:6px}
.bar span{display:block;height:8px;border-radius:4px}.kpi{display:flex;gap:12px;flex-wrap:wrap}
.kpi div{background:#f6f6f6;border-radius:10px;padding:10px 14px}.kpi b{display:block;font-size:20px}</style></head><body>
<h1>%(pet)s's network report</h1><small>%(site)s · generated %(now)s · last %(h)sh · %(app)s %(ver)s</small>
<div class="kpi"><div><b>%(loss)s%%</b>gateway loss</div><div><b>%(ms)s ms</b>median gateway delay</div>
<div><b>%(rssi)s dBm</b>median signal</div><div><b>%(wan)s%%</b>internet up</div><div><b>%(roams)s</b>roams</div>
<div><b>%(disc)s</b>disconnects</div></div>
<h2>Rooms (coverage)</h2><table><tr><th>Building</th><th>Spot</th><th>Network</th><th>Signal</th><th>Gateway</th><th>Loss</th><th>Visits</th></tr>%(rooms)s</table>
<h2>Worst hours</h2><table><tr><th>Hour</th><th>Bad samples</th><th>Gateway ms</th><th>Signal</th></tr>%(worst)s</table>
<h2>Speed tests</h2><table><tr><th>When</th><th>Down Mbps</th><th>Up Mbps</th><th>Responsiveness (RPM)</th><th>Where</th></tr>%(sp)s</table>
<h2>Recent problems</h2><ul>%(ev)s</ul></body></html>""" % {
        "app": C.APP_NAME, "ver": C.APP_VERSION, "pet": esc(cfg["pet_name"]), "site": esc(cfg.get("site_name", "")),
        "now": C.now_iso()[:16].replace("T", " "), "h": digest["window_hours"], "loss": o["gw_loss_pct"], "ms": o["gw_avg_ms"],
        "rssi": o["rssi_median"], "wan": o["wan_up_pct"], "roams": o["roams"], "disc": o["disconnects"],
        "rooms": "".join(rooms) or "<tr><td colspan=7>No rooms mapped yet. Use Scan here.</td></tr>",
        "worst": worst or "<tr><td colspan=4>No bad hours.</td></tr>",
        "sp": sp_rows or "<tr><td colspan=5>No speed tests yet.</td></tr>", "ev": ev or "<li>None.</li>"}
    out = C.DATA / "reports"
    out.mkdir(parents=True, exist_ok=True)
    p = out / ("report-%s.html" % time.strftime("%Y%m%d-%H%M"))
    p.write_text(page, encoding="utf-8")
    return p


def export_csv(days: float = 7) -> Path:
    con = db()
    out = C.DATA / "exports"
    out.mkdir(parents=True, exist_ok=True)
    p = out / ("samples-%s.csv" % time.strftime("%Y%m%d-%H%M"))
    rows = con.execute("SELECT iso, ssid, bssid, rssi, channel, band, gw_avg, gw_loss, wan_ok, dns_sys_ms, mood, fault, zone "
                       "FROM samples WHERE ts >= ? ORDER BY ts", (time.time() - days * 86400,))
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "ssid", "bssid", "rssi_dbm", "channel", "band_ghz", "gateway_ms", "gateway_loss_pct", "internet_ok",
                    "dns_ms", "mood", "fault", "zone"])
        for r in rows:
            w.writerow(list(r))
    return p
