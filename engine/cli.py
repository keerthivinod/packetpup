#!/usr/bin/env python3
"""PacketPup command line. Every command is local and offline except `ask` (optional AI brain) and `speedtest`.

  status [--json] [--speak]                 current verdict
  scan-here "Zone" [--near-ap] [--note ..]  walk-test fingerprint -> campus_rf_map.json
  why-drop [--minutes 5]                    pinpoint the failing second and layer
  digest [--hours 24]                       patterns, worst hours, suspect APs
  aps [--hours 24]                          every BSSID seen, vendor, zones, signal
  walk start|stop [--minutes 10] [--zone Z] SNIFFING mode (faster polling)
  evidence [--hours 24] [--zone Z] [--bssid B ...]
  ticket new|list|claim-fixed|verify|show   provider accountability (ISP / IT team / MSP)
  ask "question"                            typed or spoken question (local rules, then optional AI brain)
  speedtest | devices | report | export | progress | pat | brain-status
  voice "transcript"                        intent router for the voice bridge (JSON out)
  mute on|off
  init                                      create memory files
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import statistics
import subprocess
import sys
import time

import core as C
import extras as X


def out(obj, as_json):
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))
    else:
        print(obj if isinstance(obj, str) else json.dumps(obj, indent=2, default=str))


# ------------------------------------------------------------------ init

PATTERNS_TEMPLATE = """# Network Patterns ({site})

Confirmed recurring behaviour only. Every entry needs evidence counts from telemetry.db.
Status values: SUSPECTED (1-2 occurrences), CONFIRMED (3+ occurrences on different days), DISPROVEN.
Delete or mark DISPROVEN anything the telemetry contradicts. No guesses without numbers.

| ID | Pattern | Zone / BSSID | Evidence (count, dates, metric) | Status | Last checked |
|----|---------|--------------|----------------------------------|--------|--------------|
"""


def init_memory(cfg):
    C.ensure_dirs()
    if not C.RF_MAP.exists():
        C.write_json(C.RF_MAP, C.load_map())
    if not C.PATTERNS.exists():
        C.PATTERNS.write_text(PATTERNS_TEMPLATE.format(site=cfg.get("site_name", "My network")), encoding="utf-8")
    if not C.TICKETS.exists():
        C.write_json(C.TICKETS, {"tickets": []})
    if not C.PROVIDER_LOG.exists():
        render_provider_log()


# ------------------------------------------------------------------ status

def load_state():
    s = C.read_json(C.STATE_PATH) or {}
    age = None
    if s.get("updated_at"):
        try:
            import datetime as dt
            age = time.time() - dt.datetime.fromisoformat(s["updated_at"]).timestamp()
        except Exception:
            pass
    s["_age_s"] = age
    return s


NEXT_STEP = {
    "Sticky Client": "toggle Wi-Fi to force a roam, then ask {p} to enable 802.11k/v and a minimum RSSI cutoff",
    "Weak Signal": "move closer to an AP or log this spot with scan here so I can map the coverage gap",
    "Channel Overlap": "find who owns the off-plan radio and lock all 2.4 GHz to channels 1, 6 and 11 at 20 MHz",
    "Co-Channel Contention": "ask {p} to cut 2.4 GHz transmit power or push clients to 5 GHz",
    "LAN Backhaul": "check the AP uplink cable and PoE switch port",
    "Dead Local AP": "check whether the nearest AP has power and uplink",
    "DNS Stall": "test with 1.1.1.1 and ask {p} to fix the DHCP DNS setting",
    "WAN Outage": "call your internet provider and check the main router; the local network itself is fine",
    "Wi-Fi Disconnected": "check if the SSID is still broadcasting nearby",
}


def status_sentence(s) -> str:
    if not s or not s.get("mood"):
        return "No telemetry yet. The PacketPup engine is not running."
    if s.get("_age_s") and s["_age_s"] > 120:
        return "My sensor data is %d minutes old. The daemon may have stopped." % (s["_age_s"] // 60)
    mood, fault = s["mood"], s.get("primary_fault")
    zone = s.get("zone_name") or "Unknown"
    where = "" if zone == "Unknown" else " in %s" % zone.rstrip("?").replace(" / ", ", ")
    sig = "signal %s dBm on channel %s" % (s.get("rssi_dbm"), s.get("channel"))
    gw = s.get("gateway_ms")
    gws = "gateway %d milliseconds" % round(gw) if gw is not None else "gateway not answering"
    inet = "internet up" if s.get("wan_ok") else "internet down"
    if mood in ("CALM", "SNIFFING") and fault in (None, "None"):
        return "All good%s. %s, %s, %s." % (where, sig[0].upper() + sig[1:], gws, inet)
    step = NEXT_STEP.get(fault, "").replace("{p}", s.get("provider_name") or "your IT provider")
    word = {"AGITATED": "Not great", "SICK": "Sick", "CRITICAL": "Critical", "SNIFFING": "Sniffing"}.get(mood, mood.title())
    return "%s%s, %s. %s, %s, %s.%s" % (word, where, (fault or "no fault").lower(), sig[0].upper() + sig[1:], gws, inet,
                                         (" Next, %s." % step) if step else "")


def cmd_status(a, cfg):
    s = load_state()
    sentence = status_sentence(s)
    if a.speak:
        C.speak(sentence, cfg, force=True)
    if a.json:
        s["verdict"] = sentence
        out(s, True)
    else:
        print(sentence)
        if s.get("findings"):
            print("\nFindings:\n- " + "\n- ".join(s["findings"]))
        if s.get("notes"):
            print("Notes:\n- " + "\n- ".join(s["notes"]))
        if not s.get("bssid_visible"):
            print("\nWARNING: BSSIDs not visible (sensor=%s). Open PacketPup and allow Location." % s.get("sensor"))


# ------------------------------------------------------------------ scan here

def fresh_wifi(timeout_s=20) -> dict:
    """Ask for a fresh full scan and wait for it."""
    req = time.time()
    if C.IS_MAC:
        C.SCAN_REQ.write_text(str(req))
        deadline = req + timeout_s
        while time.time() < deadline:
            live = C.read_json(C.WIFI_LIVE) or {}
            if float(live.get("scan_ts", 0)) >= req - 1:
                break
            time.sleep(0.5)
    return C.wifi_snapshot()


def multi_scan(n=3, gap=3.0) -> dict:
    """One CoreWLAN scan misses radios (each scan catches only 3-6 of ~11 here). Merge n scans."""
    merged, w = {}, {}
    for i in range(n):
        w = fresh_wifi(timeout_s=15)
        for net in w.get("networks", []):
            if net.get("bssid") and net.get("rssi") is not None:
                merged.setdefault(net["bssid"], []).append(net)
        if i < n - 1:
            time.sleep(gap)
    nets = []
    for b, lst in merged.items():
        best = dict(max(lst, key=lambda x: x["rssi"]))
        best["rssi"] = round(statistics.median([x["rssi"] for x in lst]))
        best["hits"] = len(lst)
        nets.append(best)
    if C.IS_MAC and not nets:
        return w
    w["networks"] = nets
    if w.get("bssid"):
        for n_ in nets:
            n_["connected"] = 1 if n_["bssid"] == w["bssid"] else 0
    return w


NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
             "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "first": 1, "second": 2, "third": 3}
BUILDING_RE = re.compile(r"\b(cluster|block|building|wing|cottage|villa|hall|floor)\s+([a-z0-9]+)\b", re.I)


def split_place(text, building=None):
    """'cluster six near reception' -> ('Cluster 6', 'Near Reception')."""
    t = " ".join(str(NUM_WORDS.get(wd.lower(), wd)) for wd in text.strip(" .,").split())
    if building:
        b = " ".join(str(NUM_WORDS.get(wd.lower(), wd)) for wd in building.split()).title()
        return b, (t.title() or "General")
    if " / " in t:
        b, s = t.split(" / ", 1)
        return b.strip().title(), s.strip().title() or "General"
    m = BUILDING_RE.search(t)
    if not m:
        return None, t.title()
    b = ("%s %s" % (m.group(1), m.group(2))).title()
    rest = (t[:m.start()] + " " + t[m.end():]).strip(" ,.-")
    rest = re.sub(r"^(the|in|at)\s+", "", rest, flags=re.I)
    rest = re.sub(r"\bthe\s+", "", rest, flags=re.I)
    return b, (rest.title() or "General")


def zone_name(building, spot):
    return "%s / %s" % (building, spot) if building else spot


def cmd_scan_here(a, cfg):
    bld, spot = split_place(a.zone, getattr(a, "building", None))
    zone = zone_name(bld, spot)
    C.set_walk(3, zone)
    w = multi_scan(3)
    th = cfg["thresholds"]
    gw = C.default_gateway()
    p = C.ping(gw, count=10, timeout_s=6) if gw else {"loss_pct": 100, "avg_ms": None}
    if not w.get("bssid") and not any(n.get("bssid") for n in w.get("networks", [])):
        msg = "I cannot see access point IDs. macOS is hiding them. Open PacketPup and allow Location, then scan again."
        if not a.no_speak:
            C.speak(msg, cfg, force=True)
        out({"ok": False, "speak": msg, "sensor": w.get("source")}, a.json)
        return
    rf = C.load_map()
    visible = sorted([{"bssid": n["bssid"], "ssid": n.get("ssid"), "rssi": n.get("rssi"), "channel": n.get("channel"),
                       "band": n.get("band"), "width": n.get("width"), "vendor": C.oui_vendor(n["bssid"]),
                       "hits": n.get("hits", 1)}
                      for n in w.get("networks", []) if n.get("bssid") and n.get("rssi") is not None],
                     key=lambda x: -x["rssi"])
    if w.get("bssid") and not any(v["bssid"] == w["bssid"] for v in visible):
        visible.insert(0, {"bssid": w["bssid"], "ssid": w.get("ssid"), "rssi": w.get("rssi"), "channel": w.get("channel"),
                           "band": w.get("band"), "width": w.get("width"), "vendor": C.oui_vendor(w["bssid"])})
    z = rf["zones"].setdefault(zone, {"created": C.now_iso(), "visits": [], "baseline": {}, "notes": []})
    old_base = dict(z.get("baseline", {}))

    # drift versus this zone's learned baseline
    drift = []
    vis_map = {v["bssid"]: v for v in visible}
    for b, info in old_base.items():
        med = info.get("median_rssi")
        if med is None or info.get("n", 0) < 1:
            continue
        if b not in vis_map and med > -70:
            drift.append("Missing: %s (usually %d dBm here)" % (b, med))
        elif b in vis_map and vis_map[b]["rssi"] <= med - 8:
            drift.append("Weaker: %s now %d dBm vs usual %d dBm" % (b, vis_map[b]["rssi"], med))
    for v in visible:
        if old_base and v["bssid"] not in old_base and v["rssi"] > -65:
            drift.append("New strong radio: %s %s at %d dBm ch %s" % (v["bssid"], v.get("ssid") or "", v["rssi"], v["channel"]))

    visit = {"ts": C.now_iso(), "connected_bssid": w.get("bssid"), "connected_rssi": w.get("rssi"),
             "ssid": w.get("ssid"), "channel": w.get("channel"), "band": w.get("band"),
             "gw_loss_pct": p["loss_pct"], "gw_avg_ms": p["avg_ms"], "near_ap_claim": bool(a.near_ap),
             "note": a.note, "visible": visible[:60], "drift": drift}
    z["visits"].append(visit)
    z["visits"] = z["visits"][-30:]
    if a.note:
        z.setdefault("notes", []).append({"ts": C.now_iso(), "note": a.note})
    # baseline = median over last 10 visits
    samples = collections.defaultdict(list)
    for vi in z["visits"][-10:]:
        for v in vi["visible"]:
            samples[v["bssid"]].append(v["rssi"])
    z["baseline"] = {b: {"median_rssi": round(statistics.median(r)), "n": len(r)} for b, r in samples.items()}
    # BSSID registry
    for v in visible:
        b = rf["bssids"].setdefault(v["bssid"], {"first_seen": C.now_iso(), "channels": [], "bands": [], "zones": {}, "quirks": []})
        b.update(ssid=v.get("ssid"), vendor=v.get("vendor"), last_seen=C.now_iso(), ap=C.ap_key(v["bssid"]))
        if v.get("channel") is not None and v["channel"] not in b["channels"]:
            b["channels"] = (b["channels"] + [v["channel"]])[-10:]
        if v.get("band") and v["band"] not in b["bands"]:
            b["bands"].append(v["band"])
        b["zones"][zone] = z["baseline"][v["bssid"]]["median_rssi"]
        b["home_zone"] = max(b["zones"].items(), key=lambda kv: kv[1])[0]
        if len(b["channels"]) >= 4 and "channel hopping" not in b["quirks"]:
            b["quirks"].append("channel hopping")
    C.write_json(C.RF_MAP, rf)

    # verdict
    findings = C.rf_findings(w, cfg)
    con = C.db()
    best_same = max([v for v in visible if v.get("ssid") and v["ssid"] == w.get("ssid") and v["bssid"] != w.get("bssid")],
                    key=lambda v: v["rssi"], default=None)
    lines = []
    conn_home = rf["bssids"].get(w.get("bssid") or "", {}).get("home_zone")
    if w.get("connected"):
        where = (" which lives near %s" % conn_home) if conn_home and conn_home != zone else ""
        lines.append("Logged %s. You are on %s at %s dBm, channel %s%s." % (zone, w.get("ssid") or "Wi-Fi", w.get("rssi"), w.get("channel"), where))
    else:
        lines.append("Logged %s, but you are not connected to Wi-Fi." % zone)
    if best_same and w.get("rssi") is not None and best_same["rssi"] - w["rssi"] >= th["sticky_delta_db"]:
        lines.append("A closer access point is %d dB stronger and being ignored." % (best_same["rssi"] - w["rssi"]))
    if a.near_ap and (not visible or visible[0]["rssi"] < th["near_ap_rssi"]):
        lines.append("You say an AP is near, yet nothing beats %d dBm. That AP may be dead or down on power." % th["near_ap_rssi"])
    if p["loss_pct"] and p["loss_pct"] > 0:
        lines.append("Gateway lost %d percent of pings here." % p["loss_pct"])
    if drift:
        lines.append("%d change%s against this room's baseline." % (len(drift), "" if len(drift) == 1 else "s"))
    if bld:
        bd = building_data(bld, rf)
        exp = bd["expected_aps"]
        lines.append("%s so far: %d campus AP%s heard%s." % (bld, len(bd["campus_aps"]), "" if len(bd["campus_aps"]) == 1 else "s",
                                                           (" of %d expected" % exp) if exp else ""))
    speak_text = " ".join(lines[:4]).replace(" / ", ", ")
    C.log_event(con, "scan_here", "INFO", "Fingerprint saved for %s (%d radios)" % (zone, len(visible)),
                {"zone": zone, "connected": w.get("bssid"), "rssi": w.get("rssi"), "drift": drift})
    if not a.no_speak:
        C.speak(speak_text, cfg, force=True)
    res = {"ok": True, "speak": speak_text, "zone": zone, "connected_bssid": w.get("bssid"),
           "connected_rssi": w.get("rssi"), "strongest_same_ssid": best_same, "gateway": p,
           "findings": [f["text"] for f in findings], "drift": drift, "radios_seen": len(visible),
           "top_radios": visible[:10], "visits_for_zone": len(z["visits"])}
    if a.json:
        out(res, True)
    else:
        print(speak_text)
        print("\nRadios seen: %d (top 10)" % len(visible))
        for v in visible[:10]:
            print("  %-17s %-20s %4s dBm ch %-3s %s" % (v["bssid"], (v.get("ssid") or "")[:20], v["rssi"], v["channel"], v.get("vendor") or ""))
        for f in findings:
            print("Finding: " + f["text"])
        for d in drift:
            print("Drift: " + d)


# ------------------------------------------------------------------ buildings + physical APs

def _new_group(k):
    return {"ap": k, "bssids": set(), "ssids": set(), "bands": set(), "channels": set(), "best_rssi": -120, "best_spot": None,
            "ssids_by_band": {}}


def _add(g, v, spot):
    g["bssids"].add(v["bssid"])
    g["ssids"].add(v.get("ssid") or "(hidden)")
    if v.get("band"):
        g["bands"].add(v["band"])
        g["ssids_by_band"].setdefault(v["band"], set()).add(v["bssid"])
    if v.get("channel") is not None:
        g["channels"].add(v["channel"])
    if v.get("rssi") is not None and v["rssi"] > g["best_rssi"]:
        g["best_rssi"], g["best_spot"] = v["rssi"], spot


def _finish(g):
    if isinstance(g["bssids"], list):
        return g
    for k in ("bssids", "ssids", "bands", "channels"):
        g[k] = sorted(g[k], key=str)
    g["ssid_count_by_band"] = {b: len(s) for b, s in g.pop("ssids_by_band", {}).items()}
    # every SSID on a radio sends its own beacons; past ~4 on 2.4 GHz the airtime cost is real
    g["ssid_overload"] = g["ssid_count_by_band"].get("2.4", 0) >= 4
    return g


def my_ssids():
    """Networks this computer has actually connected to: they define 'our' access points."""
    try:
        return {r["ssid"] for r in C.db().execute("SELECT DISTINCT ssid FROM samples WHERE ssid IS NOT NULL")}
    except Exception:
        return set()


def campus_family(rf):
    """Octets 2-4 shared by most BSSIDs of networks we connect to (our AP vendor family). Hotspots/phones differ."""
    mine = my_ssids() | set(C.load_config().get("home_ssids") or [])
    fam = collections.Counter((C.ap_key(b) or "")[:8] for b, info in rf["bssids"].items() if info.get("ssid") in mine)
    if not fam:
        fam = collections.Counter((C.ap_key(b) or "")[:8] for b in rf["bssids"])
    return fam.most_common(1)[0][0] if fam else None


def building_data(name, rf=None):
    rf = rf or C.load_map()
    zones = {z: d for z, d in rf["zones"].items() if (C.building_of(z) or "").lower() == name.lower()}
    groups = {}
    for z, d in zones.items():
        spot = z.split(" / ", 1)[1] if " / " in z else z
        for vi in d.get("visits", []):
            for v in vi.get("visible", []):
                k = C.ap_key(v.get("bssid"))
                if k:
                    _add(groups.setdefault(k, _new_group(k)), v, spot)
    tagged = {k: ap for k, ap in rf["aps"].items() if (ap.get("building") or "").lower() == name.lower()}
    # background scans taken while the daemon placed us in this building
    try:
        con = C.db()
        for r in con.execute("""SELECT s.bssid, s.ssid, s.rssi, s.band, s.channel,
                                       (SELECT m.zone FROM samples m WHERE m.ts BETWEEN s.ts - 20 AND s.ts + 20
                                        AND m.zone LIKE ? LIMIT 1) z
                                FROM scans s WHERE s.bssid IS NOT NULL""", (name + " / %",)):
            if r["z"]:
                k = C.ap_key(r["bssid"])
                spot = r["z"].split(" / ", 1)[1].rstrip("?")
                _add(groups.setdefault(k, _new_group(k)), dict(r), spot)
    except Exception:
        pass
    for k, ap in tagged.items():
        g = groups.setdefault(k, _new_group(k))
        for b in ap.get("bssids", []):
            _add(g, {"bssid": b, "rssi": ap.get("tag_rssi")}, ap.get("spot"))
    fam = campus_family(rf) or (collections.Counter(k[:8] for k in groups).most_common(1) or [(None, 0)])[0][0]
    campus, others = [], []
    for k, g in groups.items():
        _finish(g)
        g["label"] = tagged.get(k, {}).get("label")
        g["tagged"] = k in tagged
        (campus if k[:8] == fam else others).append(g)
    ssids = set()
    for g in campus:
        ssids |= {s for s in g["ssids"] if s != "(hidden)"}
    for g in campus:
        g["missing_ssids"] = sorted(ssids - set(g["ssids"]))
    campus.sort(key=lambda g: -g["best_rssi"])
    others.sort(key=lambda g: -g["best_rssi"])
    exp = rf["buildings"].get(name, {}).get("expected_aps")
    return {"building": name, "spots": sorted(z.split(" / ", 1)[1] for z in zones), "expected_aps": exp,
            "campus_aps": campus, "other_radios": others, "tagged": len(tagged), "campus_ssids": sorted(ssids)}


def fmt_building(d):
    L = ["%s: %d spot(s) scanned (%s). Expected APs: %s. Campus APs heard: %d (%d tagged under the AP)." % (
        d["building"], len(d["spots"]), ", ".join(d["spots"]) or "none", d["expected_aps"] or "not set",
        len(d["campus_aps"]), d["tagged"])]
    L.append("Physical AP = BSSIDs sharing octets 2-6 (heuristic until tagged).")
    L.append("")
    L.append("%-17s %-20s %5s %-14s %-9s %-8s %-9s %-44s %s" % ("AP id", "Label", "Best", "Heard best at", "Channels", "SSIDs/2.4", "SSIDs/5", "SSIDs seen", "Not seen yet"))
    for g in d["campus_aps"]:
        c = g.get("ssid_count_by_band", {})
        L.append("%-17s %-20s %5s %-14s %-9s %-9s %-8s %-44s %s" % (
            g["ap"], (g["label"] or "-")[:20], g["best_rssi"], (g["best_spot"] or "")[:14],
            ",".join(str(x) for x in g["channels"]), c.get("2.4", 0), c.get("5", 0), ", ".join(g["ssids"])[:44],
            ", ".join(g["missing_ssids"]) or "-"))
    over = [g["ap"] for g in d["campus_aps"] if g.get("ssid_overload")]
    L += ["", "SSIDs per AP are a lower bound: each scan misses some beacons, so 'Not seen yet' needs several spots before it means anything."]
    if over:
        L.append("SSID overload on 2.4 GHz (4+ SSIDs on one radio, beacons eat airtime): " + ", ".join(over))
    if d["other_radios"]:
        L += ["", "Other radios (different MAC family, check who owns them):"]
        for g in d["other_radios"]:
            L.append("  %s %s best %s dBm ch %s" % (", ".join(g["bssids"]), ", ".join(g["ssids"]), g["best_rssi"], ",".join(str(c) for c in g["channels"])))
    exp, n = d["expected_aps"], len(d["campus_aps"])
    if exp and n < exp:
        L += ["", "GAP: %d of %d expected APs never heard. Scan from the far rooms; if still missing, an AP may be dead or unpowered." % (exp - n, exp)]
    elif exp and n > exp:
        L += ["", "Heard %d campus APs, more than the %d expected: some belong to neighbouring buildings." % (n, exp)]
    return "\n".join(L)


def building_sentence(d):
    exp, n = d["expected_aps"], len(d["campus_aps"])
    strong = sum(1 for g in d["campus_aps"] if g["best_rssi"] >= -65)
    s = "%s: I hear %d campus access point%s%s, %d of them stronger than minus 65." % (
        d["building"], n, "" if n == 1 else "s", (" of %d expected" % exp) if exp else "", strong)
    if exp and n < exp:
        s += " Scan from the far rooms so I can find the missing %d." % (exp - n)
    return s


def cmd_building(a, cfg):
    rf = C.load_map()
    b, _ = split_place(a.name + " / x")
    if a.expected:
        rf["buildings"].setdefault(b, {})["expected_aps"] = a.expected
        C.write_json(C.RF_MAP, rf)
    d = building_data(b, rf)
    out(d, True) if a.json else print(fmt_building(d))


def cmd_tag_ap(a, cfg):
    b, spot = split_place(a.where or "Under AP", a.building)
    if not b:
        b = C.building_of((load_state().get("zone_name") or "").rstrip("?"))
    w = multi_scan(3)
    fam = None if a.any_vendor else campus_family(C.load_map())
    groups = {}
    for v in w.get("networks", []):
        k = C.ap_key(v.get("bssid"))
        if k and (fam is None or k.startswith(fam)):
            _add(groups.setdefault(k, _new_group(k)), v, spot)
    if not groups:
        msg = "I cannot see access point IDs right now. Check that PacketPup has Location permission."
        res = {"ok": False, "speak": msg}
    else:
        ranked = sorted(groups.values(), key=lambda g: -g["best_rssi"])
        g = _finish(ranked[0])
        runner = ranked[1]["best_rssi"] if len(ranked) > 1 else -120
        near = cfg["thresholds"]["near_ap_rssi"]
        if g["best_rssi"] < near and not a.force:
            msg = "The strongest AP here is only %d dBm. Stand right under it and try again." % g["best_rssi"]
            res = {"ok": False, "speak": msg, "strongest": g}
        else:
            rf = C.load_map()
            label = a.label or ("%s %s" % (b, spot) if b else spot)
            rf["aps"][g["ap"]] = {"label": label, "building": b, "spot": spot, "bssids": g["bssids"], "ssids": g["ssids"],
                                  "bands": g["bands"], "channels": g["channels"], "tag_rssi": g["best_rssi"], "tagged_at": C.now_iso()}
            for bs in g["bssids"]:
                rf["bssids"].setdefault(bs, {"first_seen": C.now_iso(), "channels": [], "bands": [], "zones": {}, "quirks": []})["ap"] = g["ap"]
            C.write_json(C.RF_MAP, rf)
            msg = "Tagged %s at %d dBm. It broadcasts %s." % (label, g["best_rssi"], ", ".join(g["ssids"]))
            if runner > g["best_rssi"] - 6:
                msg += " Another AP is almost as loud, so double check you are under the right one."
            if b:
                d = building_data(b, rf)
                msg += " %s: %d tagged%s." % (b, d["tagged"], (" of %d" % d["expected_aps"]) if d["expected_aps"] else "")
            C.log_event(C.db(), "tag_ap", "INFO", msg, {"ap": g["ap"], "bssids": g["bssids"], "building": b})
            res = {"ok": True, "speak": msg, "ap": g}
    if not a.no_speak:
        C.speak(res["speak"], cfg, force=True)
    out(res, True) if a.json else print(res["speak"])


# ------------------------------------------------------------------ why drop

def classify(r, th):
    probs = []
    if not r["connected"]:
        probs.append(("L1/L2 Wi-Fi", "Wi-Fi not associated"))
    elif r["gw_loss"] is not None and r["gw_loss"] >= 100:
        probs.append(("L3 LAN", "gateway unreachable at %s dBm" % r["rssi"]))
    elif r["gw_loss"] and r["gw_loss"] > 0:
        probs.append(("L3 LAN", "gateway lost %.0f%% at %s dBm" % (r["gw_loss"], r["rssi"])))
    elif r["gw_avg"] and r["gw_avg"] > th["sick_gw_latency_ms"]:
        probs.append(("L3 LAN", "gateway slow %.0f ms" % r["gw_avg"]))
    if r["connected"] and (r["gw_loss"] or 0) < 100 and r["wan_ok"] == 0:
        probs.append(("L4 WAN", "internet unreachable while gateway answers"))
    if r["dns_detail"]:
        d = json.loads(r["dns_detail"])
        if d.get("sys_ms") is None and d.get("pub_ms") is not None:
            probs.append(("L3 DNS", "system DNS failed, public DNS fine"))
    return probs


def why_drop_data(con, minutes, cfg):
    th = cfg["thresholds"]
    start = time.time() - minutes * 60
    rows = [dict(r) for r in con.execute("SELECT * FROM samples WHERE ts >= ? ORDER BY ts", (start,))]
    evs = [dict(e) for e in con.execute(
        "SELECT * FROM events WHERE ts >= ? AND kind IN ('roam','disconnect','reconnect','band_flip','ssid_change') ORDER BY ts",
        (start - 30,))]
    timeline = []
    for r in rows:
        for layer, what in classify(r, th):
            timeline.append({"ts": r["ts"], "time": C.hhmmss(r["ts"]), "layer": layer, "what": what})
    for e in evs:
        timeline.append({"ts": e["ts"], "time": C.hhmmss(e["ts"]), "layer": "L2 Roaming" if e["kind"] != "disconnect" else "L1/L2 Wi-Fi",
                         "what": e["summary"]})
    timeline.sort(key=lambda x: x["ts"])
    if not rows:
        return {"speak": "I have no samples from the last %d minutes. The daemon was not running." % minutes, "timeline": []}
    if not timeline:
        st = C.window_stats([C._Row(r) for r in rows])
        return {"speak": "No drop recorded in the last %d minutes. Gateway loss %s percent, signal around %s dBm. I sample every 15 seconds, so a shorter blip can slip past." % (
            minutes, st["gw_loss_pct"], st["rssi_median"]), "timeline": [], "stats": st}
    first = next((t for t in timeline if t["layer"] != "L2 Roaming"), timeline[0])
    roam_before = [t for t in timeline if t["layer"] == "L2 Roaming" and first["ts"] - 20 <= t["ts"] <= first["ts"] + 1]
    if roam_before and first["layer"] != "L2 Roaming":
        verdict = "At %s a roaming handoff went bad, then %s. That is a layer 2 roaming problem." % (roam_before[0]["time"], first["what"])
    elif first["layer"] == "L1/L2 Wi-Fi":
        verdict = "At %s the Wi-Fi link itself dropped. That is radio or roaming, not the internet." % first["time"]
    elif first["layer"] == "L3 LAN":
        strong = re.search(r"at (-?\d+) dBm", first["what"])
        rs = int(strong.group(1)) if strong else None
        tail = " with strong signal, so suspect the AP uplink or switch" if rs is not None and rs >= th["strong_rssi"] else ""
        verdict = "At %s the local gateway failed first: %s%s." % (first["time"], first["what"], tail)
    elif first["layer"] == "L4 WAN":
        verdict = "At %s the internet failed while the local network stayed up. That is the ISP or main router." % first["time"]
    elif first["layer"] == "L3 DNS":
        verdict = "At %s DNS stalled while the network stayed up." % first["time"]
    else:
        verdict = "At %s: %s." % (first["time"], first["what"])
    return {"speak": verdict, "first": first, "timeline": timeline[-25:]}


def cmd_why_drop(a, cfg):
    res = why_drop_data(C.db(), a.minutes, cfg)
    if a.json:
        out(res, True)
        return
    print(res["speak"])
    for t in res.get("timeline", []):
        print("  %s  %-12s %s" % (t["time"], t["layer"], t["what"]))


# ------------------------------------------------------------------ digest / aps

def metrics(con, start, end, bssids=None, zone=None, interval=15):
    q, args = "SELECT * FROM samples WHERE ts >= ? AND ts < ?", [start, end]
    if bssids:
        q += " AND bssid IN (%s)" % ",".join("?" * len(bssids))
        args += list(bssids)
    elif zone:
        q += " AND (zone = ? OR zone = ?)"
        args += [zone, zone + "?"]
    rows = [dict(r) for r in con.execute(q + " ORDER BY ts", args)]
    st = C.window_stats([C._Row(r) for r in rows])
    fault_min = collections.Counter()
    mood_min = collections.Counter()
    for i, r in enumerate(rows):
        dur = min(60, (rows[i + 1]["ts"] - r["ts"]) if i + 1 < len(rows) else interval) / 60.0
        mood_min[r["mood"]] += dur
        if r["fault"]:
            fault_min[r["fault"]] += dur
    ev = collections.Counter(e["kind"] for e in con.execute(
        "SELECT kind FROM events WHERE ts >= ? AND ts < ?", (start, end)))
    st.update(fault_minutes={k: round(v, 1) for k, v in fault_min.most_common()},
              mood_minutes={k: round(v, 1) for k, v in mood_min.most_common()},
              roams=ev.get("roam", 0), disconnects=ev.get("disconnect", 0), band_flips=ev.get("band_flip", 0),
              hours=round((rows[-1]["ts"] - rows[0]["ts"]) / 3600, 1) if len(rows) > 1 else 0)
    return st, rows


def digest_data(con, hours, cfg):
    th = cfg["thresholds"]
    end = time.time()
    start = end - hours * 3600
    st, rows = metrics(con, start, end)
    by_hour = collections.defaultdict(list)
    for r in rows:
        by_hour[time.localtime(r["ts"]).tm_hour].append(r)
    hourly = []
    for h, rs in sorted(by_hour.items()):
        bad = sum(1 for r in rs if r["mood"] in ("SICK", "CRITICAL"))
        s2 = C.window_stats([C._Row(r) for r in rs])
        hourly.append({"hour": "%02d:00" % h, "samples": len(rs), "bad_pct": round(100.0 * bad / len(rs), 1),
                       "gw_loss_pct": s2["gw_loss_pct"], "gw_ms": s2["gw_avg_ms"], "rssi": s2["rssi_median"]})
    worst = sorted([x for x in hourly if x["bad_pct"] > 0 or (x["gw_loss_pct"] or 0) > 0],
                   key=lambda x: (-x["bad_pct"], -(x["gw_loss_pct"] or 0)))[:3]
    rf = C.load_map()
    per_ap = collections.defaultdict(list)
    for r in rows:
        if r["bssid"]:
            per_ap[r["bssid"]].append(r)
    aps = []
    for b, rs in per_ap.items():
        s2 = C.window_stats([C._Row(r) for r in rs])
        suspect = (s2["rssi_median"] or -100) >= th["strong_rssi"] and (
            (s2["gw_loss_pct"] or 0) > th["backhaul_gw_loss_pct"] or (s2["gw_avg_ms"] or 0) > th["backhaul_gw_latency_ms"])
        aps.append({"bssid": b, "zone": rf["bssids"].get(b, {}).get("home_zone", "unmapped"),
                    "vendor": C.oui_vendor(b), "minutes": round(len(rs) * cfg["ping_interval_s"] / 60),
                    "rssi": s2["rssi_median"], "gw_loss_pct": s2["gw_loss_pct"], "gw_ms": s2["gw_avg_ms"],
                    "backhaul_suspect": suspect})
    aps.sort(key=lambda x: -x["minutes"])
    # 2.4 GHz plan offenders from scans
    off = {}
    for s in con.execute("SELECT bssid, ssid, channel, width, MAX(rssi) r FROM scans WHERE ts >= ? AND band='2.4' AND rssi > ? GROUP BY bssid, channel, width",
                         (start, th["overlap_rssi"])):
        if s["channel"] not in (1, 6, 11) or (s["width"] or 20) >= 40:
            off[(s["bssid"], s["channel"])] = {"bssid": s["bssid"], "ssid": s["ssid"], "channel": s["channel"], "width": s["width"], "max_rssi": s["r"]}
    unmapped = con.execute("SELECT COUNT(DISTINCT bssid) n FROM scans WHERE ts >= ? AND rssi > -70 AND bssid IS NOT NULL", (start,)).fetchone()["n"]
    unmapped = max(0, unmapped - sum(1 for b in rf["bssids"]))
    events = [dict(e) for e in con.execute(
        "SELECT iso, kind, severity, summary FROM events WHERE ts >= ? AND kind IN ('mood','disconnect') AND severity IN ('SICK','CRITICAL') ORDER BY ts DESC LIMIT 15", (start,))]
    return {"window_hours": hours, "overall": st, "worst_hours": worst, "hourly": hourly, "aps": aps[:20],
            "off_plan_24ghz": list(off.values())[:15], "strong_unmapped_radios_approx": unmapped,
            "zones_mapped": len(rf["zones"]), "bssids_mapped": len(rf["bssids"]), "bad_events": events,
            "bssid_visible": any(r["bssid"] for r in rows)}


def fmt_digest(d):
    o = d["overall"]
    L = ["# PacketPup digest, last %sh" % d["window_hours"], ""]
    L.append("Samples %s over %sh. Gateway loss %s%%, median %s ms (p95 %s). Signal median %s dBm (min %s). Internet up %s%%. DNS median %s ms." % (
        o["n"], o["hours"], o["gw_loss_pct"], o["gw_avg_ms"], o["gw_p95_ms"], o["rssi_median"], o["rssi_min"], o["wan_up_pct"], o["dns_median_ms"]))
    L.append("Roams %s, disconnects %s, band flips %s." % (o["roams"], o["disconnects"], o["band_flips"]))
    L.append("Mood minutes: " + ", ".join("%s %s" % kv for kv in o["mood_minutes"].items()))
    if o["fault_minutes"]:
        L.append("Fault minutes: " + ", ".join("%s %s" % kv for kv in o["fault_minutes"].items()))
    if d["worst_hours"]:
        L += ["", "## Worst hours", "| Hour | Bad % | GW loss % | GW ms | RSSI |", "|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %s | %s |" % (h["hour"], h["bad_pct"], h["gw_loss_pct"], h["gw_ms"], h["rssi"]) for h in d["worst_hours"]]
    if d["aps"]:
        L += ["", "## Access points you were connected to", "| BSSID | Zone | Vendor | Min | RSSI | GW loss % | GW ms | Backhaul suspect |", "|---|---|---|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %s | %s | %s | %s | %s |" % (a["bssid"], a["zone"], a["vendor"] or "", a["minutes"], a["rssi"], a["gw_loss_pct"], a["gw_ms"], "YES" if a["backhaul_suspect"] else "") for a in d["aps"]]
    elif not d["bssid_visible"]:
        L += ["", "BSSIDs not visible in this window (PacketPup not running or Location denied). Per-AP analysis unavailable."]
    if d["off_plan_24ghz"]:
        L += ["", "## 2.4 GHz radios breaking the 1/6/11 @ 20 MHz plan", "| BSSID | SSID | Ch | Width | Max RSSI |", "|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %s | %s |" % (x["bssid"] or "hidden", x["ssid"] or "", x["channel"], x["width"], x["max_rssi"]) for x in d["off_plan_24ghz"]]
    L += ["", "Map: %s zones, %s BSSIDs. Roughly %s strong radios still unmapped." % (d["zones_mapped"], d["bssids_mapped"], d["strong_unmapped_radios_approx"])]
    if d["bad_events"]:
        L += ["", "## Recent SICK/CRITICAL events"] + ["- %s %s" % (e["iso"][11:19], e["summary"]) for e in d["bad_events"]]
    return "\n".join(L)


def cmd_digest(a, cfg):
    d = digest_data(C.db(), a.hours, cfg)
    out(d, True) if a.json else print(fmt_digest(d))


def cmd_aps(a, cfg):
    con = C.db()
    rf = C.load_map()
    rows = con.execute("""SELECT bssid, ssid, COUNT(*) n, MAX(rssi) best, CAST(AVG(rssi) AS INT) avg,
                          GROUP_CONCAT(DISTINCT channel) chans, MAX(width) w, MAX(band) band
                          FROM scans WHERE ts >= ? AND bssid IS NOT NULL GROUP BY bssid ORDER BY best DESC""",
                       (time.time() - a.hours * 3600,)).fetchall()
    res = []
    for r in rows:
        m = rf["bssids"].get(r["bssid"], {})
        res.append({"bssid": r["bssid"], "ssid": r["ssid"], "seen": r["n"], "best_rssi": r["best"], "avg_rssi": r["avg"],
                    "channels": r["chans"], "band": r["band"], "width": r["w"], "vendor": C.oui_vendor(r["bssid"]),
                    "zone": m.get("home_zone", ""), "quirks": m.get("quirks", [])})
    if a.json:
        out(res, True)
        return
    if not res:
        print("No BSSIDs recorded in the last %sh (macOS needs PacketPup with Location allowed)." % a.hours)
    for r in res:
        print("%-17s %-22s best %4s avg %4s ch %-8s %-4s %-28s %s" % (r["bssid"], (r["ssid"] or "")[:22], r["best_rssi"], r["avg_rssi"],
              r["channels"], r["band"], (r["vendor"] or "")[:28], r["zone"]))


# ------------------------------------------------------------------ walk / mute

def cmd_walk(a, cfg):
    if a.action == "start":
        C.set_walk(a.minutes, a.zone)
        print("Walk mode on for %s minutes. Polling every 5 seconds." % a.minutes)
    else:
        C.write_json(C.WALK_FLAG, {"until": 0})
        print("Walk mode off.")


def cmd_mute(a, cfg):
    if a.state == "on":
        C.MUTE_FLAG.write_text("1")
        print("Voice alerts muted.")
    else:
        C.MUTE_FLAG.unlink(missing_ok=True)
        print("Voice alerts on.")


# ------------------------------------------------------------------ evidence + tickets

ACTIONS = {
    "Sticky Client": ["Enable 802.11k (neighbour reports) and 802.11v (BSS transition) on this SSID; 802.11r if all clients support it.",
                      "Set a minimum RSSI / client-steering cutoff around -72 dBm on the affected APs.",
                      "Review Tx power so the far AP does not overpower the near one."],
    "Weak Signal": ["Coverage gap: relocate or add an AP for this zone; confirm Tx power is not set to minimum.",
                    "Provide a predictive or measured heatmap for the zone."],
    "Channel Overlap": ["Lock all 2.4 GHz radios to channels 1, 6, 11 only, 20 MHz width. Disable 40 MHz on 2.4 GHz.",
                        "Identify the off-plan radios listed below; if not ours, document them as external interferers."],
    "Co-Channel Contention": ["Reduce 2.4 GHz Tx power or disable 2.4 GHz on selected APs to cut overlap.",
                              "Enable band steering so dual-band clients move to 5 GHz."],
    "LAN Backhaul": ["Inspect the AP uplink: switch port errors (CRC, drops), negotiated speed/duplex, PoE budget.",
                     "Replace the patch cable and re-terminate if errors are present. A reboot alone is not a fix."],
    "Dead Local AP": ["Confirm AP power, PoE port status and controller adoption state.",
                      "Share AP uptime and reboot logs for the window below."],
    "DNS Stall": ["Check DNS servers handed out by DHCP and the DNS forwarder on the router.",
                  "Provide resolver latency logs for the window below."],
    "WAN Outage": ["Share router WAN logs and ISP ticket references for the outage window.",
                   "Confirm failover link behaviour if a second ISP exists."],
}


def evidence_data(con, cfg, hours, zone=None, bssids=None, end=None):
    end = end or time.time()
    start = end - hours * 3600
    st, rows = metrics(con, start, end, bssids=bssids, zone=zone)
    evs = [dict(e) for e in con.execute(
        "SELECT iso, kind, severity, summary FROM events WHERE ts >= ? AND ts < ? AND (severity IN ('SICK','CRITICAL') OR kind IN ('roam','disconnect','band_flip')) ORDER BY ts DESC LIMIT 30",
        (start, end))]
    if bssids:
        evs = [e for e in evs if any(b in e["summary"] for b in bssids)] or evs[:10]
    scans = []
    if bssids:
        for b in bssids:
            r = con.execute("SELECT ssid, MAX(rssi) best, CAST(AVG(rssi) AS INT) avg, GROUP_CONCAT(DISTINCT channel) ch, MAX(width) w FROM scans WHERE bssid=? AND ts >= ? AND ts < ?",
                            (b, start, end)).fetchone()
            scans.append({"bssid": b, "vendor": C.oui_vendor(b), "ssid": r["ssid"], "best_rssi": r["best"], "avg_rssi": r["avg"], "channels": r["ch"], "width": r["w"]})
    return {"window": [C.now_iso(start), C.now_iso(end)], "zone": zone, "bssids": bssids or [], "metrics": st,
            "bssid_scan_stats": scans, "events": evs}


def cmd_evidence(a, cfg):
    out(evidence_data(C.db(), cfg, a.hours, a.zone, a.bssid), True)


DEFAULT_SIGNOFF = {"gw_loss_pct_max": 0.5, "gw_avg_ms_max": 15, "rssi_median_min": -67, "disconnects_max": 0, "sticky_minutes_max": 0}


def check_signoff(m, crit):
    res = []
    def add(name, val, ok, target):
        res.append({"criterion": name, "value": val, "target": target, "pass": ok})
    if m.get("gw_loss_pct") is not None:
        add("Gateway loss %", m["gw_loss_pct"], m["gw_loss_pct"] <= crit["gw_loss_pct_max"], "<= %s" % crit["gw_loss_pct_max"])
    if m.get("gw_avg_ms") is not None:
        add("Gateway median ms", m["gw_avg_ms"], m["gw_avg_ms"] <= crit["gw_avg_ms_max"], "<= %s" % crit["gw_avg_ms_max"])
    if m.get("rssi_median") is not None:
        add("RSSI median dBm", m["rssi_median"], m["rssi_median"] >= crit["rssi_median_min"], ">= %s" % crit["rssi_median_min"])
    add("Disconnects", m.get("disconnects", 0), m.get("disconnects", 0) <= crit["disconnects_max"], "<= %s" % crit["disconnects_max"])
    sticky = m.get("fault_minutes", {}).get("Sticky Client", 0)
    add("Sticky-client minutes", sticky, sticky <= crit["sticky_minutes_max"], "<= %s" % crit["sticky_minutes_max"])
    return res


def load_tickets():
    return C.read_json(C.TICKETS, {"tickets": []}) or {"tickets": []}


def save_tickets(t):
    C.write_json(C.TICKETS, t)
    render_provider_log(t)


def render_provider_log(t=None):
    t = t or load_tickets()
    cfg = C.load_config()
    L = ["# Provider Accountability Log (%s)" % cfg.get("provider_name"), "",
         "Auto-generated from tickets.json by PacketPup. Edit tickets through the app or CLI, not by hand.", ""]
    if not t["tickets"]:
        L.append("_No tickets yet._")
    for k in reversed(t["tickets"]):
        L += ["## %s  %s  [%s]" % (k["id"], k["summary"], k["status"].upper()),
              "- Opened: %s%s" % (k["opened"], ("  | Provider ref: %s" % k["ref"]) if k.get("ref") else ""),
              "- Fault: %s | Zone: %s | BSSIDs: %s" % (k.get("fault"), k.get("zone") or "-", ", ".join(k.get("bssids") or []) or "-")]
        m = k["pre"]["metrics"]
        L.append("- Pre-fix (%sh, n=%s): loss %s%%, gw %s ms, RSSI %s dBm, roams %s, disconnects %s, faults %s" % (
            k["pre_hours"], m.get("n"), m.get("gw_loss_pct"), m.get("gw_avg_ms"), m.get("rssi_median"), m.get("roams"), m.get("disconnects"), m.get("fault_minutes")))
        if k.get("fix_claimed_at"):
            L.append("- Provider claimed fixed: %s%s" % (k["fix_claimed_at"], (" (%s)" % k["fix_note"]) if k.get("fix_note") else ""))
        for v in k.get("verifications", []):
            L.append("- Verification %s: **%s**. %s" % (v["at"], v["verdict"], v["summary"]))
        L.append("")
    C.PROVIDER_LOG.write_text("\n".join(L), encoding="utf-8")


def ticket_brief(k, cfg):
    m = k["pre"]["metrics"]
    L = ["Subject: [%s Wi-Fi] %s - %s" % (cfg.get("site_name"), k.get("fault"), k.get("zone") or ", ".join(k.get("bssids") or [])),
         "", "To: %s" % cfg.get("provider_name"), "Ticket ID (ours): %s" % k["id"], "",
         "Problem: %s" % k["summary"], "",
         "Location: %s" % (k.get("zone") or "see BSSIDs"), "Affected AP BSSIDs: %s" % (", ".join(k.get("bssids") or []) or "not isolated yet"), "",
         "Measured evidence (%s to %s, %s samples, client-side telemetry every 15 s):" % (k["pre"]["window"][0], k["pre"]["window"][1], m.get("n")),
         "- Gateway packet loss: %s%% (median latency %s ms, p95 %s ms)" % (m.get("gw_loss_pct"), m.get("gw_avg_ms"), m.get("gw_p95_ms")),
         "- Client RSSI median %s dBm, worst %s dBm" % (m.get("rssi_median"), m.get("rssi_min")),
         "- Roams %s, disconnects %s, band flips %s" % (m.get("roams"), m.get("disconnects"), m.get("band_flips")),
         "- Fault minutes: %s" % (m.get("fault_minutes") or "none")]
    for s in k["pre"].get("bssid_scan_stats", []):
        L.append("- %s (%s): best %s / avg %s dBm, channels %s, width %s MHz" % (s["bssid"], s.get("vendor") or "vendor ?", s["best_rssi"], s["avg_rssi"], s["channels"], s["width"]))
    if k["pre"].get("events"):
        L += ["", "Key events:"] + ["- %s %s" % (e["iso"], e["summary"]) for e in k["pre"]["events"][:8]]
    L += ["", "Required actions:"] + ["%d. %s" % (i + 1, x) for i, x in enumerate(ACTIONS.get(k.get("fault"), ["Root-cause analysis with controller logs for the window above."]))]
    L += ["", "Sign-off criteria (we will verify independently with the same telemetry for at least 24 h after you report the fix):"]
    c = k["signoff"]
    L += ["- Gateway loss <= %s%%" % c["gw_loss_pct_max"], "- Gateway median latency <= %s ms" % c["gw_avg_ms_max"],
          "- Client RSSI median >= %s dBm in the zone" % c["rssi_median_min"], "- Zero unexpected disconnects; zero sticky-client minutes",
          "", "A reboot without a configuration or hardware change is not accepted as a fix.",
          "Please reply with the change made, the device and port touched, and the time of change."]
    return "\n".join(L)


def cmd_ticket(a, cfg):
    con = C.db()
    t = load_tickets()
    if a.action == "new":
        if not a.summary:
            sys.exit("--summary required")
        pre = evidence_data(con, cfg, a.hours, a.zone, a.bssid)
        fault = a.fault
        if not fault:
            fm = pre["metrics"].get("fault_minutes") or {}
            fault = next(iter(fm), "LAN Backhaul")
        k = {"id": "NP-%s-%02d" % (time.strftime("%Y%m%d"), len(t["tickets"]) + 1), "opened": C.now_iso(), "opened_ts": time.time(),
             "summary": a.summary, "zone": a.zone, "bssids": a.bssid or [], "fault": fault, "ref": a.ref,
             "status": "open", "pre_hours": a.hours, "pre": pre, "signoff": dict(DEFAULT_SIGNOFF), "verifications": []}
        k["brief"] = ticket_brief(k, cfg)
        t["tickets"].append(k)
        save_tickets(t)
        print(k["brief"])
        print("\n[Logged as %s in %s]" % (k["id"], C.PROVIDER_LOG))
        return
    if a.action == "list":
        for k in t["tickets"]:
            print("%s  %-14s %-22s %s" % (k["id"], k["status"], k.get("fault"), k["summary"]))
        if not t["tickets"]:
            print("No tickets.")
        return
    k = next((x for x in t["tickets"] if x["id"] == a.id), None)
    if not k:
        sys.exit("No ticket %s" % a.id)
    if a.action == "show":
        print(k["brief"])
        for v in k.get("verifications", []):
            print("\nVerification %s: %s. %s" % (v["at"], v["verdict"], v["summary"]))
    elif a.action == "claim-fixed":
        k["status"] = "claimed_fixed"
        k["fix_claimed_at"] = C.now_iso()
        k["fix_claimed_ts"] = time.time()
        k["fix_note"] = a.note
        if a.ref:
            k["ref"] = a.ref
        save_tickets(t)
        print("%s marked as claimed fixed. Run `ticket verify %s` after at least 24 h of normal use." % (k["id"], k["id"]))
    elif a.action == "verify":
        if not k.get("fix_claimed_ts"):
            sys.exit("The provider has not claimed a fix yet. Use claim-fixed first.")
        start = k["fix_claimed_ts"]
        post_m, rows = metrics(con, start, time.time(), bssids=k.get("bssids") or None, zone=k.get("zone"))
        pre_m = k["pre"]["metrics"]
        checks = check_signoff(post_m, k["signoff"])
        failed = [c for c in checks if not c["pass"]]
        enough = post_m.get("n", 0) >= 200 and post_m.get("hours", 0) >= 6
        if not post_m.get("n"):
            verdict, summary = "NO DATA", "No samples matched this ticket's zone/BSSIDs since the fix claim. Go sit in the zone."
        elif failed:
            same = [c["criterion"] for c in failed]
            verdict = "FAILED"
            summary = "Fault persists after the claimed fix: %s. Pre-fix loss %s%% vs post %s%%; RSSI %s vs %s dBm. Treat the fix as superficial." % (
                ", ".join(same), pre_m.get("gw_loss_pct"), post_m.get("gw_loss_pct"), pre_m.get("rssi_median"), post_m.get("rssi_median"))
        elif not enough:
            verdict = "PROVISIONAL PASS"
            summary = "Passing so far but only %s h / %s samples. Re-verify after 24 h." % (post_m.get("hours"), post_m.get("n"))
        else:
            verdict = "VERIFIED"
            summary = "All sign-off criteria met over %s h. Loss %s%% -> %s%%, RSSI %s -> %s dBm." % (
                post_m.get("hours"), pre_m.get("gw_loss_pct"), post_m.get("gw_loss_pct"), pre_m.get("rssi_median"), post_m.get("rssi_median"))
        k["verifications"].append({"at": C.now_iso(), "verdict": verdict, "summary": summary, "post": post_m, "checks": checks})
        k["status"] = {"VERIFIED": "verified", "FAILED": "fix_failed"}.get(verdict, k["status"])
        save_tickets(t)
        print("%s: %s\n%s" % (k["id"], verdict, summary))
        for c in checks:
            print("  [%s] %-22s %s (target %s)" % ("PASS" if c["pass"] else "FAIL", c["criterion"], c["value"], c["target"]))


# ------------------------------------------------------------------ voice router

def voice_route(text, cfg):
    t = text.lower().strip()
    st = load_state()
    if re.search(r"\b(mute|be quiet|shut up|silence)\b", t):
        C.MUTE_FLAG.write_text("1")
        return {"speak": "Muted. I will stay quiet until you unmute me.", "intent": "mute"}
    if re.search(r"\b(unmute|you can talk|speak again)\b", t):
        C.MUTE_FLAG.unlink(missing_ok=True)
        return {"speak": "Voice alerts back on.", "intent": "unmute"}
    import io
    import contextlib
    m = re.search(r"(?:i(?:'m| am) )?(?:right )?(?:under|below|beneath|next to) (?:an |the |this )?(?:ap|access point|router)(?: (?:in|at) (.+))?$", t) \
        or re.search(r"tag (?:this |the )?(?:ap|access point)(?: (?:in|at|as) (.+))?$", t)
    if m:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_tag_ap(argparse.Namespace(where=(m.group(1) or "Under AP"), building=None, label=None, force=False, any_vendor=False,
                                          no_speak=True, json=True), cfg)
        try:
            res = json.loads(buf.getvalue())
        except Exception:
            res = {"speak": "Tagging failed."}
        return {"speak": res.get("speak"), "intent": "tag_ap", "detail": res}
    m = re.search(r"\b((?:cluster|block|building|wing|cottage|villa|hall) [a-z0-9]+) has (\w+) (?:aps|access points|a\.p\.s)", t)
    if m:
        b, _ = split_place(m.group(1) + " / x")
        n = NUM_WORDS.get(m.group(2), int(m.group(2)) if m.group(2).isdigit() else None)
        if n:
            rf = C.load_map()
            rf["buildings"].setdefault(b, {})["expected_aps"] = n
            C.write_json(C.RF_MAP, rf)
            return {"speak": "Noted. %s should have %d access points. " % (b, n) + building_sentence(building_data(b, rf)), "intent": "building_expected"}
    m = re.search(r"(?:how many (?:aps|access points)(?: are)? (?:in|at)|report (?:for|on)) ((?:cluster|block|building|wing|cottage|villa|hall) [a-z0-9]+)", t)
    if m:
        b, _ = split_place(m.group(1) + " / x")
        return {"speak": building_sentence(building_data(b)), "intent": "building"}
    m = (re.search(r"(?:log|save|mark|tag) (?:this|here)(?: room| place| spot| location)? as (.+)", t)
         or re.search(r"\bi(?:'m| am) (?:now )?(?:sitting |standing )?(?:in|at|near|inside) (?:the )?(.+?)(?:[,.]? ?(?:scan|log|check)(?: here| this)?.*)?$", t)
         or re.search(r"scan here (?:as|for) (.+)", t))
    if m:
        zone = m.group(1).strip(" .,")
        near = bool(re.search(r"\bnear (the |an |a )?(ap|access point|router)\b", t))
        args = argparse.Namespace(zone=zone, building=None, near_ap=near, note=None, no_speak=True, json=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_scan_here(args, cfg)
        try:
            res = json.loads(buf.getvalue())
        except Exception:
            res = {"speak": "Scan saved for %s." % zone}
        return {"speak": res.get("speak"), "intent": "scan_here", "detail": res}
    if re.search(r"why did (it|the (wifi|wi-fi|network|internet)) (just )?(drop|die|disconnect|go down|fail)|what (just )?happened", t):
        X.bump("why")
        r = why_drop_data(C.db(), 5, cfg)
        return {"speak": r["speak"], "intent": "why_drop", "detail": r}
    if re.search(r"\b(start|begin) (a )?walk|walk (test|mode)( on)?\b", t) and "stop" not in t:
        C.set_walk(15)
        return {"speak": "Walk mode on. Tell me each room as you enter it.", "intent": "walk_start"}
    if re.search(r"\b(stop|end) (the )?walk", t):
        C.write_json(C.WALK_FLAG, {"until": 0})
        return {"speak": "Walk mode off.", "intent": "walk_stop"}
    if re.search(r"where am i|which (room|zone|ap|access point)\b", t):
        z = st.get("zone_name") or "Unknown"
        if z == "Unknown":
            return {"speak": "I do not recognise this spot yet. Say, log this room as, and a name.", "intent": "where"}
        return {"speak": "Looks like %s, %s percent confidence." % (z.rstrip("?"), st.get("zone_confidence")), "intent": "where"}
    import tools as T
    if re.search(r"\b(which|what) (app|apps|program|application)s?\b|who(?:'s| is) (using|eating|hogging) (the |my |all the )?(bandwidth|internet|data|network)", t):
        r = T.app_traffic(3)
        return {"speak": T.apps_sentence(r), "intent": "apps", "detail": r}
    if re.search(r"\b(trace|traceroute|trace route)\b|where (is|does) the (problem|fault|slowness)", t):
        X.bump("traces")
        r = T.trace("1.1.1.1", probes=8)
        return {"speak": r["verdict"], "intent": "trace", "detail": r}
    if re.search(r"\b(check ?up|health check|full check|diagnose|diagnostics)\b", t):
        X.bump("checkups")
        r = T.checkup(cfg)
        return {"speak": r["summary"], "intent": "checkup", "detail": r}
    if re.search(r"\bscan (the |my |this )?(network|lan|subnet)\b|find (all )?(the )?devices", t):
        X.bump("lan_scans")
        r = T.lan_scan(with_ports=False)
        return {"speak": lan_sentence(r), "intent": "lan_scan", "detail": r}
    if re.search(r"how (busy|crowded|loaded) is (my|the|this) (ap|access point)|how many (people|devices|users) (are )?on (my|this|the) (ap|access point)", t):
        live = C.read_json(C.WIFI_LIVE) or {}
        ap = next((x for x in T.ap_details(1) if x["connected"]), None)
        if not ap or ap.get("stations") is None:
            return {"speak": "This access point does not publish its load.", "intent": "ap_load"}
        return {"speak": "Your access point has %d devices and its channel is %s percent busy." % (ap["stations"], ap["util_pct"]),
                "intent": "ap_load", "detail": ap}
    if re.search(r"\bwatch ?list\b|are (all )?(my |the )?(devices|cameras|servers|printers) (up|ok|online)", t):
        st = T.watch_status()
        return {"speak": T.watch_sentence(st), "intent": "watch", "detail": st}
    m = re.search(r"\bis (?:the |my |our )?(.+?) (up|down|online|offline|working|ok|okay|alive)\b", t)
    if m and m.group(1) not in ("network", "wifi", "wi-fi", "internet", "connection", "everything"):
        want = m.group(1).strip()
        items = T.watch_status()
        hit = next((i for i in items if want in i["name"].lower() or i["name"].lower() in want), None)
        if hit:
            state = "up" if hit["ok"] else "down" if hit["ok"] is False else "not checked yet"
            extra = (", %s milliseconds" % round(hit["ms"])) if hit["ok"] and hit["ms"] is not None else (". %s" % hit["detail"] if hit["ok"] is False else "")
            u = hit.get("up_24h")
            up = (" Uptime today %s percent." % (("%.1f" % u).rstrip("0").rstrip(".") if 99 < u < 100 else round(u))) if u is not None else ""
            return {"speak": "%s is %s%s.%s" % (hit["name"], state, extra, up), "intent": "watch_one", "detail": hit}
    if re.search(r"how('s| is) the (network|wifi|wi-fi|internet|connection)|status( check)?|what('s| is) wrong|are we (ok|good)|network (ok|okay)", t):
        return {"speak": status_sentence(st), "intent": "status"}
    if re.search(r"\b(speed ?test|how fast|internet speed|bandwidth)\b", t):
        r = X.speedtest(cfg)
        return {"speak": r["speak"], "intent": "speedtest", "detail": r}
    if re.search(r"\b(devices|who(?:'s| is) (?:on|connected)|what(?:'s| is) on my network)\b", t):
        ds = X.devices_list(24)
        new = [d for d in ds if time.time() - d["first_seen"] < 86400]
        return {"speak": "I have seen %d devices on this network in the last day, %d of them new." % (len(ds), len(new)),
                "intent": "devices", "detail": ds[:30]}
    if re.search(r"\b(level|xp|achievements?|how am i doing|my progress)\b", t):
        p = X.progress()
        return {"speak": "%s is level %d with %d XP. %d of %d achievements unlocked.%s" % (
            cfg["pet_name"], p["level"], p["xp"], len(p["unlocked"]), len(X.ACHIEVEMENTS),
            (" Next: %s." % p["locked"][0]["desc"]) if p["locked"] else ""), "intent": "progress", "detail": p}
    if re.search(r"\b(good (boy|girl|pup|dog|cat|pet)|i love you|who'?s a good)\b", t):
        X.bump("pats")
        return {"speak": "Happy %s noises. Thanks, %s." % (cfg.get("pet_species", "pet"), cfg.get("owner_name") or "friend"), "intent": "pat"}
    if re.search(r"\b(report|summary)\b", t) and not re.search(r"report (for|on) ", t):
        p = X.report_html(cfg, digest_data(C.db(), 24, cfg))
        return {"speak": "Report ready. Opening it now.", "intent": "report", "open": str(p)}
    if re.search(r"\b(what can you do|help|commands)\b", t):
        return {"speak": "Ask how the network is, why it dropped, is the printer up, which app is using the internet, "
                         "trace the route, run a checkup, or say: I am in the kitchen, scan here.", "intent": "help"}
    # everything else needs the brain (optional)
    X.bump("asks")
    if st.get("wan_ok") is False and X.brain_status(cfg).get("local") is not True:
        return {"speak": "My brain is offline because the internet is down. Local check: " + status_sentence(st), "intent": "offline"}
    ans, provider, err = X.brain_answer(text, cfg)
    if not ans:
        if provider not in ("none", None) and err and "switched off" not in err and "No AI brain" not in err:
            return {"speak": "My AI brain had a problem: %s %s" % (err, status_sentence(st)), "intent": "brain_error", "detail": err}
        return {"speak": "I can't answer that one without an AI brain. Set one up in Settings, Brain. " + status_sentence(st),
                "intent": "no_brain", "detail": err}
    return {"speak": ans, "intent": "brain:" + provider}


def cmd_ask(a, cfg):
    res = voice_route(" ".join(a.text), cfg)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, default=str))
    else:
        print(res.get("speak"))


def cmd_speedtest(a, cfg):
    r = X.speedtest(cfg)
    if not a.quiet:
        out(r, True) if a.json else print(r["speak"])


def cmd_devices(a, cfg):
    X.devices_tick(cfg)
    ds = X.devices_list(a.hours)
    if a.json:
        out(ds, True)
        return
    print("%d devices seen in the last %sh (passive: Bonjour announcements + ARP cache, no scanning):" % (len(ds), a.hours))
    for d in ds:
        print("  %-30s %-15s %-44s first seen %s" % ((d.get("name") or d["mac"])[:30], d["ip"] or "", (d["vendor"] or "")[:44],
                                                    C.now_iso(d["first_seen"])[:16]))


def cmd_report(a, cfg):
    p = X.report_html(cfg, digest_data(C.db(), a.hours, cfg))
    print(p)
    if a.open:
        subprocess.Popen(["open", str(p)] if C.IS_MAC else ["cmd", "/c", "start", "", str(p)])


def cmd_export(a, cfg):
    print(X.export_csv(a.days))


def cmd_progress(a, cfg):
    p = X.progress()
    if a.json:
        out(p, True)
        return
    print("Level %d, %d XP (%.0f%% to next)." % (p["level"], p["xp"], p["level_progress"] * 100))
    for x in p["unlocked"]:
        print("  [x] %s: %s" % (x["title"], x["desc"]))
    for x in p["locked"]:
        print("  [ ] %s: %s" % (x["title"], x["desc"]))


def cmd_pat(a, cfg):
    ps = X.bump("pats")
    X.check_achievements()
    print(json.dumps({"pats": ps["pats"]}))


def cmd_brain_status(a, cfg):
    out(X.brain_status(cfg), True)


def cmd_brain_test(a, cfg):
    out(X.brain_test(cfg), True)


def cmd_brain_presets(a, cfg):
    out({k: {"label": v["label"], "key_url": v["key_url"]} for k, v in X.PRESETS.items()}, True)


def cmd_voice(a, cfg):
    res = voice_route(" ".join(a.text), cfg)
    if a.speak:
        C.speak(res.get("speak"), cfg, force=True)
    print(json.dumps(res, ensure_ascii=False, default=str))


# ------------------------------------------------------------------ professional tools (tools.py)

def _out(obj, as_json):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, default=str))
        return True
    return False


def cmd_watch(a, cfg):
    import tools as T
    if a.action == "add":
        if not (a.name and a.target):
            sys.exit("usage: watch add NAME TARGET [--type ping|tcp|http|dns|tls] [--port N]")
        it = T.watch_add(a.name, a.target, a.type, a.port, a.interval, a.insecure)
        st = T.watch_check_now()
        mine = next((s for s in st if s["name"] == it["name"]), {})
        if not _out({"added": it, "status": mine}, a.json):
            print("Watching %s (%s %s). First check: %s, %s" % (it["name"], it["type"], it["target"],
                  "UP" if mine.get("ok") else "DOWN", mine.get("detail")))
    elif a.action in ("rm", "remove"):
        ok = T.watch_remove(a.name or "")
        T.watch_check_now()
        if not _out({"removed": ok}, a.json):
            print("Removed." if ok else "No such item.")
    elif a.action == "check":
        st = T.watch_check_now()
        if not _out({"items": st, "speak": T.watch_sentence(st)}, a.json):
            _print_watch(st)
    else:
        st = T.watch_status()
        if not _out({"items": st, "speak": T.watch_sentence(st)}, a.json):
            _print_watch(st)


def _print_watch(st):
    if not st:
        print("Watch list is empty. Add one: watch add \"CCTV recorder\" 10.0.0.20 --type ping")
    for s in st:
        print("%-4s %-24s %-5s %-28s %8s  24h %6s  7d %6s  %s" % (
            "UP" if s["ok"] else ("DOWN" if s["ok"] is False else "?"), s["name"][:24], s["type"], s["target"][:28],
            ("%s ms" % s["ms"]) if s["ms"] is not None else "-", ("%s%%" % s["up_24h"]) if s["up_24h"] is not None else "-",
            ("%s%%" % s["up_7d"]) if s["up_7d"] is not None else "-", s["detail"]))


def cmd_trace(a, cfg):
    import tools as T
    X.bump("traces")
    r = T.trace(a.target, probes=a.probes)
    if _out(r, a.json):
        return
    print("Route to %s (%s), %s s\n" % (r["target"], r["dest_ip"], r["secs"]))
    for h in r["hops"]:
        if not h.get("ip"):
            print("%3d  * (silent)" % h["hop"])
            continue
        print("%3d  %-16s %5s%% %8s ms  %-26s %s" % (h["hop"], h["ip"], h.get("loss_pct"), h.get("avg_ms"), h.get("segment"),
                                                (h.get("org") or h.get("host") or "")[:40]))
    print("\n" + r["verdict"])


def cmd_lan(a, cfg):
    import tools as T
    if a.action == "label":
        n = T.lan_label(a.who, a.label or "", not a.unknown)
        print("Labelled %d device(s)." % n)
        return
    if a.action == "list":
        hs = T.lan_list()
        if not _out({"hosts": hs}, a.json):
            for h in hs:
                print("%-15s %-17s %-26s %-28s %s" % (h["ip"], h["mac"] or "", (h["label"] or h["name"] or "")[:26], h["kind"], h["vendor"] or ""))
        return
    X.bump("lan_scans")
    r = T.lan_scan(with_ports=not a.no_ports, max_hosts=cfg.get("lan", {}).get("max_hosts", 2048))
    r["speak"] = lan_sentence(r)
    if _out(r, a.json):
        return
    print("%s (scanned %s) in %s s: %d devices, %d new" % (r.get("subnet"), r.get("scanned"), r.get("secs"), r.get("alive", 0), r.get("new", 0)))
    for h in r.get("hosts", []):
        print("%-15s %-17s %-28s %-26s %s%s" % (h["ip"], h["mac"] or "", h["kind"], (h["label"] or h["name"] or h["vendor"] or "")[:26],
                                             ",".join(str(p["port"]) for p in h["ports"]), "  NEW" if h["new"] else ""))
    if r.get("note"):
        print("\n" + r["note"])


def lan_sentence(r):
    if r.get("error"):
        return r["error"]
    if r.get("isolated"):
        return "Only your Mac and the gateway answered. This network keeps devices apart, which is normal on guest Wi-Fi."
    kinds = {}
    for h in r["hosts"]:
        kinds[h["kind"]] = kinds.get(h["kind"], 0) + 1
    top = ", ".join("%d %s" % (v, k.lower()) for k, v in sorted(kinds.items(), key=lambda x: -x[1])[:3])
    return "Found %d devices: %s.%s" % (r["alive"], top, (" %d are new." % r["new"]) if r["new"] else "")


def cmd_apps(a, cfg):
    import tools as T
    r = T.app_traffic(a.seconds)
    r["speak"] = T.apps_sentence(r)
    if _out(r, a.json):
        return
    print("Last %ss: %.0f kbps down, %.0f kbps up" % (r.get("seconds"), r.get("total_down_kbps", 0), r.get("total_up_kbps", 0)))
    for x in r.get("apps", []):
        print("  %-34s %10.1f kbps down %10.1f kbps up" % (x["app"][:34], x["down_kbps"], x["up_kbps"]))


def cmd_checkup(a, cfg):
    import tools as T
    X.bump("checkups")
    r = T.checkup(cfg)
    r["speak"] = r["summary"]
    if _out(r, a.json):
        return
    for c in r["checks"]:
        print("[%-4s] %-28s %s" % (c["status"].upper(), c["check"], c["value"]))
        if c["explain"]:
            print("        %s" % c["explain"])
    print("\nDNS race:")
    for d in r["dns_race"]:
        print("  %-22s %-16s %8s ms  fails %d/%d" % (d["name"], d["server"], d["median_ms"], d["fails"], d["queries"]))
    print("\n" + r["summary"])


def cmd_apinfo(a, cfg):
    import tools as T
    rows = T.ap_details(a.hours)
    if _out({"aps": rows}, a.json):
        return
    if not rows:
        print("No beacon details yet. The app adds them with each Wi-Fi scan.")
        return
    print("* = connected.  clients / busy = BSS Load the AP broadcasts ('-' = this AP does not advertise it).")
    print("roam: k = neighbour reports, v = steering, r = fast handoff.\n")
    for r in rows:
        print("%s %-17s %-20s ch%-4s %4s dBm  %-15s %-22s clients %-4s busy %-6s roam %-6s %s %s" % (
            "*" if r["connected"] else " ", r["bssid"], (r["ssid"] or "")[:20], r["channel"], r["rssi"], r["gen"], r["security"],
            r["stations"] if r["stations"] is not None else "-", ("%s%%" % r["util_pct"]) if r["util_pct"] is not None else "-",
            r["roaming"], r["ap_name"] or "", r["model"] or ""))


def cmd_linkq(a, cfg):
    import tools as T
    r = T.link_quality(a.seconds) or {}
    if _out(r, a.json):
        return
    if not r:
        print("No link-quality lines in the system log for the last %d s (Wi-Fi off, or macOS stopped logging them)." % a.seconds)
        return
    def v(k, unit=""):
        return ("%s%s" % (r[k], unit)) if r.get(k) is not None else "n/a"
    print("Wi-Fi link quality, last %d s (from the macOS system log):" % a.seconds)
    print("  Failed transmissions  %s   (%s ok, %s failed; above 5%% means interference or a weak link)" % (
        v("tx_fail_pct", "%"), v("tx_ok"), v("tx_bad")))
    print("  Signal / SNR          %s dBm / %s dB   (SNR under 20 dB is poor)" % (v("rssi"), v("snr")))
    print("  Link rate             %s Mbps send, %s Mbps receive" % (
        round(r["tx_kbps"] / 1000) if r.get("tx_kbps") else "n/a", round(r["rx_kbps"] / 1000) if r.get("rx_kbps") else "n/a"))
    print("  Bluetooth airtime     %s   (Bluetooth shares the 2.4 GHz radio)" % v("bt_air_pct", "%"))


def cmd_sla(a, cfg):
    import tools as T
    d = T.sla_data(a.month, cfg)
    p = T.sla_html(d)
    d["path"] = str(p)
    if _out(d, a.json):
        return
    print(str(p))
    if a.open and C.IS_MAC:
        subprocess.Popen(["open", str(p)])


# ------------------------------------------------------------------ email reports

def cmd_email(a, cfg):
    import mailer as M
    o = M.load_outbox()
    if a.action in ("list", "status"):
        items = o["items"] if a.action == "list" else M.pending(o)
        d = {"pending": len(M.pending(o)), "items": items[-20:], "settings": {k: v for k, v in M.cfg_email(cfg).items()}}
        if _out(d, a.json):
            return
        if not items:
            print("No emails waiting." if a.action == "status" else "Outbox is empty.")
        for m in items[-20:]:
            print("%s  %-8s %-8s %s  -> %s%s" % (m["id"], m["status"], m["kind"], m["subject"], ", ".join(m["to"]) or "(no recipient)",
                                                ("  [" + m["error"] + "]") if m.get("error") else ""))
        return
    if a.action == "preview":
        st = C.read_json(C.STATE_PATH, {}) or {}
        ep = {"start": time.time() - 900, "fault": st.get("primary_fault") if st.get("primary_fault") not in (None, "None") else "Gateway Packet Loss",
              "mood": st.get("mood"), "zone": st.get("zone_name"), "detail": (st.get("findings") or [None])[0]}
        m = M.compose(a.kind or "problem", cfg, st, ep)
        if _out(m, a.json):
            return
        print("To: %s\nCc: %s\nSubject: %s\n\n%s" % (", ".join(m["to"]) or "(not set)", ", ".join(m["cc"]), m["subject"], m["body"]))
        return
    if a.action == "test":
        to = M.addrs(a.to) or M.addrs(M.cfg_email(cfg).get("to")) or M.addrs(M.cfg_email(cfg).get("smtp_user"))
        m = {"id": "test", "to": to, "cc": [], "subject": "PacketPup test email",
             "body": "This is a test from %s on %s. If you can read this, problem reports will reach you.\n\n-- \nSent with PacketPup."
                     % (cfg.get("pet_name"), cfg.get("site_name"))}
        ok, err = M.send(m, cfg)
        d = {"ok": ok, "to": to, "error": err, "speak": ("Test email sent to %s." % ", ".join(to)) if ok else err}
        if not _out(d, a.json):
            print(d["speak"])
        return
    m = M.find(o, a.id or "")
    if not m:
        sys.exit("No email with id %s. See: packetpup email list" % a.id)
    if a.action == "send":
        if a.subject:
            m["subject"] = a.subject
        if a.body_file:
            m["body"] = open(a.body_file, encoding="utf-8").read()
        if a.to:
            m["to"] = M.addrs(a.to)
        if not m.get("to"):
            m["to"] = M.addrs(M.cfg_email(cfg).get("to"))
            m["cc"] = m.get("cc") or M.addrs(M.cfg_email(cfg).get("cc"))
        ok = M.deliver(o, m, cfg)
        d = {"ok": ok, "id": m["id"], "error": m.get("error"),
             "speak": ("Sent to %s." % ", ".join(m["to"])) if ok else m.get("error")}
    elif a.action == "mark-sent":      # handed to the user's Mail app
        m.update(status="sent", sent=time.time(), sent_iso=C.now_iso(), via="mailapp", error=None)
        M.save_outbox(o)
        d = {"ok": True, "id": m["id"], "speak": "Marked as sent."}
    else:                               # discard
        m["status"] = "discarded"
        M.save_outbox(o)
        d = {"ok": True, "id": m["id"], "speak": "Discarded."}
    if not _out(d, a.json):
        print(d["speak"])


# ------------------------------------------------------------------ main

def main():
    cfg = C.load_config()
    init_memory(cfg)
    ap = argparse.ArgumentParser(prog="packetpup")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("status"); p.add_argument("--json", action="store_true"); p.add_argument("--speak", action="store_true")
    p = sp.add_parser("scan-here"); p.add_argument("zone"); p.add_argument("--building"); p.add_argument("--near-ap", action="store_true")
    p.add_argument("--note"); p.add_argument("--no-speak", action="store_true"); p.add_argument("--json", action="store_true")
    p = sp.add_parser("why-drop"); p.add_argument("--minutes", type=float, default=5); p.add_argument("--json", action="store_true")
    p = sp.add_parser("digest"); p.add_argument("--hours", type=float, default=24); p.add_argument("--json", action="store_true")
    p = sp.add_parser("aps"); p.add_argument("--hours", type=float, default=24); p.add_argument("--json", action="store_true")
    p = sp.add_parser("walk"); p.add_argument("action", choices=["start", "stop"]); p.add_argument("--minutes", type=float, default=10); p.add_argument("--zone")
    p = sp.add_parser("mute"); p.add_argument("state", choices=["on", "off"])
    p = sp.add_parser("evidence"); p.add_argument("--hours", type=float, default=24); p.add_argument("--zone"); p.add_argument("--bssid", nargs="*")
    p = sp.add_parser("ticket"); p.add_argument("action", choices=["new", "list", "show", "claim-fixed", "verify"])
    p.add_argument("id", nargs="?"); p.add_argument("--summary"); p.add_argument("--zone"); p.add_argument("--bssid", nargs="*")
    p.add_argument("--fault"); p.add_argument("--hours", type=float, default=24); p.add_argument("--ref"); p.add_argument("--note")
    p = sp.add_parser("voice"); p.add_argument("text", nargs="+"); p.add_argument("--speak", action="store_true")
    p = sp.add_parser("building"); p.add_argument("name"); p.add_argument("--expected", type=int); p.add_argument("--json", action="store_true")
    p = sp.add_parser("tag-ap"); p.add_argument("where", nargs="?"); p.add_argument("--building"); p.add_argument("--label")
    p.add_argument("--force", action="store_true"); p.add_argument("--any-vendor", action="store_true")
    p.add_argument("--no-speak", action="store_true"); p.add_argument("--json", action="store_true")
    p = sp.add_parser("ask"); p.add_argument("text", nargs="+"); p.add_argument("--json", action="store_true")
    p = sp.add_parser("speedtest"); p.add_argument("--json", action="store_true"); p.add_argument("--quiet", action="store_true")
    p = sp.add_parser("devices"); p.add_argument("--hours", type=float, default=24); p.add_argument("--json", action="store_true")
    p = sp.add_parser("report"); p.add_argument("--hours", type=float, default=24); p.add_argument("--open", action="store_true")
    p = sp.add_parser("export"); p.add_argument("--days", type=float, default=7)
    p = sp.add_parser("progress"); p.add_argument("--json", action="store_true")
    sp.add_parser("pat"); sp.add_parser("brain-status"); sp.add_parser("brain-test"); sp.add_parser("brain-presets"); sp.add_parser("version")
    sp.add_parser("init")
    p = sp.add_parser("watch"); p.add_argument("action", nargs="?", default="list", choices=["list", "add", "rm", "remove", "check"])
    p.add_argument("name", nargs="?"); p.add_argument("target", nargs="?"); p.add_argument("--type", default=None, help="auto (default): URL=http, host:port=tcp, else ping")
    p.add_argument("--port", type=int); p.add_argument("--interval", type=int, default=60); p.add_argument("--insecure", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sp.add_parser("trace"); p.add_argument("target", nargs="?", default="1.1.1.1"); p.add_argument("--probes", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p = sp.add_parser("lan"); p.add_argument("action", nargs="?", default="scan", choices=["scan", "list", "label"])
    p.add_argument("who", nargs="?"); p.add_argument("label", nargs="?"); p.add_argument("--unknown", action="store_true")
    p.add_argument("--no-ports", action="store_true"); p.add_argument("--json", action="store_true")
    p = sp.add_parser("apps"); p.add_argument("--seconds", type=int, default=3); p.add_argument("--json", action="store_true")
    p = sp.add_parser("checkup"); p.add_argument("--json", action="store_true")
    p = sp.add_parser("apinfo"); p.add_argument("--hours", type=float, default=1); p.add_argument("--json", action="store_true")
    p = sp.add_parser("linkq"); p.add_argument("--seconds", type=int, default=60); p.add_argument("--json", action="store_true")
    p = sp.add_parser("email"); p.add_argument("action", nargs="?", default="status",
                                               choices=["status", "list", "preview", "test", "send", "mark-sent", "discard"])
    p.add_argument("id", nargs="?"); p.add_argument("--to"); p.add_argument("--subject"); p.add_argument("--body-file")
    p.add_argument("--kind", choices=["problem", "resolved"]); p.add_argument("--json", action="store_true")
    p = sp.add_parser("sla"); p.add_argument("--month"); p.add_argument("--open", action="store_true"); p.add_argument("--json", action="store_true")
    a = ap.parse_args()
    {"status": cmd_status, "scan-here": cmd_scan_here, "why-drop": cmd_why_drop, "digest": cmd_digest, "aps": cmd_aps,
     "walk": cmd_walk, "mute": cmd_mute, "building": cmd_building, "tag-ap": cmd_tag_ap, "evidence": cmd_evidence, "ticket": cmd_ticket, "voice": cmd_voice,
     "ask": cmd_ask, "speedtest": cmd_speedtest, "devices": cmd_devices, "report": cmd_report, "export": cmd_export,
     "progress": cmd_progress, "pat": cmd_pat, "brain-status": cmd_brain_status, "brain-test": cmd_brain_test, "brain-presets": cmd_brain_presets,
     "watch": cmd_watch, "trace": cmd_trace, "lan": cmd_lan, "apps": cmd_apps, "checkup": cmd_checkup,
     "apinfo": cmd_apinfo, "linkq": cmd_linkq, "sla": cmd_sla, "email": cmd_email,
     "version": lambda a, c: print("%s %s" % (C.APP_NAME, C.APP_VERSION)),
     "init": lambda a, c: print("Memory files ready in %s" % C.MEM)}[a.cmd](a, cfg)


if __name__ == "__main__":
    main()
