import Darwin
import Foundation

private struct ControlRequest: Codable {
    let command: ControlCommand
    // Both processes use the same monotonic clock. Don't apply a command
    // that expired while waiting for the app's main queue.
    let deadline: TimeInterval
}

package struct ControlEndpoint {
    private let directory: URL
    private var path: String { directory.appendingPathComponent("control.sock", isDirectory: false).path }

    package init(directory: URL) { self.directory = directory }

    package static func local() throws -> ControlEndpoint {
        // Resolve the same private location in a shell and a login item,
        // independent of the working directory and TMPDIR overrides.
        var bytes = [CChar](repeating: 0, count: Int(PATH_MAX))
        let count = confstr(_CS_DARWIN_USER_TEMP_DIR, &bytes, bytes.count)
        guard count > 1, count <= bytes.count else { throw ControlError.unavailable }
        let root = URL(fileURLWithPath: String(cString: bytes), isDirectory: true)
        return ControlEndpoint(directory: root.appendingPathComponent("org.deskhop.clipboard", isDirectory: true))
    }

    private func checkDirectory() throws {
        var info = stat()
        guard lstat(directory.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
              info.st_uid == geteuid(), info.st_mode & 0o077 == 0 else { throw ControlError.unavailable }
    }

    private func withAddress(_ operation: (UnsafePointer<sockaddr>, socklen_t) -> Int32) throws -> Int32 {
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        let name = path.utf8
        guard name.count < MemoryLayout.size(ofValue: address.sun_path) else { throw ControlError.unavailable }
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: name) }
        return withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { operation($0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
    }

    package func request(_ command: ControlCommand, deadline: TimeInterval) throws -> ControlReply {
        try checkDirectory()
        let client = try LocalSocket()
        let result = try withAddress { connect(client.fd, $0, $1) }
        if result != 0 {
            guard errno == EINPROGRESS else { throw ControlError.unavailable }
            try client.wait(POLLOUT, deadline)
        }
        try client.checkPeer()
        try client.send(ControlRequest(command: command, deadline: deadline), deadline)
        return try client.receive(deadline)
    }

    package func listen(_ handle: @escaping (ControlCommand) -> ControlReply?) throws -> DispatchSourceRead {
        guard mkdir(directory.path, 0o700) == 0 || errno == EEXIST else { throw ControlError.unavailable }
        try checkDirectory()
        // Keep a second instance from unlinking a live socket. A crash drops
        // this lock, so the next launch can remove its stale socket safely.
        let lock = open(directory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard lock >= 0 else { throw ControlError.unavailable }
        do {
            guard flock(lock, LOCK_EX | LOCK_NB) == 0 else {
                throw errno == EWOULDBLOCK ? ControlError.alreadyListening : ControlError.unavailable
            }
            var info = stat()
            if lstat(path, &info) == 0 {
                guard info.st_mode & S_IFMT == S_IFSOCK, info.st_uid == geteuid(), unlink(path) == 0
                else { throw ControlError.unavailable }
            }
            let listener = try LocalSocket()
            guard try withAddress({ Darwin.bind(listener.fd, $0, $1) }) == 0,
                  chmod(path, 0o600) == 0, Darwin.listen(listener.fd, 8) == 0 else { throw ControlError.unavailable }
            let queue = DispatchQueue(label: "org.deskhop.clipboard.control")
            let source = DispatchSource.makeReadSource(fileDescriptor: listener.fd, queue: queue)
            source.setEventHandler {
                // One small request at a time. Never do socket I/O or wait for
                // serial cleanup on the app's main thread.
                do {
                    let client = try LocalSocket(accept(listener.fd, nil, nil))
                    try client.checkPeer()
                    let request: ControlRequest = try client.receive(uptime() + 1)
                    let reply = DispatchQueue.main.sync {
                        uptime() < request.deadline ? handle(request.command) : nil
                    }
                    if let reply { try client.send(reply, min(request.deadline, uptime() + 1)) }
                } catch { /* Reject malformed, idle and disconnected clients. */ }
            }
            source.setCancelHandler {
                // Dispatch requires the listener FD to outlive its read source.
                defer { withExtendedLifetime(listener) {} }
                unlink(path)
                close(lock)
            }
            source.resume()
            return source
        } catch {
            close(lock)
            throw error
        }
    }
}

// One bounded JSON message per direction, delimited by shutdown(SHUT_WR).
// Peer credentials are checked on both ends before exchanging any data.
private final class LocalSocket {
    let fd: Int32
    init(_ fd: Int32 = socket(AF_UNIX, SOCK_STREAM, 0)) throws {
        self.fd = fd
        guard fd >= 0, fcntl(fd, F_SETFD, FD_CLOEXEC) == 0, fcntl(fd, F_SETFL, O_NONBLOCK) == 0,
              fcntl(fd, F_SETNOSIGPIPE, 1) == 0 else { throw ControlError.unavailable }
    }
    deinit { if fd >= 0 { close(fd) } }

    func checkPeer() throws {
        var uid = uid_t(), gid = gid_t()
        guard getpeereid(fd, &uid, &gid) == 0, uid == geteuid() else { throw ControlError.unavailable }
    }

    func wait(_ events: Int32, _ deadline: TimeInterval) throws {
        while true {
            let remaining = deadline - uptime()
            guard remaining > 0 else { throw ControlError.timeout }
            var p = pollfd(fd: fd, events: Int16(events), revents: 0)
            let n = poll(&p, 1, Int32(ceil(remaining * 1000)))
            if n < 0 && errno == EINTR { continue }
            guard n != 0 else { throw ControlError.timeout }
            guard n > 0, p.revents & Int16(POLLERR | POLLNVAL) == 0 else { throw ControlError.unavailable }
            return
        }
    }

    func send<T: Encodable>(_ message: T, _ deadline: TimeInterval) throws {
        let data = try JSONEncoder().encode(message)
        try data.withUnsafeBytes { bytes in
            var offset = 0
            while offset < bytes.count {
                try wait(POLLOUT, deadline)
                let n = write(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
                if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                guard n > 0 else { throw ControlError.unavailable }
                offset += n
            }
        }
        guard shutdown(fd, SHUT_WR) == 0 else { throw ControlError.unavailable }
    }

    func receive<T: Decodable>(_ deadline: TimeInterval) throws -> T {
        var bytes = [UInt8](repeating: 0, count: 512)
        var count = 0
        while count < bytes.count {
            try wait(POLLIN, deadline)
            let n = bytes.withUnsafeMutableBytes { read(fd, $0.baseAddress!.advanced(by: count), $0.count - count) }
            if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            guard n >= 0 else { throw ControlError.unavailable }
            if n == 0 { return try JSONDecoder().decode(T.self, from: Data(bytes.prefix(count))) }
            count += n
        }
        throw ControlError.unavailable
    }
}
