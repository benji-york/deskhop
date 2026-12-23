import Foundation

/// Only fixed categories enter the queue. No generic string or payload API.
package enum FlightEvent {
    case started, stopped, sleep, wake, mark, overflow
    case pointer(PointerDiagnostic)
    case monitor(MonitorDiagnostic)
    case uc(UniversalControlDiagnostic)
    case connection(ConnectionState)
    case repeatedSkips, pollingAfterShow, disconnectDuringHandoff

    var label: String {
        switch self {
        case .started: return "recorder.started"
        case .stopped: return "recorder.stopped"
        case .sleep: return "system.sleep"
        case .wake: return "system.wake"
        case .mark: return "incident.mark"
        case .overflow: return "recorder.eventsDropped"
        case .repeatedSkips: return "hint.repeatedSkips"
        case .pollingAfterShow: return "hint.pollingAfterShow"
        case .disconnectDuringHandoff: return "hint.disconnectDuringHandoff"
        case .pointer(let e): return "pointer." + e.rawValue
        case .monitor(let e): return "local." + e.rawValue
        case .uc(let e): return "uc." + e.rawValue
        case .connection(let e):
            switch e {
            case .paused: return "connection.paused"
            case .connecting: return "connection.connecting"
            case .connected: return "connection.connected"
            case .clipboardOnly: return "connection.clipboardOnly"
            case .sleeping: return "connection.sleeping"
            case .waitingForWake: return "connection.waitingForWake"
            case .stopping: return "connection.stopping"
            // HelperError has no associated data. Never store error descriptions.
            case .waiting(let failure): return "connection.retry." + String(describing: failure)
            case .failed(let failure): return "connection.failed." + String(describing: failure)
            }
        }
    }
}

package struct FlightRow {
    package init(date: Date, signal: FlightEvent) { self.date = date; self.signal = signal }
    let date: Date
    let signal: FlightEvent
    var event: String { signal.label }
}

/// Hints are correlations, not a claim that the pointer disappeared.
/// In particular, a position written to serial need not be accepted by a Pico.
package struct FlightHints {
    package init() {}
    private var skips = 0
    private var lastQuery: Date?
    private var shown: Date?

    package mutating func observe(_ row: FlightRow) -> FlightEvent? {
        switch row.signal {
        case .pointer(.query):
            lastQuery = row.date
            if let shown, row.date.timeIntervalSince(shown) >= 1 {
                self.shown = nil
                return .pollingAfterShow
            }
        case .uc(.show):
            shown = row.date
        case .uc(.hide):
            shown = nil
        case .pointer(.disconnected):
            defer { self = FlightHints() }
            if let lastQuery, row.date.timeIntervalSince(lastQuery) < 0.35 {
                return .disconnectDuringHandoff
            }
        case .pointer(.skipButtons), .pointer(.skipDisplay), .pointer(.skipFocus),
             .pointer(.skipLeftMargin), .pointer(.skipLocation), .pointer(.skipRemoteFocus),
             .pointer(.skipUnstable):
            skips += 1
            if skips == 30 { return .repeatedSkips }
        case .pointer(.replyInterior), .pointer(.replyRightEdge), .pointer(.statusOnly):
            skips = 0
        case .pointer(.excursion), .pointer(.pollGap), .stopped, .sleep, .wake, .overflow:
            self = FlightHints()
        default: break
        }
        return nil
    }
}

/// The serial worker only takes a short lock to buffer a category. Disk work,
/// formatting and hint calculations happen off the USB and AppKit threads.
package final class FlightRecorder: @unchecked Sendable {
    package static var directory: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("DeskHop Clipboard/FlightRecorder", isDirectory: true)
    }
    private let lock = NSLock()
    private var pending: [FlightRow] = []
    private var enabled = false
    private let worker = DispatchQueue(label: "org.deskhop.clipboard.flight", qos: .utility)
    private let timer: DispatchSourceTimer
    private let root: URL
    private var archive: FlightArchive?
    private var hints = FlightHints()
    private var failed = false
    private let onError: (Bool) -> Void

    package init(root: URL = FlightRecorder.directory, onError: @escaping (Bool) -> Void = { _ in }) {
        self.root = root
        self.onError = onError
        timer = DispatchSource.makeTimerSource(queue: worker)
        timer.schedule(deadline: .now(), repeating: .seconds(1), leeway: .milliseconds(150))
        timer.setEventHandler { [weak self] in self?.drain() }
        timer.resume()
    }

    deinit { timer.cancel() }

    package func setEnabled(_ value: Bool) {
        lock.lock()
        guard enabled != value else { lock.unlock(); return }
        enabled = value
        pending.append(FlightRow(date: Date(), signal: value ? .started : .stopped))
        lock.unlock()
        worker.async { self.drain() }
    }

    package func record(_ signal: FlightEvent) {
        lock.lock()
        defer { lock.unlock() }
        guard enabled, pending.count <= 512 else { return }
        pending.append(FlightRow(date: Date(), signal: pending.count == 512 ? .overflow : signal))
    }

    /// Preserve an explicit mark even if the normal batch is full.
    package func mark(_ done: @escaping (URL?) -> Void) {
        lock.lock()
        defer { lock.unlock() }
        guard enabled else { DispatchQueue.main.async { done(nil) }; return }
        worker.async {
            let url = self.drain(mark: true)
            DispatchQueue.main.async { done(url) }
        }
    }

    package func finish() {
        setEnabled(false)
        timer.cancel()
        worker.sync { _ = drain() }
    }

    @discardableResult
    private func drain(mark: Bool = false) -> URL? {
        lock.lock()
        let now = Date()
        var batch = pending
        pending = []
        lock.unlock()

        if mark { batch.append(FlightRow(date: now, signal: .mark)) }
        if archive == nil && batch.isEmpty && !FileManager.default.fileExists(atPath: root.path) { return nil }
        do {
            let store = try archive ?? FlightArchive(root: root)
            archive = store
            var rows: [FlightRow] = []
            for row in batch {
                rows.append(row)
                if let hint = hints.observe(row) {
                    rows.append(FlightRow(date: row.date, signal: hint))
                }
            }
            try store.write(rows, at: now)
            let result = mark ? try store.mark(at: now) : nil
            if failed && !rows.isEmpty {
                failed = false
                DispatchQueue.main.async { self.onError(false) }
            }
            return result
        } catch {
            archive = nil
            if !failed {
                failed = true
                DispatchQueue.main.async { self.onError(true) }
            }
            return nil
        }
    }
}
