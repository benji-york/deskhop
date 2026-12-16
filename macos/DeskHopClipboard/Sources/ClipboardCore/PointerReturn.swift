import AppKit
import CoreGraphics

/// Owned by the serial worker. Sample only while the board requests a return
/// from relative motion, and reset when that handoff ends or changes.
public final class PointerReturn {
    static let sampleLifetime: TimeInterval = 0.120
    private struct Candidate {
        let bounds: CGRect
        let point: CGPoint
        let start: TimeInterval
        var last: TimeInterval
        var count = 1
    }
    private var candidate: Candidate?
    private var leftEdge: (bounds: CGRect, last: TimeInterval)?

    public init() {}

    public func reset() {
        candidate = nil
        leftEdge = nil
    }

    static var activeDisplayCount: UInt32 {
        var count: UInt32 = 0
        return CGGetActiveDisplayList(0, nil, &count) == .success ? count : 0
    }

    public func sample() -> (x: UInt16, y: UInt16)? {
        // The connection worker can run for hours without returning to its
        // queue. Scope temporary AppKit objects to this single observation.
        autoreleasepool {
            let displays = Self.activeDisplayCount
            guard displays == 1, let point = CGEvent(source: nil)?.location else {
                reset()
                return nil
            }
            return observe(point: point, bounds: CGDisplayBounds(CGMainDisplayID()),
                           displays: displays, buttons: NSEvent.pressedMouseButtons,
                           frontmost: NSWorkspace.shared.frontmostApplication?.bundleIdentifier,
                           now: ProcessInfo.processInfo.systemUptime)
        }
    }

    package func observe(point: CGPoint, bounds: CGRect, displays: UInt32,
                         buttons: Int, frontmost: String?, now: TimeInterval)
        -> (x: UInt16, y: UInt16)? {
        guard displays == 1, buttons == 0,
              let frontmost, !frontmost.isEmpty,
              bounds.size.width > 1, bounds.size.height > 1,
              bounds.width.isFinite, bounds.height.isFinite,
              point.x.isFinite, point.y.isFinite, now.isFinite,
              bounds.contains(point) else {
            reset()
            return nil
        }

        // Universal Control can retain keyboard focus after the pointer
        // returns. In that case require a continuous sequence from the left
        // edge on this display. Local focus still permits fast returns that
        // crossed the edge before the first poll.
        if point.x < bounds.minX + 16 {
            candidate = nil
            leftEdge = (bounds, now)
            return nil
        }
        if let edge = leftEdge {
            if edge.bounds == bounds, now > edge.last, now - edge.last <= Self.sampleLifetime {
                leftEdge = (bounds, now)
            } else {
                leftEdge = nil
            }
        }
        guard frontmost != "com.apple.universalcontrol" || leftEdge != nil else {
            candidate = nil
            return nil
        }

        // At the usual 30 ms cadence require three nearly stationary samples.
        // Reject buffered bursts and restart after a pause or display change.
        guard var stable = candidate, stable.bounds == bounds,
              now > stable.last, now - stable.last <= Self.sampleLifetime,
              abs(point.x - stable.point.x) <= 2, abs(point.y - stable.point.y) <= 2 else {
            candidate = Candidate(bounds: bounds, point: point, start: now, last: now)
            return nil
        }
        stable.count += 1
        stable.last = now
        candidate = stable
        guard stable.count >= 3, now - stable.start >= 0.050 else { return nil }
        // Continue refreshing this position on every stable observation.
        // The user may operate the trackpad before resuming the trackball.

        // Quartz and DeskHop both measure Y down from the top. The last
        // addressable point is one short of the display extent.
        func axis(_ distance: CGFloat, _ extent: CGFloat) -> UInt16 {
            UInt16((min(1, distance / (extent - 1)) * 32767).rounded())
        }
        return (axis(point.x - bounds.minX, bounds.width),
                axis(point.y - bounds.minY, bounds.height))
    }
}
