// PacketPup - "IT guy" character: a vector-drawn technician with a 2-bone arm rig, poses, expressions and a
// small director that turns network events into a story (notice -> investigate -> "aha" -> desk -> email ->
// wait -> frustration or celebration). Everything is drawn with SwiftUI Canvas; no image assets. MIT licence.

import SwiftUI

// MARK: - pose model

enum TEyes { case dot, wide, happy, closed, squint, sleepy }
enum TMouth { case smile, open, grin, grit, flat, smirk }
enum THand { case fist, open, point, thumb, claw, cup }

enum TAct: String, CaseIterable {
    case idle, sip, phone, stretch, lookAround, glasses, walk, scan, startle, scratch, ponder, aha
    case typing, approve, waiting, sendMail, frustrated, frustratedDesk, headDesk, panic, celebrate
    case happy, listen, think, sleepDesk, dangle, watchful

    var seated: Bool { [.typing, .approve, .waiting, .sendMail, .frustratedDesk, .headDesk, .sleepDesk].contains(self) }
}

struct TPose {
    var dx: CGFloat = 0, y: CGFloat = 0, lean: CGFloat = 0
    var headTilt: CGFloat = 0, headDrop: CGFloat = 0, look: CGFloat = 0, lookY: CGFloat = 0
    var lh = CGPoint(x: -19, y: -40), rh = CGPoint(x: 19, y: -40)
    var lHand: THand = .fist, rHand: THand = .fist
    var lThigh: CGFloat = -3, lShin: CGFloat = -3, rThigh: CGFloat = 3, rShin: CGFloat = 3
    var sit: CGFloat = 0
    var eyeOpen: CGFloat = 1, eyes: TEyes = .dot, pupil = CGPoint.zero
    var browL: CGFloat = 0, browR: CGFloat = 0, raiseL: CGFloat = 0, raiseR: CGFloat = 0
    var mouth: TMouth = .smile, smile: CGFloat = 0.35, mouthOpen: CGFloat = 0, mouthX: CGFloat = 0
    var blush: CGFloat = 0, red: CGFloat = 0, glow: CGFloat = 0, sweat: CGFloat = 0, steam: CGFloat = 0
    var mug = 0            // 0 none, 1 in right hand, 2 on the desk
    var phone = 0          // 0 none, 1 in left hand, 2 at right ear
    var scanner = false, laptopOpen = true, armsFront = true, watch = false
    var headset: CGFloat = 0, signal: CGFloat = 0
    var bulb: CGFloat = 0, question: CGFloat = 0, exclaim: CGFloat = 0, zzz: CGFloat = 0, grumble: CGFloat = 0
    var envelope: CGFloat = -1, confetti: CGFloat = -1, hearts: CGFloat = -1, waves: CGFloat = 0, dots: CGFloat = 0
    var mailBadge: CGFloat = 0

    static func mix(_ a: TPose, _ b: TPose, _ f: CGFloat) -> TPose {
        var p = f < 0.5 ? a : b
        func l(_ x: CGFloat, _ y: CGFloat) -> CGFloat { x + (y - x) * f }
        func q(_ x: CGPoint, _ y: CGPoint) -> CGPoint { CGPoint(x: l(x.x, y.x), y: l(x.y, y.y)) }
        p.dx = l(a.dx, b.dx); p.y = l(a.y, b.y); p.lean = l(a.lean, b.lean)
        p.headTilt = l(a.headTilt, b.headTilt); p.headDrop = l(a.headDrop, b.headDrop)
        p.look = l(a.look, b.look); p.lookY = l(a.lookY, b.lookY)
        p.lh = q(a.lh, b.lh); p.rh = q(a.rh, b.rh); p.pupil = q(a.pupil, b.pupil)
        p.lThigh = l(a.lThigh, b.lThigh); p.lShin = l(a.lShin, b.lShin)
        p.rThigh = l(a.rThigh, b.rThigh); p.rShin = l(a.rShin, b.rShin)
        p.sit = l(a.sit, b.sit); p.eyeOpen = l(a.eyeOpen, b.eyeOpen)
        p.browL = l(a.browL, b.browL); p.browR = l(a.browR, b.browR)
        p.raiseL = l(a.raiseL, b.raiseL); p.raiseR = l(a.raiseR, b.raiseR)
        p.smile = l(a.smile, b.smile); p.mouthOpen = l(a.mouthOpen, b.mouthOpen); p.mouthX = l(a.mouthX, b.mouthX)
        p.blush = l(a.blush, b.blush); p.red = l(a.red, b.red); p.glow = l(a.glow, b.glow)
        p.sweat = l(a.sweat, b.sweat); p.steam = l(a.steam, b.steam); p.headset = l(a.headset, b.headset)
        p.bulb = l(a.bulb, b.bulb) * (b.bulb > 0 ? 1 : 0); p.question = l(a.question, b.question)
        p.exclaim = b.exclaim; p.zzz = l(a.zzz, b.zzz); p.grumble = b.grumble
        return p
    }
}

// MARK: - the choreography: one function per act. u = seconds in the act, t = global clock.

enum Techie {
    static func blink(_ t: Double) -> CGFloat {
        let ph = (t / 4.7 + 0.31 * sin(t / 11)).truncatingRemainder(dividingBy: 1)
        return ph < 0.028 ? 0.05 : 1
    }

    static func ease(_ x: Double) -> CGFloat { let c = min(1, max(0, x)); return CGFloat(c * c * (3 - 2 * c)) }

    static func walkLegs(_ p: inout TPose, phase φ: Double, dir: CGFloat, amount: CGFloat = 1) {
        let s = CGFloat(sin(φ)), k1 = CGFloat(max(0, sin(φ + .pi / 2))), k2 = CGFloat(max(0, sin(φ - .pi / 2)))
        p.lThigh = 24 * s * amount; p.rThigh = -24 * s * amount
        p.lShin = p.lThigh - dir * 30 * k1 * amount
        p.rShin = p.rThigh - dir * 30 * k2 * amount
        p.lh = CGPoint(x: -17 + 7 * s * amount, y: -41)
        p.rh = CGPoint(x: 17 + 7 * s * amount, y: -41)
        p.y -= abs(s) * 1.8 * amount
    }

    static func pose(_ a: TAct, u: Double, t: Double, walking: Bool = false, dir: CGFloat = 1) -> TPose {
        var p = TPose()
        let breathe = CGFloat(sin(t * 2 * .pi / 3.4))
        p.y = breathe * 0.6
        p.eyeOpen = blink(t)
        switch a {
        case .idle:
            p.look = 0.3 * CGFloat(sin(t / 5.3)); p.pupil = CGPoint(x: p.look, y: 0)
            p.lean = 1.5 * CGFloat(sin(t / 7))
            p.smile = 0.35
        case .sip:
            let ph = u.truncatingRemainder(dividingBy: 6.5)
            let lift = ease((ph - 1.4) / 0.6) * (1 - ease((ph - 3.4) / 0.6))
            p.mug = 1
            p.rh = CGPoint(x: 13 - 8 * lift, y: -60 - 27 * lift)
            p.headTilt = -6 * lift
            p.eyes = lift > 0.6 ? .closed : .dot
            p.smile = ph > 3.6 && ph < 4.8 ? 0.7 : 0.35
            if ph > 3.6 && ph < 4.8 { p.eyes = .happy }
        case .phone:
            p.phone = 1
            p.lh = CGPoint(x: -4, y: -66); p.lHand = .fist
            p.rh = CGPoint(x: 1, y: -63 + 1.4 * CGFloat(sin(t * 13)))
            p.lookY = 1; p.look = -0.3; p.headTilt = 5; p.pupil = CGPoint(x: -0.3, y: 1)
            let ph = u.truncatingRemainder(dividingBy: 7)
            if ph > 3 && ph < 4.2 { p.eyes = .happy; p.mouth = .open; p.mouthOpen = 0.35 }
        case .stretch:
            let k = ease(u / 0.6) * (1 - ease((u - 3.8) / 0.6))
            p.lh = CGPoint(x: -18 + 10 * k, y: -44 - 84 * k); p.rh = CGPoint(x: 18 - 10 * k, y: -44 - 84 * k)
            p.lHand = .open; p.rHand = .open
            p.lean = 6 * CGFloat(sin(u * 1.5)) * k
            p.eyes = k > 0.5 ? .closed : .dot
            if u > 1 && u < 3 { p.mouth = .open; p.mouthOpen = 0.9 }
            p.y -= 1.5 * k
        case .lookAround:
            p.lh = CGPoint(x: -12, y: -46); p.rh = CGPoint(x: 12, y: -46)
            p.look = CGFloat(sin(u * 1.3)); p.pupil = CGPoint(x: p.look, y: 0)
            p.raiseL = 1; p.raiseR = 1; p.smile = 0.2
        case .glasses:
            let k = ease(u / 0.5) * (1 - ease((u - 1.6) / 0.5))
            p.rh = CGPoint(x: 18 - 16 * k, y: -44 - 54 * k); p.rHand = k > 0.5 ? .point : .fist
            p.mouth = .smirk; p.raiseR = 1.8 * k
        case .walk:
            walkLegs(&p, phase: t * 2 * .pi / 0.6, dir: dir)
            p.look = dir; p.pupil = CGPoint(x: dir, y: 0); p.lean = dir * 3; p.smile = 0.4
        case .scan:
            if walking { walkLegs(&p, phase: t * 2 * .pi / 0.75, dir: dir); p.look = dir }
            else { p.look = 0.5 * CGFloat(sin(u * 0.9)) }
            p.scanner = true
            p.rh = CGPoint(x: 9, y: -64); p.lh = CGPoint(x: -12, y: -46)
            p.lookY = 0.7; p.pupil = CGPoint(x: 0.4, y: 1); p.signal = 1
            p.raiseR = 1.2; p.smile = 0.1
        case .startle:
            let hop = CGFloat(sin(min(u / 0.35, 1) * .pi))
            p.y -= 7 * hop
            let k = ease(u / 0.15)
            p.lh = CGPoint(x: -18 - 7 * k, y: -44 - 40 * k); p.rh = CGPoint(x: 18 + 7 * k, y: -44 - 40 * k)
            p.lHand = .open; p.rHand = .open
            p.eyes = .wide; p.eyeOpen = 1; p.raiseL = 3; p.raiseR = 3
            p.mouth = .open; p.mouthOpen = 0.7; p.exclaim = 1; p.sweat = 0.6
        case .scratch, .ponder:
            let move = CGFloat(cos(u * 2 * .pi / 3.6))
            p.dx = 9 * CGFloat(sin(u * 2 * .pi / 3.6))
            let face: CGFloat = move >= 0 ? 0.7 : -0.7
            walkLegs(&p, phase: u * 2 * .pi / 0.9, dir: face, amount: min(1, abs(move) * 1.3))
            p.look = face
            if a == .scratch {
                p.rh = CGPoint(x: 12 + face * 2, y: -115 + 1.6 * CGFloat(sin(t * 20))); p.rHand = .claw
                p.lh = CGPoint(x: -12, y: -46)
                p.raiseR = 3; p.browL = -1.2; p.mouth = .flat; p.mouthX = 1.5
                p.pupil = CGPoint(x: -0.4, y: -1)
            } else {
                p.rh = CGPoint(x: 3 + face * 3, y: -82); p.rHand = .fist
                p.lh = CGPoint(x: 9, y: -60)
                p.pupil = CGPoint(x: 0.6, y: -1); p.raiseL = 2; p.browR = 1; p.mouth = .flat
                p.dots = 0.6
            }
            p.question = 1
        case .aha:
            p.y -= 5 * CGFloat(sin(min(u / 0.3, 1) * .pi))
            let k = ease(u / 0.25)
            p.rh = CGPoint(x: 18 + 2 * k, y: -44 - 68 * k); p.rHand = .point
            p.lh = CGPoint(x: -12, y: -46)
            p.eyes = u < 0.8 ? .wide : .happy; p.eyeOpen = 1
            p.raiseL = 3; p.raiseR = 3; p.mouth = .grin
            p.bulb = min(1, CGFloat(u * 4))
        case .typing:
            p.sit = 1; p.armsFront = false; p.glow = 1
            let j = CGFloat(sin(t * 17))
            p.lh = CGPoint(x: -7, y: -56 + 1.5 * j); p.rh = CGPoint(x: 7, y: -56 - 1.5 * j)
            p.lean = 0.8 * j * 0.4; p.lookY = 0.8; p.pupil = CGPoint(x: 0, y: 1)
            p.eyeOpen = 0.75 * blink(t); p.browL = -1; p.browR = -1; p.mouth = .flat
            let ph = u.truncatingRemainder(dividingBy: 8)
            if ph > 6.8 { p.lookY = 0; p.pupil = .zero; p.eyeOpen = blink(t); p.raiseR = 1 }   // a glance at you
            p.mug = 2
        case .approve:
            p.sit = 1; p.glow = 0.6; p.mug = 2
            let ph = u.truncatingRemainder(dividingBy: 6)
            p.lh = CGPoint(x: -28, y: -55); p.lHand = .open
            p.rh = CGPoint(x: 26, y: -68 + 1.5 * CGFloat(sin(t * 4))); p.rHand = .thumb
            if ph < 4 { p.look = 0; p.raiseL = 2; p.raiseR = 2; p.smile = 0.5; p.eyes = .wide }
            else { p.lookY = 0.8; p.pupil = CGPoint(x: -0.3, y: 1); p.mouth = .smirk }
            p.mailBadge = 1
        case .waiting:
            p.sit = 1; p.glow = 0.5; p.mug = 2
            let ph = u.truncatingRemainder(dividingBy: 16)
            p.mouth = .flat; p.browL = -0.6; p.browR = -0.6
            if ph < 8 {        // chin in hand, fingers drumming
                p.lh = CGPoint(x: -3, y: -82); p.headTilt = -4
                p.rh = CGPoint(x: 27, y: -55 - 1.2 * CGFloat(abs(sin(t * 9)))); p.rHand = .open
                p.eyeOpen = 0.65 * blink(t); p.look = 0.3
            } else if ph < 11 { // sip
                let lift = ease((ph - 8.3) / 0.5) * (1 - ease((ph - 10.2) / 0.5))
                p.mug = lift > 0.05 ? 1 : 2
                p.rh = CGPoint(x: 27 - 22 * lift, y: -55 - 31 * lift)
                p.lh = CGPoint(x: -24, y: -55); p.lHand = .open
                p.eyes = lift > 0.6 ? .closed : .dot
            } else if ph < 14 { // check the watch
                p.watch = true
                p.lh = CGPoint(x: -6, y: -84); p.rh = CGPoint(x: 24, y: -55); p.rHand = .open
                p.lookY = 0.6; p.look = -0.4; p.pupil = CGPoint(x: -0.6, y: 1); p.raiseL = 1.5
            } else {            // sigh
                p.lean = -2; p.eyes = .closed; p.mouth = .open; p.mouthOpen = 0.25
                p.lh = CGPoint(x: -24, y: -55); p.rh = CGPoint(x: 24, y: -55); p.lHand = .open; p.rHand = .open
            }
        case .sendMail:
            p.sit = 1; p.glow = 1; p.mug = 2
            if u < 0.5 {
                p.rh = CGPoint(x: 14, y: -96); p.rHand = .point; p.lh = CGPoint(x: -7, y: -56)
                p.eyes = .squint; p.mouth = .grit
            } else if u < 1.2 {
                p.rh = CGPoint(x: 6, y: -57); p.lh = CGPoint(x: -7, y: -56); p.armsFront = false
                p.y += u < 0.65 ? 1.5 : 0; p.mouth = .grin; p.eyes = .happy
            } else {
                let k = ease((u - 1.2) / 0.4)
                p.lh = CGPoint(x: -7 - 6 * k, y: -56 - 54 * k); p.rh = CGPoint(x: 6 + 7 * k, y: -57 - 53 * k)
                p.lean = -2 * k; p.eyes = .happy; p.mouth = .grin; p.lHand = .open; p.rHand = .open
            }
            p.envelope = CGFloat(max(0, (u - 0.6) / 1.9))
        case .frustrated:
            let ph = u.truncatingRemainder(dividingBy: 7)
            p.red = 0.45; p.steam = 1; p.grumble = 1
            p.rShin = 3 + 7 * CGFloat(max(0, sin(t * 10))); p.rThigh = 3 + 4 * CGFloat(max(0, sin(t * 10)))
            if ph < 3.5 {   // facepalm
                p.rh = CGPoint(x: 4, y: -98); p.rHand = .open; p.lh = CGPoint(x: -12, y: -46)
                p.headTilt = 8; p.mouth = .smile; p.smile = -0.6; p.eyes = .closed
            } else {        // both hands in the hair
                p.lh = CGPoint(x: -14, y: -116); p.rh = CGPoint(x: 14, y: -116); p.lHand = .claw; p.rHand = .claw
                p.headTilt = 6 * CGFloat(sin(t * 14)); p.mouth = .grit; p.eyes = .squint
                p.browL = -2; p.browR = -2; p.red = 0.65
            }
        case .frustratedDesk:
            p.sit = 1; p.glow = 0.8; p.mug = 2
            p.lh = CGPoint(x: -14, y: -116); p.rh = CGPoint(x: 14, y: -116); p.lHand = .claw; p.rHand = .claw
            p.headTilt = 5 * CGFloat(sin(t * 12)); p.mouth = .grit; p.eyes = .squint
            p.browL = -2; p.browR = -2; p.red = 0.6; p.steam = 1; p.grumble = 1
        case .headDesk:
            p.sit = 1; p.glow = 0.7; p.mug = 2
            let k = ease(u / 0.35)
            p.headDrop = 23 * k; p.headTilt = 4
            p.lh = CGPoint(x: -31, y: -55); p.rh = CGPoint(x: 31, y: -55); p.lHand = .open; p.rHand = .open
            p.eyes = .closed; p.mouth = .smile; p.smile = -0.5
            p.grumble = u > 0.6 ? 0.7 : 0
        case .panic:
            p.dx = 7 * CGFloat(sin(u * 2 * .pi / 1.6))
            let face: CGFloat = cos(u * 2 * .pi / 1.6) >= 0 ? 0.6 : -0.6
            walkLegs(&p, phase: u * 2 * .pi / 0.5, dir: face, amount: 0.8)
            p.phone = 2; p.rh = CGPoint(x: 15, y: -97); p.lh = CGPoint(x: -12, y: -114); p.lHand = .open
            p.eyes = .wide; p.raiseL = 2; p.raiseR = 2; p.browL = 1.5; p.browR = 1.5
            p.mouth = .open; p.mouthOpen = 0.3 + 0.5 * CGFloat(abs(sin(t * 9)))
            p.sweat = 1; p.look = face * 0.5
        case .celebrate:
            if u < 2.2 { p.y -= 9 * CGFloat(abs(sin(u * .pi / 0.55))) }
            let k = ease(u / 0.2)
            p.lh = CGPoint(x: -18 - 6 * k, y: -44 - 74 * k); p.rh = CGPoint(x: 18 + 6 * k, y: -44 - 74 * k)
            p.eyes = .happy; p.mouth = .grin; p.confetti = CGFloat(u / 3.4)
            p.lThigh = -8; p.rThigh = 8; p.lShin = -4; p.rShin = 4
        case .happy:
            p.blush = 1; p.eyes = .happy; p.mouth = .grin
            p.rh = CGPoint(x: 22 + 3 * CGFloat(sin(t * 12)), y: -104); p.rHand = .open
            p.lh = CGPoint(x: -12, y: -46)
        case .listen:
            p.headset = 1; p.rh = CGPoint(x: 18, y: -101); p.rHand = .cup
            p.lean = 4; p.look = 0.4; p.eyes = .wide; p.eyeOpen = blink(t)
            p.raiseL = 1.5; p.raiseR = 1.5; p.mouth = .open; p.mouthOpen = 0.15; p.waves = 1
        case .think:
            p.rh = CGPoint(x: 3, y: -82); p.lh = CGPoint(x: 10, y: -60)
            p.pupil = CGPoint(x: 0.7, y: -1); p.raiseL = 2; p.mouth = .flat; p.mouthX = -1; p.dots = 1; p.look = 0.4
        case .sleepDesk:
            p.sit = 1; p.laptopOpen = false; p.glow = 0; p.mug = 2
            p.headDrop = 24; p.headTilt = 6
            p.lh = CGPoint(x: -10, y: -52); p.rh = CGPoint(x: 12, y: -52)
            p.eyes = .closed; p.mouth = .open; p.mouthOpen = 0.12 + 0.08 * breathe; p.zzz = 1
            p.y = breathe * 0.8
        case .dangle:
            p.lh = CGPoint(x: -10, y: -126); p.rh = CGPoint(x: 10, y: -126); p.lHand = .open; p.rHand = .open
            let sw = CGFloat(sin(t * 4))
            p.lThigh = 10 * sw; p.rThigh = 10 * sw; p.lShin = 14 * sw; p.rShin = 14 * sw
            p.eyes = .wide; p.mouth = .open; p.mouthOpen = 0.5; p.sweat = 0.4; p.y = -2
        case .watchful:
            p.lh = CGPoint(x: 9, y: -60); p.rh = CGPoint(x: -9, y: -58)
            p.rShin = 3 + 6 * CGFloat(max(0, sin(t * 8))); p.rThigh = 3 + 3 * CGFloat(max(0, sin(t * 8)))
            p.browL = -1.2; p.browR = -1.2; p.mouth = .flat; p.mouthX = 1; p.eyeOpen = 0.8 * blink(t)
            p.scanner = false
        }
        return p
    }

    // MARK: drawing

    static let skin = Color(red: 0.72, green: 0.51, blue: 0.37)
    static let skinShade = Color(red: 0.58, green: 0.39, blue: 0.27)
    static let hair = Color(red: 0.11, green: 0.09, blue: 0.08)
    static let shirt = Color(red: 0.56, green: 0.72, blue: 0.91)
    static let shirtShade = Color(red: 0.43, green: 0.58, blue: 0.79)
    static let pants = Color(red: 0.23, green: 0.25, blue: 0.31)
    static let ink = Color(red: 0.12, green: 0.10, blue: 0.12)

    static func dir(_ deg: CGFloat) -> CGPoint { let r = deg * .pi / 180; return CGPoint(x: sin(r), y: cos(r)) }
    static func add(_ a: CGPoint, _ d: CGPoint, _ len: CGFloat) -> CGPoint { CGPoint(x: a.x + d.x * len, y: a.y + d.y * len) }

    static func line(_ pts: [CGPoint]) -> Path {
        var p = Path()
        p.move(to: pts[0])
        for q in pts.dropFirst() { p.addLine(to: q) }
        return p
    }

    static func limb(_ c: GraphicsContext, _ pts: [CGPoint], _ w: CGFloat, _ col: Color) {
        let path = line(pts)
        c.stroke(path, with: .color(ink), style: StrokeStyle(lineWidth: w + 2.4, lineCap: .round, lineJoin: .round))
        c.stroke(path, with: .color(col), style: StrokeStyle(lineWidth: w, lineCap: .round, lineJoin: .round))
    }

    static func blob(_ c: GraphicsContext, _ path: Path, _ col: Color, _ lw: CGFloat = 1.3) {
        c.fill(path, with: .color(col))
        c.stroke(path, with: .color(ink), lineWidth: lw)
    }

    static func ik(_ s: CGPoint, _ target: CGPoint, _ a: CGFloat, _ b: CGFloat, outward: CGFloat) -> (CGPoint, CGPoint) {
        var dx = target.x - s.x, dy = target.y - s.y
        var d = (dx * dx + dy * dy).squareRoot()
        if d < 0.001 { dx = 0; dy = 1; d = 1 }
        let dc = min(max(d, abs(a - b) + 0.5), a + b - 0.01)
        let ux = dx / d, uy = dy / d
        let hand = CGPoint(x: s.x + ux * dc, y: s.y + uy * dc)
        let cosA = (a * a + dc * dc - b * b) / (2 * a * dc)
        let ang = acos(min(1, max(-1, cosA)))
        func rot(_ g: CGFloat) -> CGPoint {
            CGPoint(x: s.x + a * (ux * cos(g) - uy * sin(g)), y: s.y + a * (ux * sin(g) + uy * cos(g)))
        }
        let e1 = rot(ang), e2 = rot(-ang)
        func score(_ e: CGPoint) -> CGFloat { (e.x - s.x) * outward + (e.y - s.y) * 0.35 }
        return (score(e1) >= score(e2) ? e1 : e2, hand)
    }

    /// Draws the whole scene with the feet at `origin`.
    static func draw(_ c0: GraphicsContext, origin: CGPoint, p: TPose, t: Double, mood: String) {
        var c = c0
        c.translateBy(x: origin.x + p.dx, y: origin.y)
        let seated = p.sit > 0.5
        let drop: CGFloat = 13 * p.sit
        // floor shadow and mood glow
        let lift = max(0, -p.y)
        let sh = Path(ellipseIn: CGRect(x: -24 + lift * 0.4, y: -3, width: 48 - lift * 0.8, height: 7))
        c.fill(Path(ellipseIn: CGRect(x: -32, y: -5, width: 64, height: 11)), with: .color(moodColor(mood).opacity(seated ? 0.14 : 0.28)))
        c.fill(sh, with: .color(.black.opacity(0.28)))

        if seated { drawChair(c, drop: drop) }
        // legs (hidden behind the desk when seated)
        if p.sit < 0.95 {
            var lc = c
            lc.opacity = Double(1 - p.sit)
            lc.translateBy(x: 0, y: p.y)
            drawLegs(lc, p)
        }
        // upper body
        var u = c
        u.translateBy(x: 0, y: p.y + drop)
        u.translateBy(x: 0, y: -40); u.rotate(by: .degrees(Double(p.lean))); u.translateBy(x: 0, y: 40)
        drawTorso(u, p, t: t)
        var h = u
        h.translateBy(x: 0, y: -80 + p.headDrop); h.rotate(by: .degrees(Double(p.headTilt))); h.translateBy(x: 0, y: 80)
        if !(seated && !p.armsFront) { }
        if seated && !p.armsFront {
            drawArms(u, p)
            drawHead(h, p, t: t)
            drawDesk(c, p, t: t)
        } else if seated {
            drawHead(h, p, t: t)
            drawDesk(c, p, t: t)
            drawArms(u, p)
        } else {
            drawHead(h, p, t: t)
            drawArms(u, p)
        }
        drawProps(c, u, p, t: t, drop: drop)
        drawEffects(c, p, t: t, drop: drop)
    }

    static func drawChair(_ c: GraphicsContext, drop: CGFloat) {
        let back = Path(roundedRect: CGRect(x: -22, y: -92 + drop, width: 44, height: 56), cornerRadius: 9)
        blob(c, back, Color(red: 0.21, green: 0.23, blue: 0.29))
        c.fill(Path(roundedRect: CGRect(x: -17, y: -87 + drop, width: 34, height: 12), cornerRadius: 5),
               with: .color(.white.opacity(0.08)))
    }

    static func drawLegs(_ c: GraphicsContext, _ p: TPose) {
        for (side, th, sn) in [(CGFloat(-1), p.lThigh, p.lShin), (CGFloat(1), p.rThigh, p.rShin)] {
            let hip = CGPoint(x: 6.5 * side, y: -40)
            let knee = add(hip, dir(th), 20)
            let foot = add(knee, dir(sn), 19)
            limb(c, [hip, knee, foot], 10.5, pants)
            let shoe = Path(roundedRect: CGRect(x: foot.x - 7 + side * 2, y: foot.y - 5.5, width: 15, height: 7.5), cornerRadius: 3.5)
            blob(c, shoe, Color(red: 0.32, green: 0.21, blue: 0.15))
            c.stroke(line([CGPoint(x: foot.x - 6 + side * 2, y: foot.y + 1), CGPoint(x: foot.x + 7 + side * 2, y: foot.y + 1)]),
                     with: .color(.white.opacity(0.9)), lineWidth: 1.6)
        }
    }

    static func drawTorso(_ c: GraphicsContext, _ p: TPose, t: Double) {
        // neck
        c.fill(Path(roundedRect: CGRect(x: -4.5, y: -84, width: 9, height: 9), cornerRadius: 2), with: .color(skinShade))
        var b = Path()
        b.move(to: CGPoint(x: -13, y: -77))
        b.addQuadCurve(to: CGPoint(x: -18.5, y: -70), control: CGPoint(x: -18.5, y: -77))
        b.addLine(to: CGPoint(x: -15.5, y: -41))
        b.addQuadCurve(to: CGPoint(x: -12, y: -37.5), control: CGPoint(x: -15.5, y: -37.5))
        b.addLine(to: CGPoint(x: 12, y: -37.5))
        b.addQuadCurve(to: CGPoint(x: 15.5, y: -41), control: CGPoint(x: 15.5, y: -37.5))
        b.addLine(to: CGPoint(x: 18.5, y: -70))
        b.addQuadCurve(to: CGPoint(x: 13, y: -77), control: CGPoint(x: 18.5, y: -77))
        b.closeSubpath()
        blob(c, b, shirt)
        // shading on one side
        var s = c
        s.clip(to: b)
        s.fill(Path(CGRect(x: 9, y: -80, width: 12, height: 45)), with: .color(shirtShade.opacity(0.45)))
        // placket and buttons
        c.stroke(line([CGPoint(x: 0, y: -75), CGPoint(x: 0, y: -43)]), with: .color(shirtShade), lineWidth: 1)
        for yy in [-67.0, -59.0, -51.0] {
            c.fill(Path(ellipseIn: CGRect(x: -1.1, y: yy - 1.1, width: 2.2, height: 2.2)), with: .color(.white.opacity(0.9)))
        }
        // pocket + pen
        c.stroke(Path(roundedRect: CGRect(x: 4.5, y: -68, width: 7.5, height: 7.5), cornerRadius: 1.5), with: .color(shirtShade), lineWidth: 1)
        c.stroke(line([CGPoint(x: 6.6, y: -71.5), CGPoint(x: 6.6, y: -66)]), with: .color(Color(red: 0.15, green: 0.3, blue: 0.75)),
                 style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
        // belt
        c.fill(Path(CGRect(x: -15.6, y: -43.5, width: 31.2, height: 4.2)), with: .color(Color(red: 0.26, green: 0.17, blue: 0.12)))
        c.fill(Path(roundedRect: CGRect(x: -2.6, y: -44, width: 5.2, height: 5.2), cornerRadius: 1), with: .color(Color(white: 0.75)))
        // collar
        for sd in [CGFloat(-1), 1] {
            var k = Path()
            k.move(to: CGPoint(x: 1 * sd, y: -78)); k.addLine(to: CGPoint(x: 8 * sd, y: -79))
            k.addLine(to: CGPoint(x: 4.5 * sd, y: -71)); k.closeSubpath()
            blob(c, k, Color(red: 0.68, green: 0.81, blue: 0.96), 1)
        }
        // lanyard and ID badge
        let sway = CGFloat(sin(t * 1.7)) * 1.2 + p.lean * 0.3
        let bx = 1.5 + sway
        let red = Color(red: 0.86, green: 0.22, blue: 0.27)
        c.stroke(line([CGPoint(x: -5, y: -77), CGPoint(x: bx - 2.6, y: -57)]), with: .color(red), lineWidth: 1.7)
        c.stroke(line([CGPoint(x: 5, y: -77), CGPoint(x: bx + 2.6, y: -57)]), with: .color(red), lineWidth: 1.7)
        let card = Path(roundedRect: CGRect(x: bx - 4.2, y: -58, width: 8.4, height: 10.5), cornerRadius: 1.4)
        blob(c, card, .white, 0.9)
        c.fill(Path(CGRect(x: bx - 3.6, y: -57.4, width: 7.2, height: 2.4)), with: .color(Color(red: 0.2, green: 0.45, blue: 0.85)))
        c.fill(Path(CGRect(x: bx - 2.8, y: -53.8, width: 2.8, height: 3.2)), with: .color(Color(white: 0.7)))
        c.stroke(line([CGPoint(x: bx + 0.8, y: -53), CGPoint(x: bx + 3, y: -53)]), with: .color(Color(white: 0.6)), lineWidth: 0.7)
        c.stroke(line([CGPoint(x: bx + 0.8, y: -51.3), CGPoint(x: bx + 3, y: -51.3)]), with: .color(Color(white: 0.6)), lineWidth: 0.7)
    }

    static let upperArm: CGFloat = 18.5, foreArm: CGFloat = 17.5

    /// Shoulders rise (a shrug) when the hand reaches above the head, so overhead poses are reachable.
    static func shoulder(_ side: CGFloat, _ target: CGPoint) -> CGPoint {
        let lift = min(9, max(0, (-target.y - 98) * 0.55))
        return CGPoint(x: 15.5 * side - side * lift * 0.15, y: -72 - lift)
    }

    static func hand(_ side: CGFloat, _ target: CGPoint) -> CGPoint {
        ik(shoulder(side, target), target, upperArm, foreArm, outward: side).1
    }

    static func drawArms(_ c: GraphicsContext, _ p: TPose) {
        for (side, target, shape) in [(CGFloat(-1), p.lh, p.lHand), (CGFloat(1), p.rh, p.rHand)] {
            let s = shoulder(side, target)
            let (e, hnd) = ik(s, target, upperArm, foreArm, outward: side)
            limb(c, [s, e], 8.6, shirt)                                  // sleeve
            let d = CGPoint(x: (hnd.x - e.x), y: (hnd.y - e.y))
            let len = max(0.01, (d.x * d.x + d.y * d.y).squareRoot())
            let ud = CGPoint(x: d.x / len, y: d.y / len)
            limb(c, [add(e, ud, 2.5), hnd], 6.6, skin)                   // forearm
            limb(c, [e, add(e, ud, 3)], 9.2, shirtShade)                 // rolled cuff
            if p.watch && side < 0 {
                let w = add(e, ud, len - 4.5)
                c.fill(Path(ellipseIn: CGRect(x: w.x - 3.5, y: w.y - 3.5, width: 7, height: 7)), with: .color(ink))
                c.fill(Path(ellipseIn: CGRect(x: w.x - 2.2, y: w.y - 2.2, width: 4.4, height: 4.4)), with: .color(.white))
            }
            drawHand(c, hnd, ud, shape, side)
        }
    }

    static func drawHand(_ c: GraphicsContext, _ h: CGPoint, _ ud: CGPoint, _ shape: THand, _ side: CGFloat) {
        let r: CGFloat = shape == .open || shape == .cup ? 4.9 : 4.3
        switch shape {
        case .point:
            limb(c, [h, CGPoint(x: h.x + ud.x * 2, y: h.y - 8)], 2.6, skin)
        case .thumb:
            limb(c, [h, CGPoint(x: h.x - 6 * side, y: h.y - 4)], 2.8, skin)
        case .claw:
            limb(c, [h, CGPoint(x: h.x - 3, y: h.y - 5)], 2.2, skin)
            limb(c, [h, CGPoint(x: h.x + 2, y: h.y - 5.5)], 2.2, skin)
        default: break
        }
        blob(c, Path(ellipseIn: CGRect(x: h.x - r, y: h.y - r, width: 2 * r, height: 2 * r)), skin, 1.2)
        if shape == .open {
            for k in [-2.0, 0.0, 2.0] {
                c.stroke(line([CGPoint(x: h.x + CGFloat(k), y: h.y - 1), CGPoint(x: h.x + CGFloat(k), y: h.y - 4)]),
                         with: .color(skinShade), lineWidth: 0.8)
            }
        }
    }

    static func drawHead(_ c: GraphicsContext, _ p: TPose, t: Double) {
        let fx = p.look * 3.5, fy = p.lookY * 1.6
        // ears
        for sd in [CGFloat(-1), 1] {
            let ex = 16 * sd - p.look * 1.5
            blob(c, Path(ellipseIn: CGRect(x: ex - 4, y: -102, width: 8, height: 9)), skin, 1.1)
        }
        let head = Path(roundedRect: CGRect(x: -16, y: -118, width: 32, height: 38), cornerRadius: 15)
        c.fill(head, with: .color(skin))
        var f = c
        f.clip(to: head)
        // stubble beard + jaw shade
        var beard = Path()
        beard.move(to: CGPoint(x: -16.5 + fx * 0.3, y: -97))
        beard.addQuadCurve(to: CGPoint(x: fx * 0.6, y: -79), control: CGPoint(x: -16 + fx * 0.3, y: -80))
        beard.addQuadCurve(to: CGPoint(x: 16.5 + fx * 0.3, y: -97), control: CGPoint(x: 16 + fx * 0.3, y: -80))
        beard.addLine(to: CGPoint(x: 11 + fx, y: -93))
        beard.addQuadCurve(to: CGPoint(x: fx, y: -84.5 + fy * 0.3), control: CGPoint(x: 11 + fx, y: -85))
        beard.addQuadCurve(to: CGPoint(x: -11 + fx, y: -93), control: CGPoint(x: -11 + fx, y: -85))
        beard.closeSubpath()
        f.fill(beard, with: .color(hair.opacity(0.3)))
        if p.red > 0 { f.fill(head, with: .color(Color(red: 0.9, green: 0.15, blue: 0.1).opacity(Double(p.red) * 0.35))) }
        if p.glow > 0 {
            f.fill(Path(CGRect(x: -20, y: -100, width: 40, height: 24)),
                   with: .linearGradient(Gradient(colors: [Color.cyan.opacity(0), Color.cyan.opacity(Double(p.glow) * 0.13)]),
                                         startPoint: CGPoint(x: 0, y: -100), endPoint: CGPoint(x: 0, y: -78)))
        }
        if p.blush > 0 {
            for sd in [CGFloat(-1), 1] {
                f.fill(Path(ellipseIn: CGRect(x: 8.5 * sd + fx - 3.5, y: -92.5 + fy, width: 7, height: 4)),
                       with: .color(Color(red: 0.95, green: 0.35, blue: 0.4).opacity(Double(p.blush) * 0.55)))
            }
        }
        c.stroke(head, with: .color(ink), lineWidth: 1.3)
        // eyes
        for sd in [CGFloat(-1), 1] {
            let e = CGPoint(x: 6.5 * sd + fx, y: -98 + fy)
            drawEye(c, e, p)
        }
        // brows
        for (sd, ang, rz) in [(CGFloat(-1), p.browL, p.raiseL), (CGFloat(1), p.browR, p.raiseR)] {
            let cy = -105.5 + fy - rz
            let inner = CGPoint(x: 2.6 * sd + fx, y: cy - ang)
            let outer = CGPoint(x: 10.6 * sd + fx, y: cy + ang * 0.4)
            c.stroke(line([inner, outer]), with: .color(hair), style: StrokeStyle(lineWidth: 2.4, lineCap: .round))
        }
        // nose
        var n = Path()
        n.move(to: CGPoint(x: fx - 1.2, y: -94 + fy))
        n.addQuadCurve(to: CGPoint(x: fx + 0.8, y: -90.5 + fy), control: CGPoint(x: fx + 2.8, y: -91.5 + fy))
        c.stroke(n, with: .color(skinShade), style: StrokeStyle(lineWidth: 1.3, lineCap: .round))
        // moustache + mouth
        c.fill(Path(roundedRect: CGRect(x: fx - 5, y: -89.6 + fy * 0.5, width: 10, height: 2.8), cornerRadius: 1.4),
               with: .color(hair.opacity(0.85)))
        if p.mug != 1 || p.rh.y > -80 { drawMouth(c, CGPoint(x: fx + p.mouthX, y: -85.3 + fy * 0.5), p) }
        // glasses
        for sd in [CGFloat(-1), 1] {
            let g = CGRect(x: 6.5 * sd + fx * 0.92 - 5.8, y: -102.2 + fy * 0.6, width: 11.6, height: 8.6)
            let lens = Path(roundedRect: g, cornerRadius: 2.6)
            c.fill(lens, with: .color((p.glow > 0.3 ? Color.cyan : Color.white).opacity(0.13 + Double(p.glow) * 0.07)))
            c.stroke(lens, with: .color(ink), lineWidth: 1.45)
            c.stroke(line([CGPoint(x: g.minX + 2, y: g.minY + 2.2), CGPoint(x: g.minX + 4.5, y: g.minY + 1.6)]),
                     with: .color(.white.opacity(0.7)), lineWidth: 0.9)
        }
        c.stroke(line([CGPoint(x: fx * 0.92 - 0.8, y: -98.5 + fy * 0.6), CGPoint(x: fx * 0.92 + 0.8, y: -98.5 + fy * 0.6)]),
                 with: .color(ink), lineWidth: 1.3)
        // hair
        var hp = Path()
        let hx = fx * 0.35
        hp.move(to: CGPoint(x: -16.6, y: -97))
        hp.addQuadCurve(to: CGPoint(x: -12, y: -116.5), control: CGPoint(x: -18.2, y: -112))
        hp.addQuadCurve(to: CGPoint(x: 10, y: -119.5), control: CGPoint(x: -2, y: -124.5))
        hp.addQuadCurve(to: CGPoint(x: 16.6, y: -98), control: CGPoint(x: 19.2, y: -113.5))
        hp.addLine(to: CGPoint(x: 15.2, y: -102))
        hp.addQuadCurve(to: CGPoint(x: 3.5 + hx, y: -110.8), control: CGPoint(x: 12.8 + hx, y: -109.8))
        hp.addQuadCurve(to: CGPoint(x: -9 + hx, y: -108.4), control: CGPoint(x: -3 + hx, y: -113))
        hp.addQuadCurve(to: CGPoint(x: -14.8, y: -101), control: CGPoint(x: -13.6, y: -106.5))
        hp.closeSubpath()
        blob(c, hp, hair, 1.2)
        c.stroke(line([CGPoint(x: -6, y: -119), CGPoint(x: 2, y: -120.6)]), with: .color(.white.opacity(0.18)),
                 style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
        // headset
        if p.headset > 0.3 {
            var band = Path()
            band.move(to: CGPoint(x: -17, y: -101))
            band.addQuadCurve(to: CGPoint(x: 17, y: -101), control: CGPoint(x: 0, y: -134))
            c.stroke(band, with: .color(ink), style: StrokeStyle(lineWidth: 2.6, lineCap: .round))
            for sd in [CGFloat(-1), 1] {
                blob(c, Path(roundedRect: CGRect(x: 16.5 * sd - 3, y: -103, width: 6, height: 10), cornerRadius: 2.5),
                     Color(white: 0.25))
            }
            var boom = Path()
            boom.move(to: CGPoint(x: 18, y: -95))
            boom.addQuadCurve(to: CGPoint(x: 7 + fx, y: -85), control: CGPoint(x: 17, y: -86))
            c.stroke(boom, with: .color(ink), lineWidth: 1.4)
            c.fill(Path(ellipseIn: CGRect(x: 5 + fx, y: -87, width: 4, height: 4)), with: .color(ink))
        }
    }

    static func drawEye(_ c: GraphicsContext, _ e: CGPoint, _ p: TPose) {
        let px = p.pupil.x * 1.3, py = p.pupil.y * 1.0
        switch p.eyes {
        case .dot, .sleepy:
            let h = max(0.6, 4.4 * p.eyeOpen * (p.eyes == .sleepy ? 0.5 : 1))
            c.fill(Path(ellipseIn: CGRect(x: e.x - 1.7 + px, y: e.y - h / 2 + py, width: 3.4, height: h)), with: .color(ink))
            if h > 2.5 {
                c.fill(Path(ellipseIn: CGRect(x: e.x + px - 0.1, y: e.y - h / 2 + py + 0.5, width: 1.3, height: 1.3)),
                       with: .color(.white))
            }
        case .wide:
            let r: CGFloat = 3.3 * max(0.15, p.eyeOpen)
            let sc = Path(ellipseIn: CGRect(x: e.x - 3.3, y: e.y - r, width: 6.6, height: 2 * r))
            c.fill(sc, with: .color(.white)); c.stroke(sc, with: .color(ink), lineWidth: 0.8)
            c.fill(Path(ellipseIn: CGRect(x: e.x - 1.5 + px, y: e.y - 1.5 + py, width: 3, height: 3)), with: .color(ink))
        case .happy:
            var a = Path(); a.move(to: CGPoint(x: e.x - 2.6, y: e.y + 1))
            a.addQuadCurve(to: CGPoint(x: e.x + 2.6, y: e.y + 1), control: CGPoint(x: e.x, y: e.y - 2.8))
            c.stroke(a, with: .color(ink), style: StrokeStyle(lineWidth: 1.7, lineCap: .round))
        case .closed:
            var a = Path(); a.move(to: CGPoint(x: e.x - 2.6, y: e.y))
            a.addQuadCurve(to: CGPoint(x: e.x + 2.6, y: e.y), control: CGPoint(x: e.x, y: e.y + 2))
            c.stroke(a, with: .color(ink), style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
        case .squint:
            c.stroke(line([CGPoint(x: e.x - 2.8, y: e.y + 0.6), CGPoint(x: e.x + 2.8, y: e.y - 0.4)]),
                     with: .color(ink), style: StrokeStyle(lineWidth: 2, lineCap: .round))
        }
    }

    static func drawMouth(_ c: GraphicsContext, _ m: CGPoint, _ p: TPose) {
        switch p.mouth {
        case .smile:
            var a = Path(); a.move(to: CGPoint(x: m.x - 4, y: m.y))
            a.addQuadCurve(to: CGPoint(x: m.x + 4, y: m.y), control: CGPoint(x: m.x, y: m.y + 4 * p.smile))
            c.stroke(a, with: .color(ink), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
        case .smirk:
            var a = Path(); a.move(to: CGPoint(x: m.x - 3.5, y: m.y + 0.6))
            a.addQuadCurve(to: CGPoint(x: m.x + 4.5, y: m.y - 1.4), control: CGPoint(x: m.x + 1.5, y: m.y + 2.2))
            c.stroke(a, with: .color(ink), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
        case .flat:
            c.stroke(line([CGPoint(x: m.x - 3.5, y: m.y + 0.5), CGPoint(x: m.x + 3.5, y: m.y - 0.3)]),
                     with: .color(ink), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
        case .open:
            let h = 1.6 + 5.2 * p.mouthOpen
            let o = Path(ellipseIn: CGRect(x: m.x - 3.2, y: m.y - h / 2 + 0.5, width: 6.4, height: h))
            blob(c, o, Color(red: 0.42, green: 0.1, blue: 0.12), 1.1)
        case .grin:
            var g = Path(); g.move(to: CGPoint(x: m.x - 5, y: m.y - 1))
            g.addLine(to: CGPoint(x: m.x + 5, y: m.y - 1))
            g.addQuadCurve(to: CGPoint(x: m.x - 5, y: m.y - 1), control: CGPoint(x: m.x, y: m.y + 7))
            g.closeSubpath()
            blob(c, g, Color(red: 0.42, green: 0.1, blue: 0.12), 1.1)
            c.fill(Path(CGRect(x: m.x - 4, y: m.y - 0.8, width: 8, height: 1.6)), with: .color(.white))
        case .grit:
            let r = Path(roundedRect: CGRect(x: m.x - 5, y: m.y - 2, width: 10, height: 4.2), cornerRadius: 1.4)
            blob(c, r, .white, 1.1)
            for k in [-2.5, 0.0, 2.5] {
                c.stroke(line([CGPoint(x: m.x + CGFloat(k), y: m.y - 2), CGPoint(x: m.x + CGFloat(k), y: m.y + 2.2)]),
                         with: .color(ink), lineWidth: 0.7)
            }
        }
    }

    static func drawDesk(_ c: GraphicsContext, _ p: TPose, t: Double) {
        var d = c
        d.opacity = Double(min(1, p.sit * 1.4))
        let wood = Color(red: 0.64, green: 0.45, blue: 0.29), woodTop = Color(red: 0.74, green: 0.54, blue: 0.35)
        // legs + front panel
        blob(d, Path(CGRect(x: -42, y: -34, width: 6, height: 33)), wood)
        blob(d, Path(CGRect(x: 36, y: -34, width: 6, height: 33)), wood)
        blob(d, Path(roundedRect: CGRect(x: -40, y: -34, width: 80, height: 14), cornerRadius: 2), wood)
        d.fill(Path(roundedRect: CGRect(x: -6, y: -29, width: 12, height: 3), cornerRadius: 1.5), with: .color(Color(white: 0.85)))
        blob(d, Path(roundedRect: CGRect(x: -48, y: -41, width: 96, height: 7.5), cornerRadius: 2.5), woodTop)
        // laptop
        if p.laptopOpen {
            var lid = Path()
            lid.move(to: CGPoint(x: -19, y: -41)); lid.addLine(to: CGPoint(x: -17, y: -67))
            lid.addLine(to: CGPoint(x: 17, y: -67)); lid.addLine(to: CGPoint(x: 19, y: -41)); lid.closeSubpath()
            blob(d, lid, Color(red: 0.78, green: 0.8, blue: 0.85))
            // screen light spilling over the top edge
            if p.glow > 0 {
                d.fill(Path(ellipseIn: CGRect(x: -16, y: -73, width: 32, height: 9)),
                       with: .color(Color.cyan.opacity(Double(p.glow) * (0.18 + 0.05 * sin(t * 3)))))
            }
            // PacketPup paw sticker
            let sx: CGFloat = 0, sy: CGFloat = -54
            d.fill(Path(ellipseIn: CGRect(x: sx - 5.5, y: sy - 5.5, width: 11, height: 11)), with: .color(moodColor("CALM").opacity(0.9)))
            d.fill(Path(ellipseIn: CGRect(x: sx - 2.3, y: sy - 0.6, width: 4.6, height: 3.8)), with: .color(.white))
            for (ox, oy) in [(-2.8, -2.6), (-0.9, -3.8), (0.9, -3.8), (2.8, -2.6)] {
                d.fill(Path(ellipseIn: CGRect(x: sx + CGFloat(ox) - 0.9, y: sy + CGFloat(oy) - 0.9, width: 1.8, height: 1.8)),
                       with: .color(.white))
            }
            blob(d, Path(roundedRect: CGRect(x: -22, y: -42.5, width: 44, height: 3), cornerRadius: 1.2), Color(white: 0.68), 1)
        } else {
            blob(d, Path(roundedRect: CGRect(x: -21, y: -45, width: 42, height: 4.5), cornerRadius: 1.5), Color(red: 0.78, green: 0.8, blue: 0.85))
        }
        // mug on the desk
        if p.mug == 2 { drawMug(d, CGPoint(x: 33, y: -46), t: t, steam: true) }
    }

    static func drawMug(_ c: GraphicsContext, _ at: CGPoint, t: Double, steam: Bool) {
        var hd = Path()
        hd.addEllipse(in: CGRect(x: at.x + 2.5, y: at.y - 2.5, width: 6, height: 6.5))
        c.stroke(hd, with: .color(ink), lineWidth: 3.2)
        c.stroke(hd, with: .color(.white), lineWidth: 1.4)
        blob(c, Path(roundedRect: CGRect(x: at.x - 5, y: at.y - 5, width: 10, height: 11), cornerRadius: 2), .white, 1.1)
        c.fill(Path(CGRect(x: at.x - 4.4, y: at.y - 1.5, width: 8.8, height: 2.4)), with: .color(Color(red: 0.2, green: 0.45, blue: 0.85)))
        if steam {
            for k in 0..<2 {
                let ph = (t * 0.6 + Double(k) * 0.5).truncatingRemainder(dividingBy: 1)
                var s = Path()
                let x0 = at.x - 2 + CGFloat(k) * 4, y0 = at.y - 6 - CGFloat(ph) * 8
                s.move(to: CGPoint(x: x0, y: y0))
                s.addQuadCurve(to: CGPoint(x: x0, y: y0 - 5), control: CGPoint(x: x0 + 2.5, y: y0 - 2.5))
                c.stroke(s, with: .color(.white.opacity(0.55 * (1 - ph))), style: StrokeStyle(lineWidth: 1.2, lineCap: .round))
            }
        }
    }

    static func drawProps(_ c: GraphicsContext, _ u: GraphicsContext, _ p: TPose, t: Double, drop: CGFloat) {
        let r = hand(1, p.rh)
        let l = hand(-1, p.lh)
        if p.mug == 1 { drawMug(u, CGPoint(x: r.x - 1, y: r.y - 3), t: t, steam: p.rh.y > -75) }
        if p.phone == 1 {
            blob(u, Path(roundedRect: CGRect(x: l.x - 4, y: l.y - 11, width: 8, height: 13), cornerRadius: 1.8), Color(white: 0.15), 1)
            u.fill(Path(roundedRect: CGRect(x: l.x - 3, y: l.y - 10, width: 6, height: 10), cornerRadius: 1),
                   with: .color(Color(red: 0.4, green: 0.75, blue: 1).opacity(0.9)))
        } else if p.phone == 2 {
            var ph = u
            ph.translateBy(x: r.x, y: r.y); ph.rotate(by: .degrees(-18))
            blob(ph, Path(roundedRect: CGRect(x: 1, y: -11, width: 7, height: 15), cornerRadius: 2), Color(white: 0.3), 1.1)
            ph.fill(Path(roundedRect: CGRect(x: 2.2, y: -9.6, width: 4.6, height: 11.5), cornerRadius: 1),
                    with: .color(Color(red: 0.4, green: 0.75, blue: 1).opacity(0.85)))
        }
        if p.scanner {
            let at = CGPoint(x: r.x - 1, y: r.y - 6)
            u.stroke(line([CGPoint(x: at.x + 3, y: at.y - 5), CGPoint(x: at.x + 5, y: at.y - 13)]), with: .color(ink), lineWidth: 1.6)
            u.fill(Path(ellipseIn: CGRect(x: at.x + 3.6, y: at.y - 15, width: 3, height: 3)), with: .color(Color.red))
            blob(u, Path(roundedRect: CGRect(x: at.x - 5, y: at.y - 6, width: 10, height: 14), cornerRadius: 2.2), Color(white: 0.22), 1)
            u.fill(Path(roundedRect: CGRect(x: at.x - 3.6, y: at.y - 4.4, width: 7.2, height: 6), cornerRadius: 1),
                   with: .color(Color(red: 0.3, green: 0.95, blue: 0.5)))
            for k in 0..<3 {   // tiny bar graph on the screen
                let hgt = CGFloat(1.5 + 3 * abs(sin(t * 3 + Double(k))))
                u.fill(Path(CGRect(x: at.x - 2.6 + CGFloat(k) * 2.2, y: at.y + 1.2 - hgt, width: 1.4, height: hgt)),
                       with: .color(Color(red: 0.05, green: 0.35, blue: 0.15)))
            }
            if p.signal > 0 {
                for k in 0..<3 {
                    let ph = (t * 0.9 + Double(k) / 3).truncatingRemainder(dividingBy: 1)
                    var a = Path()
                    a.addArc(center: CGPoint(x: at.x + 5, y: at.y - 13), radius: CGFloat(3 + ph * 12),
                             startAngle: .degrees(-140), endAngle: .degrees(-40), clockwise: false)
                    u.stroke(a, with: .color(Color(red: 0.3, green: 0.9, blue: 1).opacity(0.8 * (1 - ph))), lineWidth: 1.3)
                }
            }
        }
    }

    static func txt(_ c: GraphicsContext, _ s: String, _ at: CGPoint, _ size: CGFloat, _ col: Color, _ op: Double = 1) {
        var k = c
        k.opacity = op
        k.draw(Text(s).font(.system(size: size, weight: .black, design: .rounded)).foregroundColor(col), at: at)
    }

    static func drawEffects(_ c: GraphicsContext, _ p: TPose, t: Double, drop: CGFloat) {
        let top: CGFloat = -122 + p.y + drop + p.headDrop
        if p.bulb > 0 {
            let at = CGPoint(x: 0, y: top - 18)
            c.fill(Path(ellipseIn: CGRect(x: at.x - 16, y: at.y - 16, width: 32, height: 32)),
                   with: .radialGradient(Gradient(colors: [Color.yellow.opacity(0.55 * Double(p.bulb)), .clear]),
                                         center: at, startRadius: 2, endRadius: 16))
            for k in 0..<8 {
                let a = Double(k) * .pi / 4 + t * 0.8
                let d1 = CGPoint(x: cos(a), y: sin(a))
                c.stroke(line([add(at, d1, 10), add(at, d1, 14)]), with: .color(Color.yellow.opacity(Double(p.bulb))),
                         style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
            }
            blob(c, Path(ellipseIn: CGRect(x: at.x - 6.5, y: at.y - 8, width: 13, height: 13)), Color(red: 1, green: 0.88, blue: 0.3), 1.1)
            blob(c, Path(roundedRect: CGRect(x: at.x - 3.2, y: at.y + 4, width: 6.4, height: 4.5), cornerRadius: 1), Color(white: 0.6), 1)
        }
        if p.question > 0 {
            let bob = CGFloat(sin(t * 3)) * 2
            txt(c, "?", CGPoint(x: 22 + p.dx * 0, y: top - 6 + bob), 17, Color(red: 1, green: 0.8, blue: 0.2), Double(p.question))
            txt(c, "?", CGPoint(x: 31, y: top + 6 - bob), 11, Color(red: 1, green: 0.8, blue: 0.2), Double(p.question) * 0.7)
        }
        if p.exclaim > 0 { txt(c, "!", CGPoint(x: 0, y: top - 12), 22, Color(red: 1, green: 0.3, blue: 0.25)) }
        if p.dots > 0 {
            for k in 0..<3 {
                let o = 0.35 + 0.65 * max(0, sin(t * 5 - Double(k)))
                var d = c; d.opacity = o * Double(p.dots)
                d.fill(Path(ellipseIn: CGRect(x: 14 + CGFloat(k) * 6, y: top - 4 - CGFloat(k) * 4, width: 4.5, height: 4.5)),
                       with: .color(Color(red: 0.5, green: 0.62, blue: 0.95)))
            }
        }
        if p.sweat > 0 {
            let ph = CGFloat((t * 0.8).truncatingRemainder(dividingBy: 1))
            var s = Path()
            let x0: CGFloat = 17, y0: CGFloat = top + 12 + ph * 10
            s.move(to: CGPoint(x: x0, y: y0 - 4))
            s.addQuadCurve(to: CGPoint(x: x0, y: y0 + 3), control: CGPoint(x: x0 + 4, y: y0 + 2))
            s.addQuadCurve(to: CGPoint(x: x0, y: y0 - 4), control: CGPoint(x: x0 - 4, y: y0 + 2))
            var k = c; k.opacity = Double(p.sweat * (1 - ph * 0.6))
            blob(k, s, Color(red: 0.55, green: 0.85, blue: 1), 0.9)
        }
        if p.steam > 0 {
            for k in 0..<4 {
                let ph = (t * 1.1 + Double(k) * 0.25).truncatingRemainder(dividingBy: 1)
                let sd: CGFloat = k % 2 == 0 ? -1 : 1
                let r = CGFloat(2.5 + ph * 5)
                var d = c; d.opacity = Double(p.steam) * (1 - ph) * 0.8
                let puff = Path(ellipseIn: CGRect(x: sd * (14 + CGFloat(ph) * 8) - r, y: top + 2 - CGFloat(ph) * 16 - r, width: 2 * r, height: 2 * r))
                d.fill(puff, with: .color(Color(white: 0.88)))
                d.stroke(puff, with: .color(Color(white: 0.45)), lineWidth: 0.7)
            }
        }
        if p.grumble > 0 {
            let at = CGPoint(x: -30, y: top - 4)
            var d = c; d.opacity = Double(p.grumble)
            let b = Path(roundedRect: CGRect(x: at.x - 15, y: at.y - 9, width: 30, height: 17), cornerRadius: 7)
            blob(d, b, Color(red: 0.2, green: 0.12, blue: 0.14), 1)
            let sym = ["#@!", "%&!", "@#$"][Int(t * 2.5) % 3]
            txt(d, sym, at, 10, Color(red: 1, green: 0.45, blue: 0.4))
        }
        if p.zzz > 0 {
            for k in 0..<3 {
                let ph = (t / 2.4 + Double(k) / 3).truncatingRemainder(dividingBy: 1)
                txt(c, "z", CGPoint(x: 18 + CGFloat(ph) * 14, y: top + 18 - CGFloat(ph) * 26), 9 + CGFloat(ph) * 8,
                    Color(red: 0.5, green: 0.62, blue: 0.95), Double(p.zzz) * (1 - ph))
            }
        }
        if p.waves > 0 {
            for k in 0..<3 {
                let ph = (t * 1.2 + Double(k) / 3).truncatingRemainder(dividingBy: 1)
                var a = Path()
                a.addArc(center: CGPoint(x: 24, y: top + 22), radius: CGFloat(4 + ph * 10),
                         startAngle: .degrees(-50), endAngle: .degrees(50), clockwise: false)
                c.stroke(a, with: .color(Color.cyan.opacity(0.8 * (1 - ph))), lineWidth: 1.4)
            }
        }
        if p.mailBadge > 0 {
            let pulse = 1 + 0.08 * CGFloat(sin(t * 5))
            let at = CGPoint(x: 34, y: top + 8)
            var d = c
            d.translateBy(x: at.x, y: at.y); d.scaleBy(x: pulse, y: pulse)
            drawEnvelope(d, .zero, 1, t: t, wings: false)
            blob(d, Path(ellipseIn: CGRect(x: 5, y: -12, width: 10, height: 10)), Color(red: 1, green: 0.35, blue: 0.3), 1)
            txt(d, "?", CGPoint(x: 10, y: -7), 8, .white)
        }
        if p.envelope >= 0 && p.envelope < 1 {
            let k = p.envelope
            let at = CGPoint(x: 6 + 44 * k, y: -66 - 80 * k + 18 * k * k)
            var d = c; d.opacity = Double(1 - max(0, (k - 0.7) / 0.3))
            d.translateBy(x: at.x, y: at.y); d.rotate(by: .degrees(Double(-12 + 18 * k)))
            drawEnvelope(d, .zero, 1, t: t, wings: true)
            if k > 0.5 { txt(c, "Sent ✓", CGPoint(x: 30, y: top - 2), 10, Color(red: 0.35, green: 0.95, blue: 0.55), Double(min(1, (k - 0.5) * 4))) }
        }
        if p.confetti >= 0 && p.confetti < 1 {
            let cols: [Color] = [.yellow, .pink, .cyan, .green, .orange, .purple]
            for k in 0..<16 {
                let seed = Double(k) * 1.37
                let x = CGFloat(sin(seed * 3.1) * 46)
                let y = top - 20 + CGFloat(p.confetti) * 120 * CGFloat(0.6 + 0.4 * abs(sin(seed)))
                var d = c; d.opacity = Double(1 - p.confetti)
                d.translateBy(x: x, y: y); d.rotate(by: .degrees(t * 200 + seed * 50))
                d.fill(Path(CGRect(x: -2, y: -1, width: 4, height: 2.4)), with: .color(cols[k % cols.count]))
            }
        }
        if p.hearts >= 0 && p.hearts < 1.8 {
            for k in 0..<3 {
                txt(c, "❤️", CGPoint(x: CGFloat(k - 1) * 20, y: top - 4 - CGFloat(p.hearts) * 30 - CGFloat(k % 2) * 8),
                    12 + CGFloat(k) * 3, .red, Double(max(0, 1 - p.hearts / 1.8)))
            }
        }
    }

    static func drawEnvelope(_ c: GraphicsContext, _ at: CGPoint, _ s: CGFloat, t: Double, wings: Bool) {
        if wings {
            let flap = CGFloat(sin(t * 18)) * 5
            for sd in [CGFloat(-1), 1] {
                var w = Path()
                w.move(to: CGPoint(x: at.x + 5 * sd, y: at.y - 2))
                w.addQuadCurve(to: CGPoint(x: at.x + 15 * sd, y: at.y - 8 - flap), control: CGPoint(x: at.x + 12 * sd, y: at.y + 2))
                w.addQuadCurve(to: CGPoint(x: at.x + 5 * sd, y: at.y - 2), control: CGPoint(x: at.x + 8 * sd, y: at.y - 10 - flap))
                blob(c, w, .white, 0.9)
            }
        }
        let r = CGRect(x: at.x - 8, y: at.y - 5.5, width: 16, height: 11)
        blob(c, Path(roundedRect: r, cornerRadius: 1.5), .white, 1.1)
        c.stroke(line([CGPoint(x: r.minX, y: r.minY), CGPoint(x: at.x, y: at.y + 1), CGPoint(x: r.maxX, y: r.minY)]), with: .color(ink), lineWidth: 1)
        c.fill(Path(ellipseIn: CGRect(x: at.x - 1.8, y: at.y - 0.8, width: 3.6, height: 3.6)), with: .color(Color(red: 0.86, green: 0.22, blue: 0.27)))
    }
}

// MARK: - director: network events -> story

struct TechieInputs {
    var mood = "CALM", fault = "", walking = false, facingRight = false, listening = false, thinking = false
    var heartsAge = 99.0, dragging = false, emailPending = 0, lastSent: Double? = nil, emailEnabled = false
    var provider = "your IT provider", hour = 12
}

final class TechieDirector {
    var onQuip: ((String) -> Void)?
    private(set) var act: TAct = .idle
    private var actStart = 0.0
    private var from: TPose?
    private var blendStart = 0.0
    private var last = TPose()
    private var lastMood = "CALM"
    private var badSince: Double?
    private var recoveredAt = -100.0
    private var sentAt = -100.0
    private var seenSent: Double?
    private var idleAct: TAct = .idle
    private var idleUntil = 0.0
    private var lastQuip = -1000.0

    private static let bad: Set<String> = ["AGITATED", "SICK", "CRITICAL"]

    func pose(_ i: TechieInputs, t: Double) -> TPose {
        let a = choose(i, t)
        if a != act {
            from = last; blendStart = t
            act = a; actStart = t
            quip(on: a, i, t)
        }
        let dir: CGFloat = i.facingRight ? 1 : -1
        var p = Techie.pose(a, u: t - actStart, t: t, walking: i.walking, dir: dir)
        if i.heartsAge < 1.8 { p.hearts = CGFloat(i.heartsAge) }
        if let f = from {
            let k = Techie.ease((t - blendStart) / 0.35)
            if k < 1 { p = TPose.mix(f, p, k) } else { from = nil }
        }
        last = p
        return p
    }

    private func choose(_ i: TechieInputs, _ t: Double) -> TAct {
        let isBad = Self.bad.contains(i.mood)
        if i.mood != lastMood {
            if Self.bad.contains(lastMood) && !isBad && i.mood != "OFFLINE" { recoveredAt = t }
            if isBad && !Self.bad.contains(lastMood) { badSince = t }
            if !isBad { badSince = nil }
            lastMood = i.mood
        }
        if let s = i.lastSent, s != seenSent {
            if seenSent != nil || Date().timeIntervalSince1970 - s < 30 { sentAt = t }
            seenSent = s
        }
        if i.dragging { return .dangle }
        if i.listening { return .listen }
        if i.thinking { return .think }
        if i.heartsAge < 2.2 { return .happy }
        if i.mood == "OFFLINE" { return .sleepDesk }
        if t - recoveredAt < 3.4 { return .celebrate }
        if t - sentAt < 3.2 { return .sendMail }
        if isBad {
            let d = t - (badSince ?? t)
            let known = !i.fault.isEmpty && i.fault != "None"
            switch i.mood {
            case "CRITICAL":
                if d < 1.2 { return .startle }
                if d < 7 { return .panic }
                if !known { return investigate(d, frustrateAfter: 90) }
                if d < 12 { return .scratch }
                if d < 13.8 { return .aha }
                return desk(i, d - 13.8, frustrateAfter: 240)
            case "SICK":
                if d < 1.0 { return .startle }
                if !known { return investigate(d, frustrateAfter: 60) }
                if d < 7 { return .scratch }
                if d < 10 { return .ponder }
                if d < 11.8 { return .aha }
                return desk(i, d - 11.8, frustrateAfter: 360)
            default:        // AGITATED: a nuisance with a known cause, e.g. weak signal
                if !known { return investigate(d, frustrateAfter: 120) }
                if d < 6 { return .scratch }
                if d < 7.6 { return .aha }
                if d < 15 { return .typing }
                if d > 600 && Int(d) % 30 < 6 { return .frustrated }
                return .watchful
            }
        }
        if i.mood == "SNIFFING" { return .scan }
        if i.walking { return .walk }
        if i.hour >= 23 || i.hour < 6 { return .sleepDesk }
        if t >= idleUntil || idleAct == .walk {
            if idleAct != .idle {
                idleAct = .idle; idleUntil = t + Double.random(in: 6...12)
            } else {
                let menu: [(TAct, Double)] = [(.sip, 6.5), (.phone, 7), (.lookAround, 5), (.glasses, 2.6), (.stretch, 4.5)]
                let pick = menu.randomElement()!
                idleAct = pick.0; idleUntil = t + pick.1
            }
        }
        return idleAct
    }

    private func investigate(_ d: Double, frustrateAfter: Double) -> TAct {
        let cyc = d.truncatingRemainder(dividingBy: 20)
        if d > frustrateAfter && cyc >= 13 { return .frustrated }
        return cyc < 7 ? .scratch : (cyc < 11 ? .ponder : .scan)
    }

    private func desk(_ i: TechieInputs, _ d: Double, frustrateAfter: Double) -> TAct {
        if i.emailPending > 0 { return d < 6 ? .typing : .approve }
        let sentThisEpisode = sentAt > (badSince ?? .infinity) - 1 || (i.lastSent.map { Date().timeIntervalSince1970 - $0 < d + 60 } ?? false)
        if !sentThisEpisode && d < 20 { return .typing }
        if d > frustrateAfter {
            let cyc = d.truncatingRemainder(dividingBy: 40)
            if cyc >= 30 && cyc < 35 { return .frustratedDesk }
            if cyc >= 35 { return .headDesk }
        }
        let cyc = d.truncatingRemainder(dividingBy: 45)
        return (!sentThisEpisode && cyc > 36) ? .typing : .waiting
    }

    private func quip(on a: TAct, _ i: TechieInputs, _ t: Double) {
        let lines: [String]
        switch a {
        case .aha: lines = ["Found it: \(i.fault)."]
        case .approve: lines = ["I've written the email to \(i.provider). Check it and hit Send."]
        case .sendMail: lines = ["Email's out to \(i.provider). Clock's ticking."]
        case .celebrate: lines = ["Back up. You're welcome.", "Fixed. Coffee time.", "And we're back."]
        case .frustrated, .frustratedDesk:
            lines = ["Still broken. Unbelievable.", "I've checked everything twice.", "Who designed this network?",
                     "Third time today. I'm writing this down."]
        case .headDesk: lines = ["*sigh*"]
        case .startle: lines = ["Whoa. Something just broke.", "Hang on. That's not right."]
        case .panic: lines = ["Internet's down. On it."]
        case .stretch, .glasses:
            guard Double.random(in: 0...1) < 0.15 else { return }
            lines = ["Quiet network. Suspiciously quiet.", "All green. Don't touch anything.",
                     "Have you tried turning it off and on again? Kidding."]
        default: return
        }
        let important = [.aha, .approve, .sendMail, .celebrate].contains(a)
        guard important || t - lastQuip > 90 else { return }
        lastQuip = t
        if let s = lines.randomElement() { onQuip?(s) }
    }
}

// MARK: - view

struct TechieView: View {
    let p: TPose
    let t: Double
    let mood: String
    var body: some View {
        Canvas { ctx, size in
            Techie.draw(ctx, origin: CGPoint(x: size.width / 2, y: size.height - 8), p: p, t: t, mood: mood)
        }
    }
}
