# Changelog

## 1.1.0 beta 2 (2026-12-03)
- New "IT guy" character, hand-animated in code: idles with coffee and phone, startles, paces and scratches his head
  while investigating, gets an "aha" bulb, writes the report at his desk, sends it, waits, gets frustrated if it
  drags on, celebrates the fix. Reacts to talking, patting and dragging. The 10 animals remain.
- Problem reports by email: after a serious problem lasts (10 min by default) the pet writes an email with time,
  place and measurements, plus a "resolved" follow-up. Review on the dashboard, open in your Mail app, or send
  directly via Gmail, Outlook, iCloud, Yahoo, Zoho or any SMTP server (ask first / automatic for outages / always).
  One report per problem, 6 h cooldown, at most 4 a day. App password kept in the Keychain.
- AI brain presets: Google Gemini, ChatGPT, Claude, OpenRouter (key per provider, automatic model choice with
  fallback, real test), Ollama, Hermes, custom server.
- Settings save instantly and on quit.

## 1.0.0 (2026-11-29)
First public release.
- Desktop pet with 5 network moods, 10 species, wandering, petting, levels and 10 achievements.
- Hold-to-talk voice with on-device recognition and spoken replies; half-duplex so it never hears itself; ⌥⌘T hotkey.
- Dashboard with live charts, health tiles, actions and typed questions.
- Diagnosis: sticky client, weak signal, channel overlap, co-channel contention, gateway backhaul vs range, DNS stall, WAN outage.
- Room fingerprints, building / access point model, walk tests.
- Speed test (Apple networkQuality), Bonjour device discovery with new-device alerts, HTML report, CSV export.
- Provider tickets with before/after fix verification.
- Optional AI brain: Hermes Agent, Ollama / LM Studio, or any OpenAI-compatible API (key in Keychain).
- Self-contained app: bundled Python runtime, no install steps beyond drag-to-Applications.
