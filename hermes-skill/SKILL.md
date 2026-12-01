---
name: packetpup
description: "Use when the user asks about their Wi-Fi via PacketPup."
version: 1.0.0
author: PacketPup
license: MIT
metadata:
  hermes:
    tags: [network, wifi, diagnostics, desktop-pet, packetpup]
---

# PacketPup network pet

## When to Use
The user asks about their Wi-Fi, internet, access points, a drop, speed, devices, or their PacketPup pet; or a
PacketPup voice question arrives.

## Tools
`packetpup` command (installed by PacketPup > Settings > Brain > Install Hermes skill into `~/.local/bin`).
Data: `~/Library/Application Support/PacketPup` (`data/telemetry.db` SQLite: tables samples, scans, events, speedtests, devices).

| Need | Command |
|---|---|
| Verdict now | `packetpup status --json` |
| Why it dropped | `packetpup why-drop --minutes 15` |
| Patterns, worst hours, suspect APs | `packetpup digest --hours 24` |
| Room fingerprint | `packetpup scan-here "Building / Room" --no-speak` |
| Building / AP report | `packetpup building "Block A"` |
| Speed test | `packetpup speedtest` |
| Devices | `packetpup devices` |
| Provider ticket | `packetpup ticket new --summary "..." [--zone Z]`, later `ticket claim-fixed ID`, `ticket verify ID` |
| Report | `packetpup report` |

## Rules
- Client-side read-only. Never change router or access point settings. Draft instructions for whoever runs the network.
- Never invent numbers; quote telemetry. Lead with root cause, one decisive metric, next action.
- Gateway loss or delay with strong signal (>= -67 dBm) points to the router, cable or AP uplink, not range.
- Healthy gateway with internet failing points to the internet provider.
- One access point broadcasts several BSSIDs (one per network name and band). Count APs, not BSSIDs.
- Voice replies: max 3 short spoken sentences, no MAC addresses, no markdown.
