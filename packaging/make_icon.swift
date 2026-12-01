// Renders the app icon (pet emoji on a gradient squircle) into an .iconset. Run: swift packaging/make_icon.swift <out.iconset>
import AppKit
let out = URL(fileURLWithPath: CommandLine.arguments[1])
try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
for (px, name) in [(16, "16x16"), (32, "16x16@2x"), (32, "32x32"), (64, "32x32@2x"), (128, "128x128"), (256, "128x128@2x"),
                   (256, "256x256"), (512, "256x256@2x"), (512, "512x512"), (1024, "512x512@2x")] {
    let s = CGFloat(px)
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let inset = s * 0.09
    let rect = NSRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let path = NSBezierPath(roundedRect: rect, xRadius: s * 0.2, yRadius: s * 0.2)
    NSGradient(colors: [NSColor(calibratedRed: 0.13, green: 0.55, blue: 0.95, alpha: 1),
                        NSColor(calibratedRed: 0.20, green: 0.80, blue: 0.55, alpha: 1)])!.draw(in: path, angle: -60)
    // Wi-Fi arcs
    NSColor.white.withAlphaComponent(0.35).setStroke()
    for i in 1...3 {
        let r = s * (0.13 + 0.09 * CGFloat(i))
        let arc = NSBezierPath()
        arc.appendArc(withCenter: NSPoint(x: s * 0.70, y: s * 0.58), radius: r, startAngle: 45, endAngle: 135)
        arc.lineWidth = max(1, s * 0.035)
        arc.lineCapStyle = .round
        arc.stroke()
    }
    let emoji = NSAttributedString(string: "🐶", attributes: [.font: NSFont.systemFont(ofSize: s * 0.5)])
    let sz = emoji.size()
    emoji.draw(at: NSPoint(x: s * 0.42 - sz.width / 2, y: s * 0.44 - sz.height / 2))
    NSGraphicsContext.restoreGraphicsState()
    try! rep.representation(using: .png, properties: [:])!.write(to: out.appendingPathComponent("icon_\(name).png"))
}
print("iconset ok")
