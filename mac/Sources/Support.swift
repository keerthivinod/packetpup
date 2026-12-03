// PacketPup - shared plumbing: paths, config, engine runner, keychain, voice output (half-duplex).
// MIT licence.

import AppKit
import Foundation
import Security

let appName = "PacketPup"
let appVersion = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "1.0.0"

// MARK: - Paths

enum Paths {
    /// User data: ~/Library/Application Support/PacketPup (override with PUP_HOME).
    static let home: URL = {
        if let h = ProcessInfo.processInfo.environment["PUP_HOME"], !h.isEmpty { return URL(fileURLWithPath: h) }
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return base.appendingPathComponent(appName)
    }()
    static let data = home.appendingPathComponent("data")
    static let memory = home.appendingPathComponent("memory")
    static let config = home.appendingPathComponent("config.json")
    static let state = data.appendingPathComponent("pet_state.json")
    static let live = data.appendingPathComponent("wifi_live.json")
    static let history = data.appendingPathComponent("history.json")
    static let notify = data.appendingPathComponent("notify.jsonl")
    static let scanRequest = data.appendingPathComponent("scan_request")
    static let walk = data.appendingPathComponent("walk_mode.json")
    static let mute = data.appendingPathComponent("mute")
    static let listening = data.appendingPathComponent("listening")
    static let sayPid = data.appendingPathComponent("say.pid")

    /// Engine (Python) shipped inside the app; in a dev build fall back to <repo>/engine.
    static let engine: URL = {
        let bundled = Bundle.main.resourceURL!.appendingPathComponent("engine")
        if FileManager.default.fileExists(atPath: bundled.appendingPathComponent("cli.py").path) { return bundled }
        let repo = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("engine")
        return repo
    }()

    /// Bundled Python runtime (python-build-standalone), per CPU architecture.
    static let python: String = {
        #if arch(arm64)
        let arch = "arm64"
        #else
        let arch = "x86_64"
        #endif
        let fm = FileManager.default
        for p in [Bundle.main.resourceURL!.appendingPathComponent("python-\(arch)/bin/python3").path,
                  Bundle.main.resourceURL!.appendingPathComponent("python/bin/python3").path,
                  "/opt/homebrew/bin/python3.11", "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        where fm.isExecutableFile(atPath: p) {
            return p
        }
        return "/usr/bin/python3"
    }()

    static func ensure() {
        for d in [home, data, memory] { try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true) }
    }
}

// MARK: - JSON + config

func readJSON(_ url: URL) -> [String: Any]? {
    guard let d = try? Data(contentsOf: url) else { return nil }
    return (try? JSONSerialization.jsonObject(with: d)) as? [String: Any]
}

func writeJSON(_ obj: [String: Any], _ url: URL) {
    guard let d = try? JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys]) else { return }
    let tmp = url.appendingPathExtension("tmp")
    do {
        try d.write(to: tmp)
        rename(tmp.path, url.path)
    } catch {}
}

enum Config {
    static func load() -> [String: Any] { readJSON(Paths.config) ?? [:] }

    static func string(_ key: String, _ def: String = "") -> String { (load()[key] as? String) ?? def }

    static func bool(_ key: String, _ def: Bool) -> Bool { (load()[key] as? Bool) ?? def }

    static func section(_ key: String) -> [String: Any] { (load()[key] as? [String: Any]) ?? [:] }

    /// Merge top-level keys (and one level of nested dicts) into config.json. The engine reloads it every minute.
    static func update(_ changes: [String: Any]) {
        var c = load()
        for (k, v) in changes {
            if let nv = v as? [String: Any], var old = c[k] as? [String: Any] {
                for (k2, v2) in nv { old[k2] = v2 }
                c[k] = old
            } else {
                c[k] = v
            }
        }
        writeJSON(c, Paths.config)
    }
}

// MARK: - Keychain (API key for an optional cloud AI brain)

enum Keychain {
    static let service = appName

    static func get(_ account: String) -> String? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account, kSecReturnData as String: true,
                                kSecMatchLimit as String: kSecMatchLimitOne]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    static func set(_ account: String, _ value: String) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                   kSecAttrAccount as String: account]
        SecItemDelete(base as CFDictionary)
        guard !value.isEmpty else { return }
        var add = base
        add[kSecValueData as String] = Data(value.utf8)
        SecItemAdd(add as CFDictionary, nil)
    }
}

// MARK: - AI brain choices (all optional: the pet diagnoses everything without one)

enum Brain {
    struct Cloud { let name: String; let keyURL: String; let howTo: String }
    static let cloud: [String: Cloud] = [
        "gemini": Cloud(name: "Google Gemini", keyURL: "https://aistudio.google.com/apikey",
                        howTo: "Sign in with your Google account, click Create API key, paste it here. Free for light use."),
        "openai": Cloud(name: "ChatGPT (OpenAI)", keyURL: "https://platform.openai.com/api-keys",
                        howTo: "Sign in, create a key and add a few dollars of credit. A ChatGPT Plus plan does not include API use."),
        "anthropic": Cloud(name: "Claude (Anthropic)", keyURL: "https://console.anthropic.com/settings/keys",
                           howTo: "Sign in, create a key and add a few dollars of credit. A Claude Pro plan does not include API use."),
        "openrouter": Cloud(name: "OpenRouter", keyURL: "https://openrouter.ai/keys",
                            howTo: "Sign in (Google sign-in works), create a key, add credit. One key reaches Gemini, GPT, Claude and more."),
    ]
    static func account(_ provider: String) -> String { "brain_api_key." + provider }
    /// Each provider keeps its own key, so switching providers never sends one company's key to another.
    static func key(for provider: String) -> String {
        if let k = Keychain.get(account(provider)), !k.isEmpty { return k }
        if provider == "custom", let k = Keychain.get("brain_api_key") { return k }   // key saved by version 1.0 settings
        return ""
    }
}

// MARK: - Engine runner

func engineEnvironment() -> [String: String] {
    var env = ProcessInfo.processInfo.environment
    let h = NSHomeDirectory()
    let extra = ["/opt/homebrew/bin", "/usr/local/bin", h + "/.local/bin", h + "/.hermes/hermes-agent/.hermes/bin"]
    env["PATH"] = (extra + [env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"]).joined(separator: ":")
    env["PUP_HOME"] = Paths.home.path
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    let bp = ((Config.load()["brain"] as? [String: Any])?["provider"] as? String) ?? "auto"
    let k = Brain.key(for: bp)
    if !k.isEmpty { env["PUP_API_KEY"] = k } else { env.removeValue(forKey: "PUP_API_KEY") }
    if let m = Keychain.get("smtp_password"), !m.isEmpty { env["PUP_SMTP_PASSWORD"] = m } else { env.removeValue(forKey: "PUP_SMTP_PASSWORD") }
    return env
}

/// Run `cli.py <args>` off the main thread; completion gets stdout on the main thread.
func runEngine(_ args: [String], completion: @escaping (String) -> Void) {
    DispatchQueue.global(qos: .userInitiated).async {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: Paths.python)
        p.arguments = [Paths.engine.appendingPathComponent("cli.py").path] + args
        p.environment = engineEnvironment()
        p.currentDirectoryURL = Paths.home
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch {
            DispatchQueue.main.async { completion("") }
            return
        }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        let s = String(data: data, encoding: .utf8) ?? ""
        DispatchQueue.main.async { completion(s) }
    }
}

/// Last JSON object printed by the engine, if any.
func lastJSON(_ out: String) -> [String: Any]? {
    if let d = out.data(using: .utf8), let j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] { return j }
    for line in out.split(separator: "\n").reversed() {
        if let d = line.data(using: .utf8), let j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] { return j }
    }
    return nil
}

func speakText(from out: String) -> String {
    if let j = lastJSON(out), let s = j["speak"] as? String { return s }
    let t = out.trimmingCharacters(in: .whitespacesAndNewlines)
    return t.isEmpty ? "Something went wrong running my tools." : String(t.prefix(400))
}

// MARK: - Voice output with half-duplex rules (the pet must never transcribe itself)

enum Voice {
    static var process: Process?
    static var lastText = ""
    static var lastAt = Date.distantPast

    static func say(_ text: String) {
        guard !FileManager.default.fileExists(atPath: Paths.listening.path) else { return }
        process?.terminate()
        lastText = text
        lastAt = Date()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/say")
        var args: [String] = []
        if let v = Config.section("voice")["mac_voice"] as? String, !v.isEmpty { args += ["-v", v] }
        p.arguments = args + [text.replacingOccurrences(of: " / ", with: ", ")]
        try? p.run()
        process = p
    }

    private static func daemonSayPid() -> Int32? {
        guard let s = try? String(contentsOf: Paths.sayPid, encoding: .utf8),
              let pid = Int32(s.trimmingCharacters(in: .whitespacesAndNewlines)) else { return nil }
        var buf = [CChar](repeating: 0, count: 64)
        return (proc_name(pid, &buf, 64) > 0 && String(cString: buf) == "say") ? pid : nil
    }

    static var anyRunning: Bool { process?.isRunning == true || daemonSayPid() != nil }

    /// Barge-in: silence the app's and the daemon's voices immediately.
    static func stopAll() {
        if process?.isRunning == true { process?.terminate() }
        if let pid = daemonSayPid() { kill(pid, SIGTERM) }
    }

    static func setListening(_ on: Bool) {
        if on { try? "1".write(to: Paths.listening, atomically: true, encoding: .utf8) }
        else { try? FileManager.default.removeItem(at: Paths.listening) }
    }

    /// True when a transcript is mostly the pet's own last sentence picked up by the mic.
    static func isSelfEcho(_ heard: String) -> Bool {
        guard Date().timeIntervalSince(lastAt) < 30 else { return false }
        func words(_ s: String) -> [String] {
            s.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted).filter { $0.count > 2 }
        }
        let h = words(heard), said = Set(words(lastText))
        guard h.count >= 2, !said.isEmpty else { return false }
        return Double(h.filter { said.contains($0) }.count) / Double(h.count) >= 0.6
    }
}
