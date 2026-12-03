// PacketPup - click-the-pet dashboard: live charts (Stats/gping idea), health tiles, actions, typed questions,
// level and achievements. MIT licence.

import Charts
import SwiftUI

/// Set by `--snapshot`: AppKit-backed controls (TextField, ScrollView, ProgressView) do not render offscreen.
var isSnapshot = false

struct LevelBar: View {
    let value: Double
    var body: some View {
        ZStack(alignment: .leading) {
            Capsule().fill(Color.primary.opacity(0.12))
            Capsule().fill(LinearGradient(colors: [.blue, .green], startPoint: .leading, endPoint: .trailing))
                .frame(width: max(6, 110 * min(1, max(0, value))))
        }
        .frame(width: 110, height: 7)
    }
}

struct DashboardActions {
    var talk: () -> Void = {}
    var scanHere: () -> Void = {}
    var whyDrop: () -> Void = {}
    var speedTest: () -> Void = {}
    var devices: () -> Void = {}
    var walk: () -> Void = {}
    var report: () -> Void = {}
    var ticket: () -> Void = {}
    var toolbox: () -> Void = {}
    var settings: () -> Void = {}
    var toggleMute: () -> Void = {}
    var quit: () -> Void = {}
    var ask: (String, @escaping (String) -> Void) -> Void = { _, _ in }
}

final class DashboardModel: ObservableObject {
    @Published var answer: String = ""
    @Published var resultTitle: String = ""
    @Published var busy = false

    /// Immediate acknowledgment: every action shows what it is doing before the engine answers.
    func start(_ title: String, _ message: String) {
        resultTitle = title
        answer = message
        busy = true
    }

    func finish(_ text: String) {
        answer = text
        busy = false
    }
    @Published var unlocked: [[String: Any]] = []
    @Published var locked: [[String: Any]] = []
    @Published var xp = 0
}

private func quality(_ rssi: Double?) -> (String, Color) {
    guard let r = rssi else { return ("No data", .secondary) }
    if r >= -60 { return ("Excellent", .green) }
    if r >= -67 { return ("Good", .green) }
    if r >= -75 { return ("Fair", .orange) }
    return ("Weak", .red)
}

struct Tile: View {
    let title: String
    let value: String
    let sub: String
    let color: Color
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.system(size: 10, weight: .semibold)).foregroundColor(.secondary)
            Text(value).font(.system(size: 17, weight: .bold, design: .rounded)).foregroundColor(color)
                .lineLimit(1).minimumScaleFactor(0.6)
            Text(sub).font(.system(size: 10)).foregroundColor(.secondary).lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(8)
        .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.06)))
    }
}

/// Visible press + hover feedback so every tap is acknowledged.
struct PressStyle: ButtonStyle {
    @State private var hover = false
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(RoundedRectangle(cornerRadius: 8)
                .fill(configuration.isPressed ? Color.accentColor.opacity(0.35) : Color.primary.opacity(hover ? 0.12 : 0.06)))
            .scaleEffect(configuration.isPressed ? 0.94 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
            .onHover { hover = $0 }
    }
}

struct ActionButton: View {
    let icon: String
    let label: String
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            VStack(spacing: 3) {
                Text(icon).font(.system(size: 18))
                Text(label).font(.system(size: 10, weight: .medium)).lineLimit(1).minimumScaleFactor(0.8)
            }
            .frame(maxWidth: .infinity, minHeight: 46)
            .contentShape(Rectangle())
        }
        .buttonStyle(PressStyle())
    }
}

struct DashboardView: View {
    @ObservedObject var pet: PetModel
    @ObservedObject var dm: DashboardModel
    let actions: DashboardActions
    @State private var question = ""

    var s: [String: Any] { pet.state }
    func num(_ k: String) -> Double? { (s[k] as? Double) ?? (s[k] as? Int).map(Double.init) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            Text(pet.headline).font(.system(size: 13, weight: .medium)).fixedSize(horizontal: false, vertical: true)
            EmailCard(pending: ((s["email"] as? [String: Any])?["pending"] as? Int) ?? 0, petName: pet.name)
            tiles
            charts
            if let f = s["findings"] as? [String], !f.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    ForEach(f.prefix(3), id: \.self) { Text("• " + $0).font(.system(size: 11)).foregroundColor(.secondary) }
                }
            }
            actionsGrid
            resultPanel
            askBox
            achievements
            footer
        }
        .padding(14)
        .frame(width: 370)
    }

    var header: some View {
        HStack(spacing: 10) {
            Text(species(pet.speciesID).rest).font(.system(size: 34))
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text(pet.name).font(.system(size: 16, weight: .bold))
                    Text(pet.mood.capitalized).font(.system(size: 10, weight: .bold)).foregroundColor(.white)
                        .padding(.horizontal, 7).padding(.vertical, 2)
                        .background(Capsule().fill(moodColor(pet.mood)))
                }
                HStack(spacing: 6) {
                    Text("Level \(pet.level)").font(.system(size: 11, weight: .semibold))
                    LevelBar(value: pet.levelProgress)
                    Text("\(dm.xp) XP").font(.system(size: 10)).foregroundColor(.secondary)
                }
            }
            Spacer()
        }
    }

    var tiles: some View {
        let q = quality(num("rssi_dbm"))
        let ms = num("gateway_ms"), loss = num("gateway_loss_pct"), dns = num("dns_ms")
        let wan = (s["wan_ok"] as? Bool) ?? false
        let ssid = (s["ssid"] as? String) ?? "Hidden"
        let band = (s["band_ghz"] as? String).map { "\($0) GHz" } ?? ""
        return LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 3), spacing: 6) {
            Tile(title: "SIGNAL", value: num("rssi_dbm").map { "\(Int($0)) dBm" } ?? "-", sub: q.0, color: q.1)
            Tile(title: "GATEWAY", value: ms.map { "\(Int($0.rounded())) ms" } ?? "no reply",
                 sub: (loss ?? 0) > 0 ? "\(loss!)% loss" : "no loss", color: (ms ?? 99) <= 15 ? .green : (ms ?? 99) <= 40 ? .orange : .red)
            Tile(title: "INTERNET", value: wan ? "Up" : "Down", sub: dns.map { "DNS \(Int($0)) ms" } ?? "DNS -", color: wan ? .green : .red)
            Tile(title: "NETWORK", value: ssid, sub: "ch \(s["channel"] ?? "-") \(band)", color: .primary)
            Tile(title: "PLACE", value: ((s["zone_name"] as? String) ?? "Unknown").replacingOccurrences(of: " / ", with: ", "),
                 sub: "Scan here to teach me", color: .primary)
            Tile(title: "FAULT", value: (s["primary_fault"] as? String) ?? "None", sub: (s["sensor"] as? String) ?? "",
                 color: ((s["primary_fault"] as? String) ?? "None") == "None" ? .green : .orange)
        }
    }

    var charts: some View {
        VStack(alignment: .leading, spacing: 4) {
            if pet.history.count < 2 {
                Text("Last 30 minutes").font(.system(size: 10, weight: .semibold)).foregroundColor(.secondary)
                Text("Collecting data…").font(.system(size: 11)).foregroundColor(.secondary).frame(height: 60)
            } else {
                Text("Gateway delay, last 30 min (ms)").font(.system(size: 10, weight: .semibold)).foregroundColor(.secondary)
                Chart(pet.history.filter { $0.ms != nil }) { p in
                    LineMark(x: .value("Time", p.date), y: .value("Gateway ms", min(p.ms!, 300)))
                        .foregroundStyle(Color.orange)
                        .interpolationMethod(.monotone)
                }
                .chartXAxis(.hidden)
                .frame(height: 64)
                Text("Signal (dBm, higher is better)").font(.system(size: 10, weight: .semibold)).foregroundColor(.secondary)
                Chart(pet.history.filter { $0.rssi != nil }) { p in
                    AreaMark(x: .value("Time", p.date), yStart: .value("floor", -95), yEnd: .value("Signal", p.rssi!))
                        .foregroundStyle(LinearGradient(colors: [.green.opacity(0.45), .green.opacity(0.05)], startPoint: .top, endPoint: .bottom))
                    LineMark(x: .value("Time", p.date), y: .value("Signal", p.rssi!)).foregroundStyle(Color.green)
                }
                .chartYScale(domain: -95 ... -30)
                .frame(height: 64)
            }
        }
    }

    var actionsGrid: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 3), spacing: 6) {
            ActionButton(icon: "🧰", label: "Toolbox", action: actions.toolbox)
            ActionButton(icon: "🎙️", label: "Talk", action: actions.talk)
            ActionButton(icon: "📍", label: "Scan here", action: actions.scanHere)
            ActionButton(icon: "❓", label: "Why drop?", action: actions.whyDrop)
            ActionButton(icon: "⚡", label: "Speed test", action: actions.speedTest)
            ActionButton(icon: "📱", label: "Devices", action: actions.devices)
            ActionButton(icon: "🚶", label: "Walk test", action: actions.walk)
            ActionButton(icon: "📄", label: "Report", action: actions.report)
            ActionButton(icon: "🎫", label: "Ticket", action: actions.ticket)
        }
    }

    var askBox: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                if isSnapshot {
                    Text("Ask \(pet.name) anything about the network…").font(.system(size: 12)).foregroundColor(.secondary)
                        .frame(maxWidth: .infinity, minHeight: 22, alignment: .leading).padding(.horizontal, 6)
                        .background(RoundedRectangle(cornerRadius: 5).stroke(Color.primary.opacity(0.25)))
                } else {
                    TextField("Ask \(pet.name) anything about the network…", text: $question)
                        .textFieldStyle(.roundedBorder)
                        .onSubmit(send)
                }
                Button(dm.busy ? "…" : "Ask", action: send).disabled(dm.busy || question.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    @ViewBuilder var resultPanel: some View {
        if !dm.answer.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    if dm.busy && !isSnapshot { ProgressView().controlSize(.small) }
                    Text(dm.resultTitle.isEmpty ? "Result" : dm.resultTitle).font(.system(size: 11, weight: .bold))
                    Spacer()
                    if !dm.busy {
                        Button("✕") { dm.answer = "" }.buttonStyle(.plain).foregroundColor(.secondary)
                    }
                }
                if isSnapshot {
                    Text(dm.answer).font(.system(size: 12)).frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    ScrollView {
                        Text(dm.answer).font(.system(size: 12)).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(minHeight: 36, maxHeight: 170)
                    .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(9)
            .background(RoundedRectangle(cornerRadius: 8).fill(Color.accentColor.opacity(0.09)))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.accentColor.opacity(dm.busy ? 0.6 : 0.2), lineWidth: 1))
        }
    }

    func send() {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return }
        dm.start("“\(q)”", "Thinking…")
        actions.ask(q) { a in dm.finish(a) }
        question = ""
    }

    var achievements: some View {
        DisclosureGroup("Achievements \(dm.unlocked.count)/\(dm.unlocked.count + dm.locked.count)") {
            VStack(alignment: .leading, spacing: 3) {
                ForEach(Array(dm.unlocked.enumerated()), id: \.offset) { _, a in
                    Text("🏅 \(a["title"] as? String ?? ""): \(a["desc"] as? String ?? "")").font(.system(size: 11))
                }
                ForEach(Array(dm.locked.enumerated()), id: \.offset) { _, a in
                    Text("🔒 \(a["title"] as? String ?? ""): \(a["desc"] as? String ?? "")").font(.system(size: 11))
                        .foregroundColor(.secondary)
                }
            }
            .padding(.top, 4)
        }
        .font(.system(size: 11, weight: .semibold))
    }

    var footer: some View {
        HStack {
            Button("Settings…", action: actions.settings)
            Button(FileManager.default.fileExists(atPath: Paths.mute.path) ? "Unmute" : "Mute", action: actions.toggleMute)
            Spacer()
            Text("v\(appVersion)").font(.system(size: 10)).foregroundColor(.secondary)
            Button("Quit", action: actions.quit)
        }
        .controlSize(.small)
    }
}


/// A problem report the pet wrote and is waiting for you to approve.
struct EmailCard: View {
    let pending: Int
    let petName: String
    @State private var items: [[String: Any]] = []
    @State private var busy = ""
    @State private var showBody = false

    var body: some View {
        Group {
            if let m = items.first {
                VStack(alignment: .leading, spacing: 6) {
                    HStack {
                        Text("✉️ \(petName) wrote an email").font(.system(size: 12, weight: .bold))
                        Spacer()
                        if items.count > 1 { Text("+\(items.count - 1) more").font(.caption).foregroundColor(.secondary) }
                    }
                    Text((m["subject"] as? String) ?? "").font(.system(size: 11, weight: .semibold))
                    let to = (m["to"] as? [String]) ?? []
                    Text("To: " + (to.isEmpty ? "nobody yet (set it in Settings > Email)" : to.joined(separator: ", ")))
                        .font(.system(size: 10)).foregroundColor(to.isEmpty ? .orange : .secondary)
                    if let err = m["error"] as? String { Text("⚠️ " + err).font(.system(size: 10)).foregroundColor(.orange) }
                    DisclosureGroup("Show the email", isExpanded: $showBody) {
                        ScrollView { Text((m["body"] as? String) ?? "").font(.system(size: 10, design: .monospaced))
                            .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled) }
                            .frame(height: 150)
                    }.font(.system(size: 11))
                    HStack {
                        let direct = ((Config.load()["email"] as? [String: Any])?["method"] as? String) == "smtp"
                        if direct { Button("Send") { act(["email", "send", id(m), "--json"]) }.keyboardShortcut(.defaultAction) }
                        Button(direct ? "Open in Mail" : "Open in Mail to send") {
                            openMailDraft(to: to.joined(separator: ","), cc: ((m["cc"] as? [String]) ?? []).joined(separator: ","),
                                          subject: (m["subject"] as? String) ?? "", body: (m["body"] as? String) ?? "")
                            act(["email", "mark-sent", id(m), "--json"])
                        }
                        Button("Discard", role: .destructive) { act(["email", "discard", id(m), "--json"]) }
                        Text(busy).font(.caption).foregroundColor(.secondary)
                    }
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 10).fill(Color.blue.opacity(0.10)))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.blue.opacity(0.35)))
            }
        }
        .onAppear(perform: load)
        .onChange(of: pending) { _ in load() }
    }

    func id(_ m: [String: Any]) -> String { (m["id"] as? String) ?? "" }

    func load() {
        let o: [String: Any] = readJSON(Paths.data.appendingPathComponent("outbox.json")) ?? [:]
        items = ((o["items"] as? [[String: Any]]) ?? []).filter { ($0["status"] as? String) == "pending" }.reversed()
    }

    func act(_ args: [String]) {
        busy = "…"
        runEngine(args) { out in
            busy = (lastJSON(out)?["speak"] as? String) ?? ""
            load()
        }
    }
}
