import ClipboardCore
import Foundation

// Feed fixture coordinates through the real three-sample detector.
private final class ObservedPointer: PointerSampling {
    let detector = PointerReturn()
    var now: TimeInterval = 1
    var x: CGFloat = 500
    var frontmost = "local.app"
    func reset() { detector.reset() }
    func discardPosition() { detector.discardPosition() }
    var crossedLeftMargin: Bool { detector.crossedLeftMargin }
    func sample() -> (x: UInt16, y: UInt16)? {
        detector.observe(point: CGPoint(x: x, y: 200),
                         bounds: CGRect(x: 0, y: 0, width: 1001, height: 501),
                         displays: 1, buttons: 0, frontmost: frontmost, now: now)
    }
}

private final class FixturePointer: PointerSampling {
    var sampleCount = 0, resetCount = 0
    var point: (x: UInt16, y: UInt16)?
    var duringSample: (() -> Void)?
    func reset() { resetCount += 1 }
    func sample() -> (x: UInt16, y: UInt16)? { sampleCount += 1; duringSample?(); return point }
}

private final class FixtureDisplay: DisplayAssertion {
    var holds = 0, releases = 0
    func hold() { holds += 1 }
    func release() { releases += 1 }
}

private func query(_ id: UInt64, _ sequence: UInt64, flags: UInt8 = 0) -> Bytes {
    let b = Wire.frame(7)
    b.put(1, at: 8)
    b.put(3, at: 16)
    b.put(id, at: 24, width: 4)
    b.put(sequence, at: 28, width: 4)
    b[32] = flags
    return b
}

extension CoreTests {
    func testNegotiatedOwnership() {
        // Run the diagnostic handshake as well as the binary session.
        // Older receivers treat unknown opcodes as a protocol violation.
        for (build, optIn, expected) in [("0.142", true, [6]), ("0.143", false, []),
                                         ("0.143", true, [6, 9])] {
            let t = diagnosticFixture(status(build: build))
            let c = ConnectionController(reader: FixtureReader(), enumerate: { [candidate()] }) { _, _, token in
                t.whenRead = { [weak t] in
                    if t?.input.isEmpty == true { try token.wait(for: 0.010) }
                }
                return t
            }
            c.singleDisplay = { true }
            let signal = UniversalControlState()
            signal.observe(.hide)
            c.universalControlState = signal
            var done = false
            c.onState = { [weak c] in
                if $0 == .connected { c?.stop { done = true } }
            }
            c.start(Configuration(boardID: config.boardID, build: build), universalControl: optIn)
            pump { done }
            XCTAssertEqual(t.closes, 1)
            let controls = t.writes.filter { $0.count == 64 && $0[4] != 5 }
            XCTAssertEqual(controls.map { Int($0[4]) }, expected)
            if expected.contains(9) {
                XCTAssertEqual(bytes(controls[0]).get(8), bytes(controls[1]).get(8))
            }
        }
    }

    func testOwnershipRecovery() throws {
        let t = FakeTransport(), pointer = ObservedPointer(), signal = UniversalControlState()
        let session = Session(transport: t, reader: FixtureReader(), cancellation: Cancellation(),
                              boot: 1, helper: 3, now: { pointer.now })
        session.universalControlState = signal
        try session.enablePointerReturn(pointer, display: FixtureDisplay())
        var sequence: UInt64 = 0
        func poll(_ count: Int, x: CGFloat) throws {
            pointer.x = x
            for _ in 0..<count {
                pointer.now += 0.031
                sequence += 1
                try session.heartbeat()
                try session.handle(query(1, sequence))
            }
        }
        func messages() -> [UInt8] { t.writes.filter { $0[4] != 5 }.map { $0[4] } }
        // A stable position acquired during hide must not become a return.
        signal.observe(.hide, now: pointer.now)
        try poll(5, x: 500)
        signal.observe(.show, now: pointer.now)
        pointer.now += 0.110
        try poll(2, x: 500)
        XCTAssertEqual(messages(), [6, 9, 9])
        try poll(1, x: 500)
        XCTAssertEqual(messages().last, 8)

        // Keyboard focus stays remote. Sampling the left margin followed
        // by a real show and stable interior still allows a return.
        signal.observe(.hide, now: pointer.now)
        pointer.frontmost = "com.apple.universalcontrol"
        try poll(3, x: 0)
        signal.observe(.show, now: pointer.now)
        try poll(3, x: 600)
        XCTAssertEqual(messages().last, 9)
        try poll(1, x: 600)
        XCTAssertEqual(Array(messages().suffix(3)), [9, 9, 8])

        // A lost log stream is not a return. Neither a parked point nor
        // evidence from before the loss is sufficient to release the hold.
        pointer.frontmost = "local.app"
        signal.observe(.hide, now: pointer.now)
        try poll(3, x: 0)
        signal.observe(.unavailable, now: pointer.now)
        let held = messages()
        try poll(30, x: 600)
        try poll(10, x: 1000)
        XCTAssertEqual(messages(), held)
        try poll(2, x: 3)
        try poll(3, x: 120)
        XCTAssertEqual(messages(), held + [9])
        XCTAssertEqual(t.writes.last?[16], 0)
        try poll(1, x: 120)
        XCTAssertEqual(messages(), held + [9, 8])
    }

    func testOwnershipWire() throws {
        let t = FakeTransport(), reader = FixtureReader(), signal = UniversalControlState()
        var clock = 1.0
        let session = Session(transport: t, reader: reader, cancellation: Cancellation(),
                              boot: 1, helper: 3, now: { clock })
        let pointer = FixturePointer()
        session.universalControlState = signal
        signal.observe(.hide, now: clock)
        try session.heartbeat()
        XCTAssertEqual(t.writes.map { $0[4] }, [5]) // No pointer opt-in yet.
        try session.enablePointerReturn(pointer, display: FixtureDisplay())
        XCTAssertEqual(t.writes.map { $0[4] }, [5, 6, 9]) // No query or motion required.
        let take = bytes(t.writes.last!)
        try Wire.header(take, opcode: 9, used: 9)
        XCTAssertEqual(take.get(8), 3)
        XCTAssertEqual(take[16], 1)

        // The live trace: first poll 3.388 s after hide, three stable
        // interior samples over 62 ms. Heartbeats must keep flowing.
        for tick in 1...13 {
            clock = 1 + Double(tick) * 0.25
            try session.heartbeat()
        }
        pointer.point = (16384, 16384)
        for i in 0..<3 {
            clock = 4.388 + Double(i) * 0.031
            try session.handle(query(1, UInt64(i + 1)))
        }
        pointer.point = (32767, 16384)
        try session.handle(query(1, 4))
        XCTAssertEqual(t.writes.filter { $0[4] == 5 }.count, 14)
        signal.observe(.show, now: clock)
        clock += 0.064 // Transient show, then a second hide on trackpad recovery.
        try session.handle(query(1, 5))
        signal.observe(.hide, now: clock)
        clock += 0.125
        try session.handle(query(1, 6))
        XCTAssertEqual(t.writes.filter { $0[4] != 5 }.map { $0[4] }, [6, 9])
        signal.observe(.show, now: clock)
        clock += 0.101
        try session.heartbeat()
        let release = bytes(t.writes.last { $0[4] == 9 }!)
        try Wire.header(release, opcode: 9, used: 9)
        XCTAssertEqual(release.get(8), 3)
        XCTAssertEqual(release[16], 0)
        try session.handle(query(1, 7))
        XCTAssertEqual(t.writes.filter { $0[4] != 5 }.map { $0[4] }, [6, 9, 9, 8])
        // A hide observed while obtaining an AppKit sample wins.
        pointer.duringSample = { signal.observe(.hide, now: clock) }
        try session.handle(query(2, 8))
        XCTAssertEqual(t.writes.suffix(2).map { $0[4] }, [8, 9])
        XCTAssertEqual(t.writes.last?[16], 1)
        XCTAssertEqual(reader.calls, 0)
        signal.observe(.show, now: clock)
        clock += 0.110
        t.failOpcode = 9
        XCTAssertThrowsError(try session.heartbeat()) { XCTAssertEqual($0 as? HelperError, .io) }
    }

    func testDisplayLayoutChanges() throws {
        let t = FakeTransport(), reader = FixtureReader()
        var clock = 1.0, enabled = 0
        let session = Session(transport: t, reader: reader, cancellation: Cancellation(),
                              boot: 1, helper: 3, now: { clock })
        // No display, ready, brief display reset, ready, then a persistent
        // unsupported layout. Only the last two samples end the session.
        var ready = [false, true, false, true, false, false]
        t.whenRead = {
            if ready.isEmpty { throw HelperError.timeout }
            clock += 1
        }
        try session.run(singleDisplay: { ready.removeFirst() }) { enabled += 1 }
        XCTAssertTrue(ready.isEmpty)
        XCTAssertEqual(enabled, 1)
        XCTAssertEqual(t.writes.filter { $0[4] == 6 }.count, 1)
        XCTAssertEqual(reader.calls, 0)
    }

    func testPointerWire() throws {
        let t = FakeTransport(), reader = FixtureReader(), token = Cancellation(), pointer = FixturePointer()
        var clock = 1.0
        let session = Session(transport: t, reader: reader, cancellation: token, boot: 1, helper: 3, now: { clock })
        XCTAssertThrowsError(try session.handle(query(1, 1)))
        XCTAssertTrue(t.writes.isEmpty)
        let display = FixtureDisplay()
        try session.enablePointerReturn(pointer, display: display)
        XCTAssertThrowsError(try session.enablePointerReturn(pointer))
        for i in Array(0..<24) + Array(32..<64) {
            let bad = query(1, 1, flags: 1); bad[i] ^= 0x80
            XCTAssertThrowsError(try session.handle(bad))
        }
        XCTAssertThrowsError(try session.handle(query(0, 1, flags: 1)))
        XCTAssertThrowsError(try session.handle(query(1, 0, flags: 1)))
        for flags in UInt8(4)...255 { XCTAssertThrowsError(try session.handle(query(1, 1, flags: flags))) }
        XCTAssertEqual(pointer.sampleCount, 0)
        XCTAssertEqual(pointer.resetCount, 0)
        try session.handle(query(1, 2))
        XCTAssertThrowsError(try session.handle(query(1, 2, flags: 1)))
        XCTAssertThrowsError(try session.handle(query(2, 1, flags: 3)))
        XCTAssertEqual(pointer.sampleCount, 1)
        XCTAssertEqual(pointer.resetCount, 1)
        XCTAssertEqual(t.writes.map { $0[4] }, [6])
        pointer.point = (0x1234, 32767)
        try session.handle(query(1, 0x12345678))
        XCTAssertEqual(pointer.resetCount, 1)
        let response = bytes(t.writes.last!)
        try Wire.header(response, opcode: 8, used: 20)
        XCTAssertEqual(response.get(8), 3)
        XCTAssertEqual(Array(response.readView(16, 12)),
                       [1, 0, 0, 0, 0x78, 0x56, 0x34, 0x12, 0x34, 0x12, 0xff, 0x7f])
        clock += 0.030
        try session.handle(query(1, 0x12345679))
        XCTAssertEqual(bytes(t.writes.last!).get(20, width: 4), 0x12345679)
        XCTAssertEqual(reader.calls, 0)
        try session.handle(request())
        XCTAssertEqual(reader.calls, 1)
        XCTAssertEqual(pointer.sampleCount, 3)
        XCTAssertEqual(pointer.resetCount, 1)
        clock += 0.150
        try session.heartbeat()
        XCTAssertEqual(pointer.resetCount, 2)
        for (n, invalid) in [(0, 123), (32768, 0), (1, 32768)].enumerated() {
            pointer.point = (UInt16(invalid.0), UInt16(invalid.1))
            XCTAssertThrowsError(try session.handle(query(2, 0x1234567a + UInt64(n))))
        }
        XCTAssertEqual(pointer.resetCount, 3)
        token.cancel()
        XCTAssertThrowsError(try session.handle(query(2, 0x12345680)))
        XCTAssertEqual(pointer.sampleCount, 6)
        XCTAssertEqual(t.writes.map { $0[4] }, [6, 8, 8, 5, 2, 3, 4])
        XCTAssertEqual(display.holds, 0)
        XCTAssertEqual(display.releases, 0)
    }

    func testPointerDisplayLease() throws {
        let t = FakeTransport(), pointer = FixturePointer(), display = FixtureDisplay()
        var clock = 1.0
        let session = Session(transport: t, reader: FixtureReader(), cancellation: Cancellation(),
                              boot: 1, helper: 3, now: { clock })
        try session.enablePointerReturn(pointer, display: display)
        try session.handle(query(1, 1, flags: 1))
        XCTAssertEqual(display.holds, 1) // Even before the pointer has returned.
        XCTAssertEqual(pointer.sampleCount, 1)
        pointer.point = (500, 600)
        for n in 1...70 {
            clock = 1 + Double(n) * 0.030
            try session.heartbeat()
            try session.handle(query(1, UInt64(n + 1), flags: 3))
            XCTAssertEqual(display.holds, n < 67 ? 1 : 2)
        }
        XCTAssertEqual(display.releases, 0)
        XCTAssertEqual(pointer.sampleCount, 1)
        XCTAssertFalse(t.writes.contains { $0[4] == 8 })
        try session.handle(query(1, 72, flags: 2))
        XCTAssertEqual(display.releases, 1)
        XCTAssertEqual(pointer.sampleCount, 1)
        try session.handle(query(1, 73, flags: 1))
        XCTAssertEqual(display.holds, 3)
        XCTAssertEqual(pointer.sampleCount, 2)
        XCTAssertEqual(t.writes.last?[4], 8)
        clock += 0.300
        XCTAssertThrowsError(try session.handle(query(1, 73, flags: 1))) // Replay cannot extend the lease.
        try session.heartbeat()
        XCTAssertEqual(display.releases, 1)
        clock += 0.060
        try session.heartbeat()
        XCTAssertEqual(display.releases, 2)
        try session.handle(query(2, 74, flags: 3))
        XCTAssertEqual(display.holds, 4)
        try session.handle(query(2, 75))
        XCTAssertEqual(display.releases, 3)
        XCTAssertEqual(t.writes.last?[4], 8)
    }

    func testPointerLeaseSessionExit() throws {
        for failure in [HelperError.cancelled, .io, .protocolViolation] {
            let t = FakeTransport(), token = Cancellation(), display = FixtureDisplay()
            let session = Session(transport: t, reader: FixtureReader(), cancellation: token, boot: 1, helper: 3)
            try session.enablePointerReturn(FixturePointer(), display: display)
            let first = query(1, 1, flags: 3), malformed = query(1, 2, flags: 4)
            t.input = withExtendedLifetime(first) { Array(first.readView()) }
            t.whenRead = { [weak t] in
                guard let t, t.input.isEmpty else { return }
                if failure == .cancelled { token.cancel() }
                else if failure == .io { throw HelperError.io }
                else { t.input = withExtendedLifetime(malformed) { Array(malformed.readView()) } }
            }
            XCTAssertThrowsError(try session.run()) { XCTAssertEqual($0 as? HelperError, failure) }
            XCTAssertEqual(display.holds, 1)
            XCTAssertEqual(display.releases, 1)
        }
    }
}
