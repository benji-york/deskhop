import Foundation
import Darwin

public protocol Transport: AnyObject {
    func read(into buffer: UnsafeMutableRawBufferPointer, deadline: TimeInterval) throws -> Int
    func write(_ buffer: UnsafeRawBufferPointer, deadline: TimeInterval) throws
    func close()
}
public final class SerialTransport: Transport {
    private var fd: Int32 = -1
    private var original: termios?
    private var configured = false, touchedDTR = false
    private let cancellation: Cancellation
    // Offline tests supply an owned Unix socket endpoint, never a serial port.
    package init(fixtureFD: Int32, cancellation: Cancellation) {
        self.fd = fixtureFD; self.cancellation = cancellation
        _ = fcntl(fd, F_SETFL, O_NONBLOCK)
        _ = fcntl(fd, F_SETFD, FD_CLOEXEC)
    }
    public init(candidate: SerialCandidate, configuration: Configuration, cancellation: Cancellation) throws {
        self.cancellation = cancellation
        try configuration.validate(); try cancellation.check()
        try SerialDiscovery.revalidate(candidate, configuration: configuration)
        try SerialOwnership.requireFree(paths: [candidate.port, candidate.dialin])
        var before = stat()
        guard lstat(candidate.port, &before) == 0 else { throw Self.failure(errno) }
        try require((before.st_mode & S_IFMT) == S_IFCHR, .discoveryUnavailable)
        try cancellation.check()
        fd = Darwin.open(candidate.port, O_RDWR | O_NOCTTY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC)
        do {
            guard fd >= 0 else { throw Self.failure(errno) }
            var info = stat()
            try require(fstat(fd, &info) == 0 && (info.st_mode & S_IFMT) == S_IFCHR &&
                        info.st_dev == before.st_dev && info.st_ino == before.st_ino && info.st_rdev == before.st_rdev, .deviceMissing)
            guard ioctl(fd, TIOCEXCL) == 0 else { throw Self.failure(errno) }
            // TIOCEXCL prevents new opens, but does not evict earlier nonexclusive
            // owners. Check both tty aliases again before termios, flush or DTR.
            try SerialOwnership.requireFree(paths: [candidate.port, candidate.dialin], excluding: getpid())
            try SerialDiscovery.revalidate(candidate, configuration: configuration)
            try cancellation.check()
            var attrs = termios(); try require(tcgetattr(fd, &attrs) == 0, .io); original = attrs
            cfmakeraw(&attrs); attrs.c_cflag |= tcflag_t(CLOCAL | CREAD)
            attrs.c_cflag &= ~tcflag_t(CCTS_OFLOW | CRTS_IFLOW)
            cfsetispeed(&attrs, speed_t(B115200)); cfsetospeed(&attrs, speed_t(B115200))
            withUnsafeMutableBytes(of: &attrs.c_cc) { p in p[Int(VMIN)] = 0; p[Int(VTIME)] = 0 }
            try require(tcsetattr(fd, TCSANOW, &attrs) == 0, .io); configured = true
            try dtr(false); touchedDTR = true
            try cancellation.wait(for: 0.15)
            try require(tcflush(fd, TCIFLUSH) == 0, .io); try dtr(true)
        } catch { close(); throw error }
    }
    deinit { close() }
    package static func failure(_ code: Int32) -> HelperError {
        switch code {
        case ENOENT, ENXIO, ENODEV: return .deviceMissing
        case EBUSY, EAGAIN: return .portBusy
        case EACCES, EPERM: return .portPermission
        default: return .io
        }
    }
    private func dtr(_ value: Bool) throws {
        var mask = Int32(TIOCM_DTR)
        try require(ioctl(fd, value ? TIOCMBIS : TIOCMBIC, &mask) == 0, .io)
    }
    public func close() {
        guard fd >= 0 else { return }
        if touchedDTR { try? dtr(false) }
        if configured, var attrs = original { _ = tcsetattr(fd, TCSANOW, &attrs) }
        // Closing the last tty descriptor releases exclusivity. Do not issue
        // TIOCNXCL: a racing owner detected after open may have set it too.
        _ = Darwin.close(fd); fd = -1; original = nil
        configured = false; touchedDTR = false
    }
    private func ready(_ events: Int16, deadline: TimeInterval) throws -> Bool {
        while uptime() < deadline {
            try cancellation.check()
            var p = pollfd(fd: fd, events: events, revents: 0)
            let ms = Int32(max(1, min(50, ceil((deadline - uptime()) * 1000))))
            let n = poll(&p, 1, ms)
            if n < 0 && errno == EINTR { continue }
            try require(n >= 0 && p.revents & Int16(POLLERR | POLLHUP | POLLNVAL) == 0, .io)
            if p.revents & events != 0 { return true }
        }
        return false
    }
    public func read(into buffer: UnsafeMutableRawBufferPointer, deadline: TimeInterval) throws -> Int {
        try require(buffer.count > 0)
        while try ready(Int16(POLLIN), deadline: deadline) {
            let n = Darwin.read(fd, buffer.baseAddress!, buffer.count)
            if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            try require(n >= 0, .io)
            if n > 0 { return n }
            Thread.sleep(forTimeInterval: 0.005)
        }
        return 0
    }
    public func write(_ buffer: UnsafeRawBufferPointer, deadline: TimeInterval) throws {
        var offset = 0
        while offset < buffer.count {
            try require(try ready(Int16(POLLOUT), deadline: deadline), .timeout)
            let n = Darwin.write(fd, buffer.baseAddress!.advanced(by: offset), buffer.count - offset)
            if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            try require(n > 0, .io); offset += n
        }
    }
}

package enum SerialOwnership {
    // Kernel path lookup also matches descriptors opened through path aliases.
    // Explicitly check dial-in as well as callout: they are different vnodes.
    // This is a courtesy check plus TIOCEXCL, not a privileged takeover facility.
    package static func requireFree(paths: [String], excluding: Int32? = nil,
                            owners: (String) throws -> [Int32] = owners) throws {
        for path in paths {
            try require(try !owners(path).contains { $0 > 0 && $0 != excluding }, .portBusy)
        }
    }
    package static func owners(_ path: String) throws -> [Int32] {
        // A bounded result buffer. A full result or API failure is not "free".
        var pids = [Int32](repeating: 0, count: 16384)
        let capacity = Int32(pids.count * MemoryLayout<Int32>.size)
        let count = path.withCString { proc_listpidspath(UInt32(PROC_ALL_PIDS), 0, $0, 0, &pids, capacity) }
        if count < 0 {
            if errno == ENOENT || errno == ENXIO { throw HelperError.deviceMissing }
            throw HelperError.discoveryUnavailable
        }
        try require(count < capacity && count % Int32(MemoryLayout<Int32>.size) == 0, .discoveryUnavailable)
        return Array(pids.prefix(Int(count) / MemoryLayout<Int32>.size))
    }
}
public enum Handshake {
    static let prompt = "deskhop> "
    static func send(_ text: String, on transport: Transport, deadline: TimeInterval) throws {
        try Array(text.utf8).withUnsafeBytes { try transport.write($0, deadline: deadline) }
    }
    static func until(_ marker: String, limit: Int, on transport: Transport, deadline: TimeInterval) throws -> Bytes {
        let b = Bytes(capacity: limit), end = Array(marker.utf8)
        while b.count < limit {
            let n = try transport.read(into: b.writeView(b.count, 1), deadline: deadline)
            try require(n == 1, .timeout); b.count += 1
            if b.count >= end.count && end.indices.allSatisfy({ b[b.count - end.count + $0] == end[$0] }) { return b }
        }
        throw HelperError.protocolViolation
    }
    public static func open(on transport: Transport, configuration: Configuration, helper: UInt64, now: () -> TimeInterval = uptime) throws -> UInt64 {
        let boot = try query(on: transport, configuration: configuration, now: now)
        try activate(on: transport, boot: boot, helper: helper, now: now)
        return boot
    }
    // Discovery sends only status until local identity, both builds, idle update
    // state and the entire bounded response have passed the existing parser.
    public static func query(on transport: Transport, configuration: Configuration, now: () -> TimeInterval = uptime) throws -> UInt64 {
        let greeting = try until(prompt, limit: 128, on: transport, deadline: now() + 6)
        defer { greeting.clear() }
        try require(String(decoding: greeting.readView(), as: UTF8.self) == "\r\nDeskHop diagnostic console. Type help.\r\ndeskhop> ")
        try send("status\n", on: transport, deadline: now() + 2)
        let status = try until(prompt, limit: 32768, on: transport, deadline: now() + 6)
        defer { status.clear() }
        return try Identity.localBoot(status, configuration: configuration)
    }
    static func activate(on transport: Transport, boot: UInt64, helper: UInt64, now: () -> TimeInterval) throws {
        try require(helper != 0)
        let command = String(format: "clipboard %016llx", helper)
        try send(command + "\n", on: transport, deadline: now() + 2)
        let echo = try until("\r\n", limit: 128, on: transport, deadline: now() + 2)
        defer { echo.clear() }
        try require(String(decoding: echo.readView(), as: UTF8.self) == command + "\r\n")
        let hello = Bytes(capacity: 64); defer { hello.clear() }
        let deadline = now() + 2
        while hello.count < 64 {
            let n = try transport.read(into: hello.writeView(hello.count), deadline: deadline)
            try require(n > 0, .timeout); hello.count += n
        }
        try Wire.hello(hello, boot: boot, helper: helper)
    }
}
