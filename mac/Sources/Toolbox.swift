// PacketPup - Toolbox window: professional network tools. MIT licence.
// Tabs: Watch list, Route, Devices, Apps, Checkup, Access points, Live ping, Reports.
// Every tool runs in the engine (engine/tools.py) except Live ping, which streams /sbin/ping here.

import AppKit
import Charts
import SwiftUI
import WebKit

// MARK: - small helpers for engine JSON

func tbS(_ d: [String: Any], _ k: String) -> String {
    if let v = d[k] as? String { return v }
    if let v = d[k] as? NSNumber { return v.stringValue }
    return ""
}

func tbN(_ d: [String: Any], _ k: String) -> Double? {
    // JSON 0 and 1 also cast to Bool in Swift, so test the CoreFoundation type instead
    if let v = d[k] as? NSNumber, CFGetTypeID(v) != CFBooleanGetTypeID() { return v.doubleValue }
    return nil
}

func tbMs(_ v: Double?) -> String { v.map { String(format: $0 < 10 ? "%.1f ms" : "%.0f ms", $0) } ?? "–" }
func tbPct(_ v: Double?) -> String { v.map { String(format: $0 >= 99.95 || $0 == 0 ? "%.0f%%" : "%.2f%%", $0) } ?? "–" }

func tbRate(_ kbps: Double) -> String {
    kbps >= 1000 ? String(format: "%.1f Mbps", kbps / 1000) : String(format: "%.0f kbps", kbps)
}

let toolTabs: [(id: String, icon: String)] = [
    ("Watch list", "👁️"), ("Route", "🧭"), ("Devices", "📱"), ("Apps", "📊"),
    ("Checkup", "🩺"), ("Access points", "📡"), ("Live ping", "📈"), ("Reports", "📄"),
]

// MARK: - model

final class ToolboxModel: ObservableObject {
    @Published var tab = "Watch list"
    @Published var busy: Set<String> = []
    @Published var status: [String: String] = [:]
    @Published var watch: [[String: Any]] = []
    @Published var trace: [String: Any] = [:]
    @Published var lan: [String: Any] = [:]
    @Published var apps: [String: Any] = [:]
    @Published var checkup: [String: Any] = [:]
    @Published var aps: [[String: Any]] = []
    @Published var traceTarget = "1.1.1.1"
    @Published var newName = ""
    @Published var newTarget = ""
    @Published var newType = "auto"
    @Published var newPort = ""
    @Published var lanSelected: Int? = nil
    @Published var lanLabel = ""
    @Published var month = 0          // 0 = this month, 1 = last month
    var timer: Timer?
    weak var window: NSWindow?

    func run(_ tab: String, _ args: [String], working: String, done: @escaping ([String: Any]) -> Void) {
        busy.insert(tab)
        status[tab] = working
        runEngine(args) { [weak self] out in
            self?.busy.remove(tab)
            if let j = lastJSON(out) {
                self?.status[tab] = (j["speak"] as? String) ?? ""
                done(j)
            } else {
                self?.status[tab] = "The engine returned no result. Try again."
            }
        }
    }

    func startAutoRefresh() {
        timer?.invalidate()
        loadWatchFile()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            if self.tab == "Watch list" { self.loadWatchFile() }
        }
    }

    func stopAutoRefresh() { timer?.invalidate(); timer = nil }

    func loadWatchFile() {
        if let j = readJSON(Paths.data.appendingPathComponent("watch.json")), let items = j["items"] as? [[String: Any]] {
            watch = items
        } else if watch.isEmpty {
            refreshWatch()
        }
    }

    func refreshWatch() {
        run("Watch list", ["watch", "list", "--json"], working: "Loading…") { [weak self] j in self?.watch = (j["items"] as? [[String: Any]]) ?? [] }
    }

    func checkWatch() {
        run("Watch list", ["watch", "check", "--json"], working: "Checking every device now…") { [weak self] j in
            self?.watch = (j["items"] as? [[String: Any]]) ?? []
        }
    }

    func addWatch() {
        let name = newName.trimmingCharacters(in: .whitespaces), target = newTarget.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty, !target.isEmpty else { status["Watch list"] = "Give it a name and an address first."; return }
        var args = ["watch", "add", name, target, "--type", newType, "--json"]
        if let p = Int(newPort), newType == "tcp" || newType == "tls" { args += ["--port", String(p)] }
        run("Watch list", args, working: "Adding \(name) and checking it…") { [weak self] j in
            let st = j["status"] as? [String: Any] ?? [:]
            self?.status["Watch list"] = "Added \(name): " + ((st["ok"] as? Bool) == true ? "up" : "DOWN") + ", " + tbS(st, "detail")
            self?.newName = ""; self?.newTarget = ""; self?.newPort = ""
            self?.refreshWatch()
        }
    }

    func removeWatch(_ name: String) {
        run("Watch list", ["watch", "rm", name, "--json"], working: "Removing \(name)…") { [weak self] _ in
            self?.status["Watch list"] = "Removed \(name)."
            self?.refreshWatch()
        }
    }

    func runTrace() {
        let t = traceTarget.trimmingCharacters(in: .whitespaces)
        run("Route", ["trace", t.isEmpty ? "1.1.1.1" : t, "--json"], working: "Tracing the route and testing every hop… (5 to 25 seconds)") { [weak self] j in
            self?.trace = j
            self?.status["Route"] = tbS(j, "verdict")
        }
    }

    func scanLan(ports: Bool = true) {
        var args = ["lan", "scan", "--json"]
        if !ports { args.append("--no-ports") }
        run("Devices", args, working: "Scanning your network: pinging every address, checking ports and names… (about 15 seconds)") { [weak self] j in
            self?.lan = j
            self?.lanSelected = nil
        }
    }

    func saveLabel() {
        guard let i = lanSelected, let hosts = lan["hosts"] as? [[String: Any]], i < hosts.count else { return }
        let ip = tbS(hosts[i], "ip"), label = lanLabel
        runEngine(["lan", "label", ip, label]) { [weak self] _ in
            guard let self = self else { return }
            var hs = hosts
            hs[i]["label"] = label
            hs[i]["known"] = true
            self.lan["hosts"] = hs
            self.status["Devices"] = "Named \(ip) \"\(label)\"."
            self.lanLabel = ""
        }
    }

    func measureApps() {
        run("Apps", ["apps", "--seconds", "5", "--json"], working: "Measuring every app's traffic for 5 seconds…") { [weak self] j in self?.apps = j }
    }

    func runCheckup() {
        run("Checkup", ["checkup", "--json"], working: "Checking DHCP, DNS speed, login pages, packet size, proxy, IPv6 and your provider… (about 10 seconds)") { [weak self] j in
            self?.checkup = j
        }
    }

    func loadAps() {
        run("Access points", ["apinfo", "--hours", "1", "--json"], working: "Reading access point beacons…") { [weak self] j in
            let rows = (j["aps"] as? [[String: Any]]) ?? []
            self?.aps = rows
            self?.status["Access points"] = rows.isEmpty
                ? "No beacon details yet. They arrive with the next Wi-Fi scan (every 2 minutes)."
                : "\(rows.count) access points heard in the last hour. Strongest first."
        }
    }

    var monthArg: String {
        let cal = Calendar.current
        let d = cal.date(byAdding: .month, value: -month, to: Date()) ?? Date()
        let c = cal.dateComponents([.year, .month], from: d)
        return String(format: "%04d-%02d", c.year ?? 2026, c.month ?? 1)
    }

    func slaReport(pdf: Bool) {
        run("Reports", ["sla", "--month", monthArg, "--json"], working: "Building the \(monthArg) report…") { [weak self] j in
            guard let self = self else { return }
            let p = tbS(j, "path")
            guard !p.isEmpty else { self.status["Reports"] = "Could not build the report."; return }
            let up = tbN(j, "internet_uptime").map { String(format: "%.2f%%", $0) } ?? "n/a"
            self.status["Reports"] = "\(tbS(j, "month")): internet uptime \(up) over \(tbS(j, "covered_h")) measured hours."
            if pdf {
                PDFExporter.shared.export(html: URL(fileURLWithPath: p), suggested: "\(appName)-report-\(self.monthArg).pdf", window: self.window) { msg in
                    self.status["Reports"] = msg
                }
            } else {
                NSWorkspace.shared.open(URL(fileURLWithPath: p))
            }
        }
    }
}

// MARK: - live ping (gping style)

struct PingPoint: Identifiable {
    let id = UUID()
    let target: String
    let t: Date
    let ms: Double?
}

final class LineBuffer {
    var text = ""
}

final class LivePinger: ObservableObject {
    @Published var points: [PingPoint] = []
    @Published var running = false
    @Published var custom = ""
    var procs: [String: Process] = [:]
    var targets: [(String, String)] = []

    func defaultTargets() -> [(String, String)] {
        var t: [(String, String)] = []
        if let s = readJSON(Paths.state), let gw = s["gateway"] as? String, !gw.isEmpty { t.append(("Gateway", gw)) }
        t.append(("Cloudflare", "1.1.1.1"))
        t.append(("Google DNS", "8.8.8.8"))
        let c = custom.trimmingCharacters(in: .whitespaces)
        if !c.isEmpty { t.append((c, c)) }
        return t
    }

    func start() {
        stop()
        points = []
        targets = defaultTargets()
        running = true
        for (label, host) in targets { launch(label, host) }
    }

    func launch(_ label: String, _ host: String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/sbin/ping")
        p.arguments = ["-i", "1", "-t", "600", host]     // self-limits to 10 min so it can never be orphaned forever
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        let buf = LineBuffer()
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            if d.isEmpty { return }
            buf.text += String(data: d, encoding: .utf8) ?? ""
            while let r = buf.text.range(of: "\n") {
                let line = String(buf.text[..<r.lowerBound])
                buf.text.removeSubrange(..<r.upperBound)
                self?.handle(label, line)
            }
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, self.running, self.procs[label] === p else { return }
                self.launch(label, host)       // 10 min limit reached: keep going while the tab is open
            }
        }
        do { try p.run(); procs[label] = p } catch {}
    }

    func handle(_ label: String, _ line: String) {
        var ms: Double? = nil
        if let r = line.range(of: #"time=([\d.]+) ms"#, options: .regularExpression) {
            ms = Double(line[r].replacingOccurrences(of: "time=", with: "").replacingOccurrences(of: " ms", with: ""))
        } else if !line.contains("Request timeout") {
            return
        }
        DispatchQueue.main.async {
            self.points.append(PingPoint(target: label, t: Date(), ms: ms))
            let cut = Date().addingTimeInterval(-120)
            if self.points.count > 800 { self.points.removeAll { $0.t < cut } }
        }
    }

    func stop() {
        running = false
        for (_, p) in procs {
            (p.standardOutput as? Pipe)?.fileHandleForReading.readabilityHandler = nil
            if p.isRunning { p.terminate() }
        }
        procs = [:]
    }

    func stats(_ label: String) -> (last: Double?, avg: Double?, loss: Double, jitter: Double?) {
        let pts = points.filter { $0.target == label && $0.t > Date().addingTimeInterval(-120) }
        let ok = pts.compactMap { $0.ms }
        let loss = pts.isEmpty ? 0 : 100.0 * Double(pts.count - ok.count) / Double(pts.count)
        let avg = ok.isEmpty ? nil : ok.reduce(0, +) / Double(ok.count)
        var jit: Double? = nil
        if ok.count > 2 { jit = zip(ok.dropFirst(), ok).map { abs($0 - $1) }.reduce(0, +) / Double(ok.count - 1) }
        return (pts.last?.ms, avg, loss, jit)
    }
}

// MARK: - PDF export (paginated, via WebKit printing)

final class PDFExporter: NSObject, WKNavigationDelegate {
    static let shared = PDFExporter()
    var web: WKWebView?
    var dest: URL?
    var done: ((String) -> Void)?
    var host: NSWindow?

    func export(html: URL, suggested: String, window: NSWindow?, done: @escaping (String) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggested
        panel.allowedContentTypes = [.pdf]
        guard panel.runModal() == .OK, let url = panel.url else { done("Cancelled."); return }
        render(html: html, to: url, window: window, done: done)
    }

    func render(html: URL, to url: URL, window: NSWindow?, done: @escaping (String) -> Void) {
        self.dest = url
        self.done = done
        try? FileManager.default.removeItem(at: url)
        let w = WKWebView(frame: NSRect(x: 0, y: 0, width: 800, height: 1100))
        w.navigationDelegate = self
        web = w
        // WebKit only prints reliably from a view that lives in a window: use a hidden off-screen one
        let hw = NSWindow(contentRect: NSRect(x: -20000, y: -20000, width: 800, height: 1100), styleMask: [.borderless],
                          backing: .buffered, defer: false)
        hw.isReleasedWhenClosed = false
        hw.contentView = w
        hw.orderBack(nil)
        host = hw
        w.loadFileURL(html, allowingReadAccessTo: html.deletingLastPathComponent())
    }

    @objc func printDone(_ op: NSPrintOperation, success: Bool, contextInfo: UnsafeMutableRawPointer?) {
        guard let url = dest else { return }
        let ok = success && ((try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0) > 1000
        // hide the helper window only after AppKit has finished the print transaction (doing it here traps)
        DispatchQueue.main.async { [weak self] in
            self?.host?.orderOut(nil)
            self?.host = nil
            self?.web = nil
            self?.done?(ok ? "Saved PDF: \(url.lastPathComponent)" : "PDF export failed.")
            if ok && !isSnapshot { NSWorkspace.shared.activateFileViewerSelecting([url]) }
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = dest else { return }
        let pi = NSPrintInfo()
        pi.paperSize = NSSize(width: 595, height: 842)    // A4
        pi.topMargin = 36; pi.bottomMargin = 36; pi.leftMargin = 30; pi.rightMargin = 30
        pi.horizontalPagination = .fit
        pi.verticalPagination = .automatic
        pi.jobDisposition = .save
        pi.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL] = url
        let op = webView.printOperation(with: pi)
        op.showsPrintPanel = false
        op.showsProgressPanel = false
        op.view?.frame = webView.bounds
        guard let win = host else { done?("PDF export failed."); return }
        op.runModal(for: win, delegate: self, didRun: #selector(printDone(_:success:contextInfo:)), contextInfo: nil)
    }
}

// MARK: - views

struct ToolboxView: View {
    @ObservedObject var m: ToolboxModel
    @ObservedObject var pinger: LivePinger

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            tabBar
            Divider()
            Group {
                switch m.tab {
                case "Watch list": WatchTab(m: m)
                case "Route": RouteTab(m: m)
                case "Devices": DevicesTab(m: m)
                case "Apps": AppsTab(m: m)
                case "Checkup": CheckupTab(m: m)
                case "Access points": APTab(m: m)
                case "Live ping": PingTab(p: pinger)
                default: ReportsTab(m: m)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .frame(minWidth: 860, minHeight: 560)
    }

    var tabBar: some View {
        HStack(spacing: 4) {
            ForEach(toolTabs, id: \.id) { t in
                Button(action: { m.tab = t.id }) {
                    HStack(spacing: 4) {
                        Text(t.icon)
                        Text(t.id).font(.system(size: 12, weight: m.tab == t.id ? .bold : .regular))
                        if m.busy.contains(t.id) { Circle().fill(Color.orange).frame(width: 6, height: 6) }
                    }
                    .padding(.horizontal, 9).padding(.vertical, 6)
                    .background(RoundedRectangle(cornerRadius: 7).fill(m.tab == t.id ? Color.accentColor.opacity(0.18) : Color.clear))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Spacer()
        }
        .padding(.horizontal, 10).padding(.vertical, 8)
    }
}

/// Header line used by every tab: what the tool is for, plus the live status/result line.
struct ToolHeader: View {
    let title: String
    let blurb: String
    let tab: String
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.system(size: 16, weight: .bold))
            Text(blurb).font(.system(size: 12)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
            if let s = m.status[tab], !s.isEmpty {
                HStack(spacing: 6) {
                    if m.busy.contains(tab) && !isSnapshot { ProgressView().controlSize(.small) }
                    Text(s).font(.system(size: 12, weight: .medium)).fixedSize(horizontal: false, vertical: true)
                }
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 7).fill(Color.accentColor.opacity(0.09)))
            }
        }
    }
}

struct Field: View {
    let placeholder: String
    @Binding var text: String
    var width: CGFloat? = nil
    var body: some View {
        if isSnapshot {
            Text(text.isEmpty ? placeholder : text).font(.system(size: 12)).foregroundColor(text.isEmpty ? .secondary : .primary)
                .frame(width: width, alignment: .leading).frame(maxWidth: width == nil ? .infinity : nil, alignment: .leading)
                .padding(.horizontal, 6).padding(.vertical, 3)
                .background(RoundedRectangle(cornerRadius: 5).stroke(Color.primary.opacity(0.25)))
        } else {
            TextField(placeholder, text: $text).textFieldStyle(.roundedBorder).frame(width: width)
        }
    }
}

struct PillButton: View {
    let title: String
    var prominent = false
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Text(title).font(.system(size: 12, weight: .semibold))
                .padding(.horizontal, 12).padding(.vertical, 5)
                .foregroundColor(prominent ? .white : .primary)
                .background(RoundedRectangle(cornerRadius: 6).fill(prominent ? Color.accentColor : Color.primary.opacity(0.08)))
                .contentShape(Rectangle())
        }
        .buttonStyle(PressStyle())
    }
}

/// ScrollView in the app, plain stack in snapshots (ImageRenderer cannot draw NSScrollView).
struct Scroller<Content: View>: View {
    @ViewBuilder let content: () -> Content
    var body: some View {
        if isSnapshot { VStack(alignment: .leading, spacing: 0) { content() } } else { ScrollView { content() } }
    }
}

func statusDot(_ ok: Bool?) -> some View {
    Circle().fill(ok == true ? Color.green : ok == false ? Color.red : Color.gray).frame(width: 9, height: 9)
}

struct Spark: View {
    let values: [Double]
    var body: some View {
        GeometryReader { g in
            let mx = max(values.filter { $0 >= 0 }.max() ?? 1, 1)
            HStack(alignment: .bottom, spacing: 1) {
                ForEach(Array(values.enumerated()), id: \.offset) { _, v in
                    Rectangle().fill(v < 0 ? Color.red : Color.green.opacity(0.7))
                        .frame(height: v < 0 ? g.size.height : max(2, g.size.height * CGFloat(v / mx)))
                }
            }
        }
        .frame(width: 90, height: 18)
    }
}

// Watch list
struct WatchTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ToolHeader(title: "Watch list", blurb: "Important devices and sites checked every minute in the background. "
                       + "\(appName) tells you the moment one goes down, and how long it was out.", tab: "Watch list", m: m)
            HStack(spacing: 6) {
                Field(placeholder: "Name (e.g. CCTV recorder)", text: $m.newName, width: 190)
                Field(placeholder: "Address (IP, host or https://…)", text: $m.newTarget, width: 220)
                if isSnapshot {
                    Text(m.newType).font(.system(size: 12)).padding(4).background(RoundedRectangle(cornerRadius: 5).stroke(Color.primary.opacity(0.25)))
                } else {
                    Picker("", selection: $m.newType) {
                        Text("Automatic").tag("auto")
                        Text("Ping").tag("ping"); Text("Port").tag("tcp"); Text("Website").tag("http")
                        Text("DNS name").tag("dns"); Text("Certificate").tag("tls")
                    }
                    .labelsHidden().frame(width: 110)
                }
                if m.newType == "tcp" || m.newType == "tls" { Field(placeholder: "Port", text: $m.newPort, width: 60) }
                PillButton(title: "Add", prominent: true) { m.addWatch() }
                Spacer()
                PillButton(title: "Check all now") { m.checkWatch() }
            }
            if m.watch.isEmpty {
                Text("Nothing watched yet. Ideas: CCTV recorder (Ping 10.0.0.20), billing PC (Port 3389), printer (Port 9100), "
                     + "your website (Website https://…), its certificate (Certificate example.com).")
                    .font(.system(size: 12)).foregroundColor(.secondary).padding(.top, 8)
            }
            Scroller {
                VStack(spacing: 6) {
                    ForEach(Array(m.watch.enumerated()), id: \.offset) { _, w in WatchRow(w: w, remove: { m.removeWatch(tbS(w, "name")) }) }
                }
            }
        }
    }
}

struct WatchRow: View {
    let w: [String: Any]
    let remove: () -> Void
    var body: some View {
        let ok = w["ok"] as? Bool
        let down = (w["down"] as? Bool) == true
        HStack(spacing: 10) {
            statusDot(down ? false : ok)
            VStack(alignment: .leading, spacing: 2) {
                Text(tbS(w, "name")).font(.system(size: 13, weight: .semibold))
                Text("\(tbS(w, "type")) · \(tbS(w, "target"))").font(.system(size: 11)).foregroundColor(.secondary)
            }
            .frame(width: 230, alignment: .leading)
            Text(down ? "DOWN" : ok == true ? tbMs(tbN(w, "ms")) : ok == false ? "failing" : "–")
                .font(.system(size: 12, weight: .bold)).foregroundColor(down || ok == false ? .red : .primary).frame(width: 70, alignment: .leading)
            Spark(values: ((w["spark"] as? [Any]) ?? []).map { ($0 as? NSNumber)?.doubleValue ?? -1 })
            VStack(alignment: .leading, spacing: 2) {
                Text("24 h \(tbPct(tbN(w, "up_24h")))  ·  7 d \(tbPct(tbN(w, "up_7d")))").font(.system(size: 11, weight: .medium))
                Text(tbS(w, "detail")).font(.system(size: 11)).foregroundColor(.secondary).lineLimit(1)
            }
            Spacer()
            Button("✕", action: remove).buttonStyle(.plain).foregroundColor(.secondary).help("Stop watching")
        }
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 8).fill(down ? Color.red.opacity(0.08) : Color.primary.opacity(0.04)))
    }
}

// Route
func segmentColor(_ s: String) -> Color {
    switch s {
    case "Your Wi-Fi and gateway": return .blue
    case "Site network": return .purple
    case "ISP", "ISP (carrier NAT)": return .orange
    case "Destination": return .green
    case "silent": return .gray
    default: return .teal
    }
}

struct RouteTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ToolHeader(title: "Route tracer", blurb: "Follows your traffic hop by hop and tests every router on the way, like mtr. "
                       + "Shows whether a problem is your Wi-Fi, the site network, your internet provider or the wider internet.", tab: "Route", m: m)
            HStack(spacing: 6) {
                Field(placeholder: "Destination", text: $m.traceTarget, width: 220)
                PillButton(title: "Trace", prominent: true) { m.runTrace() }
                PillButton(title: "Cloudflare") { m.traceTarget = "1.1.1.1"; m.runTrace() }
                PillButton(title: "Google") { m.traceTarget = "8.8.8.8"; m.runTrace() }
                PillButton(title: "YouTube") { m.traceTarget = "youtube.com"; m.runTrace() }
            }
            if let hops = m.trace["hops"] as? [[String: Any]] {
                let maxMs = max(hops.compactMap { tbN($0, "avg_ms") }.max() ?? 1, 1)
                HStack {
                    Text("Hop").frame(width: 34, alignment: .leading)
                    Text("Address").frame(width: 120, alignment: .leading)
                    Text("Part of the path").frame(width: 170, alignment: .leading)
                    Text("Loss").frame(width: 50, alignment: .leading)
                    Text("Delay").frame(width: 190, alignment: .leading)
                    Text("Owner")
                }
                .font(.system(size: 11, weight: .semibold)).foregroundColor(.secondary)
                Scroller {
                    VStack(spacing: 3) {
                        ForEach(Array(hops.enumerated()), id: \.offset) { _, h in HopRow(h: h, maxMs: maxMs) }
                    }
                }
            }
        }
    }
}

struct HopRow: View {
    let h: [String: Any]
    let maxMs: Double
    var body: some View {
        let seg = tbS(h, "segment")
        let loss = tbN(h, "loss_pct")
        let ms = tbN(h, "avg_ms")
        HStack {
            Text(tbS(h, "hop")).frame(width: 34, alignment: .leading)
            Text(tbS(h, "ip").isEmpty ? "* silent" : tbS(h, "ip")).font(.system(size: 12, design: .monospaced)).frame(width: 120, alignment: .leading)
            Text(seg == "silent" ? "no answer (normal)" : seg).font(.system(size: 11, weight: .semibold)).foregroundColor(.white)
                .padding(.horizontal, 6).padding(.vertical, 2)
                .background(Capsule().fill(segmentColor(seg)))
                .frame(width: 170, alignment: .leading)
            Text(loss.map { String(format: "%.0f%%", $0) } ?? "")
                .foregroundColor((loss ?? 0) >= 5 ? .red : .primary).frame(width: 50, alignment: .leading)
            HStack(spacing: 6) {
                Capsule().fill(Color.accentColor.opacity(0.6)).frame(width: ms.map { max(3, 120 * CGFloat($0 / maxMs)) } ?? 0, height: 7)
                Text(ms.map { tbMs($0) } ?? "")
            }
            .frame(width: 190, alignment: .leading)
            Text(tbS(h, "org").isEmpty ? tbS(h, "host") : tbS(h, "org")).lineLimit(1).foregroundColor(.secondary)
            Spacer()
        }
        .font(.system(size: 12))
        .padding(.vertical, 3)
    }
}

// Devices
func kindIcon(_ k: String) -> String {
    let k = k.lowercased()
    if k.contains("router") || k.contains("network gear") { return "🛜" }
    if k.contains("camera") { return "📹" }
    if k.contains("printer") { return "🖨️" }
    if k.contains("tv") { return "📺" }
    if k.contains("windows") { return "🖥️" }
    if k.contains("this mac") || k.contains("apple") { return "💻" }
    if k.contains("server") { return "🗄️" }
    if k.contains("phone") { return "📱" }
    return "🔌"
}

struct DevicesTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ToolHeader(title: "Devices on this network", blurb: "Pings every address on your subnet, checks common ports and asks devices their names. "
                       + "New devices are flagged and you get a notification when an unknown one appears.", tab: "Devices", m: m)
            HStack(spacing: 6) {
                PillButton(title: "Scan network", prominent: true) { m.scanLan() }
                PillButton(title: "Quick scan (no ports)") { m.scanLan(ports: false) }
                if !m.lan.isEmpty {
                    Text("\(tbS(m.lan, "alive")) devices on \(tbS(m.lan, "subnet")), \(tbS(m.lan, "new")) new · \(tbS(m.lan, "secs")) s")
                        .font(.system(size: 12)).foregroundColor(.secondary)
                }
            }
            if !tbS(m.lan, "note").isEmpty {
                Text(tbS(m.lan, "note")).font(.system(size: 12)).foregroundColor(.orange)
            }
            if let hosts = m.lan["hosts"] as? [[String: Any]] {
                Scroller {
                    VStack(spacing: 3) {
                        ForEach(Array(hosts.enumerated()), id: \.offset) { i, h in
                            DeviceRow(h: h, selected: m.lanSelected == i)
                                .onTapGesture { m.lanSelected = i; m.lanLabel = tbS(h, "label") }
                        }
                    }
                }
                if m.lanSelected != nil {
                    HStack(spacing: 6) {
                        Text("Name this device:").font(.system(size: 12))
                        Field(placeholder: "e.g. Reception printer", text: $m.lanLabel, width: 240)
                        PillButton(title: "Save", prominent: true) { m.saveLabel() }
                        Text("Named devices count as known and never trigger new-device alerts.").font(.system(size: 11)).foregroundColor(.secondary)
                    }
                }
            }
        }
    }
}

struct DeviceRow: View {
    let h: [String: Any]
    let selected: Bool
    var body: some View {
        let ports = ((h["ports"] as? [[String: Any]]) ?? []).map { "\(tbS($0, "port")) \(tbS($0, "what"))" }.joined(separator: ", ")
        let label = tbS(h, "label"), name = tbS(h, "name")
        HStack(spacing: 8) {
            Text(kindIcon(tbS(h, "kind"))).frame(width: 22)
            VStack(alignment: .leading, spacing: 1) {
                Text(!label.isEmpty ? label : !name.isEmpty ? name : tbS(h, "kind")).font(.system(size: 12, weight: .semibold)).lineLimit(1)
                if !label.isEmpty || !name.isEmpty {
                    Text(tbS(h, "kind")).font(.system(size: 10)).foregroundColor(.secondary).lineLimit(1)
                }
            }
            .frame(width: 230, alignment: .leading)
            Text(tbS(h, "ip")).font(.system(size: 12, design: .monospaced)).frame(width: 115, alignment: .leading)
            Text(tbS(h, "vendor")).font(.system(size: 11)).lineLimit(1).frame(width: 170, alignment: .leading)
            Text(ports).font(.system(size: 11)).foregroundColor(.secondary).lineLimit(1)
            Spacer()
            if (h["new"] as? Bool) == true {
                Text("NEW").font(.system(size: 10, weight: .bold)).foregroundColor(.white).padding(.horizontal, 5).background(Capsule().fill(Color.orange))
            }
        }
        .padding(.vertical, 4).padding(.horizontal, 6)
        .background(RoundedRectangle(cornerRadius: 6).fill(selected ? Color.accentColor.opacity(0.15) : Color.clear))
        .contentShape(Rectangle())
    }
}

// Apps
struct AppsTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ToolHeader(title: "Which app is using the network", blurb: "Measures every app on this Mac for 5 seconds. "
                       + "Answers: is the network slow, or is a backup, update or video eating the bandwidth?", tab: "Apps", m: m)
            HStack(spacing: 6) {
                PillButton(title: "Measure now", prominent: true) { m.measureApps() }
                if let d = tbN(m.apps, "total_down_kbps"), let u = tbN(m.apps, "total_up_kbps") {
                    Text("This Mac total: \(tbRate(d)) down, \(tbRate(u)) up").font(.system(size: 12)).foregroundColor(.secondary)
                }
            }
            if let apps = m.apps["apps"] as? [[String: Any]] {
                let mx = max(apps.map { (tbN($0, "down_kbps") ?? 0) + (tbN($0, "up_kbps") ?? 0) }.max() ?? 1, 1)
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(apps.enumerated()), id: \.offset) { _, a in
                        let d = tbN(a, "down_kbps") ?? 0, u = tbN(a, "up_kbps") ?? 0
                        HStack(spacing: 8) {
                            Text(tbS(a, "app")).font(.system(size: 12, weight: .medium)).lineLimit(1).frame(width: 200, alignment: .leading)
                            HStack(spacing: 0) {
                                Rectangle().fill(Color.blue.opacity(0.7)).frame(width: 300 * CGFloat(d / mx))
                                Rectangle().fill(Color.orange.opacity(0.7)).frame(width: 300 * CGFloat(u / mx))
                            }
                            .frame(width: 300, height: 12, alignment: .leading)
                            Text("↓ \(tbRate(d))   ↑ \(tbRate(u))").font(.system(size: 11)).foregroundColor(.secondary)
                        }
                    }
                }
                Text("Blue = download, orange = upload.").font(.system(size: 11)).foregroundColor(.secondary)
            }
        }
    }
}

// Checkup
func statusIcon(_ s: String) -> String {
    switch s { case "ok": return "✅"; case "warn": return "⚠️"; case "fail": return "❌"; default: return "ℹ️" }
}

struct CheckupTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ToolHeader(title: "Network checkup", blurb: "One click checks Wi-Fi security, who hands out addresses (catches rogue routers), "
                       + "DNS speed against Cloudflare, Google, Quad9 and OpenDNS, login pages, packet size, proxy, IPv6 and which internet provider you are on.",
                       tab: "Checkup", m: m)
            PillButton(title: "Run checkup", prominent: true) { m.runCheckup() }
            if let checks = m.checkup["checks"] as? [[String: Any]] {
                Scroller {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(Array(checks.enumerated()), id: \.offset) { _, c in
                            HStack(alignment: .top, spacing: 8) {
                                Text(statusIcon(tbS(c, "status")))
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack {
                                        Text(tbS(c, "check")).font(.system(size: 12, weight: .semibold)).frame(width: 190, alignment: .leading)
                                        Text(tbS(c, "value")).font(.system(size: 12))
                                    }
                                    if !tbS(c, "explain").isEmpty {
                                        Text(tbS(c, "explain")).font(.system(size: 11)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                            }
                        }
                        if let race = m.checkup["dns_race"] as? [[String: Any]] {
                            Text("DNS race (median of 6 lookups)").font(.system(size: 12, weight: .bold)).padding(.top, 8)
                            let mx = max(race.compactMap { tbN($0, "median_ms") }.max() ?? 1, 1)
                            ForEach(Array(race.enumerated()), id: \.offset) { i, r in
                                HStack(spacing: 8) {
                                    Text((i == 0 ? "🏆 " : "") + tbS(r, "name")).font(.system(size: 12)).frame(width: 170, alignment: .leading)
                                    Text(tbS(r, "server")).font(.system(size: 11, design: .monospaced)).foregroundColor(.secondary).frame(width: 120, alignment: .leading)
                                    Capsule().fill(tbS(r, "name").hasPrefix("Your") ? Color.orange : Color.accentColor.opacity(0.6))
                                        .frame(width: 200 * CGFloat((tbN(r, "median_ms") ?? mx) / mx), height: 8)
                                    Text(tbMs(tbN(r, "median_ms"))).font(.system(size: 11))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// Access points
struct APTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ToolHeader(title: "Access point details", blurb: "Read from the beacons every access point broadcasts: how many devices it serves, how busy its channel is, "
                       + "fast-roaming support (k/v/r), security, Wi-Fi generation, transmit power and, when published, the AP's name or model.",
                       tab: "Access points", m: m)
            PillButton(title: "Refresh", prominent: true) { m.loadAps() }
            HStack(spacing: 0) {
                Group {
                    Text("Network").frame(width: 150, alignment: .leading)
                    Text("Signal").frame(width: 60, alignment: .leading)
                    Text("Ch").frame(width: 40, alignment: .leading)
                    Text("Clients").frame(width: 55, alignment: .leading)
                    Text("Busy").frame(width: 55, alignment: .leading)
                    Text("Roaming").frame(width: 65, alignment: .leading)
                }
                Group {
                    Text("Generation").frame(width: 85, alignment: .leading)
                    Text("Security").frame(width: 130, alignment: .leading)
                    Text("Name / model / room")
                }
            }
            .font(.system(size: 11, weight: .semibold)).foregroundColor(.secondary)
            Scroller {
                VStack(spacing: 2) {
                    ForEach(Array(m.aps.enumerated()), id: \.offset) { _, a in APRow(a: a) }
                }
            }
        }
    }
}

struct APRow: View {
    let a: [String: Any]
    var body: some View {
        let conn = (a["connected"] as? Bool) == true
        let util = tbN(a, "util_pct")
        let sec = tbS(a, "security")
        let extra = [tbS(a, "ap_name"), tbS(a, "model"), tbS(a, "zone")].filter { !$0.isEmpty }.joined(separator: " · ")
        HStack(spacing: 0) {
            Group {
                VStack(alignment: .leading, spacing: 0) {
                    Text((conn ? "★ " : "") + (tbS(a, "ssid").isEmpty ? "(hidden)" : tbS(a, "ssid"))).font(.system(size: 12, weight: conn ? .bold : .regular)).lineLimit(1)
                    Text(tbS(a, "bssid")).font(.system(size: 9, design: .monospaced)).foregroundColor(.secondary)
                }
                .frame(width: 150, alignment: .leading)
                Text("\(tbS(a, "rssi")) dBm").frame(width: 60, alignment: .leading)
                Text(tbS(a, "channel")).frame(width: 40, alignment: .leading)
                Text(tbS(a, "stations").isEmpty ? "–" : tbS(a, "stations")).frame(width: 55, alignment: .leading)
                Text(util.map { String(format: "%.0f%%", $0) } ?? "–").foregroundColor((util ?? 0) >= 70 ? .red : .primary).frame(width: 55, alignment: .leading)
                Text(tbS(a, "roaming")).frame(width: 65, alignment: .leading)
            }
            Group {
                Text(tbS(a, "gen")).frame(width: 85, alignment: .leading)
                Text(sec).foregroundColor(sec == "Open" || sec.contains("old") ? .red : .primary).frame(width: 130, alignment: .leading)
                Text(extra).foregroundColor(.secondary).lineLimit(1)
            }
            Spacer()
        }
        .font(.system(size: 12))
        .padding(.vertical, 3)
        .background(conn ? Color.accentColor.opacity(0.08) : Color.clear)
    }
}

// Live ping
struct PingTab: View {
    @ObservedObject var p: LivePinger
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Live ping").font(.system(size: 16, weight: .bold))
                Text("Pings your gateway and the internet every second, side by side (like gping). If only the internet lines spike, "
                     + "the problem is outside; if the gateway spikes too, it is your Wi-Fi or local network.")
                    .font(.system(size: 12)).foregroundColor(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 6) {
                Field(placeholder: "Extra target (optional, e.g. 10.0.0.20)", text: $p.custom, width: 260)
                PillButton(title: p.running ? "Restart" : "Start", prominent: true) { p.start() }
                if p.running { PillButton(title: "Stop") { p.stop() } }
            }
            let recent = p.points.filter { $0.t > Date().addingTimeInterval(-120) }
            Chart {
                ForEach(recent.filter { $0.ms != nil }) { pt in
                    LineMark(x: .value("Time", pt.t), y: .value("ms", pt.ms ?? 0))
                        .foregroundStyle(by: .value("Target", pt.target))
                        .interpolationMethod(.monotone)
                }
                ForEach(recent.filter { $0.ms == nil }) { pt in
                    PointMark(x: .value("Time", pt.t), y: .value("ms", 0)).foregroundStyle(Color.red).symbolSize(30)
                }
            }
            .chartYAxisLabel("milliseconds")
            .frame(height: 260)
            HStack(spacing: 18) {
                ForEach(p.targets.map { $0.0 }, id: \.self) { label in
                    let s = p.stats(label)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(label).font(.system(size: 12, weight: .bold))
                        Text("now \(tbMs(s.last))  avg \(tbMs(s.avg))").font(.system(size: 11))
                        Text("loss \(String(format: "%.0f%%", s.loss))  jitter \(tbMs(s.jitter))").font(.system(size: 11))
                            .foregroundColor(s.loss > 0 ? .red : .secondary)
                    }
                }
            }
            Text("Red dots on the zero line = lost pings. Stops automatically when you close the Toolbox.")
                .font(.system(size: 11)).foregroundColor(.secondary)
        }
    }
}

// Reports
struct ReportsTab: View {
    @ObservedObject var m: ToolboxModel
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ToolHeader(title: "Reports", blurb: "The monthly service report is built for meetings with whoever runs your network: internet uptime, every outage, "
                       + "watch-list uptime per device, fault time by type, speed tests, provider changes and ticket outcomes.", tab: "Reports", m: m)
            HStack(spacing: 6) {
                Text("Month:").font(.system(size: 12))
                PillButton(title: "This month", prominent: m.month == 0) { m.month = 0 }
                PillButton(title: "Last month", prominent: m.month == 1) { m.month = 1 }
            }
            HStack(spacing: 6) {
                PillButton(title: "Open service report", prominent: true) { m.slaReport(pdf: false) }
                PillButton(title: "Save as PDF…") { m.slaReport(pdf: true) }
            }
            Divider()
            HStack(spacing: 6) {
                PillButton(title: "Today's network report") {
                    m.status["Reports"] = "Opening today's report in your browser…"
                    runEngine(["report"]) { out in
                        let p = out.trimmingCharacters(in: .whitespacesAndNewlines)
                        if FileManager.default.fileExists(atPath: p) { NSWorkspace.shared.open(URL(fileURLWithPath: p)) }
                    }
                }
                PillButton(title: "Export data (CSV)") {
                    runEngine(["export"]) { out in
                        let p = out.trimmingCharacters(in: .whitespacesAndNewlines)
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)])
                    }
                }
            }
            Text("Uptime counts only the time this Mac was on and connected, and the report says how many hours that was.")
                .font(.system(size: 11)).foregroundColor(.secondary)
        }
    }
}
