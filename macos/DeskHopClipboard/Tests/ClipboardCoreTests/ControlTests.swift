import Foundation
import Darwin
import ClipboardCore

func controlCommandTests() throws {
    for args in [[], ["stop"], ["pause", "now"], ["resume", "--timeout"], ["resume", "-t", "1"],
                 ["status", "--timeout", "status"], ["pause", "--timeout", "0"], ["pause", "--timeout", "61"],
                 ["pause", "--timeout", "1.5"], ["resume", "--timeout", "-1"], ["pause", "resume", "status"]] {
        XCTAssertEqual(ControlCLI.run(args) { _, _ in failure(#filePath, #line) }.code, 2)
    }
    XCTAssertEqual(ControlCLI.run(["--help"]) { _, _ in failure(#filePath, #line) }.code, 0)
    for state: ConnectionState in [.connected, .clipboardOnly, .connecting, .paused, .stopping,
                                   .sleeping, .waitingForWake, .waiting(.portBusy), .failed(.wrongBoard)] {
        let status = ControlCLI.run(["status"]) { command, _ in
            XCTAssertEqual(command, .status)
            return ControlReply(state)
        }
        XCTAssertEqual(status.code, 0)
        XCTAssertEqual(status.output, state.token)
    }
    for state: ConnectionState in [.waiting(.deviceMissing), .waiting(.portBusy), .sleeping,
                                   .waitingForWake, .failed(.configuration), .failed(.incompatibleFirmware)] {
        let result = ControlCLI.run(["resume"]) { _, _ in ControlReply(state) }
        XCTAssertEqual(result.code, 5)
        XCTAssertTrue(result.output.contains(state.label))
    }
    // A menu pause during a pending resume must win.
    var requests: [ControlCommand] = []
    let interrupted = ControlCLI.run(["resume"]) { command, _ in
        requests.append(command)
        return ControlReply(command == .resume ? .connecting : .paused)
    }
    XCTAssertEqual(requests, [.resume, .status])
    XCTAssertEqual(interrupted.code, 6)
    XCTAssertEqual(ControlCLI.run(["resume"]) { _, _ in ControlReply(.stopping) }.code, 6)
    XCTAssertEqual(ControlCLI.run(["pause"]) { _, _ in throw ControlError.timeout }.code, 4)
    XCTAssertEqual(ControlCLI.run(["status"]) { _, _ in throw ControlError.unavailable }.code, 3)
}

func controlSocketTests() throws {
    let directory = URL(fileURLWithPath: "/private/tmp", isDirectory: true)
        .appendingPathComponent("deskhop-fixture-" + UUID().uuidString, isDirectory: true)
    let endpoint = ControlEndpoint(directory: directory)
    let path = directory.appendingPathComponent("control.sock").path
    defer { try? FileManager.default.removeItem(at: directory) }

    // Every child gets a fixture-only argument, even when testing bad input.
    // There is no fallback to a real helper, including with a release binary.
    func run(_ arguments: [String], _ expected: Int32, _ output: String = "") throws {
        let process = Process(), stdout = Pipe(), stderr = Pipe()
        process.executableURL = URL(fileURLWithPath: CommandLine.arguments[0])
            .deletingLastPathComponent().appendingPathComponent("deskhopctl")
        process.arguments = ["--fixture-directory", directory.path] + arguments
        process.standardOutput = stdout
        process.standardError = stderr
        try process.run()
        pump { !process.isRunning }
        XCTAssertEqual(process.terminationStatus, expected)
        let out = String(decoding: stdout.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        let err = String(decoding: stderr.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        XCTAssertEqual(out, output.isEmpty ? "" : output + "\n")
        XCTAssertEqual(err.isEmpty, expected == 0)
    }

    try run(["status"], 3)
    try run(["pause", "--timeout", "0"], 2)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
    XCTAssertEqual(chmod(directory.path, 0o755), 0)
    XCTAssertThrowsError(try endpoint.listen { _ in nil })
    XCTAssertEqual(chmod(directory.path, 0o700), 0)
    // A non-socket at the target path must be left intact.
    XCTAssertTrue(FileManager.default.createFile(atPath: path, contents: Data()))
    XCTAssertThrowsError(try endpoint.listen { _ in nil })
    XCTAssertTrue(FileManager.default.fileExists(atPath: path))
    try FileManager.default.removeItem(atPath: path)

    var state = ConnectionState.connected, commands: [ControlCommand] = []
    var hold = false
    let server = try endpoint.listen { command in
        XCTAssertTrue(Thread.isMainThread)
        commands.append(command)
        switch command {
        case .pause where state == .connected:
            state = .stopping
            return ControlReply(state, didPause: true)
        case .resume where state == .paused: state = .connecting
        case .status where state == .stopping && !hold: state = .paused
        case .status where state == .connecting: state = .connected
        default: break
        }
        return ControlReply(state)
    }
    defer { server.cancel() }
    var info = stat()
    XCTAssertEqual(lstat(path, &info), 0)
    XCTAssertEqual(info.st_mode & S_IFMT, S_IFSOCK)
    XCTAssertEqual(info.st_mode & 0o777, 0o600)
    XCTAssertThrowsError(try endpoint.listen { _ in nil }) {
        XCTAssertEqual($0 as? ControlError, .alreadyListening)
    }

    // Deliberately hold the main queue until a client's deadline. The expired
    // request must never pause the target once the queue becomes available.
    XCTAssertThrowsError(try endpoint.request(.pause, deadline: uptime() + 0.1)) {
        XCTAssertEqual($0 as? ControlError, .timeout)
    }
    try run(["status"], 0, "connected")
    try run(["pause"], 0, "paused")
    try run(["pause"], 0, "already-paused")
    try run(["resume"], 0, "connected")
    XCTAssertEqual(commands, [.status, .pause, .status, .pause, .resume, .status])
    state = .waiting(.portBusy)
    try run(["resume"], 5)
    state = .connected
    hold = true
    let start = uptime()
    try run(["pause", "--timeout", "1"], 4)
    XCTAssertLessThan(uptime() - start, 3)
    XCTAssertEqual(state, .stopping)
    try run(["resume"], 6)
    server.cancel()
    pump { !FileManager.default.fileExists(atPath: path) }
    try run(["resume"], 3)
}
