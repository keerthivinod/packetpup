#!/usr/bin/env python3
"""PacketPup sensor daemon. Zero LLM cost. Runs forever, polls the OS, writes SQLite + pet_state.json.

  python3 daemon.py          run forever (the app starts and supervises this)
  python3 daemon.py --once   one cycle, print pet_state, exit (for testing)
"""
from __future__ import annotations

import collections
import json
import os
import shlex
import signal
import subprocess
import sys
import time
import traceback

import core as C
import extras as X
import tools as T
import mailer as M

SEV = {"CALM": 0, "SNIFFING": 1, "AGITATED": 2, "SICK": 3, "CRITICAL": 4}


class Daemon:
    def __init__(self):
        self.cfg = C.load_config()
        self.con = C.db()
        self.recent = collections.deque(maxlen=8)
        self.wifi = {}
        self.dns = None
        self.dns_ts = 0.0
        self.wan = None
        self.wan_ts = 0.0
        self.wifi_ts = 0.0
        self.last_scan_stored = 0.0
        self.prev = None          # previous sample
        self.mood = "CALM"
        self.fault = None
        self.fault_since = None
        self.proposed = None
        self.proposed_count = 0
        self.last_roam_ts = 0.0
        self.last_prune = 0.0
        self.last_cfg_load = time.time()
        self.alerts = C.read_json(C.ALERT_STATE, {}) or {}
        self.last_finding = None
        self.last_devices = 0.0
        self.last_progress = 0.0
        self.progress = {}
        self.last_speedtest_day = ""
        self.watch = T.WatchRunner()
        self.last_lq = 0.0
        self.last_pub = 0.0
        self.last_lan = time.time()
        self.notes_extra = []
        self.bg = {}             # name -> running thread (one at a time per job)

    # ------------------------------------------------------------ helpers
    def store_scan(self, w):
        sts = float(w.get("scan_ts") or 0)
        nets = w.get("networks") or []
        if not nets or sts <= self.last_scan_stored:
            return
        self.last_scan_stored = sts
        self.con.executemany(
            "INSERT INTO scans(ts, ssid, bssid, rssi, noise, channel, band, width, connected) VALUES(?,?,?,?,?,?,?,?,?)",
            [(sts, n.get("ssid"), n.get("bssid"), n.get("rssi"), n.get("noise"), n.get("channel"),
              n.get("band"), n.get("width"), n.get("connected", 0)) for n in nets])
        self.con.commit()
        try:
            T.ap_info_tick(self.con, w)       # beacon details: AP load, clients, roaming support, security
        except Exception:
            pass

    def background(self, name, fn, *args):
        """Run slow jobs (system log, public IP, LAN sweep) off the 15 s loop, one instance each."""
        import threading
        t = self.bg.get(name)
        if t and t.is_alive():
            return

        def wrap():
            try:
                fn(*args)
            except Exception:
                with open(C.DATA / "daemon_errors.log", "a") as f:
                    f.write("%s %s\n%s\n" % (C.now_iso(), name, traceback.format_exc()))
        t = threading.Thread(target=wrap, daemon=True)
        self.bg[name] = t
        t.start()

    def tools_tick(self, s, cfg):
        now = time.time()
        self.watch.tick(cfg, net_ok=bool(s["connected"]) and (s["gw_loss"] or 0) < 100, wan_ok=bool(s["wan_ok"]))
        tcfg = cfg.get("tools", {})
        if tcfg.get("link_quality", True) and C.IS_MAC and s["connected"] and now - self.last_lq >= 60:
            self.last_lq = now
            self.background("linkq", lambda: T.link_quality_tick(T.db()))
        if s["wan_ok"] and now - self.last_pub >= 60 * float(tcfg.get("public_ip_min", 10)):
            self.last_pub = now
            self.background("public_ip", lambda: T.public_ip_tick(T.db(), cfg))
        auto = float(cfg.get("lan", {}).get("auto_minutes") or 0)
        if auto and s["connected"] and now - self.last_lan >= auto * 60:
            self.last_lan = now
            self.background("lan", lambda: T.lan_scan(with_ports=False, max_hosts=int(cfg["lan"].get("max_hosts", 2048))))
        try:
            self.notes_extra = T.link_notes(self.con, s.get("bssid"))
        except Exception:
            self.notes_extra = []

    def link_events(self, s):
        p = self.prev
        if not p:
            return
        if p["connected"] and not s["connected"]:
            C.log_event(self.con, "disconnect", "CRITICAL", "Wi-Fi disassociated from %s (last %s dBm)" % (p["bssid"], p["rssi"]),
                        {"from": p["bssid"], "rssi": p["rssi"]})
        elif not p["connected"] and s["connected"]:
            C.log_event(self.con, "reconnect", "INFO", "Wi-Fi associated to %s at %s dBm" % (s["bssid"], s["rssi"]),
                        {"to": s["bssid"], "rssi": s["rssi"]})
        elif p["connected"] and s["connected"] and p["bssid"] and s["bssid"] and p["bssid"] != s["bssid"]:
            self.last_roam_ts = time.time()
            C.log_event(self.con, "roam", "INFO", "Roamed %s (%s dBm, ch %s) -> %s (%s dBm, ch %s)" % (
                p["bssid"], p["rssi"], p["channel"], s["bssid"], s["rssi"], s["channel"]),
                {"from": p["bssid"], "to": s["bssid"], "from_rssi": p["rssi"], "to_rssi": s["rssi"],
                 "from_band": p["band"], "to_band": s["band"], "gw_loss": s["gw_loss"]})
            if p["band"] and s["band"] and p["band"] != s["band"]:
                C.log_event(self.con, "band_flip", "INFO", "Band change %s -> %s GHz" % (p["band"], s["band"]),
                            {"from": p["band"], "to": s["band"]})
        if p["ssid"] and s["ssid"] and p["ssid"] != s["ssid"]:
            C.log_event(self.con, "ssid_change", "INFO", "SSID changed %s -> %s" % (p["ssid"], s["ssid"]))

    def maybe_speak(self, mood, finding, spoken):
        vcfg = self.cfg["voice"]
        now = time.time()
        key = finding["fault"] if finding else None
        if mood in ("SICK", "CRITICAL") and key and spoken:
            last = self.alerts.get(key, {})
            limit = vcfg["rate_limit_min"] * 60
            escalated = mood == "CRITICAL" and last.get("mood") != "CRITICAL"
            any_recent = now - self.alerts.get("_last_any", 0) < limit
            if escalated or (now - last.get("ts", 0) >= limit and not any_recent):
                if C.speak(spoken, self.cfg):
                    self.alerts[key] = {"ts": now, "mood": mood}
                    self.alerts["_last_any"] = now
                    self.alerts["_last_critical"] = now if mood == "CRITICAL" else self.alerts.get("_last_critical", 0)
                    C.write_json(C.ALERT_STATE, self.alerts)
        elif mood in ("CALM", "SNIFFING", "AGITATED") and SEV.get(self.mood, 0) == 4:
            # one short all-clear after a critical alert was actually spoken
            if now - self.alerts.get("_last_critical", 0) < 3600:
                C.speak("Recovered. Network is back.", self.cfg)
                self.alerts["_last_critical"] = 0
                C.write_json(C.ALERT_STATE, self.alerts)

    def maybe_wake_hermes(self, mood, finding):
        h = self.cfg["hermes"]
        if not h.get("wake_on_anomaly") or mood not in ("SICK", "CRITICAL") or not finding:
            return
        if not self.fault_since or time.time() - self.fault_since < h["min_fault_minutes"] * 60:
            return
        if not (self.recent and self.recent[-1].get("wan_ok")):
            return  # brain is cloud-side; local triage already spoke
        w = C.read_json(C.DATA / "hermes_wakes.json", {"day": "", "count": 0, "last": 0})
        today = time.strftime("%Y-%m-%d")
        if w["day"] != today:
            w = {"day": today, "count": 0, "last": 0}
        if w["count"] >= h["max_wakes_per_day"] or time.time() - w["last"] < h["cooldown_min"] * 60:
            return
        w["count"] += 1
        w["last"] = time.time()
        C.write_json(C.DATA / "hermes_wakes.json", w)
        np_cmd = " ".join(shlex.quote(x) for x in C.python_cmd())
        prompt = ("PacketPup anomaly wake. Fault: %s (%s) since %s. Run `%s why-drop --minutes 15` and "
                  "`%s status --json`, diagnose across the 5 layers, and append any confirmed pattern with "
                  "evidence to memory/network_patterns.md. Reply in under 60 words." % (
                      finding["fault"], finding["text"], C.now_iso(self.fault_since), np_cmd, np_cmd))
        hcmd = X.find_hermes(self.cfg)
        if not hcmd:
            return
        logf = open(C.DATA / "hermes_wakes.log", "a")
        logf.write("\n==== %s %s\n" % (C.now_iso(), finding["fault"]))
        logf.flush()
        try:
            subprocess.Popen([hcmd, "chat", "-Q", "-s", h["skill"], "-q", prompt],
                             stdout=logf, stderr=logf, cwd=str(C.HOME))
        except Exception as e:
            logf.write("spawn failed: %s\n" % e)

    # ------------------------------------------------------------ one cycle
    def cycle(self):
        cfg = self.cfg
        now = time.time()
        gw = C.default_gateway()
        p = C.ping(gw) if gw else {"loss_pct": 100.0, "avg_ms": None, "max_ms": None}

        walking = C.walk_active()
        need_wifi = (C.IS_MAC and C.WIFI_LIVE.exists()) or walking or now - self.wifi_ts >= cfg["wifi_interval_s"]
        if need_wifi or not self.wifi:
            self.wifi = C.wifi_snapshot()
            self.wifi_ts = now
            self.store_scan(self.wifi)
        w = self.wifi

        if now - self.wan_ts >= cfg["wan_interval_s"] or (self.recent and not self.recent[-1].get("wan_ok")):
            self.wan = C.wan_check(cfg)
            self.wan_ts = now
        if now - self.dns_ts >= cfg["dns_interval_s"]:
            self.dns = C.dns_check(cfg, gw)
            self.dns_ts = now

        s = {
            "ts": now, "connected": 1 if w.get("connected") else 0, "ssid": w.get("ssid"), "bssid": w.get("bssid"),
            "rssi": w.get("rssi"), "noise": w.get("noise"), "channel": w.get("channel"), "band": w.get("band"),
            "width": w.get("width"), "tx_rate": w.get("tx_rate"), "phy": w.get("phy"), "wifi_src": w.get("source"),
            "gw": gw, "gw_loss": p["loss_pct"], "gw_avg": p["avg_ms"], "gw_max": p["max_ms"],
            "wan_ok": 1 if (self.wan or {}).get("ok") else 0, "wan_loss": (self.wan or {}).get("loss_pct"),
            "wan_avg": (self.wan or {}).get("avg_ms"),
            "dns_sys_ms": (self.dns or {}).get("sys_ms"), "dns_pub_ms": (self.dns or {}).get("pub_ms"),
            "dns_detail": json.dumps(self.dns) if self.dns and self.dns_ts == now else None,
        }
        self.link_events(s)
        self.recent.append(s)

        dns_fresh = self.dns if self.dns and now - self.dns_ts < 5 else None
        findings = C.rf_findings(w, cfg) + C.l3_findings(list(self.recent)[-4:], w, dns_fresh, cfg)
        # keep a DNS stall alive between DNS checks
        if not dns_fresh and self.fault == "DNS Stall" and self.dns:
            findings += [f for f in C.l3_findings(list(self.recent)[-4:], w, self.dns, cfg) if f["fault"] == "DNS Stall"]
        proposed, finding = C.decide_mood(findings, walking, now - self.last_roam_ts < 60)

        # hysteresis: escalate on 2 consecutive proposals (CRITICAL logic already needs 2 rounds), de-escalate on 2
        if proposed == self.proposed:
            self.proposed_count += 1
        else:
            self.proposed, self.proposed_count = proposed, 1
        new_mood = self.mood
        if proposed != self.mood and (self.proposed_count >= 2 or proposed in ("CRITICAL", "SNIFFING") or self.prev is None):
            new_mood = proposed
        if new_mood == proposed:
            cur_finding = finding
        else:
            # holding the old mood through a one-cycle blip: keep the old fault too
            cur_finding = next((f for f in findings if f["fault"] == self.fault), None) or self.last_finding or finding
        self.last_finding = cur_finding
        fault = cur_finding["fault"] if cur_finding and new_mood != "CALM" else None
        if new_mood == "CALM":
            fault = None

        zone, conf = C.zone_for(w)
        if walking and zone == "Unknown":
            zone = (C.read_json(C.WALK_FLAG) or {}).get("zone") or "Unknown"

        if new_mood != self.mood or fault != self.fault:
            C.log_event(self.con, "mood", new_mood, "%s -> %s (%s)" % (self.mood, new_mood, fault or "None"),
                        {"finding": cur_finding, "findings": [f["text"] for f in findings]})
            self.fault_since = now if fault else None
            if self.cfg.get("notifications"):
                if new_mood == "CRITICAL" and self.mood != "CRITICAL":
                    C.notify("%s: %s" % (cfg["pet_name"], fault or "Critical"),
                             C.spoken_for(new_mood, cur_finding, w, list(self.recent)) or "Network critical", "critical")
                elif self.mood == "CRITICAL" and new_mood != "CRITICAL":
                    C.notify("%s: recovered" % cfg["pet_name"], "Network is back.", "recovered")

        spoken = C.spoken_for(new_mood, cur_finding, w, list(self.recent))
        self.maybe_speak(new_mood, cur_finding, spoken)
        self.mood, self.fault = new_mood, fault
        self.maybe_wake_hermes(new_mood, cur_finding)

        s.update(mood=new_mood, fault=fault, zone=zone)
        cols = list(s.keys())
        self.con.execute("INSERT INTO samples(iso,%s) VALUES(?,%s)" % (",".join(cols), ",".join("?" * len(cols))),
                         [C.now_iso(now)] + [s[c] for c in cols])
        self.con.commit()
        self.prev = s

        state = {
            "pet_name": cfg["pet_name"],
            "mood": new_mood,
            "headline": C.headline_for(new_mood, cur_finding, w, zone),
            "spoken_alert": spoken,
            "connected_bssid": w.get("bssid"),
            "ssid": w.get("ssid"),
            "zone_name": zone,
            "zone_confidence": conf,
            "rssi_dbm": w.get("rssi"),
            "channel": w.get("channel"),
            "band_ghz": w.get("band"),
            "primary_fault": fault or "None",
            "findings": [f["text"] for f in findings if f["severity"] != "INFO"],
            "notes": [f["text"] for f in findings if f["severity"] == "INFO"] + self.notes_extra,
            "gateway": gw,
            "gateway_ms": p["avg_ms"],
            "gateway_loss_pct": p["loss_pct"],
            "wan_ok": bool(s["wan_ok"]),
            "dns_ms": s["dns_sys_ms"],
            "sensor": w.get("source"),
            "bssid_visible": bool(w.get("bssid")),
            "walk_mode": walking,
            "muted": C.MUTE_FLAG.exists(),
            "updated_at": C.now_iso(now),
        }
        try:
            if not hasattr(self, "mailwatch"):
                self.mailwatch = M.Watcher()
            state["email"] = self.mailwatch.tick(cfg, new_mood, cur_finding if new_mood != "CALM" else None, state)
        except Exception:
            with open(C.DATA / "daemon_errors.log", "a") as f:
                f.write("%s mailer\n%s\n" % (C.now_iso(), traceback.format_exc()))
        state.update(pet_species=cfg.get("pet_species", "dog"), level=self.progress.get("level", 1),
                     xp=self.progress.get("xp", 0), level_progress=self.progress.get("level_progress", 0),
                     site_name=cfg.get("site_name"), provider_name=cfg.get("provider_name"), app_version=C.APP_VERSION)
        C.write_json(C.STATE_PATH, state)
        X.write_history(self.con)
        self.tools_tick(s, cfg)
        if now - self.last_devices > cfg["devices"].get("interval_s", 300):
            self.last_devices = now
            X.devices_tick(cfg)
        if now - self.last_progress > 300:
            self.last_progress = now
            self.progress = X.progress()
            X.check_achievements()
        sp = cfg.get("speedtest", {})
        today = time.strftime("%Y-%m-%d")
        if sp.get("auto_daily") and time.localtime().tm_hour == int(sp.get("hour", 3)) and self.last_speedtest_day != today and s["wan_ok"]:
            self.last_speedtest_day = today
            subprocess.Popen(C.python_cmd() + ["speedtest", "--quiet"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if now - self.last_prune > 3600:
            C.prune(self.con, cfg)
            self.last_prune = now
        if now - self.last_cfg_load > 60:
            self.cfg = C.load_config()
            self.last_cfg_load = now
        return state

    def check_parent(self):
        """Started by the PacketPup app? Then die with it, even after a force-quit or crash."""
        want = os.environ.get("PUP_PARENT_PID")
        if want and os.getppid() != int(want):
            C.log_event(self.con, "daemon", "INFO", "Pet app is gone; engine stopping")
            shutdown()

    def forever(self):
        C.log_event(self.con, "daemon", "INFO", "%s daemon %s started (%s)" % (C.APP_NAME, C.APP_VERSION, sys.platform))
        X.db()
        T.db()
        while True:
            t0 = time.time()
            self.check_parent()
            try:
                self.cycle()
            except Exception:
                with open(C.DATA / "daemon_errors.log", "a") as f:
                    f.write("%s\n%s\n" % (C.now_iso(), traceback.format_exc()))
            interval = 5 if C.walk_active() else self.cfg["ping_interval_s"]
            end = time.time() + max(1.0, interval - (time.time() - t0))
            while time.time() < end:  # short naps so a vanished parent is noticed within ~2 s
                time.sleep(min(2.0, max(0.0, end - time.time())))
                self.check_parent()


def shutdown(*_):
    C.stop_speech()
    os._exit(0)


if __name__ == "__main__":
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, shutdown)
    d = Daemon()
    if "--once" in sys.argv:
        print(json.dumps(d.cycle(), indent=2))
    else:
        d.forever()
