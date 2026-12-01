# PacketPup roadmap (research 29 Nov 2026)

Stars and licences pulled live from the GitHub API. Rule: borrow ideas only from GPL/AGPL/NPSL projects and write
our own code. MIT/Apache/BSD binaries may be bundled if needed.

## Phase 1 (no admin rights needed, all probed on the dev Mac)
| Tool | Sources | macOS mechanism |
|---|---|---|
| Live route tracer, per-hop loss/latency, ASN/ISP names | trippy (8.2k, Apache-2.0), mtr (GPL), NextTrace (8.4k, GPL) | `traceroute -n` loops + `whois -h whois.cymru.com` |
| Watch list / uptime monitor + incident timeline | Uptime Kuma (95k, MIT), Gatus (13k, Apache-2.0) | ping, TCP connect, HTTP(S), DNS, TLS expiry (openssl) |
| LAN scanner + device inventory + unknown-device alert | NETworkManager (9k, GPL), Angry IP (5.2k, GPL), WatchYourLAN (7.7k, MIT), NetAlertX (7.5k, GPL) | ping sweep + `arp -a` + TCP connect ports + Bonjour + OUI |
| Per-app bandwidth | Sniffnet (43k, Apache-2.0), bandwhich (12k, MIT) | `nettop -P -L1 -J bytes_in,bytes_out -x` |
| Connection health pack | NETworkManager, namebench (Apache-2.0) | `ipconfig getpacket`, DNS race, captive.apple.com, `ping -D -s` MTU, `scutil --proxy`, public IP/ASN change |
| Multi-target live ping graph | gping (12.8k, MIT) | ping |
| Monthly provider SLA report (PDF) | Uptime Kuma status pages | from the data above |

## Phase 2
- LAN throughput between two points: iperf3 (8.9k, BSD-3 LBNL). Needs a second machine.
- SNMP read-only health of switches/APs: LibreNMS (GPL), thola (BSD-2). `snmpwalk` 5.6.2.1 ships with macOS. Needs provider access.
- Floor-plan heatmap: wifi-heatmapper (MIT), python-wifi-survey-heatmap (AGPL, idea only).
- Toolbox: subnet calc, Wake-on-LAN, whois/ASN, port and OUI lookup.

## Not doable without admin / not compatible
- Packet capture: /dev/bpf* is root-only (tested). LLDP/CDP switch-port discovery depends on it.
- Other clients' RF: needs monitor-mode hardware.
- Bundling nmap / Wireshark / NetAlertX / Angry IP code: licence clash with MIT.

## UI rule
Popover stays simple; new tools go in a separate Toolbox window with tabs. Background checks run in the engine at
zero LLM cost. Voice + Hermes skill + daily digest learn each tool.
