// Run from the repository root with swift packaging/macos_icons.swift.
import AppKit

let files = FileManager.default
let assets = URL(fileURLWithPath: "packaging/assets", isDirectory: true)
let source = NSImage(contentsOf: assets.appendingPathComponent("zheron.png"))!
let mark = source.cgImage(forProposedRect: nil, context: nil, hints: nil)!
let iconset = files.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".iconset")
try files.createDirectory(at: iconset, withIntermediateDirectories: false)
defer { try? files.removeItem(at: iconset) }

func render(_ size: Int, dock: Bool) -> Data {
    let rgb = CGColorSpace(name: CGColorSpace.sRGB)!
    let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
                        bytesPerRow: 0, space: rgb, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.scaleBy(x: CGFloat(size)/1024, y: CGFloat(size)/1024)
    ctx.interpolationQuality = .high
    let canvas = CGRect(x: 0, y: 0, width: 1024, height: 1024)
    if dock {
        let tile = canvas.insetBy(dx: 100, dy: 100)
        let outline = CGPath(roundedRect: tile, cornerWidth: 198, cornerHeight: 198, transform: nil)
        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 22,
                      color: CGColor(gray: 0, alpha: 0.28))
        ctx.addPath(outline)
        ctx.fillPath()
        ctx.restoreGState()
        ctx.addPath(outline)
        ctx.clip()
        let colors = [CGColor(srgbRed: 1, green: 0.31, blue: 0.25, alpha: 1),
                      CGColor(srgbRed: 0.93, green: 0.14, blue: 0.12, alpha: 1),
                      CGColor(srgbRed: 0.76, green: 0.06, blue: 0.07, alpha: 1)]
        let gradient = CGGradient(colorsSpace: rgb, colors: colors as CFArray, locations: nil)!
        ctx.drawLinearGradient(gradient, start: CGPoint(x: 512, y: 924),
                               end: CGPoint(x: 512, y: 100), options: [])
        ctx.addPath(outline)
        ctx.setStrokeColor(CGColor(gray: 1, alpha: 0.32))
        ctx.setLineWidth(10)
        ctx.strokePath()
    }
    let inset: CGFloat = dock ? 68 : -125
    ctx.clip(to: canvas.insetBy(dx: inset, dy: inset), mask: mark)
    ctx.setFillColor(CGColor(gray: 1, alpha: 1))
    ctx.fill(canvas)
    return NSBitmapImageRep(cgImage: ctx.makeImage()!).representation(using: .png, properties: [:])!
}

for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let suffix = scale == 2 ? "@2x" : ""
        let name = "icon_\(points)x\(points)\(suffix).png"
        try render(points * scale, dock: true).write(to: iconset.appendingPathComponent(name))
    }
}
let tool = Process()
tool.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
tool.arguments = ["-c", "icns", iconset.path, "-o", assets.appendingPathComponent("zheron-mac.icns").path]
try tool.run()
tool.waitUntilExit()
guard tool.terminationStatus == 0 else { exit(tool.terminationStatus) }
try render(72, dock: false).write(to: assets.appendingPathComponent("zheron-status.png"))
