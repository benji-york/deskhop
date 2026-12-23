import Foundation
import Darwin

public protocol TextReader { func read(deadline: TimeInterval, tick: () throws -> Void) throws -> TextResult }
public final class NativeTextReader: TextReader {
    private let executable: URL
    private let arguments: [String]
    public init(executable: URL) { self.executable = executable; self.arguments = ["--read-current"] }
    // The test harness uses an explicit fixture executable; never a pasteboard.
    package init(fixtureExecutable: URL, arguments: [String]) { executable = fixtureExecutable; self.arguments = arguments }
    public func read(deadline: TimeInterval, tick: () throws -> Void) throws -> TextResult {
        let raw = Bytes(capacity: 1028); defer { raw.clear() }
        let process = Process(), pipe = Pipe()
        process.executableURL = executable; process.arguments = arguments
        process.standardInput = FileHandle.nullDevice; process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return TextResult(status: .unavailable) }
        pipe.fileHandleForWriting.closeFile()
        defer {
            if process.isRunning { _ = kill(process.processIdentifier, SIGKILL) }
            process.waitUntilExit(); pipe.fileHandleForReading.closeFile()
        }
        let fd = pipe.fileHandleForReading.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { return TextResult(status: .unavailable) }
        let end = min(deadline, uptime() + 2)
        var eof = false
        while !eof || process.isRunning {
            try tick()
            if uptime() >= end { return TextResult(status: .unavailable) }
            if eof { Thread.sleep(forTimeInterval: 0.01); continue }
            var p = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            let result = poll(&p, 1, 25)
            if result < 0 && errno == EINTR { continue }
            if result < 0 || p.revents & Int16(POLLERR | POLLNVAL) != 0 { return TextResult(status: .unavailable) }
            if p.revents & Int16(POLLIN | POLLHUP) == 0 { continue }
            let n = Darwin.read(fd, raw.writeView(raw.count).baseAddress!, raw.capacity - raw.count)
            if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            if n < 0 { return TextResult(status: .unavailable) }
            if n == 0 { eof = true }
            raw.count += max(0, n)
            if raw.count == raw.capacity { return TextResult(status: .unavailable) }
        }
        process.waitUntilExit()
        guard process.terminationStatus == 0, raw.count >= 3, let status = TextStatus(rawValue: raw[0]) else { return TextResult(status: .unavailable) }
        let length = Int(raw.get(1, width: 2))
        guard length <= 1024 && raw.count == length + 3 && (status == .ok || length == 0) else { return TextResult(status: .unavailable) }
        let bytes = Bytes(capacity: 1024); bytes.count = length
        bytes.copy(from: raw.readView(3, length))
        if status == .ok && classify(bytes) != .ok { bytes.clear(); return TextResult(status: .unavailable) }
        return TextResult(status: status, bytes: bytes)
    }
}
package protocol PointerSampling: AnyObject {
    func reset()
    func discardPosition()
    var crossedLeftMargin: Bool { get }
    func sample() -> (x: UInt16, y: UInt16)?
    var skipReason: PointerDiagnostic { get }
}
extension PointerSampling {
    package func discardPosition() { reset() }
    package var crossedLeftMargin: Bool { false }
    package var skipReason: PointerDiagnostic { .skipUnstable }
}
extension PointerReturn: PointerSampling {}

public final class Session {
    private let transport: Transport, reader: TextReader, cancellation: Cancellation
    private let boot: UInt64, helper: UInt64, now: () -> TimeInterval
    private var targetBoot: UInt64?, lastNonce: UInt64 = 0, nextPing: TimeInterval = 0
    private var pointer: PointerSampling?
    package var universalControlState: UniversalControlState?
    private var ownershipGeneration: UInt64 = 0
    private var ownershipPhase: UniversalControlState.Phase = .local
    private var excursion: UInt64 = 0, lastQuery: UInt64 = 0
    private var pointerExpiry: TimeInterval?
    private var display: DisplayAssertion?
    private var displayExpiry: TimeInterval?, nextRenewal: TimeInterval = 0
    package var onPointerEvent: @Sendable (PointerDiagnostic) -> Void = { _ in }
    public init(transport: Transport, reader: TextReader, cancellation: Cancellation, boot: UInt64, helper: UInt64, now: @escaping () -> TimeInterval = uptime) {
        self.transport = transport; self.reader = reader; self.cancellation = cancellation
        self.boot = boot; self.helper = helper; self.now = now
    }
    private func checkLease() throws {
        try cancellation.check()
        // The Pico silently drops frames after 3 s without a heartbeat.
        // A successful write cannot renew an expired session. Leave 250 ms
        // of margin beyond the normal 250 ms interval for USB delivery.
        if nextPing != 0 && now() - nextPing >= 2.5 { throw HelperError.timeout }
    }
    public func heartbeat() throws {
        try checkLease()
        try syncOwnership()
        if let expiry = displayExpiry, now() >= expiry { releaseDisplay() }
        // There is no end-of-handoff frame. Forget the temporary position as
        // soon as the board stops polling, even if this session remains open.
        if let expiry = pointerExpiry, now() >= expiry {
            pointer?.reset()
            pointerExpiry = nil
            onPointerEvent(.pollGap)
        }
        if now() >= nextPing {
            let b = Wire.frame(5); defer { b.clear() }; b.put(helper, at: 8)
            try transport.write(b.readView(), deadline: now() + 0.5)
            nextPing = now() + 0.25
        }
    }
    // Opt in once per verified session. Keep the ordinary heartbeat identical
    // for both modes and never sample the cursor on a clipboard request.
    package func enablePointerReturn(_ sampler: PointerSampling,
                                     display: DisplayAssertion = TimedDisplayAssertion()) throws {
        try cancellation.check()
        try require(pointer == nil)
        let b = Wire.frame(6); defer { b.clear() }
        b.put(helper, at: 8)
        try transport.write(b.readView(), deadline: now() + 0.5)
        pointer = sampler
        self.display = display
        onPointerEvent(.enabled)
        try syncOwnership()
    }

    // One writer for the serial stream. A hide may precede *all* pointer
    // queries; check between reads, during clipboard work and at a reply.
    @discardableResult
    private func syncOwnership() throws -> Bool {
        guard let pointer, let state = universalControlState else { return false }
        let (generation, phase) = state.snapshot(now: now())
        guard generation != ownershipGeneration || phase != ownershipPhase else { return false }
        let wasHeld = ownershipPhase != .local
        let held = phase != .local
        if generation != ownershipGeneration || phase == .uncertain {
            pointer.reset()
        } else if ownershipPhase == .hidden {
            pointer.discardPosition()
        }
        ownershipGeneration = generation
        ownershipPhase = phase
        if held != wasHeld {
            try cancellation.check()
            let b = Wire.frame(9); defer { b.clear() }
            b.put(helper, at: 8)
            b[16] = held ? 1 : 0
            try transport.write(b.readView(), deadline: now() + 0.5)
            onPointerEvent(held ? .ownershipTaken : .ownershipReleased)
        }
        return true
    }
    private func releaseDisplay() {
        guard displayExpiry != nil else { return }
        displayExpiry = nil
        display?.release()
        onPointerEvent(.displayRelease)
    }
    private func updateDisplay(keepAwake: Bool) {
        guard keepAwake else { releaseDisplay(); return }
        let time = now()
        if displayExpiry == nil || time >= nextRenewal {
            display?.hold()
            onPointerEvent(.displayHold)
            nextRenewal = time + 2
        }
        displayExpiry = time + 0.350
    }
    private func handlePointerQuery(_ frame: Bytes) throws {
        guard let pointer else { throw HelperError.protocolViolation }
        try Wire.header(frame, opcode: 7, used: 25)
        let id = frame.get(24, width: 4), query = frame.get(28, width: 4)
        let flags = frame[32]
        try require(frame.get(8) == boot && frame.get(16) == helper && id != 0 && query > lastQuery && flags <= 3)
        lastQuery = query
        try syncOwnership()
        if id != excursion { onPointerEvent(.excursion) }
        onPointerEvent(.query)
        // Held buttons interrupt the stable window. No sampling or reply.
        let statusOnly = flags & 2 != 0
        if id != excursion || statusOnly {
            pointer.reset()
            pointerExpiry = nil
            excursion = id
        }
        if statusOnly { onPointerEvent(.statusOnly) }
        else { try replyWithPointer(pointer, id: id, query: query) }
        // Prioritize the 30 ms position reply over any IOKit work.
        try cancellation.check()
        updateDisplay(keepAwake: flags & 1 != 0)
    }
    private func replyWithPointer(_ pointer: PointerSampling, id: UInt64, query: UInt64) throws {
        pointerExpiry = now() + PointerReturn.sampleLifetime
        let sample = pointer.sample()
        // AppKit can take long enough for ownership to change under us.
        // No reply, even an exact right-edge observation, can override a hide.
        if try syncOwnership() { return }
        if ownershipPhase != .local {
            if ownershipPhase == .uncertain, sample != nil, pointer.crossedLeftMargin,
               universalControlState?.recover(generation: ownershipGeneration) == true {
                onPointerEvent(.ownershipRecovered)
                try syncOwnership()
            }
            return
        }
        guard let point = sample else {
            onPointerEvent(pointer.skipReason)
            return
        }
        try cancellation.check()
        try require(point.x > 0 && point.x <= 32767 && point.y <= 32767)
        let b = Wire.frame(8); defer { b.clear() }
        b.put(helper, at: 8)
        b.put(id, at: 16, width: 4)
        b.put(query, at: 20, width: 4)
        b.put(UInt64(point.x), at: 24, width: 2)
        b.put(UInt64(point.y), at: 26, width: 2)
        try transport.write(b.readView(), deadline: now() + 0.5)
        // A completed write is not a firmware acknowledgement.
        onPointerEvent(point.x == 32767 ? .replyRightEdge : .replyInterior)
    }
    public func handle(_ frame: Bytes) throws {
        // The worker may have stalled in read() while a request was queued.
        try checkLease()
        if frame.count == 64 && frame[4] == 7 { return try handlePointerQuery(frame) }
        let started = now(), binding = try Wire.request(frame)
        try require(binding.sourceBoot == boot && binding.helper == helper)
        if let previous = targetBoot, previous != binding.targetBoot { throw HelperError.peerRestarted }
        try require(binding.nonce > lastNonce)
        targetBoot = binding.targetBoot; lastNonce = binding.nonce
        let result = try reader.read(deadline: started + 2.5, tick: heartbeat)
        defer { result.bytes.clear() }
        try cancellation.check()
        if now() >= started + 2.5 { return }
        try Wire.respond(binding, result: result) { frame in
            try self.heartbeat()
            try require(self.now() < started + 2.5, .timeout)
            try self.transport.write(frame.readView(), deadline: min(started + 2.5, self.now() + 0.5))
        }
    }
    public func run() throws {
        try run(singleDisplay: nil, onPointerEnabled: {})
    }
    package func run(singleDisplay: (() -> Bool)?, onPointerEnabled: () -> Void) throws {
        defer {
            releaseDisplay()
            if pointer != nil { onPointerEvent(.disconnected) }
        }
        let frame = Bytes(capacity: 64); defer { frame.clear() }
        var partialSince: TimeInterval?
        var nextDisplayCheck = now() + 1
        var displayMissing = false
        while true {
            try heartbeat()
            if let start = partialSince { try require(now() - start < 1) }
            // USB and individual displays can wake in either order. Check
            // only the display count, between frames, for opted-in users.
            if let singleDisplay, partialSince == nil, now() >= nextDisplayCheck {
                nextDisplayCheck = now() + 1
                if singleDisplay() {
                    displayMissing = false
                    if pointer == nil {
                        try enablePointerReturn(PointerReturn())
                        onPointerEnabled()
                    }
                } else if pointer != nil {
                    // No disarm frame exists. Two failed checks end this
                    // session so the Pico won't wait forever for a position.
                    if displayMissing { return }
                    displayMissing = true
                }
            }
            let pollInterval = pointer != nil && universalControlState != nil ? 0.010 : 0.050
            let n = try transport.read(into: frame.writeView(frame.count), deadline: now() + pollInterval)
            if n > 0 {
                if let start = partialSince { try require(now() - start < 1) }
                if frame.count == 0 { partialSince = now() }
                frame.count += n
                if frame.count == 64 { try handle(frame); frame.clear(); partialSince = nil }
            }
        }
    }
}
