import ClipboardCore

private final class FixturePointer: PointerSampling {
    var sampleCount = 0, resetCount = 0
    var point: (x: UInt16, y: UInt16)?
    func reset() { resetCount += 1 }
    func sample() -> (x: UInt16, y: UInt16)? { sampleCount += 1; return point }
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
