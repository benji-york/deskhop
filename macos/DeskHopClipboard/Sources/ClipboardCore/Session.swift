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
    func sample() -> (x: UInt16, y: UInt16)?
}
extension PointerReturn: PointerSampling {}

public final class Session {
    private let transport: Transport, reader: TextReader, cancellation: Cancellation
    private let boot: UInt64, helper: UInt64, now: () -> TimeInterval
    private var targetBoot: UInt64?, lastNonce: UInt64 = 0, nextPing: TimeInterval = 0
    private var pointer: PointerSampling?
    private var excursion: UInt64 = 0, lastQuery: UInt64 = 0
    private var pointerExpiry: TimeInterval?
    private var display: DisplayAssertion?
    private var displayExpiry: TimeInterval?, nextRenewal: TimeInterval = 0
    public init(transport: Transport, reader: TextReader, cancellation: Cancellation, boot: UInt64, helper: UInt64, now: @escaping () -> TimeInterval = uptime) {
        self.transport = transport; self.reader = reader; self.cancellation = cancellation
        self.boot = boot; self.helper = helper; self.now = now
    }
    public func heartbeat() throws {
        try cancellation.check()
        if let expiry = displayExpiry, now() >= expiry { releaseDisplay() }
        // There is no end-of-handoff frame. Forget the temporary position as
        // soon as the board stops polling, even if this session remains open.
        if let expiry = pointerExpiry, now() >= expiry {
            pointer?.reset()
            pointerExpiry = nil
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
    }
    private func releaseDisplay() {
        guard displayExpiry != nil else { return }
        displayExpiry = nil
        display?.release()
    }
    private func updateDisplay(keepAwake: Bool) {
        guard keepAwake else { releaseDisplay(); return }
        let time = now()
        if displayExpiry == nil || time >= nextRenewal {
            display?.hold()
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
        // Held buttons interrupt the stable window. No sampling or reply.
        let statusOnly = flags & 2 != 0
        if id != excursion || statusOnly {
            pointer.reset()
            pointerExpiry = nil
            excursion = id
        }
        if !statusOnly { try replyWithPointer(pointer, id: id, query: query) }
        // Prioritize the 30 ms position reply over any IOKit work.
        try cancellation.check()
        updateDisplay(keepAwake: flags & 1 != 0)
    }
    private func replyWithPointer(_ pointer: PointerSampling, id: UInt64, query: UInt64) throws {
        pointerExpiry = now() + PointerReturn.sampleLifetime
        guard let point = pointer.sample() else { return }
        try cancellation.check()
        try require(point.x > 0 && point.x <= 32767 && point.y <= 32767)
        let b = Wire.frame(8); defer { b.clear() }
        b.put(helper, at: 8)
        b.put(id, at: 16, width: 4)
        b.put(query, at: 20, width: 4)
        b.put(UInt64(point.x), at: 24, width: 2)
        b.put(UInt64(point.y), at: 26, width: 2)
        try transport.write(b.readView(), deadline: now() + 0.5)
    }
    public func handle(_ frame: Bytes) throws {
        try cancellation.check()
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
        defer { releaseDisplay() }
        let frame = Bytes(capacity: 64); defer { frame.clear() }
        var partialSince: TimeInterval?
        while true {
            try heartbeat()
            if let start = partialSince { try require(now() - start < 1) }
            let n = try transport.read(into: frame.writeView(frame.count), deadline: now() + 0.05)
            if n > 0 {
                if let start = partialSince { try require(now() - start < 1) }
                if frame.count == 0 { partialSince = now() }
                frame.count += n
                if frame.count == 64 { try handle(frame); frame.clear(); partialSince = nil }
            }
        }
    }
}
