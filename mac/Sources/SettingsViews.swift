// PacketPup - settings window and first-run onboarding. Everything personal lives here, not in code. MIT licence.

import Combine
import ServiceManagement
import SwiftUI

final class SettingsStore: ObservableObject {
    @Published var petName = "Scout"
    @Published var speciesID = "dog"
    @Published var ownerName = ""
    @Published var siteName = "My network"
    @Published var providerName = "your IT provider"
    @Published var wander = true
    @Published var notifications = true
    @Published var voiceAlerts = true
    @Published var quietFrom = "22:00"
    @Published var quietTo = "07:00"
    @Published var rateLimit = 15
    @Published var newDeviceAlerts = true
    @Published var dailySpeedTest = false
    @Published var speedHour = 3
    @Published var locale = "en-US"
    @Published var brainProvider = "auto" {
        didSet {
            guard oldValue != brainProvider, !loading else { return }
            apiKey = Brain.key(for: brainProvider)
            model = ""
            brainStatus = ""
        }
    }
    private var loading = false
    @Published var baseURL = "http://localhost:11434/v1"
    @Published var model = ""
    @Published var apiKey = ""
    @Published var brainStatus = ""
    @Published var launchAtLogin = false

    private var autosave: AnyCancellable?
    private var lastSaved = ""
    var onSaved: (() -> Void)?

    init() {
        reload()
        // Save every change straight away (debounced), not only when the window closes:
        // quitting with Settings open used to lose the changes.
        autosave = objectWillChange
            .debounce(for: .milliseconds(400), scheduler: RunLoop.main)
            .sink { [weak self] _ in self?.save() }
    }

    func reload() {
        defer { lastSaved = snapshot() }
        let c = Config.load()
        petName = c["pet_name"] as? String ?? petName
        speciesID = c["pet_species"] as? String ?? speciesID
        ownerName = c["owner_name"] as? String ?? ""
        siteName = c["site_name"] as? String ?? siteName
        providerName = c["provider_name"] as? String ?? providerName
        wander = c["wander"] as? Bool ?? true
        notifications = c["notifications"] as? Bool ?? true
        locale = c["speech_locale"] as? String ?? locale
        let v = c["voice"] as? [String: Any] ?? [:]
        voiceAlerts = v["alerts"] as? Bool ?? true
        if let q = v["quiet_hours"] as? [String], q.count == 2 { quietFrom = q[0]; quietTo = q[1] }
        rateLimit = v["rate_limit_min"] as? Int ?? 15
        newDeviceAlerts = (c["devices"] as? [String: Any])?["alert_new"] as? Bool ?? true
        let sp = c["speedtest"] as? [String: Any] ?? [:]
        dailySpeedTest = sp["auto_daily"] as? Bool ?? false
        speedHour = sp["hour"] as? Int ?? 3
        let b = c["brain"] as? [String: Any] ?? [:]
        loading = true
        var bp = b["provider"] as? String ?? "auto"
        baseURL = b["base_url"] as? String ?? baseURL
        if bp == "openai", !baseURL.isEmpty, !baseURL.contains("api.openai.com") { bp = "custom" }  // 1.0 settings
        brainProvider = bp
        loading = false
        model = b["model"] as? String ?? ""
        apiKey = Brain.key(for: bp)
        launchAtLogin = SMAppService.mainApp.status == .enabled
    }

    private func values() -> [String: Any] {
        [
            "pet_name": petName.isEmpty ? "Scout" : petName, "pet_species": speciesID, "owner_name": ownerName,
            "site_name": siteName.isEmpty ? "My network" : siteName,
            "provider_name": providerName.isEmpty ? "your IT provider" : providerName,
            "wander": wander, "notifications": notifications, "speech_locale": locale,
            "voice": ["alerts": voiceAlerts, "quiet_hours": [quietFrom, quietTo], "rate_limit_min": rateLimit],
            "devices": ["alert_new": newDeviceAlerts],
            "speedtest": ["auto_daily": dailySpeedTest, "hour": speedHour],
            "brain": ["provider": brainProvider, "base_url": baseURL, "model": model],
        ]
    }

    private func snapshot() -> String {
        let d = (try? JSONSerialization.data(withJSONObject: values(), options: [.sortedKeys])) ?? Data()
        return String(decoding: d, as: UTF8.self) + "|" + brainProvider + "|" + apiKey
    }

    func save() {
        let snap = snapshot()
        guard snap != lastSaved else { return }   // nothing changed: no write
        lastSaved = snap
        Config.update(values())
        if !["none", "auto", "hermes"].contains(brainProvider) { Keychain.set(Brain.account(brainProvider), apiKey) }
        onSaved?()
    }

    func setLaunchAtLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {}
        launchAtLogin = SMAppService.mainApp.status == .enabled
        Config.update(["launch_at_login": launchAtLogin])
    }

    func testBrain() {
        save()
        brainStatus = "Testing with a real question…"
        runEngine(["brain-test"]) { out in
            if let j = lastJSON(out) {
                self.brainStatus = ((j["ready"] as? Bool) == true ? "✅ " : "⚠️ ") + ((j["why"] as? String) ?? "")
            } else {
                self.brainStatus = "⚠️ Engine did not answer."
            }
        }
    }
}

struct SpeciesPicker: View {
    @Binding var selection: String
    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(52), spacing: 6), count: 5), spacing: 6) {
            ForEach(allSpecies, id: \.id) { sp in
                Button { selection = sp.id } label: {
                    VStack(spacing: 1) {
                        Text(sp.rest).font(.system(size: 26))
                        Text(sp.title).font(.system(size: 9))
                    }
                    .frame(width: 52, height: 50)
                    .background(RoundedRectangle(cornerRadius: 8)
                        .stroke(selection == sp.id ? Color.accentColor : Color.clear, lineWidth: 2)
                        .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.05))))
                }
                .buttonStyle(.plain)
            }
        }
    }
}

struct SettingsView: View {
    @ObservedObject var st: SettingsStore
    var openData: () -> Void = {}
    var exportCSV: () -> Void = {}
    var resetData: () -> Void = {}
    var installHermesSkill: () -> Void = {}
    var locationStatus: () -> String = { "" }
    var requestLocation: () -> Void = {}

    var body: some View {
        TabView {
            Form {
                TextField("Pet name", text: $st.petName)
                LabeledContent("Pet") { SpeciesPicker(selection: $st.speciesID) }
                TextField("Your name (optional)", text: $st.ownerName)
                TextField("Site name", text: $st.siteName, prompt: Text("Home, Office, School…"))
                TextField("Who runs your network", text: $st.providerName, prompt: Text("ISP, IT team, MSP…"))
                Toggle("Let the pet wander along the screen when all is calm", isOn: $st.wander)
                Toggle("Open at login", isOn: Binding(get: { st.launchAtLogin }, set: { st.setLaunchAtLogin($0) }))
                Picker("Speech language", selection: $st.locale) {
                    ForEach(["en-US", "en-GB", "en-IN", "en-AU", "en-CA", "en-NZ", "en-IE", "en-ZA"], id: \.self) { Text($0) }
                }
                LabeledContent("Location") {
                    HStack { Text(locationStatus()).font(.caption); Button("Ask again", action: requestLocation) }
                }
                Text("Talk shortcut: Option+Command+T, or press and hold the pet.").font(.caption).foregroundColor(.secondary)
            }
            .padding()
            .tabItem { Text("General") }

            Form {
                Toggle("Speak alerts when the network is sick or down", isOn: $st.voiceAlerts)
                HStack {
                    TextField("Quiet from", text: $st.quietFrom).frame(width: 140)
                    TextField("to", text: $st.quietTo).frame(width: 100)
                }
                Stepper("Repeat the same alert at most every \(st.rateLimit) min", value: $st.rateLimit, in: 5...120, step: 5)
                Toggle("Desktop notifications", isOn: $st.notifications)
                Toggle("Notify when a new device appears on the network", isOn: $st.newDeviceAlerts)
                Toggle("Run a speed test every day (uses roughly 100 to 500 MB)", isOn: $st.dailySpeedTest)
                if st.dailySpeedTest { Stepper("at \(st.speedHour):00", value: $st.speedHour, in: 0...23) }
            }
            .padding()
            .tabItem { Text("Alerts") }

            Form {
                Picker("AI brain", selection: $st.brainProvider) {
                    Text("Off: local rules only").tag("none")
                    Text("Automatic (Hermes or a local model if found)").tag("auto")
                    Divider()
                    Text("Google Gemini (free key)").tag("gemini")
                    Text("ChatGPT (OpenAI)").tag("openai")
                    Text("Claude (Anthropic)").tag("anthropic")
                    Text("OpenRouter (one key, many models)").tag("openrouter")
                    Divider()
                    Text("Local model with Ollama (free, offline)").tag("ollama")
                    Text("Hermes Agent").tag("hermes")
                    Text("Custom OpenAI-compatible server").tag("custom")
                }
                if let c = Brain.cloud[st.brainProvider] {
                    HStack {
                        SecureField("\(c.name) API key", text: $st.apiKey)
                        Button("Get a key…") { if let u = URL(string: c.keyURL) { NSWorkspace.shared.open(u) } }
                    }
                    Text(c.howTo).font(.caption).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
                    TextField("Model", text: $st.model, prompt: Text("Automatic (recommended)"))
                } else if st.brainProvider == "ollama" {
                    HStack {
                        TextField("Model", text: $st.model, prompt: Text("Automatic: first installed model"))
                        Button("Get Ollama…") { NSWorkspace.shared.open(URL(string: "https://ollama.com/download")!) }
                    }
                    Text("Install Ollama, then in Terminal run: ollama pull llama3.2  (about 2 GB). Answers work with no internet.")
                        .font(.caption).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
                } else if st.brainProvider == "custom" {
                    TextField("Base URL", text: $st.baseURL, prompt: Text("http://localhost:1234/v1"))
                    TextField("Model", text: $st.model)
                    SecureField("API key (empty for local servers)", text: $st.apiKey)
                }
                if st.brainProvider != "none" {
                    HStack {
                        Button("Save and test", action: st.testBrain)
                        Text(st.brainStatus).font(.caption).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Text("The pet diagnoses everything without AI. A brain only adds free-form answers. "
                     + "Chat subscriptions (ChatGPT Plus, Claude Pro, Gemini app) cannot be used by other apps, so cloud brains need an API key. "
                     + "Your key stays in this Mac's Keychain and is sent only to the company you picked.")
                    .font(.caption).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
                if st.brainProvider == "hermes" || st.brainProvider == "auto" {
                    Button("Install Hermes skill", action: installHermesSkill)
                }
            }
            .padding()
            .tabItem { Text("Brain") }

            Form {
                LabeledContent("Data folder") { Button("Open", action: openData) }
                LabeledContent("Telemetry") { Button("Export last 7 days as CSV", action: exportCSV) }
                LabeledContent("Reset") { Button("Erase all data…", role: .destructive, action: resetData) }
                Text("All data stays on this Mac. Nothing is uploaded except questions you send to a cloud AI brain you chose, "
                     + "and Apple's speed test when you run one.")
                    .font(.caption).foregroundColor(.secondary)
            }
            .padding()
            .tabItem { Text("Data") }

            VStack(alignment: .leading, spacing: 8) {
                Text("\(appName) \(appVersion)").font(.title2.bold())
                Text("A desktop pet that watches your Wi-Fi, explains problems in plain words, and keeps the evidence.")
                Text("MIT licence. Uses Apple CoreWLAN, Speech and networkQuality; Python runtime from python-build-standalone.")
                    .font(.caption).foregroundColor(.secondary)
                Spacer()
            }
            .padding()
            .tabItem { Text("About") }
        }
        .frame(width: 580, height: 560)
        .onDisappear { st.save() }
    }
}

struct OnboardingView: View {
    @ObservedObject var st: SettingsStore
    var locationStatus: () -> String
    var requestLocation: () -> Void
    var requestNotifications: () -> Void
    var done: () -> Void
    @State private var locText = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                Text(species(st.speciesID).rest).font(.system(size: 54))
                VStack(alignment: .leading) {
                    Text("Meet your network pet").font(.title.bold())
                    Text("It watches your Wi-Fi quietly, speaks up only when something breaks, and tells you why.")
                        .foregroundColor(.secondary)
                }
            }
            Group {
                Text("1. Choose your pet").font(.headline)
                SpeciesPicker(selection: $st.speciesID)
                HStack {
                    TextField("Pet name", text: $st.petName)
                    TextField("Your name (optional)", text: $st.ownerName)
                }
                Text("2. Where is this?").font(.headline)
                HStack {
                    TextField("Site name", text: $st.siteName, prompt: Text("Home, Office, School…"))
                    TextField("Who runs the network", text: $st.providerName, prompt: Text("ISP, IT team, MSP…"))
                }
            }
            Text("3. Permissions").font(.headline)
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Button("Allow Location", action: { requestLocation(); refresh() })
                    Text(locText.isEmpty ? locationStatus() : locText).font(.caption)
                }
                Text("macOS hides Wi-Fi access point IDs unless Location is allowed. Your location is never stored or sent.")
                    .font(.caption).foregroundColor(.secondary)
                Button("Allow notifications", action: requestNotifications)
                Text("Microphone and Speech Recognition are asked the first time you hold the pet to talk.")
                    .font(.caption).foregroundColor(.secondary)
            }
            Text("4. AI brain (optional)").font(.headline)
            Text("Everything works without AI. To ask free-form questions later, add a Gemini, ChatGPT, Claude or OpenRouter key "
                 + "in Settings > Brain. Gemini's key is free with a Google account.")
                .font(.caption).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
            Text("Tip: click the pet for the dashboard, hold it to talk, double-click to pat it.")
                .font(.callout)
            HStack {
                Spacer()
                Button("Start") { st.save(); done() }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 560)
        .onAppear(perform: refresh)
    }

    func refresh() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { locText = locationStatus() }
    }
}
