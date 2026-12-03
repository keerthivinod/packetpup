// PacketPup - app entry: pet panel, menu bar item, dashboard popover, windows, voice routing. MIT licence.

import AppKit
import ServiceManagement
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let sensor = WiFiSensor()
    let pet = PetModel()
    let dash = DashboardModel()
    let settings = SettingsStore()
    let listener = Listener()
    let engine = EngineSupervisor()
    let notifier = Notifier()
    var hotKey: HotKey?
    var wanderer: Wanderer?
    var panel: NSPanel!
    var host: PetHostingView!
    var statusItem: NSStatusItem!
    var popover: NSPopover!
    var settingsWindow: NSWindow?
    var toolboxWindow: NSWindow?
    let toolbox = ToolboxModel()
    let pinger = LivePinger()
    var onboardingWindow: NSWindow?
    var bubbleTimer: Timer?
    var lastAlert: String?
    var lastZone = ""
    var holdToTalk = false

    // MARK: launch

    func applicationDidFinishLaunching(_ n: Notification) {
        if let id = Bundle.main.bundleIdentifier, NSRunningApplication.runningApplications(withBundleIdentifier: id).count > 1 {
            NSApp.terminate(nil)  // one pet at a time
            return
        }
        Paths.ensure()
        installSignalHandlers()
        settings.onSaved = { [weak self] in self?.applySettings() }
        settings.onMailPasswordChanged = { [weak self] in
            guard let s = self else { return }
            s.engine.stop()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { s.engine.start() }
        }   // rename / new look shows at once
        runEngine(["init"]) { [weak self] _ in
            self?.engine.start()
            // config can request login start (used by setup scripts and migrations)
            if Config.bool("launch_at_login", false) && SMAppService.mainApp.status != .enabled {
                try? SMAppService.mainApp.register()
            }
            self?.settings.reload()
            self?.applySettings()
            if !Config.bool("onboarded", false) { self?.showOnboarding() }
        }
        sensor.onAuth = { [weak self] in self?.refresh() }
        sensor.start()
        buildPanel()
        buildStatusItem()
        buildPopover()
        notifier.onAchievement = { [weak self] text in self?.showBubble("🏅 " + text, secs: 8) }
        notifier.start()
        hotKeyAction = { [weak self] in self?.toggleTalk() }
        hotKey = HotKey()
        wanderer = Wanderer(panel: panel, model: pet,
                            enabled: { Config.bool("wander", true) },
                            blocked: { [weak self] in
                                guard let s = self else { return true }
                                return s.popover.isShown || s.pet.listening || s.pet.thinking || s.host.isDragging
                            })
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.refresh() }
        refresh()
    }

    func applicationWillTerminate(_ n: Notification) {
        settings.save()  // never lose an edit, even when quitting with Settings open
        pinger.stop()
        Voice.stopAll()  // no pet, no voice: silence the app's and the engine's speech now
        engine.stop()
        Voice.setListening(false)
    }

    /// `kill`, logout and shutdown send signals that skip applicationWillTerminate; route them through it.
    var signalSources: [DispatchSourceSignal] = []
    func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler { NSApp.terminate(nil) }
            src.resume()
            signalSources.append(src)
        }
    }

    func applySettings() {
        pet.name = settings.petName
        pet.speciesID = settings.speciesID
    }

    // MARK: UI construction

    func buildPanel() {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 250, height: 300),
                        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary]
        host = PetHostingView(rootView: PetView(m: pet))
        host.onClick = { [weak self] in self?.toggleDashboard() }
        host.onDoubleClick = { [weak self] in self?.patPet() }
        host.onHoldStart = { [weak self] in
            self?.holdToTalk = true
            self?.startListening()
        }
        host.onHoldEnd = { [weak self] in
            guard let s = self, s.holdToTalk else { return }
            s.holdToTalk = false
            // give the recognizer a moment to finish the last word
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.listener.stop() }
        }
        host.onMoved = { [weak self] in
            if let o = self?.panel.frame.origin { UserDefaults.standard.set([o.x, o.y], forKey: "petOrigin") }
        }
        host.onDrag = { [weak self] d in self?.pet.dragging = d }
        pet.techie.onQuip = { [weak self] text in
            // the director runs inside a view update; publish on the next run-loop turn, never over a real alert
            DispatchQueue.main.async {
                guard let s = self, s.pet.bubble == nil else { return }
                s.showBubble(text, secs: 4.5)
            }
        }
        host.onMenu = { [weak self] e in
            guard let s = self else { return }
            NSMenu.popUpContextMenu(s.makeMenu(), with: e, for: s.host)
        }
        panel.contentView = host
        if let o = UserDefaults.standard.array(forKey: "petOrigin") as? [Double], o.count == 2 {
            panel.setFrameOrigin(NSPoint(x: o[0], y: o[1]))
        } else if let s = NSScreen.main?.visibleFrame {
            panel.setFrameOrigin(NSPoint(x: s.maxX - 270, y: s.minY + 4))
        }
        if !UserDefaults.standard.bool(forKey: "petHidden") { panel.orderFrontRegardless() }
    }

    func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "🐶"
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu
    }

    func buildPopover() {
        var a = DashboardActions()
        a.talk = { [weak self] in self?.popover.performClose(nil); self?.toggleTalk() }
        a.scanHere = { [weak self] in self?.popover.performClose(nil); self?.scanHere() }
        a.whyDrop = { [weak self] in
            self?.dash.start("Why did it drop?", "Checking the last 5 minutes of telemetry…")
            self?.runVoice("why did it just drop", speak: true)
        }
        a.speedTest = { [weak self] in self?.speedTest() }
        a.devices = { [weak self] in self?.popover.performClose(nil); self?.openTool("Devices", run: true) }
        a.toolbox = { [weak self] in self?.popover.performClose(nil); self?.openTool(nil) }
        a.walk = { [weak self] in self?.toggleWalk() }
        a.report = { [weak self] in self?.openReport() }
        a.ticket = { [weak self] in self?.popover.performClose(nil); self?.draftTicket() }
        a.settings = { [weak self] in self?.popover.performClose(nil); self?.showSettings() }
        a.toggleMute = { [weak self] in self?.toggleMute() }
        a.quit = { NSApp.terminate(nil) }
        a.ask = { [weak self] q, done in
            self?.pet.thinking = true
            runEngine(["ask", q, "--json"]) { out in
                self?.pet.thinking = false
                let text = speakText(from: out)
                if let j = lastJSON(out), let p = j["open"] as? String { NSWorkspace.shared.open(URL(fileURLWithPath: p)) }
                done(text)
            }
        }
        popover = NSPopover()
        popover.behavior = .transient
        popover.animates = true
        let hc = NSHostingController(rootView: DashboardView(pet: pet, dm: dash, actions: a))
        hc.sizingOptions = [.preferredContentSize]  // popover grows when a result appears (was clipped before)
        popover.contentViewController = hc
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        for i in makeMenu().items { menu.addItem(i.copy() as! NSMenuItem) }
    }

    func item(_ title: String, _ sel: Selector?, key: String = "") -> NSMenuItem {
        let i = NSMenuItem(title: title, action: sel, keyEquivalent: key)
        i.target = self
        return i
    }

    func makeMenu() -> NSMenu {
        let m = NSMenu()
        if let h = ProcessInfo.processInfo.environment["PUP_HOME"], !h.isEmpty {
            // A test data folder is in use: make it impossible to miss (settings and history go there, not to the real folder)
            let warn = NSMenuItem(title: "⚠️ Test data folder: \(h)", action: nil, keyEquivalent: "")
            warn.isEnabled = false
            m.addItem(warn)
            m.addItem(.separator())
        }
        let head = item("\(pet.name): \(pet.headline)", nil)
        head.isEnabled = false
        m.addItem(head)
        m.addItem(.separator())
        m.addItem(item("Open dashboard", #selector(toggleDashboard)))
        m.addItem(item(listener.active ? "Stop listening" : "Talk  (⌥⌘T or hold the pet)", #selector(toggleTalk)))
        m.addItem(item("Status check", #selector(statusCheck)))
        m.addItem(item("Scan here…", #selector(scanHere)))
        m.addItem(item("Why did it drop?", #selector(whyDrop)))
        m.addItem(item("Speed test", #selector(speedTest)))
        m.addItem(item("Toolbox…", #selector(showToolbox), key: "t"))
        m.addItem(item("Watch list", #selector(showWatch)))
        m.addItem(item("Trace the route", #selector(showRoute)))
        m.addItem(item("Network checkup", #selector(showCheckup)))
        m.addItem(item("Devices on my network", #selector(showLan)))
        let walking = ((readJSON(Paths.walk)?["until"] as? Double) ?? 0) > Date().timeIntervalSince1970
        m.addItem(item(walking ? "Stop walk test" : "Start walk test (15 min)", #selector(toggleWalk)))
        m.addItem(.separator())
        m.addItem(item("Open report", #selector(openReport)))
        m.addItem(item("Draft a ticket for \(settings.providerName)…", #selector(draftTicket)))
        m.addItem(item("Settings…", #selector(showSettings), key: ","))
        m.addItem(.separator())
        m.addItem(item(FileManager.default.fileExists(atPath: Paths.mute.path) ? "Unmute voice" : "Mute voice", #selector(toggleMute)))
        m.addItem(item(Config.bool("wander", true) ? "Stop wandering" : "Let it wander", #selector(toggleWander)))
        m.addItem(item(panel.isVisible ? "Hide pet" : "Show pet", #selector(togglePet)))
        if !sensor.authorized { m.addItem(item("⚠️ Allow Location (needed to see access points)…", #selector(grantLocation))) }
        m.addItem(.separator())
        m.addItem(item("Quit \(appName)", #selector(quit), key: "q"))
        return m
    }

    // MARK: state

    func refresh() {
        guard let s = readJSON(Paths.state) else {
            pet.mood = "OFFLINE"
            pet.headline = engine.running ? "Warming up…" : "Engine not running"
            statusItem?.button?.title = "💤"
            return
        }
        pet.state = s
        pet.name = (s["pet_name"] as? String) ?? settings.petName
        pet.speciesID = (s["pet_species"] as? String) ?? settings.speciesID
        pet.level = (s["level"] as? Int) ?? 1
        pet.levelProgress = (s["level_progress"] as? Double) ?? 0
        var mood = (s["mood"] as? String) ?? "CALM"
        if let u = s["updated_at"] as? String, let d = ISO8601DateFormatter().date(from: u), Date().timeIntervalSince(d) > 120 {
            mood = "OFFLINE"
            pet.headline = "Engine stopped. Last update \(u)"
        } else {
            pet.headline = (s["headline"] as? String) ?? ""
        }
        if pet.mood != mood { pet.mood = mood }
        let icons = ["CALM": species(pet.speciesID).rest, "SNIFFING": "📡", "AGITATED": "🐾", "SICK": "🤒", "CRITICAL": "🚨", "OFFLINE": "💤"]
        statusItem?.button?.title = icons[mood] ?? "🐶"
        statusItem?.button?.toolTip = pet.headline
        let alert = s["spoken_alert"] as? String
        if let a = alert, a != lastAlert, !pet.listening, !pet.thinking { showBubble(a, secs: 10) }
        lastAlert = alert
        if popover?.isShown == true || pet.history.isEmpty { loadHistory() }
    }

    func loadHistory() {
        guard let h = readJSON(Paths.history), let pts = h["points"] as? [[String: Any]] else { return }
        pet.history = pts.compactMap { p in
            guard let t = (p["t"] as? Double) ?? (p["t"] as? Int).map(Double.init) else { return nil }
            func d(_ k: String) -> Double? { (p[k] as? Double) ?? (p[k] as? Int).map(Double.init) }
            return HistoryPoint(id: Int(t), date: Date(timeIntervalSince1970: t), ms: d("ms"), rssi: d("rssi"), mood: p["mood"] as? String ?? "")
        }
    }

    func showBubble(_ text: String?, secs: Double) {
        bubbleTimer?.invalidate()
        pet.bubble = text
        guard text != nil, secs > 0 else { return }
        bubbleTimer = Timer.scheduledTimer(withTimeInterval: secs, repeats: false) { [weak self] _ in self?.pet.bubble = nil }
    }

    func reply(_ text: String, speak: Bool = true) {
        pet.thinking = false
        if dash.busy { dash.finish(text) }
        let words = Double(text.split(separator: " ").count)
        showBubble(text, secs: max(6, words * 0.45 + 3))
        if speak && !listener.active { Voice.say(text) }
    }

    func runVoice(_ phrase: String, speak: Bool) {
        pet.thinking = true
        runEngine(["voice", phrase]) { [weak self] out in
            if let j = lastJSON(out), let p = j["open"] as? String { NSWorkspace.shared.open(URL(fileURLWithPath: p)) }
            self?.reply(speakText(from: out), speak: speak)
        }
    }

    // MARK: voice (half-duplex: never listen while talking, never talk while listening)

    @objc func toggleTalk() {
        if listener.active { listener.stop(); return }
        startListening()
    }

    func startListening() {
        guard !listener.active else { return }
        let wasTalking = Voice.anyRunning
        Voice.stopAll()
        Voice.setListening(true)
        listener.permissions { [weak self] ok, why in
            guard let self = self else { return }
            guard ok else { Voice.setListening(false); self.showBubble(why, secs: 10); return }
            self.listener.onPartial = { [weak self] t in
                Voice.setListening(true)
                self?.showBubble("“\(t)”", secs: 0)
            }
            self.listener.onFinal = { [weak self] t in
                Voice.setListening(false)
                self?.handleTranscript(t)
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + (wasTalking ? 0.6 : 0.15)) {
                if Voice.anyRunning { Voice.stopAll() }
                if let err = self.listener.start(locale: self.settings.locale) {
                    Voice.setListening(false)
                    self.showBubble(err, secs: 8)
                    return
                }
                self.pet.listening = true
                self.showBubble(self.holdToTalk ? "Listening… release when done" : "Listening…", secs: 0)
            }
        }
    }

    func handleTranscript(_ t: String) {
        pet.listening = false
        guard !t.isEmpty else { showBubble("Didn't catch that. Hold me and talk again.", secs: 4); return }
        if Voice.isSelfEcho(t) { showBubble("I only heard myself. Try again.", secs: 4); return }
        showBubble("“\(t)”", secs: 0)
        runVoice(t, speak: true)
    }

    // MARK: actions

    @objc func toggleDashboard() {
        if popover.isShown { popover.performClose(nil); return }
        loadHistory()
        runEngine(["progress", "--json"]) { [weak self] out in
            guard let j = lastJSON(out) else { return }
            self?.dash.unlocked = j["unlocked"] as? [[String: Any]] ?? []
            self?.dash.locked = j["locked"] as? [[String: Any]] ?? []
            self?.dash.xp = j["xp"] as? Int ?? 0
        }
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: NSRect(x: 70, y: 40, width: 110, height: 104), of: host, preferredEdge: .maxY)
    }

    func patPet() {
        pet.heartsAt = Date()
        NSSound(named: "Pop")?.play()
        let lines = ["Happy wiggle.", "Thanks! The packets feel lighter already.", "Good human.", "Purr. I mean, ping.", "Tail wag at 60 frames per second."]
        showBubble(lines.randomElement()!, secs: 3)
        runEngine(["pat"]) { _ in }
    }

    @objc func statusCheck() { runVoice("status check", speak: true) }
    @objc func whyDrop() { runVoice("why did it just drop", speak: true) }

    @objc func speedTest() {
        pet.thinking = true
        dash.start("Speed test", "Running Apple's speed test. This takes 20 to 40 seconds…")
        showBubble("Running a speed test…", secs: 0)
        runEngine(["speedtest", "--json"]) { [weak self] out in
            self?.reply(speakText(from: out), speak: true)
        }
    }

    @objc func showDevices() {
        pet.thinking = true
        dash.start("Devices on this network", "Listening for devices for a few seconds…")
        if popover.isShown == false { toggleDashboard() }
        runEngine(["devices", "--json"]) { [weak self] out in
            guard let self = self else { return }
            self.pet.thinking = false
            guard let d = out.data(using: .utf8), let arr = (try? JSONSerialization.jsonObject(with: d)) as? [[String: Any]] else {
                self.dash.finish("I could not list devices this time. Try again in a minute.")
                return
            }
            if arr.isEmpty {
                self.dash.finish("No devices answered yet. Phones and laptops often stay silent; TVs, speakers and printers usually show up.")
                return
            }
            let lines = arr.prefix(40).map { x -> String in
                let kind = (x["vendor"] as? String) ?? ""
                let icon = kind.hasPrefix("Speaker") ? "🔊" : kind.hasPrefix("Printer") ? "🖨️" : kind.hasPrefix("Smart") ? "🏠"
                    : kind.hasPrefix("Computer") ? "💻" : "📱"
                return "\(icon)  \((x["name"] as? String) ?? (x["ip"] as? String) ?? "?")   \(kind)"
            }
            self.dash.finish("\(arr.count) devices seen in the last 24 hours:\n" + lines.joined(separator: "\n")
                             + "\n\nOnly devices that announce themselves appear (TVs, speakers, printers, Macs, smart home).")
            self.showBubble("I can see \(arr.count) devices on this network.", secs: 5)
        }
    }

    @objc func toggleWalk() {
        let walking = ((readJSON(Paths.walk)?["until"] as? Double) ?? 0) > Date().timeIntervalSince1970
        dash.start("Walk test", walking ? "Stopping walk mode…" : "Starting walk mode…")
        runVoice(walking ? "stop walk" : "start walk test", speak: true)
    }

    @objc func openReport() {
        dash.start("Report", "Building your report…")
        runEngine(["report"]) { [weak self] out in
            let p = out.trimmingCharacters(in: .whitespacesAndNewlines)
            if FileManager.default.fileExists(atPath: p) {
                NSWorkspace.shared.open(URL(fileURLWithPath: p))
                self?.dash.finish("Opened in your browser:\n\(p)")
            } else {
                self?.dash.finish("Could not build the report.")
            }
        }
    }

    func prompt(_ title: String, _ info: String, _ placeholder: String, initial: String = "", checkbox: String? = nil) -> (String, Bool)? {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = title
        a.informativeText = info
        let tf = NSTextField(frame: NSRect(x: 0, y: checkbox == nil ? 0 : 28, width: 320, height: 24))
        tf.placeholderString = placeholder
        tf.stringValue = initial
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 320, height: checkbox == nil ? 24 : 54))
        box.addSubview(tf)
        var cb: NSButton?
        if let c = checkbox {
            let b = NSButton(checkboxWithTitle: c, target: nil, action: nil)
            b.frame = NSRect(x: 0, y: 0, width: 320, height: 20)
            box.addSubview(b)
            cb = b
        }
        a.accessoryView = box
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = tf
        guard a.runModal() == .alertFirstButtonReturn else { return nil }
        let v = tf.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        return v.isEmpty ? nil : (v, cb?.state == .on)
    }

    @objc func scanHere() {
        guard let (zone, near) = prompt("Scan here", "Name this spot. Use Building / Room if you have several buildings, "
                                        + "for example: Block A / Reception, or just: Kitchen.", "Spot name", initial: lastZone,
                                        checkbox: "An access point is right next to me") else { return }
        lastZone = zone
        pet.thinking = true
        showBubble("Sniffing \(zone)… (3 scans, about 15 s)", secs: 0)
        var args = ["scan-here", zone, "--no-speak", "--json"]
        if near { args.append("--near-ap") }
        runEngine(args) { [weak self] out in self?.reply(speakText(from: out)) }
    }

    @objc func draftTicket() {
        guard let (summary, _) = prompt("Draft a ticket for \(settings.providerName)",
                                        "One line in your words. The last 24 h of evidence is attached automatically.", "What is wrong")
        else { return }
        var args = ["ticket", "new", "--summary", summary]
        if let z = pet.state["zone_name"] as? String, z != "Unknown" { args += ["--zone", z.replacingOccurrences(of: "?", with: "")] }
        runEngine(args) { out in
            let url = Paths.data.appendingPathComponent("ticket_latest.txt")
            try? out.write(to: url, atomically: true, encoding: .utf8)
            NSWorkspace.shared.open(url)
        }
    }

    @objc func toggleMute() {
        if FileManager.default.fileExists(atPath: Paths.mute.path) {
            try? FileManager.default.removeItem(at: Paths.mute)
            showBubble("Voice alerts on.", secs: 3)
        } else {
            try? "1".write(to: Paths.mute, atomically: true, encoding: .utf8)
            Voice.stopAll()
            showBubble("Muted. I'll stay quiet.", secs: 3)
        }
    }

    @objc func toggleWander() {
        Config.update(["wander": !Config.bool("wander", true)])
        settings.reload()
    }

    @objc func togglePet() {
        if panel.isVisible { panel.orderOut(nil) } else { panel.orderFrontRegardless() }
        UserDefaults.standard.set(!panel.isVisible, forKey: "petHidden")
    }

    @objc func grantLocation() {
        sensor.requestAuth()
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_LocationServices") {
            NSWorkspace.shared.open(u)
        }
    }

    @objc func quit() { NSApp.terminate(nil) }

    // MARK: windows

    func window(_ title: String, _ view: some View) -> NSWindow {
        let w = NSWindow(contentViewController: NSHostingController(rootView: view))
        w.title = title
        w.styleMask = [.titled, .closable]
        w.isReleasedWhenClosed = false
        w.center()
        return w
    }

    // MARK: Toolbox

    @objc func showToolbox() { openTool(nil) }
    @objc func showWatch() { openTool("Watch list") }
    @objc func showRoute() { openTool("Route", run: true) }
    @objc func showCheckup() { openTool("Checkup", run: true) }
    @objc func showLan() { openTool("Devices", run: true) }

    func openTool(_ tab: String?, run: Bool = false) {
        if toolboxWindow == nil {
            let w = NSWindow(contentViewController: NSHostingController(rootView: ToolboxView(m: toolbox, pinger: pinger)))
            w.title = "\(appName) Toolbox"
            w.styleMask = [.titled, .closable, .resizable, .miniaturizable]
            w.isReleasedWhenClosed = false
            w.setContentSize(NSSize(width: 960, height: 640))
            w.center()
            toolbox.window = w
            toolboxWindow = w
            NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: w, queue: .main) { [weak self] _ in
                self?.pinger.stop()              // no background pings once the window is gone
                self?.toolbox.stopAutoRefresh()
            }
        }
        if let t = tab { toolbox.tab = t }
        toolbox.startAutoRefresh()
        NSApp.activate(ignoringOtherApps: true)
        toolboxWindow?.makeKeyAndOrderFront(nil)
        guard run, toolbox.busy.isEmpty else { return }
        switch toolbox.tab {
        case "Route": toolbox.runTrace()
        case "Checkup": toolbox.runCheckup()
        case "Devices": toolbox.scanLan()
        case "Access points": toolbox.loadAps()
        default: break
        }
    }

    @objc func showSettings() {
        settings.reload()
        if settingsWindow == nil {
            let v = SettingsView(st: settings,
                                 openData: { NSWorkspace.shared.open(Paths.home) },
                                 exportCSV: {
                                     runEngine(["export"]) { out in
                                         let p = out.trimmingCharacters(in: .whitespacesAndNewlines)
                                         NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)])
                                     }
                                 },
                                 resetData: { [weak self] in self?.resetData() },
                                 installHermesSkill: { [weak self] in self?.installHermesSkill() },
                                 locationStatus: { [weak self] in self?.sensor.authText ?? "" },
                                 requestLocation: { [weak self] in self?.grantLocation() })
            settingsWindow = window("\(appName) Settings", v)
            NotificationCenter.default.addObserver(forName: NSWindow.willCloseNotification, object: settingsWindow, queue: .main) { [weak self] _ in
                self?.settings.save()
                self?.applySettings()
            }
        }
        NSApp.activate(ignoringOtherApps: true)
        settingsWindow?.makeKeyAndOrderFront(nil)
    }

    func showOnboarding() {
        let v = OnboardingView(st: settings,
                               locationStatus: { [weak self] in self?.sensor.authText ?? "" },
                               requestLocation: { [weak self] in self?.sensor.requestAuth() },
                               requestNotifications: { [weak self] in self?.notifier.requestPermission() },
                               done: { [weak self] in
                                   guard let s = self else { return }
                                   Config.update(["onboarded": true])
                                   s.applySettings()
                                   s.onboardingWindow?.close()
                                   let hi = "Hi\(s.settings.ownerName.isEmpty ? "" : " " + s.settings.ownerName)! I'm \(s.settings.petName). "
                                       + "Click me for the dashboard, hold me to talk."
                                   s.reply(hi)
                               })
        onboardingWindow = window("Welcome to \(appName)", v)
        NSApp.activate(ignoringOtherApps: true)
        onboardingWindow?.makeKeyAndOrderFront(nil)
    }

    func resetData() {
        let a = NSAlert()
        a.messageText = "Erase all \(appName) data?"
        a.informativeText = "Telemetry, mapped rooms, tickets and settings will be deleted. This cannot be undone."
        a.addButton(withTitle: "Erase")
        a.addButton(withTitle: "Cancel")
        a.alertStyle = .critical
        guard a.runModal() == .alertFirstButtonReturn else { return }
        engine.stop()
        try? FileManager.default.removeItem(at: Paths.home)
        Paths.ensure()
        runEngine(["init"]) { [weak self] _ in
            self?.engine.start()
            self?.settingsWindow?.close()
            self?.settings.reload()
            self?.showOnboarding()
        }
    }

    func installHermesSkill() {
        let fm = FileManager.default
        var msgs: [String] = []
        let hermes = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".hermes")
        if let src = Bundle.main.resourceURL?.appendingPathComponent("hermes-skill/SKILL.md"), fm.fileExists(atPath: hermes.path) {
            let dst = hermes.appendingPathComponent("skills/packetpup")
            try? fm.createDirectory(at: dst, withIntermediateDirectories: true)
            try? fm.removeItem(at: dst.appendingPathComponent("SKILL.md"))
            msgs.append((try? fm.copyItem(at: src, to: dst.appendingPathComponent("SKILL.md"))) != nil
                ? "Hermes skill installed: ~/.hermes/skills/packetpup" : "Could not copy the Hermes skill.")
        } else {
            msgs.append("Hermes Agent is not installed (~/.hermes not found).")
        }
        // command-line shim so Hermes (or you) can run `packetpup status`
        let bin = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".local/bin")
        try? fm.createDirectory(at: bin, withIntermediateDirectories: true)
        let shim = "#!/bin/bash\nexport PUP_HOME=\"\(Paths.home.path)\"\nexec \"\(Paths.python)\" \"\(Paths.engine.appendingPathComponent("cli.py").path)\" \"$@\"\n"
        let shimURL = bin.appendingPathComponent("packetpup")
        if (try? shim.write(to: shimURL, atomically: true, encoding: .utf8)) != nil {
            chmod(shimURL.path, 0o755)
            msgs.append("Command line tool: ~/.local/bin/packetpup")
        }
        let a = NSAlert()
        a.messageText = "Hermes integration"
        a.informativeText = msgs.joined(separator: "\n")
        a.runModal()
    }
}

// MARK: - entry

let app = NSApplication.shared

// Self-test: `PacketPup --snapshot <dir>` renders the pet moods, species and dashboard to PNGs and exits.
if CommandLine.arguments.count > 2 && CommandLine.arguments[1] == "--snapshot" {
    let dir = URL(fileURLWithPath: CommandLine.arguments[2])
    isSnapshot = true
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    MainActor.assumeIsolated {
        @MainActor func save<V: View>(_ v: V, _ name: String) {
            let r = ImageRenderer(content: v)
            r.scale = 2
            if let img = r.nsImage, let tiff = img.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
               let png = rep.representation(using: .png, properties: [:]) {
                try? png.write(to: dir.appendingPathComponent(name))
                print("wrote \(name)")
            }
        }
        // IT guy: every act, frozen at a telling moment, on dark and light desktops
        let acts: [(TAct, Double)] = [(.idle, 1), (.sip, 2.5), (.phone, 3.5), (.stretch, 2), (.lookAround, 1.2), (.glasses, 0.9),
            (.walk, 0.2), (.scan, 1), (.startle, 0.2), (.scratch, 1), (.ponder, 1), (.aha, 1.2), (.typing, 2), (.approve, 1),
            (.waiting, 3), (.sendMail, 1.3), (.frustrated, 1), (.frustratedDesk, 1), (.headDesk, 1), (.panic, 1),
            (.celebrate, 0.4), (.happy, 0.5), (.listen, 1), (.think, 1), (.sleepDesk, 1), (.dangle, 1), (.watchful, 1)]
        func snapPose(_ a: TAct, _ u: Double) -> TPose {
            var p = Techie.pose(a, u: u, t: 10 + u, walking: a == .scan, dir: 1)
            if a == .happy { p.hearts = 0.5 }
            return p
        }
        for (bg, name) in [(Color(red: 0.16, green: 0.18, blue: 0.22), "techie_dark.png"), (Color(white: 0.93), "techie_light.png")] {
            let grid = VStack(alignment: .leading, spacing: 6) {
                ForEach(0..<5, id: \.self) { row in
                    HStack(spacing: 6) {
                        ForEach(0..<6, id: \.self) { col in
                            let k = row * 6 + col
                            if k < acts.count {
                                let (a, u) = acts[k]
                                VStack(spacing: 2) {
                                    TechieView(p: snapPose(a, u), t: 10 + u, mood: a == .panic ? "CRITICAL" : (a.seated ? "SICK" : "CALM"))
                                        .frame(width: 176, height: 182)
                                    Text(a.rawValue).font(.system(size: 11, weight: .bold)).foregroundColor(.gray)
                                }
                            }
                        }
                    }
                }
            }.padding(12).background(bg)
            save(grid, name)
        }
        let walkStrip = HStack(spacing: 0) {
            ForEach(0..<8, id: \.self) { k in
                TechieView(p: Techie.pose(.walk, u: 0, t: Double(k) * 0.075, dir: 1), t: Double(k) * 0.075, mood: "CALM")
                    .frame(width: 120, height: 182)
            }
        }.padding(8).background(Color(red: 0.16, green: 0.18, blue: 0.22))
        save(walkStrip, "techie_walk.png")
        save(PetView(m: { let p = PetModel(); p.speciesID = "techie"; p.name = "Ravi"; p.mood = "SICK"
                          p.bubble = "Found it: LAN Backhaul."; p.level = 3; return p }())
            .background(Color(red: 0.16, green: 0.18, blue: 0.22)), "techie_pet.png")
        if CommandLine.arguments.count > 3 && CommandLine.arguments[3] == "techie" {
            // story check: drive the director through one incident and print what he does
            let d = TechieDirector()
            var quips: [String] = []
            d.onQuip = { quips.append($0) }
            var i = TechieInputs(); i.provider = "NetCare"; i.hour = 11
            var lastAct = ""
            let t0 = 1000.0
            let sentEpoch = Date().timeIntervalSince1970 + 34
            for k in 0..<400 {
                let s = Double(k) * 0.25
                i.mood = s < 5 ? "CALM" : (s < 70 ? "SICK" : "CALM")
                i.fault = (s >= 5 && s < 70) ? "LAN Backhaul" : ""
                i.emailPending = (s >= 24 && s < 34) ? 1 : 0
                i.lastSent = s >= 34 ? sentEpoch : nil
                if s >= 80 && s < 84 { i.listening = true } else { i.listening = false }
                if s >= 90 && s < 91 { i.heartsAge = s - 90 } else { i.heartsAge = 99 }
                _ = d.pose(i, t: t0 + s)
                if d.act.rawValue != lastAct { print(String(format: "t=%5.1fs  %@", s, d.act.rawValue)); lastAct = d.act.rawValue }
            }
            print("quips:", quips)
            exit(0)
        }
        let moods = ["CALM", "SNIFFING", "AGITATED", "SICK", "CRITICAL", "OFFLINE"]
        let strip = VStack(alignment: .leading, spacing: 12) {
            ForEach(["dog", "cat", "fox", "robot"], id: \.self) { sid in
                HStack(spacing: 12) {
                    ForEach(moods, id: \.self) { m in
                        VStack(spacing: 4) {
                            PetBody(mood: m, sp: species(sid), listening: false, thinking: m == "SICK", walking: false,
                                    facingRight: false, heartsAge: m == "CALM" && sid == "cat" ? 0.6 : 9, t: 0.9)
                                .frame(width: 110, height: 104)
                            Text(m).font(.system(size: 10, weight: .bold)).foregroundColor(.white)
                                .padding(.horizontal, 6).padding(.vertical, 2).background(Capsule().fill(moodColor(m)))
                        }
                    }
                }
            }
        }
        .padding(16).background(Color(red: 0.16, green: 0.18, blue: 0.22))
        save(strip, "moods.png")
        let pm = PetModel()
        pm.mood = "AGITATED"
        pm.headline = "Weak signal at -76 dBm"
        pm.level = 3
        pm.levelProgress = 0.4
        pm.state = ["rssi_dbm": -76, "gateway_ms": 24.5, "gateway_loss_pct": 0.0, "wan_ok": true, "dns_ms": 8.0,
                    "ssid": "Office Wi-Fi", "channel": 6, "band_ghz": "2.4", "zone_name": "Block A / Reception",
                    "primary_fault": "Weak Signal", "sensor": "corewlan",
                    "findings": ["Connected signal is weak at -76 dBm", "1 strong 2.4 GHz radio off the 1/6/11 plan"]]
        let now = Date()
        pm.history = (0..<120).map { (i: Int) -> HistoryPoint in
            let x = Double(i)
            let spike: Double = (i % 37 == 0) ? 60.0 : 0.0
            let ms: Double = 12.0 + 10.0 * abs(sin(x / 9.0)) + spike
            let rssi: Double = -74.0 + 4.0 * sin(x / 14.0)
            return HistoryPoint(id: i, date: now.addingTimeInterval((x - 120.0) * 15.0), ms: ms, rssi: rssi, mood: "CALM")
        }
        let dm = DashboardModel()
        dm.xp = 185
        dm.unlocked = [["title": "First Sniff", "desc": "Map your first room"]]
        dm.locked = [["title": "Cartographer", "desc": "Map 10 rooms"]]
        dm.resultTitle = "Speed test"
        dm.answer = "Download 21 megabits, upload 27. Responsiveness is poor at 22 round trips per minute."
        save(DashboardView(pet: pm, dm: dm, actions: DashboardActions()).background(Color(nsColor: .windowBackgroundColor)), "dashboard.png")
        save(PetView(m: { let p = PetModel(); p.bubble = "Gateway slow at 64 ms and signal is weak at -77 dBm."; p.level = 3; return p }())
            .background(Color(red: 0.16, green: 0.18, blue: 0.22)), "pet_bubble.png")
        // Toolbox tabs, filled from real engine output saved as fixtures (tb_<name>.json) next to the PNGs
        let fx = { (n: String) -> [String: Any] in readJSON(dir.appendingPathComponent("tb_\(n).json")) ?? [:] }
        let tm = ToolboxModel()
        tm.watch = (fx("watch")["items"] as? [[String: Any]]) ?? []
        tm.trace = fx("trace"); tm.lan = fx("lan"); tm.apps = fx("apps"); tm.checkup = fx("checkup")
        tm.aps = (fx("apinfo")["aps"] as? [[String: Any]]) ?? []
        tm.status = ["Route": tbS(tm.trace, "verdict"), "Checkup": tbS(tm.checkup, "summary"), "Apps": tbS(tm.apps, "speak")]
        for t in ["Watch list", "Route", "Devices", "Apps", "Checkup", "Access points", "Reports"] {
            tm.tab = t
            save(ToolboxView(m: tm, pinger: LivePinger()).frame(width: 960, height: 640).background(Color(nsColor: .windowBackgroundColor)),
                 "toolbox_\(t.lowercased().replacingOccurrences(of: " ", with: "_")).png")
        }
    }
    exit(0)
}

// Self-test: `PacketPup --pdf in.html out.pdf` renders a report to a paginated PDF and exits.
if CommandLine.arguments.count > 3 && CommandLine.arguments[1] == "--pdf" {
    isSnapshot = true
    app.setActivationPolicy(.accessory)
    PDFExporter.shared.render(html: URL(fileURLWithPath: CommandLine.arguments[2]), to: URL(fileURLWithPath: CommandLine.arguments[3]),
                              window: nil) { msg in
        print(msg)
        exit(msg.hasPrefix("Saved") ? 0 : 1)
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + 30) { print("PDF timeout"); exit(2) }
    app.run()
}

let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
