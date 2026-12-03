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
    // problem reports by email
    @Published var emailEnabled = false
    @Published var emailMode = "approve"
    @Published var emailMethod = "mailapp"
    @Published var emailTo = ""
    @Published var emailCc = ""
    @Published var emailFromName = ""
    @Published var smtpPreset = "gmail"
    @Published var smtpHost = ""
    @Published var smtpPort = 587
    @Published var smtpUser = ""
    @Published var smtpPassword = ""
    @Published var emailMinMinutes = 10
    @Published var emailRecovery = true
    @Published var emailStatus = ""
    var onMailPasswordChanged: (() -> Void)?
    private var savedMailPassword = ""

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
        let e = c["email"] as? [String: Any] ?? [:]
        emailEnabled = e["enabled"] as? Bool ?? false
        emailMode = e["mode"] as? String ?? "approve"
        emailMethod = e["method"] as? String ?? "mailapp"
        emailTo = e["to"] as? String ?? ""
        emailCc = e["cc"] as? String ?? ""
        emailFromName = e["from_name"] as? String ?? ""
        smtpPreset = e["smtp_preset"] as? String ?? "gmail"
        smtpHost = e["smtp_host"] as? String ?? ""
        smtpPort = e["smtp_port"] as? Int ?? 587
        smtpUser = e["smtp_user"] as? String ?? ""
        emailMinMinutes = e["min_minutes"] as? Int ?? 10
        emailRecovery = e["send_recovery"] as? Bool ?? true
        smtpPassword = Keychain.get("smtp_password") ?? ""
        savedMailPassword = smtpPassword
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
            "email": ["enabled": emailEnabled, "mode": emailMethod == "smtp" ? emailMode : "approve", "method": emailMethod,
                      "to": emailTo, "cc": emailCc, "from_name": emailFromName, "smtp_preset": smtpPreset,
                      "smtp_host": smtpHost, "smtp_port": smtpPort, "smtp_user": smtpUser,
                      "min_minutes": emailMinMinutes, "send_recovery": emailRecovery],
        ]
    }

    private func snapshot() -> String {
        let d = (try? JSONSerialization.data(withJSONObject: values(), options: [.sortedKeys])) ?? Data()
        return String(decoding: d, as: UTF8.self) + "|" + brainProvider + "|" + apiKey + "|" + smtpPassword
    }

    func save() {
        let snap = snapshot()
        guard snap != lastSaved else { return }   // nothing changed: no write
        lastSaved = snap
        Config.update(values())
        if !["none", "auto", "hermes"].contains(brainProvider) { Keychain.set(Brain.account(brainProvider), apiKey) }
        if smtpPassword != savedMailPassword {
            Keychain.set("smtp_password", smtpPassword)
            savedMailPassword = smtpPassword
            onMailPasswordChanged?()      // the background engine needs it for automatic sending
        }
        onSaved?()
    }

    func setLaunchAtLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {}
        launchAtLogin = SMAppService.mainApp.status == .enabled
        Config.update(["launch_at_login": launchAtLogin])
    }

    func testEmail() {
        save()
        emailStatus = "Sending a test email…"
        runEngine(["email", "test", "--json"]) { out in
            if let j = lastJSON(out) {
                self.emailStatus = ((j["ok"] as? Bool) == true ? "✅ " : "⚠️ ") + ((j["speak"] as? String) ?? "")
            } else {
                self.emailStatus = "⚠️ Engine did not answer."
            }
        }
    }

    func previewEmail() {
        save()
        runEngine(["email", "preview", "--json"]) { out in
            guard let j = lastJSON(out) else { return }
            openMailDraft(to: self.emailTo, cc: self.emailCc, subject: (j["subject"] as? String) ?? "", body: (j["body"] as? String) ?? "")
        }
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

func mailHelp(_ preset: String) -> String {
    switch preset {
    case "gmail": return "Google needs an App Password: Google Account > Security > 2-Step Verification > App passwords. Your normal password will not work."
    case "outlook": return "Use your Microsoft password or an app password. Some company accounts block this; then choose \"From my Mail app\"."
    case "icloud": return "Create an app-specific password at account.apple.com > Sign-In and Security."
    case "yahoo": return "Create an app password in Yahoo Account Security."
    case "zoho": return "Use an application-specific password from Zoho Accounts > Security."
    default: return "Ask your email provider for the SMTP server name. Port 587 (STARTTLS) or 465 (SSL)."
    }
}

/// Opens a ready-to-send email in the user's default mail app. No password needed; the user presses Send.
func openMailDraft(to: String, cc: String, subject: String, body: String) {
    var c = URLComponents()
    c.scheme = "mailto"
    c.path = to.replacingOccurrences(of: " ", with: "")
    var q = [URLQueryItem(name: "subject", value: subject), URLQueryItem(name: "body", value: body)]
    if !cc.isEmpty { q.append(URLQueryItem(name: "cc", value: cc.replacingOccurrences(of: " ", with: ""))) }
    c.queryItems = q
    if let u = c.url { NSWorkspace.shared.open(u) }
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
                Toggle("Email a problem report when the network breaks", isOn: $st.emailEnabled)
                Group {
                    TextField("Send to", text: $st.emailTo, prompt: Text("helpdesk@yourprovider.com"))
                    TextField("Cc (optional)", text: $st.emailCc, prompt: Text("you@example.com"))
                    Stepper("Wait \(st.emailMinMinutes) min before reporting", value: $st.emailMinMinutes, in: 2...120)
                    Toggle("Send a short \"resolved\" email when it's fixed", isOn: $st.emailRecovery)
                    Picker("Send it", selection: $st.emailMethod) {
                        Text("From my Mail app (I press Send, no password)").tag("mailapp")
                        Text("Directly (Gmail, Outlook, iCloud, Yahoo, Zoho, other)").tag("smtp")
                    }
                    if st.emailMethod == "smtp" {
                        Picker("When", selection: $st.emailMode) {
                            Text("Ask me first (recommended)").tag("approve")
                            Text("Automatic for outages, ask for the rest").tag("auto_critical")
                            Text("Always automatic").tag("auto")
                        }
                        Picker("Mail service", selection: $st.smtpPreset) {
                            Text("Gmail / Google Workspace").tag("gmail")
                            Text("Outlook / Microsoft 365").tag("outlook")
                            Text("iCloud Mail").tag("icloud")
                            Text("Yahoo Mail").tag("yahoo")
                            Text("Zoho Mail").tag("zoho")
                            Text("Other server").tag("custom")
                        }
                        if st.smtpPreset == "custom" {
                            HStack {
                                TextField("Server", text: $st.smtpHost, prompt: Text("smtp.example.com"))
                                TextField("Port", value: $st.smtpPort, format: .number.grouping(.never)).frame(width: 60)
                            }
                        }
                        TextField("Your email address", text: $st.smtpUser, prompt: Text("you@example.com"))
                        SecureField("App password (stored in your Keychain)", text: $st.smtpPassword)
                        TextField("Sender name (optional)", text: $st.emailFromName, prompt: Text(st.petName))
                        Text(mailHelp(st.smtpPreset)).font(.caption).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    HStack {
                        Button("Preview a report", action: st.previewEmail)
                        if st.emailMethod == "smtp" { Button("Send a test email", action: st.testEmail) }
                        Text(st.emailStatus).font(.caption).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .disabled(!st.emailEnabled)
                Text("The report has the time, place, signal, router and internet measurements, so whoever looks after the network "
                     + "can act without asking questions. At most one report per problem, and never more than 4 a day.")
                    .font(.caption).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            .padding()
            .tabItem { Text("Email") }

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
        .frame(width: 600, height: 600)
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
