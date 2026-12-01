// PacketPup - background services: engine supervisor, desktop notifications (Sniffnet idea), global hotkey. MIT licence.

import Carbon
import Foundation
import UserNotifications

/// Runs engine/daemon.py as a child process and restarts it if it dies. Children inherit the app's
/// privacy permissions (Local Network), so no separate launchd agent is needed.
final class EngineSupervisor {
    private var process: Process?
    private var stopping = false
    private var restarts: [Date] = []
    var onStatus: ((String) -> Void)?

    func start() {
        stopping = false
        launch()
    }

    private func launch() {
        guard !stopping else { return }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: Paths.python)
        p.arguments = [Paths.engine.appendingPathComponent("daemon.py").path]
        var env = engineEnvironment()
        env["PUP_PARENT_PID"] = String(getpid())  // engine exits by itself if this app disappears
        p.environment = env
        p.currentDirectoryURL = Paths.home
        let log = Paths.data.appendingPathComponent("engine.log")
        if !FileManager.default.fileExists(atPath: log.path) { FileManager.default.createFile(atPath: log.path, contents: nil) }
        if let h = try? FileHandle(forWritingTo: log) {
            h.seekToEndOfFile()
            p.standardOutput = h
            p.standardError = h
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.died() }
        }
        do {
            try p.run()
            process = p
            onStatus?("running")
        } catch {
            onStatus?("failed: \(error.localizedDescription)")
        }
    }

    private func died() {
        guard !stopping else { return }
        restarts = restarts.filter { Date().timeIntervalSince($0) < 300 } + [Date()]
        let wait: Double = restarts.count > 5 ? 60 : 5
        onStatus?("restarting in \(Int(wait)) s")
        DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in self?.launch() }
    }

    func stop() {
        stopping = true
        process?.terminate()
    }

    var running: Bool { process?.isRunning == true }
}

/// Tails data/notify.jsonl (written by the engine) and shows desktop notifications.
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    private var offset: UInt64 = 0
    private var timer: Timer?
    var onAchievement: ((String) -> Void)?

    func start() {
        UNUserNotificationCenter.current().delegate = self
        if let a = try? FileManager.default.attributesOfItem(atPath: Paths.notify.path), let s = a[.size] as? UInt64 { offset = s }
        timer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in self?.poll() }
    }

    func requestPermission() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    private func poll() {
        guard let h = try? FileHandle(forReadingFrom: Paths.notify) else { return }
        defer { try? h.close() }
        let end = h.seekToEndOfFile()
        if end < offset { offset = 0 }  // file rotated
        guard end > offset else { return }
        h.seek(toFileOffset: offset)
        let data = h.readDataToEndOfFile()
        offset = end
        guard let text = String(data: data, encoding: .utf8) else { return }
        for line in text.split(separator: "\n") {
            guard let d = line.data(using: .utf8), let j = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else { continue }
            let title = j["title"] as? String ?? appName, body = j["body"] as? String ?? ""
            if (j["kind"] as? String) == "achievement" { onAchievement?("\(title). \(body)") }
            guard Config.bool("notifications", true) else { continue }
            let c = UNMutableNotificationContent()
            c.title = title
            c.body = body
            if (j["kind"] as? String) == "critical" { c.sound = .default }
            UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil))
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }
}

/// Global hotkey (Carbon; needs no Accessibility permission). Default Option+Command+T.
var hotKeyAction: (() -> Void)?

final class HotKey {
    private var ref: EventHotKeyRef?

    init(keyCode: UInt32 = UInt32(kVK_ANSI_T), modifiers: UInt32 = UInt32(cmdKey | optionKey)) {
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, _, _ -> OSStatus in
            DispatchQueue.main.async { hotKeyAction?() }
            return noErr
        }, 1, &spec, nil, nil)
        let id = EventHotKeyID(signature: OSType(0x5055_5050), id: 1)  // 'PUPP'
        RegisterEventHotKey(keyCode, modifiers, id, GetApplicationEventTarget(), 0, &ref)
    }
}
