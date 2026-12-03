// PacketPup - the pet: model, species skins, animated body, interactions, wandering. MIT licence.
//
// Interactions:  click = dashboard · double-click = pat (hearts, XP) · press and hold = talk (release to send)
//                drag = move · right-click = menu · Option+Cmd+T = talk from anywhere.
// Ideas borrowed (not code): RunCat (motion speed shows a metric), Shimeji / Desktop Goose (wandering),
// AgentPet (levels and achievements).

import AppKit
import SwiftUI

struct Species {
    let id: String
    let title: String
    let rest: String   // idle / calm face
    let move: String   // walking / alert face
}

let allSpecies: [Species] = [
    Species(id: "techie", title: "IT guy", rest: "🧑🏽‍💻", move: "🧑🏽‍💻"),   // vector-drawn, see Techie.swift
    Species(id: "dog", title: "Dog", rest: "🐶", move: "🐕"),
    Species(id: "cat", title: "Cat", rest: "🐱", move: "🐈"),
    Species(id: "fox", title: "Fox", rest: "🦊", move: "🦊"),
    Species(id: "rabbit", title: "Rabbit", rest: "🐰", move: "🐇"),
    Species(id: "panda", title: "Panda", rest: "🐼", move: "🐼"),
    Species(id: "hamster", title: "Hamster", rest: "🐹", move: "🐹"),
    Species(id: "penguin", title: "Penguin", rest: "🐧", move: "🐧"),
    Species(id: "owl", title: "Owl", rest: "🦉", move: "🦉"),
    Species(id: "dragon", title: "Dragon", rest: "🐲", move: "🐉"),
    Species(id: "robot", title: "Robot", rest: "🤖", move: "🤖"),
]

func species(_ id: String) -> Species { allSpecies.first { $0.id == id } ?? allSpecies[1] }

func moodColor(_ m: String) -> Color {
    switch m {
    case "CALM": return Color(red: 0.2, green: 0.75, blue: 0.45)
    case "SNIFFING": return Color(red: 0.25, green: 0.55, blue: 1.0)
    case "AGITATED": return Color(red: 1.0, green: 0.55, blue: 0.1)
    case "SICK": return Color(red: 0.95, green: 0.75, blue: 0.1)
    case "CRITICAL": return Color(red: 0.95, green: 0.15, blue: 0.15)
    default: return Color.gray
    }
}

final class PetModel: ObservableObject {
    @Published var mood = "CALM"
    @Published var headline = "Starting up"
    @Published var name = "Scout"
    @Published var speciesID = "dog"
    @Published var bubble: String?
    @Published var listening = false
    @Published var thinking = false
    @Published var walking = false
    @Published var facingRight = false
    @Published var heartsAt = Date.distantPast
    @Published var level = 1
    @Published var levelProgress = 0.0
    @Published var state: [String: Any] = [:]
    @Published var history: [HistoryPoint] = []
    @Published var dragging = false
    let techie = TechieDirector()

    func techieInputs(heartsAge: Double) -> TechieInputs {
        let em = state["email"] as? [String: Any] ?? [:]
        var i = TechieInputs()
        i.mood = mood; i.fault = (state["primary_fault"] as? String) ?? ""
        i.walking = walking; i.facingRight = facingRight; i.listening = listening; i.thinking = thinking
        i.heartsAge = heartsAge; i.dragging = dragging
        i.emailPending = (em["pending"] as? Int) ?? 0
        i.lastSent = em["last_sent_ts"] as? Double
        i.emailEnabled = (em["enabled"] as? Bool) ?? false
        i.provider = (state["provider_name"] as? String) ?? "your IT provider"
        i.hour = Calendar.current.component(.hour, from: Date())
        return i
    }
}

struct HistoryPoint: Identifiable {
    let id: Int
    let date: Date
    let ms: Double?
    let rssi: Double?
    let mood: String
}

struct PetBody: View {
    let mood: String
    let sp: Species
    let listening: Bool
    let thinking: Bool
    let walking: Bool
    let facingRight: Bool
    let heartsAge: Double
    let t: Double

    var body: some View {
        let c = moodColor(mood)
        let breathe = 1 + 0.035 * sin(t * 2 * .pi / 3.2)
        let pace = mood == "AGITATED" && !walking ? 14 * sin(t * 2 * .pi / 1.4) : 0
        let paceRight = cos(t * 2 * .pi / 1.4) > 0
        let flash = mood == "CRITICAL" ? 0.5 + 0.5 * sin(t * 2 * .pi / 0.7) : 0
        let droop = mood == "SICK" ? 9 + 3 * sin(t * 2 * .pi / 4) : 0
        let bob = walking ? abs(4 * sin(t * 2 * .pi / 0.45)) : (mood == "SNIFFING" ? 3 * sin(t * 2 * .pi / 0.5) : 0)
        let zf = (t / 2.6).truncatingRemainder(dividingBy: 1)
        let face = (walking || mood == "SNIFFING" || mood == "AGITATED") ? sp.move : sp.rest
        // emoji animals face left; flip to face right
        let flip: CGFloat = (walking ? facingRight : (mood == "AGITATED" && paceRight)) ? -1 : 1
        return ZStack {
            Circle()
                .fill(c.opacity(mood == "CRITICAL" ? 0.25 + 0.5 * flash : 0.22))
                .frame(width: 86, height: 86)
                .scaleEffect(mood == "CRITICAL" ? 1 + 0.14 * flash : 1)
            if mood == "SNIFFING" || listening {
                Circle().trim(from: 0, to: 0.22)
                    .stroke(listening ? Color.cyan : c, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    .frame(width: 98, height: 98)
                    .rotationEffect(.degrees(t * 260))
            }
            Text(face)
                .font(.system(size: 50))
                .scaleEffect(x: flip, y: 1)
                .scaleEffect(mood == "CALM" && !walking ? breathe : 1)
                .offset(x: pace, y: (mood == "SICK" ? 6 : 0) - bob)
                .rotationEffect(.degrees(droop))
                .saturation(mood == "SICK" ? 0.35 : 1)
                .opacity(mood == "OFFLINE" ? 0.45 : 1)
            if mood == "CALM" && !listening && !thinking && !walking && heartsAge > 2 {
                Text("z").font(.system(size: 13 + 5 * zf, weight: .heavy, design: .rounded))
                    .foregroundColor(.white.opacity(0.9))
                    .opacity(1 - zf)
                    .offset(x: 30 + 8 * zf, y: -26 - 16 * zf)
            }
            if heartsAge < 1.8 {
                ForEach(0..<3) { i in
                    Text("❤️").font(.system(size: 14 + CGFloat(i) * 3))
                        .offset(x: CGFloat(i - 1) * 22, y: -30 - CGFloat(heartsAge) * 34 - CGFloat(i % 2) * 8)
                        .opacity(max(0, 1 - heartsAge / 1.8))
                }
            }
            Text(badge).font(.system(size: 20)).offset(x: 34, y: -34)
                .opacity(mood == "CRITICAL" ? 0.4 + 0.6 * flash : 1)
            if thinking {
                HStack(spacing: 4) {
                    ForEach(0..<3) { i in
                        Circle().fill(Color.white).frame(width: 6, height: 6)
                            .opacity(0.3 + 0.7 * max(0, sin(t * 6 - Double(i))))
                    }
                }.offset(y: 44)
            }
        }
    }

    var badge: String {
        if listening { return "🎙️" }
        switch mood {
        case "SNIFFING": return "📡"
        case "AGITATED": return "❗"
        case "SICK": return "⚠️"
        case "CRITICAL": return "🚨"
        case "OFFLINE": return "💤"
        default: return ""
        }
    }
}

struct PetView: View {
    @ObservedObject var m: PetModel
    var body: some View {
        VStack(spacing: 6) {
            Spacer(minLength: 0)
            if let b = m.bubble {
                Text(b)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundColor(.white)
                    .multilineTextAlignment(.leading)
                    .padding(.horizontal, 10).padding(.vertical, 7)
                    .background(RoundedRectangle(cornerRadius: 10).fill(Color.black.opacity(0.8)))
                    .frame(maxWidth: 236)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Group { if m.speciesID == "techie" {
                TimelineView(.animation(minimumInterval: 1.0 / 30)) { ctx in
                    let t = ctx.date.timeIntervalSinceReferenceDate
                    TechieView(p: m.techie.pose(m.techieInputs(heartsAge: ctx.date.timeIntervalSince(m.heartsAt)), t: t),
                               t: t, mood: m.mood)
                }
                .frame(width: 176, height: 182)
            } else {
                TimelineView(.periodic(from: .now, by: (m.mood == "CALM" && !m.walking) ? 0.1 : 0.05)) { ctx in
                    PetBody(mood: m.mood, sp: species(m.speciesID), listening: m.listening, thinking: m.thinking,
                            walking: m.walking, facingRight: m.facingRight,
                            heartsAge: ctx.date.timeIntervalSince(m.heartsAt), t: ctx.date.timeIntervalSinceReferenceDate)
                }
                .frame(width: 110, height: 104)
            } }
            .help("\(m.headline)\nClick: dashboard · Hold: talk · Double-click: pat")
            HStack(spacing: 4) {
                Text("\(m.name) · \(m.mood == "OFFLINE" ? "engine off" : m.mood.lowercased())")
                Text("L\(m.level)").opacity(0.8)
            }
            .font(.system(size: 10, weight: .semibold, design: .rounded))
            .foregroundColor(.white)
            .padding(.horizontal, 7).padding(.vertical, 2)
            .background(Capsule().fill(moodColor(m.mood).opacity(0.9)))
        }
        .frame(width: 250, height: 300, alignment: .bottom)
    }
}

/// Click / double-click / press-and-hold / drag on a borderless panel.
final class PetHostingView: NSHostingView<PetView> {
    var onClick: (() -> Void)?
    var onDoubleClick: (() -> Void)?
    var onHoldStart: (() -> Void)?
    var onHoldEnd: (() -> Void)?
    var onMenu: ((NSEvent) -> Void)?
    var onMoved: (() -> Void)?
    var onDrag: ((Bool) -> Void)?
    var isDragging = false { didSet { if isDragging != oldValue { onDrag?(isDragging) } } }
    private var downAt: NSPoint = .zero
    private var originAt: NSPoint = .zero
    private var holdTimer: Timer?
    private var clickTimer: Timer?
    private var holding = false

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func mouseDown(with e: NSEvent) {
        downAt = NSEvent.mouseLocation
        originAt = window?.frame.origin ?? .zero
        isDragging = false
        holding = false
        if e.clickCount >= 2 {
            clickTimer?.invalidate()
            onDoubleClick?()
            return
        }
        holdTimer?.invalidate()
        holdTimer = Timer.scheduledTimer(withTimeInterval: 0.45, repeats: false) { [weak self] _ in
            guard let self = self, !self.isDragging else { return }
            self.holding = true
            self.onHoldStart?()
        }
    }

    override func mouseDragged(with e: NSEvent) {
        let p = NSEvent.mouseLocation
        let dx = p.x - downAt.x, dy = p.y - downAt.y
        if !holding && abs(dx) + abs(dy) > 3 {
            isDragging = true
            holdTimer?.invalidate()
        }
        if isDragging { window?.setFrameOrigin(NSPoint(x: originAt.x + dx, y: originAt.y + dy)) }
    }

    override func mouseUp(with e: NSEvent) {
        holdTimer?.invalidate()
        if holding {
            holding = false
            onHoldEnd?()
        } else if isDragging {
            isDragging = false
            onMoved?()
        } else if e.clickCount < 2 {
            clickTimer?.invalidate()
            clickTimer = Timer.scheduledTimer(withTimeInterval: NSEvent.doubleClickInterval, repeats: false) { [weak self] _ in
                self?.onClick?()
            }
        }
    }

    override func rightMouseDown(with e: NSEvent) { onMenu?(e) }
}

/// Shimeji-style stroll along the pet's current row. Walking speed follows network health (RunCat idea):
/// a fast, clean network gives a brisk trot; slow gateway replies make a sluggish shuffle.
final class Wanderer {
    weak var panel: NSPanel?
    let model: PetModel
    var enabled: () -> Bool
    var blocked: () -> Bool
    private var timer: Timer?
    private var phaseEnds = Date().addingTimeInterval(20)
    private var dir: CGFloat = -1

    init(panel: NSPanel, model: PetModel, enabled: @escaping () -> Bool, blocked: @escaping () -> Bool) {
        self.panel = panel
        self.model = model
        self.enabled = enabled
        self.blocked = blocked
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { [weak self] _ in self?.tick() }
    }

    private var speed: CGFloat {
        let ms = (model.state["gateway_ms"] as? Double) ?? 20
        return 42 * CGFloat(min(1.5, max(0.3, 20 / max(ms, 5))))
    }

    private func tick() {
        guard let panel = panel, let screen = panel.screen ?? NSScreen.main else { return }
        let allowed = enabled() && !blocked() && (model.mood == "CALM" || model.mood == "SNIFFING")
        if !allowed {
            if model.walking { model.walking = false }
            return
        }
        let now = Date()
        if now >= phaseEnds {
            if model.walking {
                model.walking = false
                phaseEnds = now.addingTimeInterval(Double.random(in: 25...70))  // nap
            } else {
                model.walking = true
                dir = Bool.random() ? 1 : -1
                phaseEnds = now.addingTimeInterval(Double.random(in: 4...10))
            }
        }
        guard model.walking else { return }
        let vf = screen.visibleFrame
        var o = panel.frame.origin
        o.x += dir * speed / 30
        let minX = vf.minX - 60, maxX = vf.maxX - panel.frame.width + 60
        if o.x < minX { o.x = minX; dir = 1 }
        if o.x > maxX { o.x = maxX; dir = -1 }
        model.facingRight = dir > 0
        panel.setFrameOrigin(o)
    }
}
