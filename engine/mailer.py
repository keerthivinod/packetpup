"""PacketPup mailer: the pet writes a problem report and emails whoever looks after the network. MIT licence.

Flow (driven by daemon.Daemon each cycle through Watcher.tick):
  1. A SICK / CRITICAL problem with a known cause lasts `min_minutes`  -> a report is written to data/outbox.json.
  2. mode "approve"       -> it waits; the user reviews it on the dashboard and clicks Send (or Open in Mail).
     mode "auto_critical" -> CRITICAL problems go out on their own, the rest wait for approval.
     mode "auto"          -> everything goes out on its own (only possible with method "smtp").
  3. When the network has been healthy for `recovery_minutes`, a short "resolved" follow-up is prepared the same way.
Guards: one report per problem episode, a cooldown per fault, and a daily cap, so a flapping network can never spam
anyone. The SMTP password never touches disk: the app passes it from the macOS Keychain as PUP_SMTP_PASSWORD.
"""
from __future__ import annotations

import os
import smtplib
import socket
import ssl
import time
import uuid
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import core as C

OUTBOX = C.DATA / "outbox.json"
WATCH = C.DATA / "email_state.json"
BAD = ("SICK", "CRITICAL")

# Common providers: host, port. Users only pick a name and type their address and app password.
SMTP_PRESETS = {
    "gmail": ("smtp.gmail.com", 587),          # Gmail and Google Workspace (needs an App Password)
    "outlook": ("smtp.office365.com", 587),    # Outlook.com and Microsoft 365
    "icloud": ("smtp.mail.me.com", 587),
    "yahoo": ("smtp.mail.yahoo.com", 587),
    "zoho": ("smtp.zoho.com", 587),
}


def cfg_email(cfg) -> dict:
    return cfg.get("email") or {}


def addrs(s) -> list:
    if isinstance(s, list):
        return [a.strip() for a in s if a and a.strip()]
    return [a.strip() for a in str(s or "").replace(";", ",").split(",") if "@" in a]


# ------------------------------------------------------------------ outbox

def load_outbox() -> dict:
    return C.read_json(OUTBOX, {"items": []}) or {"items": []}


def save_outbox(o: dict) -> None:
    o["items"] = o["items"][-60:]
    C.write_json(OUTBOX, o)


def pending(o=None) -> list:
    return [m for m in (o or load_outbox())["items"] if m["status"] == "pending"]


def find(o, mid):
    return next((m for m in o["items"] if m["id"] == mid or m["id"].startswith(mid)), None)


# ------------------------------------------------------------------ writing the report

def _fmt_minutes(sec) -> str:
    m = int(round(sec / 60))
    return "%d min" % m if m < 90 else "%.1f hours" % (m / 60)


def compose(kind: str, cfg, state: dict, episode: dict) -> dict:
    """kind 'problem' or 'resolved'. Plain text; written for a person, with the numbers an engineer needs."""
    e = cfg_email(cfg)
    site = cfg.get("site_name") or "our site"
    prov = cfg.get("provider_name") or "IT team"
    owner = (cfg.get("owner_name") or "").strip()
    fault = episode.get("fault") or "Network problem"
    zone = episode.get("zone") or state.get("zone_name") or ""
    where = "" if zone in ("", "Unknown", None) else " in %s" % zone
    started = time.strftime("%d %b %Y, %H:%M", time.localtime(episode["start"]))
    sign = ["", "Regards,", owner] if owner else ["", "Regards,"]
    if kind == "problem":
        subj = "[%s network] %s%s since %s" % (site, fault, where, time.strftime("%H:%M", time.localtime(episode["start"])))
        L = ["Hello %s," % (prov if prov != "your IT provider" else "team"), "",
             "We have an ongoing network problem at %s%s. It started at %s and has lasted %s so far." % (
                 site, where, started, _fmt_minutes(time.time() - episode["start"])), "",
             "Problem: %s" % fault]
        if episode.get("detail"):
            L.append("What we see: %s" % episode["detail"])
        L += ["", "Measurements from this computer (checked every 15 seconds):"]
        def add(label, v, unit=""):
            if v not in (None, "", "None"):
                L.append("- %s: %s%s" % (label, v, unit))
        add("Wi-Fi network", state.get("ssid"))
        add("Signal", state.get("rssi_dbm"), " dBm")
        add("Channel", ("%s (%s GHz)" % (state.get("channel"), state.get("band_ghz"))) if state.get("channel") else None)
        add("Access point (BSSID)", state.get("connected_bssid"))
        add("Router / gateway", state.get("gateway"))
        add("Gateway delay", state.get("gateway_ms"), " ms")
        add("Gateway packet loss", state.get("gateway_loss_pct"), "%")
        add("Internet reachable", "yes" if state.get("wan_ok") else "no")
        add("DNS lookup time", state.get("dns_ms"), " ms")
        for f in (state.get("findings") or [])[:4]:
            L.append("- %s" % f)
        step = _next_step(fault, prov)
        if step:
            L += ["", "Suggested next step: %s" % step]
        L += ["", "Please reply with what you found and the time it was fixed. We will confirm independently with the same",
              "measurements and send a follow-up when the network is healthy again."]
        if episode.get("ticket"):
            L += ["", "Our reference: %s" % episode["ticket"]]
    else:
        dur = (episode.get("end") or time.time()) - episode["start"]
        subj = "Resolved: [%s network] %s%s" % (site, fault, where)
        L = ["Hello %s," % (prov if prov != "your IT provider" else "team"), "",
             "Update on the problem we reported: the network at %s%s has been healthy since %s." % (
                 site, where, time.strftime("%H:%M", time.localtime(episode.get("end") or time.time()))),
             "Total disruption: %s (from %s)." % (_fmt_minutes(dur), started), "",
             "If you changed something, please reply with what was done so we can record the root cause."]
        if episode.get("ticket"):
            L += ["", "Our reference: %s" % episode["ticket"]]
    L += sign + ["", "-- ", "Sent with PacketPup, a network monitor running on this computer."]
    return {"id": uuid.uuid4().hex[:8], "kind": kind, "created": time.time(), "created_iso": C.now_iso(),
            "to": addrs(e.get("to")), "cc": addrs(e.get("cc")), "subject": subj, "body": "\n".join(L),
            "fault": fault, "severity": episode.get("mood"), "status": "pending", "via": None, "error": None}


def _next_step(fault, prov):
    try:
        import cli as CLI  # lazy: cli imports this module's neighbours, not this one
        return (CLI.NEXT_STEP.get(fault, "") or "").replace("{p}", prov)
    except Exception:
        return ""


# ------------------------------------------------------------------ sending

def smtp_settings(cfg) -> dict:
    e = cfg_email(cfg)
    host, port = SMTP_PRESETS.get(e.get("smtp_preset") or "", (e.get("smtp_host") or "", e.get("smtp_port") or 587))
    return {"host": host, "port": int(port or 587), "user": (e.get("smtp_user") or "").strip(),
            "password": os.environ.get("PUP_SMTP_PASSWORD", ""), "from_name": e.get("from_name") or cfg.get("pet_name")}


def friendly_smtp_error(ex, host="") -> str:
    s = str(ex)
    if isinstance(ex, smtplib.SMTPAuthenticationError):
        if "gmail" in host or "google" in s.lower():
            return ("Google refused the password. Use an App Password (Google Account > Security > 2-Step "
                    "Verification > App passwords), not your normal password.")
        if "office365" in host:
            return "Microsoft refused the login. Your admin may have SMTP sending turned off; use 'My Mail app' instead."
        return "The mail server refused the user name or password."
    if isinstance(ex, (socket.gaierror, ConnectionRefusedError, TimeoutError, socket.timeout, OSError)) and not isinstance(ex, smtplib.SMTPException):
        return "Could not reach the mail server %s (%s). Check the internet or the server name." % (host, s[:60])
    if isinstance(ex, smtplib.SMTPRecipientsRefused):
        return "The server refused the recipient address. Check the To and Cc fields."
    return ("Mail error: %s" % s)[:200]


def send(item: dict, cfg) -> tuple:
    """Returns (ok, error message)."""
    st = smtp_settings(cfg)
    if not st["host"] or not st["user"]:
        return False, "Sending is not set up. Open Settings > Email."
    if not st["password"]:
        return False, "No mail password saved. Open Settings > Email and enter your app password."
    if not item.get("to"):
        return False, "No recipient. Open Settings > Email and fill in Send to."
    msg = EmailMessage()
    msg["From"] = formataddr((st["from_name"] or "", st["user"]))
    msg["To"] = ", ".join(item["to"])
    if item.get("cc"):
        msg["Cc"] = ", ".join(item["cc"])
    msg["Subject"] = item["subject"]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=st["user"].split("@")[-1])
    msg["X-Mailer"] = "PacketPup %s" % C.APP_VERSION
    msg.set_content(item["body"])
    try:
        ctx = ssl.create_default_context()
        if st["port"] == 465:
            s = smtplib.SMTP_SSL(st["host"], 465, timeout=25, context=ctx)
        else:
            s = smtplib.SMTP(st["host"], st["port"], timeout=25)
            s.ehlo()
            s.starttls(context=ctx)
            s.ehlo()
        with s:
            s.ehlo_or_helo_if_needed()
            if "plain" in (s.esmtp_features.get("auth") or "").lower():
                # one clean attempt: smtplib.login() falls through to AUTH LOGIN after a refusal, and Gmail then
                # hangs up, which hides the real "wrong password" error behind "connection closed".
                s.user, s.password = st["user"], st["password"]
                s.auth("PLAIN", s.auth_plain)
            else:
                s.login(st["user"], st["password"])
            s.send_message(msg)
        return True, None
    except Exception as ex:
        return False, friendly_smtp_error(ex, st["host"])


def deliver(o: dict, item: dict, cfg) -> bool:
    ok, err = send(item, cfg)
    item["attempts"] = item.get("attempts", 0) + 1
    if ok:
        item.update(status="sent", sent=time.time(), sent_iso=C.now_iso(), via="smtp", error=None)
        _count_today()
    else:
        item["error"] = err
        if item["attempts"] >= 3:
            item["status"] = "failed"
    save_outbox(o)
    return ok


def _count_today():
    w = C.read_json(WATCH, {}) or {}
    day = time.strftime("%Y-%m-%d")
    d = w.get("sent_today") or {}
    w["sent_today"] = {"day": day, "n": (d.get("n", 0) if d.get("day") == day else 0) + 1}
    C.write_json(WATCH, w)


def _auto_ok(cfg, severity) -> bool:
    e = cfg_email(cfg)
    if (e.get("method") or "mailapp") != "smtp":
        return False
    mode = e.get("mode") or "approve"
    return mode == "auto" or (mode == "auto_critical" and severity == "CRITICAL")


# ------------------------------------------------------------------ the watcher (called by the daemon)

class Watcher:
    def __init__(self):
        self.w = C.read_json(WATCH, {}) or {}

    def _save(self):
        C.write_json(WATCH, self.w)

    def tick(self, cfg, mood: str, finding: dict | None, state: dict) -> dict:
        """Advance the episode state machine; returns a summary for pet_state.json."""
        e = cfg_email(cfg)
        now = time.time()
        ep = self.w.get("episode")
        fault = (finding or {}).get("fault")
        if mood in BAD and fault:
            if not ep:
                ep = self.w["episode"] = {"start": now, "fault": fault, "mood": mood, "zone": state.get("zone_name"),
                                          "detail": (finding or {}).get("text"), "report": None}
            else:
                if C.RANK.get(mood, 0) >= C.RANK.get(ep.get("mood"), 0):
                    ep.update(fault=fault, mood=mood, detail=(finding or {}).get("text") or ep.get("detail"))
                ep.pop("ok_since", None)
            if e.get("enabled") and not ep.get("report") and now - ep["start"] >= 60 * float(e.get("min_minutes", 10)):
                if self._allowed(e, ep["fault"], now):
                    self._make(cfg, "problem", ep, state)
            elif e.get("enabled") and ep.get("report") and _auto_ok(cfg, mood):
                # the problem got worse while its report waited for approval: send it now if the mode allows
                o = load_outbox()
                item = find(o, ep["report"])
                if item and item["status"] == "pending" and item.get("attempts", 0) < 3 and \
                        now - item.get("last_try", 0) > 120:
                    item["last_try"] = now
                    if deliver(o, item, cfg) and cfg.get("notifications"):
                        C.notify("%s emailed %s" % (cfg["pet_name"], ", ".join(item["to"])), item["subject"], "email")
            self._save()
        elif ep:
            ep.setdefault("ok_since", now)
            if now - ep["ok_since"] >= 60 * float(e.get("recovery_minutes", 5)):
                ep["end"] = ep["ok_since"]
                rep = ep.get("report")
                if e.get("enabled") and rep and e.get("send_recovery", True):
                    o = load_outbox()
                    first = find(o, rep)
                    if first and first["status"] == "pending":   # never sent: the problem report is now moot
                        first["status"] = "expired"
                        save_outbox(o)
                    elif first and first["status"] == "sent":
                        self._make(cfg, "resolved", ep, state)
                self.w["last_episode"] = {k: ep.get(k) for k in ("start", "end", "fault", "mood", "report")}
                self.w["episode"] = None
            self._save()
        return self.summary(cfg)

    def _allowed(self, e, fault, now) -> bool:
        last = (self.w.get("last_by_fault") or {}).get(fault, 0)
        if now - last < 3600 * float(e.get("cooldown_hours", 6)):
            return False
        d = (C.read_json(WATCH, {}) or {}).get("sent_today") or self.w.get("sent_today") or {}
        n = d.get("n", 0) if d.get("day") == time.strftime("%Y-%m-%d") else 0
        return n < int(e.get("daily_max", 4))

    def _make(self, cfg, kind, ep, state):
        item = compose(kind, cfg, state, ep)
        o = load_outbox()
        o["items"].append(item)
        save_outbox(o)
        if kind == "problem":
            ep["report"] = item["id"]
            self.w.setdefault("last_by_fault", {})[ep["fault"]] = time.time()
        sent = _auto_ok(cfg, ep.get("mood")) and deliver(o, item, cfg)
        w = C.read_json(WATCH, {}) or {}
        if "sent_today" in w:
            self.w["sent_today"] = w["sent_today"]
        if cfg.get("notifications"):
            who = ", ".join(item["to"]) or "nobody yet"
            if sent:
                C.notify("%s emailed %s" % (cfg["pet_name"], who), item["subject"], "email")
            else:
                C.notify("%s wrote an email for you" % cfg["pet_name"],
                         "%s. Click the pet to review and send." % item["subject"], "email")

    def summary(self, cfg) -> dict:
        o = load_outbox()
        sent = [m for m in o["items"] if m["status"] == "sent"]
        ep = self.w.get("episode") or {}
        return {"enabled": bool(cfg_email(cfg).get("enabled")), "pending": len(pending(o)),
                "last_sent_ts": sent[-1]["sent"] if sent else None,
                "last_sent_kind": sent[-1]["kind"] if sent else None,
                "episode_start": ep.get("start"), "episode_fault": ep.get("fault"),
                "failed": sum(1 for m in o["items"] if m["status"] == "pending" and m.get("error"))}
