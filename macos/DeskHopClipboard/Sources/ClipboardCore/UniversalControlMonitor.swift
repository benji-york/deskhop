import Darwin
import Foundation

/// Mac A's Universal Control messages only. An absence of messages does not
/// establish cursor visibility on this Mac, let alone on the other Macs.
public enum UniversalControlDiagnostic: String, Sendable {
    case available, unavailable, hide, show, warp, focusMove
}

/// Bridge the asynchronous log observer and the serial worker. A hide can
/// precede the first pointer query or arrive during a sampling interval.
/// Keep no coordinates or log data, and never do I/O under this lock.
public final class UniversalControlState: @unchecked Sendable {
    public enum Phase: Equatable, Sendable { case local, hidden, settling, uncertain }
    private let lock = NSLock()
    private var generation: UInt64 = 0
    private var phase: Phase = .local
    private var settlesAt: TimeInterval = 0

    public init() {}

    private func settle(now: TimeInterval) {
        if phase == .settling && now >= settlesAt { phase = .local }
    }

    public func observe(_ event: UniversalControlDiagnostic, now: TimeInterval = uptime()) {
        lock.lock()
        defer { lock.unlock() }
        settle(now: now)
        switch event {
        case .hide:
            generation &+= 1
            phase = .hidden
        case .show:
            // A trackpad takeover can briefly show, then immediately hide
            // again. Do not release on that first transient show.
            if phase != .local {
                phase = .settling
                settlesAt = now + 0.100
            }
        case .unavailable:
            if phase != .local { phase = .uncertain }
        case .available, .focusMove, .warp:
            // Neither renewed monitoring nor keyboard focus proves return.
            break
        }
    }

    public func snapshot(now: TimeInterval) -> (generation: UInt64, phase: Phase) {
        lock.lock()
        defer { lock.unlock() }
        settle(now: now)
        return (generation, phase)
    }

    /// Allow sampled recovery only after a stream failure. A new handoff
    /// or an actual show always wins a race with the serial worker.
    @discardableResult
    package func recover(generation: UInt64) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard self.generation == generation, phase == .uncertain else { return false }
        phase = .local
        return true
    }

    public func reset() {
        lock.lock()
        defer { lock.unlock() }
        // Never reuse a generation across connections.
        phase = .local
        settlesAt = 0
    }
}

/// Keep partial NDJSON lines bounded and discard unrecognized messages.
/// Never pass a raw system-log message, device name or location to the recorder.
package struct UniversalControlDecoder {
    private struct Row: Decodable {
        let processImagePath, subsystem, category, eventMessage: String
    }
    private var line = Data()
    private var oversized = false
    package init() {}

    package mutating func consume(_ bytes: Data, emit: (UniversalControlDiagnostic) -> Void) {
        for byte in bytes {
            if byte == 10 {
                if !oversized, let event = Self.parse(line) { emit(event) }
                line.removeAll(keepingCapacity: true)
                oversized = false
            } else if line.count < 4096 {
                line.append(byte)
            } else {
                oversized = true
            }
        }
    }

    private static func parse(_ data: Data) -> UniversalControlDiagnostic? {
        guard let row = try? JSONDecoder().decode(Row.self, from: data),
              row.processImagePath.hasSuffix("/UniversalControl"),
              row.subsystem == "com.apple.universalcontrol" else { return nil }
        if row.category == "pointer" {
            if row.eventMessage.hasPrefix("Hide cursor ") { return .hide }
            if row.eventMessage.hasPrefix("Show cursor ") { return .show }
            if row.eventMessage.hasPrefix("Warp Location:") { return .warp }
        } else if row.category == "EVNT", row.eventMessage.contains("FocusMove pointer=") {
            return .focusMove
        }
        return nil
    }
}

/// On a dedicated queue independent of serial deadlines.
/// Event timestamps are time of receipt, not the system log's emission time.
public final class UniversalControlMonitor: @unchecked Sendable {
    private static let predicate = """
        process == "UniversalControl" AND subsystem == "com.apple.universalcontrol" AND
        ((category == "pointer" AND (eventMessage BEGINSWITH "Hide cursor " OR
          eventMessage BEGINSWITH "Show cursor " OR eventMessage BEGINSWITH "Warp Location:"))
         OR (category == "EVNT" AND eventMessage CONTAINS "FocusMove pointer="))
        """
    private let queue = DispatchQueue(label: "org.deskhop.clipboard.universal-control", qos: .utility)
    private let emit: @Sendable (UniversalControlDiagnostic) -> Void
    // Only the queue accesses mutable state. Each start invalidates old retries.
    private var runID: UUID?
    private var child: Process?
    private var input: DispatchSourceRead?
    private var available: Bool?
    private var decoder = UniversalControlDecoder()

    public init(emit: @escaping @Sendable (UniversalControlDiagnostic) -> Void) {
        self.emit = emit
    }

    public func start() {
        queue.async { [weak self] in
            guard let self, self.runID == nil else { return }
            self.runID = UUID()
            self.launch()
        }
    }

    public func stop() {
        queue.sync {
            runID = nil
            closeStream()
            available = nil
        }
    }
    deinit { closeStream() }

    private func closeStream() {
        input?.cancel()
        input = nil
        if let child, child.isRunning { child.terminate() }
        child = nil
        decoder = UniversalControlDecoder()
    }

    private func availability(_ value: Bool) {
        guard available != value else { return }
        available = value
        emit(value ? .available : .unavailable)
    }

    private func relaunch(after delay: TimeInterval) {
        closeStream()
        // Even a scheduled renewal can miss a show between the two log
        // processes. Keep the hold but permit evidence-based recovery.
        availability(false)
        guard let id = runID else { return }
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, self.runID == id else { return }
            self.launch()
        }
    }

    private func launch() {
        let process = Process(), pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/log")
        // Bound the child's lifetime even if the app crashes. No sudo, shell,
        // broad fallback, stderr capture or permanent logging configuration.
        process.arguments = ["stream", "--user", String(getuid()), "--type", "log", "--style", "ndjson", "--no-backtrace",
                             "--timeout", "5m", "--predicate", Self.predicate]
        process.standardOutput = pipe
        process.standardInput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        let reader = pipe.fileHandleForReading
        let fd = reader.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { relaunch(after: 60); return }
        do { try process.run() } catch { relaunch(after: 60); return }
        child = process
        let started = ProcessInfo.processInfo.systemUptime
        let source = DispatchSource.makeReadSource(fileDescriptor: fd, queue: queue)
        source.setCancelHandler { try? reader.close() }
        source.setEventHandler { [weak self] in
            guard let self, self.child === process else { return }
            var bytes = Data(count: 4096)
            let n = bytes.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress!, $0.count) }
            if n < 0 && (errno == EAGAIN || errno == EINTR) { return }
            if n <= 0 {
                // Normal timeout: immediately renew. Back off if the OS
                // declines access or log streaming repeatedly stops early.
                let elapsed = ProcessInfo.processInfo.systemUptime - started
                self.relaunch(after: n == 0 && elapsed >= 299 ? 0 : 60)
                return
            }
            self.availability(true)
            bytes.count = n
            self.decoder.consume(bytes, emit: self.emit)
        }
        input = source
        source.resume()
    }
}
