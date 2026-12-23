import Foundation
import ClipboardCore

// Stand in for AppModel without loading preferences, AppKit or a real reader.
private final class ControlledSession: ControlTarget {
    let controller: ConnectionController
    var state: ConnectionState = .paused
    var running: Bool { controller.running }
    var starts = 0, stops = 0

    init(_ controller: ConnectionController) {
        self.controller = controller
        controller.singleDisplay = { false }
        controller.onState = { [weak self] in self?.state = $0 }
    }
    func connect() {
        starts += 1
        controller.start(Configuration(boardID: config.boardID, build: "0.143"), universalControl: true)
    }
    func pause() {
        stops += 1
        controller.stop()
    }

    // Run both sides on main, servicing the worker's state callbacks between polls.
    func run(_ argument: String, afterFirstPoll: (() -> Void)? = nil) -> ControlResult {
        var release = afterFirstPoll
        return ControlCLI.run([argument]) { command, _ in
            if case .status = command {
                RunLoop.main.run(until: Date().addingTimeInterval(0.005))
                let reply = self.handle(command)
                release?()
                release = nil
                return reply
            }
            return self.handle(command)
        }
    }
}

func controlLifecycleTests() throws {
    let reader = FixtureReader()
    let allowHello = DispatchSemaphore(value: 0), reading = DispatchSemaphore(value: 0)
    let allowClose = DispatchSemaphore(value: 0)
    let transport = diagnosticFixture(status(build: "0.143")) { _ in
        // Hold back the binary hello until the client has polled at least once.
        XCTAssertEqual(allowHello.wait(timeout: .now() + 4), .success)
    }
    transport.whenRead = { [weak transport] in
        guard transport?.input.isEmpty == true else { return }
        // Keep a read in flight across cancellation so close cannot finish early.
        reading.signal()
        XCTAssertEqual(allowClose.wait(timeout: .now() + 4), .success)
    }
    let resumed = diagnosticFixture(status(build: "0.143"))
    let target = ControlledSession(ConnectionController(reader: reader, enumerate: { [candidate()] }) { _, _, token in
        if transport.closes == 0 { return transport }
        resumed.whenRead = { [weak resumed] in
            if resumed?.input.isEmpty == true { try token.wait(for: 0.01) }
        }
        return resumed
    })
    XCTAssertEqual(target.run("pause").output, "already-paused")
    XCTAssertEqual(target.stops, 0)
    let resume = target.run("resume") {
        XCTAssertEqual(target.state, .connecting)
        allowHello.signal()
    }
    XCTAssertEqual(resume.code, 0)
    XCTAssertEqual(resume.output, "clipboard-only")
    XCTAssertEqual(target.state, .clipboardOnly)
    XCTAssertEqual(reading.wait(timeout: .now() + 4), .success)
    XCTAssertEqual(target.run("resume").output, "clipboard-only")
    XCTAssertEqual(target.starts, 1)

    let pause = target.run("pause") {
        XCTAssertEqual(target.state, .stopping)
        XCTAssertTrue(target.running)
        XCTAssertEqual(transport.closes, 0)
        allowClose.signal()
    }
    XCTAssertEqual(pause.code, 0)
    XCTAssertEqual(pause.output, "paused")
    XCTAssertEqual(transport.closes, 1)
    XCTAssertFalse(target.running)
    XCTAssertEqual(target.run("pause").output, "already-paused")
    XCTAssertEqual(target.stops, 1)

    // A display is ready again. Resume with a new session and preserve the
    // v0.143 ownership signal, even when it arrives before the first query.
    target.controller.singleDisplay = { true }
    let signal = UniversalControlState()
    signal.observe(.hide)
    target.controller.universalControlState = signal
    XCTAssertEqual(target.run("resume").output, "connected")
    XCTAssertEqual(target.run("pause").output, "paused")
    XCTAssertEqual(resumed.closes, 1)
    let controls = resumed.writes.filter { $0.count == 64 && $0[4] != 5 }
    XCTAssertEqual(controls.map { Int($0[4]) }, [6, 9])
    XCTAssertEqual(controls[1][16], 1)
    XCTAssertEqual(bytes(controls[0]).get(8), bytes(controls[1]).get(8))

    // Terminal handshake rejection and transient contention both fail resume.
    // The latter leaves automatic discovery active until explicitly paused.
    let incompatible = diagnosticFixture(status(build: "0.142"))
    let unavailable = ControlledSession(ConnectionController(reader: reader, enumerate: { [candidate()] }) { _, _, _ in
        if incompatible.closes == 0 { return incompatible }
        throw HelperError.portBusy
    })
    XCTAssertEqual(unavailable.run("resume").code, 5)
    XCTAssertEqual(unavailable.state, .failed(.incompatibleFirmware))
    XCTAssertEqual(incompatible.closes, 1)
    XCTAssertFalse(unavailable.running)
    XCTAssertEqual(unavailable.run("resume").code, 5)
    XCTAssertEqual(unavailable.state, .waiting(.portBusy))
    XCTAssertTrue(unavailable.running)
    XCTAssertEqual(unavailable.run("pause").output, "paused")
    XCTAssertFalse(unavailable.running)
    XCTAssertEqual(reader.calls, 0)
}
