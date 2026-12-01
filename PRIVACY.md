# PacketPup privacy

- **Stays on your Mac:** Wi-Fi readings, access point IDs, ping and DNS timings, mapped rooms, device names, tickets,
  settings. Folder: `~/Library/Application Support/PacketPup`. Settings > Data > Erase deletes all of it.
- **Location permission** is needed only because macOS hides Wi-Fi access point IDs otherwise. PacketPup never
  reads, stores or sends your geographic location.
- **Microphone** is open only while you hold the pet (or after ⌥⌘T) and closes after you stop talking.
  Speech is recognised on-device when your Mac supports it; audio is never saved.
- **Network traffic PacketPup creates:** pings to your router and to 1.1.1.1 / 8.8.8.8, small DNS lookups,
  Bonjour listening on your local network, Apple's speed test only when you run it (or enable it daily).
- **Optional cloud AI brain:** if you configure one, your question plus a short status summary (mood, signal, delay,
  recent events) is sent to the provider you chose. Local models (Ollama, LM Studio) keep it on your Mac.
- No analytics, no telemetry to the developer, no account.
