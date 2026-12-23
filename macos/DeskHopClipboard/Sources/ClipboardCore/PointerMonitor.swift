import AppKit
import IOKit

/// Only these categories leave the sampling queue. They describe this Mac,
/// not which computer owns the pointer or whether its cursor is visible.
public enum MonitorDiagnostic: String, Sendable {
    case cursorLeft, cursorNearRight, cursorRight, cursorTopRight, cursorBottomRight
    case cursorInterior, cursorOutside, cursorUnknown
    case focusLocal, focusUniversalControl, focusUnknown
    case hidCountersOnline, hidCountersUnavailable
    case hidCompositeWithMotion, hidRelativeActivity, cursorMovedWithoutHID
    case possibleRelativeStall
}

/// The composite interface also carries keyboard reports. Never report a
/// change on it unless the local cursor moved; never log counter values.
package struct MonitorCounts {
    let composite: UInt64
    let relative: UInt64
    package init(composite: UInt64, relative: UInt64) {
        self.composite = composite
        self.relative = relative
    }
}

package final class MonitorTransitions {
    private var point: CGPoint?
    private var region: MonitorDiagnostic?
    private var focus: MonitorDiagnostic?
    private var counts: MonitorCounts?
    private var last: TimeInterval?
    private var nextSnapshot: TimeInterval = 0
    private var stationary = 0

    package init() {}

    private func location(_ point: CGPoint?, _ bounds: CGRect) -> MonitorDiagnostic {
        guard let point, point.x.isFinite, point.y.isFinite, bounds.width > 1,
              bounds.height > 1, !bounds.isInfinite else { return .cursorUnknown }
        guard bounds.contains(point) else { return .cursorOutside }
        if point.x < bounds.minX + 16 { return .cursorLeft }
        if point.x >= bounds.maxX - 1 {
            if point.y < bounds.minY + 1 { return .cursorTopRight }
            if point.y >= bounds.maxY - 1 { return .cursorBottomRight }
            return .cursorRight
        }
        return point.x >= bounds.maxX - 16 ? .cursorNearRight : .cursorInterior
    }

    package func observe(point: CGPoint?, bounds: CGRect, frontmost: String?, counts: MonitorCounts?,
                         now: TimeInterval) -> [MonitorDiagnostic] {
        let region = location(point, bounds)
        let focus: MonitorDiagnostic = (frontmost ?? "").isEmpty ? .focusUnknown :
            (frontmost == "com.apple.universalcontrol" ? .focusUniversalControl : .focusLocal)
        let contiguous = last.map { now > $0 && now - $0 < 0.5 } ?? false
        // Keep context even when the last transition ages out of the log.
        let snapshot = !contiguous || now >= nextSnapshot
        if snapshot { nextSnapshot = now + 10 }
        var events = [MonitorDiagnostic]()
        if snapshot || self.region != region { events.append(region) }
        if snapshot || self.focus != focus { events.append(focus) }
        if snapshot || (self.counts == nil) != (counts == nil) {
            events.append(counts == nil ? .hidCountersUnavailable : .hidCountersOnline)
        }
        defer {
            last = now
            self.focus = focus
            self.region = region
            self.point = region == .cursorUnknown ? nil : point
            self.counts = counts
        }

        guard contiguous, let counts, let old = self.counts,
              counts.relative >= old.relative, counts.composite >= old.composite else {
            stationary = 0
            return events
        }
        let relative = counts.relative > old.relative
        if relative { events.append(.hidRelativeActivity) }
        guard let point, let previous = self.point, region != .cursorUnknown else {
            stationary = 0
            return events
        }
        if point != previous {
            if counts.composite > old.composite { events.append(.hidCompositeWithMotion) }
            else if !relative { events.append(.cursorMovedWithoutHID) }
        }
        // Cursor clipping, scrolling and remote control all make raw report
        // activity ambiguous. Flag only prolonged bursts in the local interior.
        if point == previous, region == .cursorInterior, focus == .focusLocal,
           counts.relative - old.relative >= 3 {
            stationary += 1
            if stationary == 5 { events.append(.possibleRelativeStall) }
        } else {
            stationary = 0
        }
        return events
    }
}

/// Query registry metadata only. Never open an HID interface, inspect its
/// reports, tap input events or contend with the serial worker.
private final class RegistryCounters {
    private let boardID: String
    private var entries = [Int: io_registry_entry_t]()
    private var nextDiscovery: TimeInterval = 0

    init(_ boardID: String) { self.boardID = boardID.uppercased() }
    deinit { detach() }

    private func detach() {
        for entry in entries.values { IOObjectRelease(entry) }
        entries.removeAll()
    }

    private func property(_ entry: io_registry_entry_t, _ key: String) -> Any? {
        IORegistryEntryCreateCFProperty(entry, key as CFString, kCFAllocatorDefault, 0)?.takeRetainedValue()
    }

    private func discover() {
        var iterator: io_iterator_t = 0
        guard matches(boardID, "[0-9A-F]{16}"),
              IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOHIDDevice"), &iterator) == KERN_SUCCESS else { return }
        defer { IOObjectRelease(iterator) }
        while true {
            let entry = IOIteratorNext(iterator)
            if entry == 0 { break }
            guard property(entry, "VendorID") as? Int == 0x1209,
                  property(entry, "ProductID") as? Int == 0xc000,
                  (property(entry, "SerialNumber") as? String)?.uppercased() == boardID,
                  let usage = property(entry, "PrimaryUsage") as? Int, usage == 2 || usage == 6
            else { IOObjectRelease(entry); continue }
            guard entries[usage] == nil else {
                IOObjectRelease(entry)
                detach() // Ambiguous attachment, never combine different devices.
                return
            }
            entries[usage] = entry
        }
        if entries.count != 2 || IOIteratorIsValid(iterator) == 0 { detach() }
    }

    private func count(_ usage: Int) -> UInt64? {
        guard let entry = entries[usage], IORegistryEntryInPlane(entry, kIOServicePlane) != 0,
              let state = property(entry, "DebugState") as? NSDictionary else { return nil }
        return (state["InputReportCount"] as? NSNumber)?.uint64Value
    }

    func read(now: TimeInterval) -> MonitorCounts? {
        if entries.isEmpty {
            guard now >= nextDiscovery else { return nil }
            nextDiscovery = now + 5
            discover()
        }
        guard let composite = count(6), let relative = count(2) else {
            detach()
            return nil
        }
        return MonitorCounts(composite: composite, relative: relative)
    }
}

public final class PointerMonitor {
    private let boardID: String
    private let emit: @Sendable (MonitorDiagnostic) -> Void
    private let queue = DispatchQueue(label: "org.deskhop.clipboard.pointerMonitor", qos: .utility)
    private var timer: DispatchSourceTimer?
    private var generation = 0

    public init(boardID: String, emit: @escaping @Sendable (MonitorDiagnostic) -> Void) {
        self.boardID = boardID
        self.emit = emit
    }

    deinit { timer?.cancel() }

    public func start() {
        precondition(Thread.isMainThread)
        guard timer == nil else { return }
        let generation = self.generation
        let counters = RegistryCounters(boardID)
        let state = MonitorTransitions()
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now(), repeating: .milliseconds(200), leeway: .milliseconds(20))
        timer.setEventHandler { [weak self] in
            let events = autoreleasepool {
                let now = uptime()
                return state.observe(point: CGEvent(source: nil)?.location,
                                     bounds: CGDisplayBounds(CGMainDisplayID()),
                                     frontmost: NSWorkspace.shared.frontmostApplication?.bundleIdentifier,
                                     counts: counters.read(now: now), now: now)
            }
            if !events.isEmpty {
                DispatchQueue.main.async { [weak self] in
                    guard let self, self.timer != nil, self.generation == generation else { return }
                    events.forEach(self.emit)
                }
            }
        }
        self.timer = timer
        timer.resume()
    }

    public func stop() {
        precondition(Thread.isMainThread)
        generation &+= 1
        timer?.cancel()
        timer = nil
    }
}
