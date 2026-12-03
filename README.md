# PacketPup 🐶📡

**A desktop pet that watches your Wi-Fi, tells you in plain words why it is slow, and keeps the evidence.**

PacketPup sits on your Mac's desktop. It sleeps while your network is healthy, paces when your Wi-Fi is weak,
looks sick when the router is struggling and flashes red when the internet is down. Ask it "why did it just drop?"
and it tells you the exact second and the layer that failed: Wi-Fi, local network, DNS, or your internet provider.

Everything runs on your Mac. No account, no cloud, no tracking. An AI brain is optional.

![IT guy](docs/screenshots/it_guy.png)

![moods](docs/screenshots/moods.png)

## Features

| | |
|---|---|
| **IT guy character** | A hand-animated technician (vector, no assets): sips coffee and checks his phone when all is well, jumps when something breaks, paces and scratches his head while he investigates, gets the "aha" bulb, sits at his desk to write the report, sends it, waits, gets visibly frustrated if it drags on, and celebrates when it's fixed. Or pick one of 10 animals |
| **Problem reports by email** | When a serious problem lasts (10 min by default) the pet writes an email with the time, place and measurements. You review and send it, it opens in your Mail app, or it goes out automatically (Gmail, Outlook, iCloud, Yahoo, Zoho or any SMTP server). Sends a "resolved" follow-up. One report per problem, at most 4 a day |
| **Living status** | 5 moods (calm, sniffing, agitated, sick, critical), 10 pets to choose from, wanders along your screen when all is well; walking speed follows your network speed |
| **Talk to it** | Hold the pet (or press ⌥⌘T) and ask. On-device speech recognition; answers out loud. It never listens to itself |
| **Dashboard** | Click the pet: live signal and delay charts, health tiles, one-tap actions, a typed "Ask" box |
| **Real diagnosis** | Sticky client, weak signal, 2.4 GHz channel overlap, co-channel contention, gateway loss vs range, DNS stalls, ISP outages |
| **Why did it drop?** | Pinpoints the second and the layer from local telemetry (every 15 s) |
| **Room mapping** | "I am in the kitchen, scan here" saves a Wi-Fi fingerprint; it then knows where you are and spots weak rooms |
| **Access points** | Groups the many network IDs one access point broadcasts into one physical AP; counts APs per building |
| **Speed test** | Apple's built-in responsiveness test (download, upload, RPM) on demand or daily |
| **Devices** | Lists devices announcing themselves on your network (AirPlay, printers, TVs, smart home) and notifies on new ones |
| **Provider tickets** | Drafts an evidence-backed ticket for your ISP or IT team, then verifies their fix with before/after numbers |
| **Report** | One-page HTML coverage report: rooms, worst hours, speed tests, recent problems. CSV export |
| **Levels and achievements** | Your pet levels up as you map rooms, tag access points and keep the network healthy |
| **Notifications** | Desktop alerts for outages, recovery, new devices and achievements. Quiet hours built in |
| **Optional AI brain** | Google Gemini (free key), ChatGPT, Claude or OpenRouter with your API key; Ollama for offline answers; Hermes Agent; any OpenAI-compatible server |

## Install

1. Download `PacketPup-x.y.z.dmg` from [Releases](https://github.com/keerthivinod/packetpup/releases).
2. Open it and drag **PacketPup** into **Applications**.
3. Open PacketPup from Applications. If macOS says it cannot verify the developer, open
   **System Settings > Privacy & Security**, scroll down and click **Open Anyway**. (This appears because the
   app is not notarized yet. It is open source; you can build it yourself, below.)
4. Follow the welcome window: pick a pet, name your site, and allow **Location**.
   macOS hides Wi-Fi access point IDs from every app without Location permission. PacketPup never stores or sends your location.

Requires macOS 13 Ventura or newer. Apple Silicon and Intel.

## Using it

| Do this | To |
|---|---|
| Click the pet | Open the dashboard |
| Hold the pet, talk, release | Ask a question |
| Double-click | Pat it (it likes that) |
| Drag | Move it |
| Right-click, or the menu bar icon | Every action and Settings |

Things you can say: *"How is the network?"* · *"Why did it just drop?"* · *"I am in the living room, scan here"* ·
*"I am under an access point in block A"* · *"Block A has four access points"* · *"Run a speed test"* ·
*"What's on my network?"* · *"Start walk test"* · *"Open the report"* · *"How am I doing?"* · *"Mute"*

## The AI brain (optional)

Without a brain, PacketPup still diagnoses everything with local rules. A brain adds free-form answers.
Settings > Brain:

- **Google Gemini, ChatGPT (OpenAI), Claude (Anthropic), OpenRouter**: pick one, click **Get a key**, paste it,
  **Save and test**. PacketPup picks a fast, cheap model automatically and falls back to the next one if a model is
  overloaded. Gemini's key is free for light use. Chat subscriptions (ChatGPT Plus, Claude Pro) are not usable by
  other apps; those need an API key. Each provider's key is stored separately in your macOS Keychain.
- **Local model (Ollama)**: free, private, works with the internet down.
- **Automatic**: Hermes Agent if installed, else a running Ollama.
- **Custom**: any OpenAI-compatible server (LM Studio, a company gateway): base URL, model, optional key.

## Privacy

See [PRIVACY.md](PRIVACY.md). Short version: telemetry stays in `~/Library/Application Support/PacketPup`.
Nothing is uploaded unless you choose a cloud AI brain (then only your question and a short status summary) or run
Apple's speed test.

## Build from source

```bash
git clone https://github.com/keerthivinod/packetpup && cd packetpup
packaging/build_app.sh --universal   # downloads a trimmed Python runtime, compiles Swift, assembles build/PacketPup.app
packaging/make_dmg.sh                # dist/PacketPup-<version>.dmg
```

Needs Xcode or the Command Line Tools (Swift 5.9+). Notarized builds: `packaging/notarize.sh` (needs an Apple Developer ID).

The engine (`engine/`) is standard-library Python and also runs from the terminal:
`PUP_HOME=/tmp/pup python3 engine/cli.py status`. Windows support in the engine is experimental (no pet window yet).

## Project layout

```
engine/      Python engine: sensors, diagnosis, CLI (stdlib only)
mac/Sources  Swift app: pet, dashboard, settings, voice, Wi-Fi sensor
packaging/   build, DMG, notarization, icon
hermes-skill Hermes Agent skill
docs/        install notes, screenshots
```

## Credits

Ideas (no code copied) from [RunCat](https://github.com/HAOGRE/RunCatClassic), Shimeji and Desktop Goose,
[AgentPet](https://github.com/ntd4996/agentpet), [Stats](https://github.com/exelban/stats),
[Sniffnet](https://github.com/GyulyVGC/sniffnet), [wifi-heatmapper](https://github.com/hnykda/wifi-heatmapper) and
[gping](https://github.com/orf/gping). See [CREDITS.md](CREDITS.md).

MIT licence.
