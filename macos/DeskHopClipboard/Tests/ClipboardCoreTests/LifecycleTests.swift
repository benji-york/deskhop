import Foundation
import Darwin
import ClipboardCore

extension CoreTests {
    func testPOSIXTransportWithOnlySocketFixtures() throws {
        var pair: [Int32] = [-1, -1]
        XCTAssertEqual(socketpair(AF_UNIX, SOCK_STREAM, 0, &pair), 0)
        let token = Cancellation(), transport = SerialTransport(fixtureFD: pair[0], cancellation: token)
        XCTAssertTrue(fcntl(pair[0], F_GETFD) & FD_CLOEXEC != 0)
        defer { transport.close(); Darwin.close(pair[1]) }
        let incoming = Array("fixture".utf8)
        XCTAssertEqual(incoming.withUnsafeBytes { Darwin.write(pair[1], $0.baseAddress!, $0.count) }, incoming.count)
        let b = Bytes(capacity: 64)
        let n = try transport.read(into: b.writeView(0, 3), deadline: uptime() + 1)
        XCTAssertEqual(n, 3); XCTAssertEqual(Array(b.readView(0, 3)), Array("fix".utf8))
        try incoming.withUnsafeBytes { try transport.write($0, deadline: uptime() + 1) }
        var returned = [UInt8](repeating: 0, count: 7)
        XCTAssertEqual(Darwin.read(pair[1], &returned, 7), 7); XCTAssertEqual(returned, incoming)
        token.cancel(); XCTAssertThrowsError(try transport.read(into: b.writeView(), deadline: uptime() + 1))
        transport.close(); XCTAssertEqual(fcntl(pair[0], F_GETFD), -1)
        transport.close() // idempotent; no stale FD reuse
    }
    func testPOSIXWriteBackpressureDeadline() throws {
        var pair: [Int32] = [-1,-1]; XCTAssertEqual(socketpair(AF_UNIX, SOCK_STREAM, 0, &pair), 0)
        let t = SerialTransport(fixtureFD: pair[0], cancellation: Cancellation())
        defer { t.close(); Darwin.close(pair[1]) }
        var size: Int32 = 1024
        XCTAssertEqual(setsockopt(pair[0], SOL_SOCKET, SO_SNDBUF, &size, socklen_t(MemoryLayout.size(ofValue: size))), 0)
        let fill = [UInt8](repeating: 65, count: 1024)
        while fill.withUnsafeBytes({ Darwin.write(pair[0], $0.baseAddress!, $0.count) }) > 0 {}
        let start = uptime()
        XCTAssertThrowsError(try fill.withUnsafeBytes { try t.write($0, deadline: uptime() + 0.08) }) { XCTAssertEqual($0 as? HelperError, .timeout) }
        XCTAssertLessThan(uptime() - start, 0.5)
    }
    func testControllerPauseResumeClosesAndRenewsSessionWithoutRead() throws {
        let reader = FixtureReader(); var transports: [FakeTransport] = [], helpers: [String] = []
        let c = ConnectionController(reader: reader, enumerate: { [candidate()] }) { _, configuration, _ in
            XCTAssertEqual(configuration.boardID, config.boardID)
            XCTAssertEqual(configuration.port, config.port)
            let t = diagnosticFixture(status(build: configuration.build)) { helpers.append($0) }
            t.whenRead = { [weak t] in if t?.input.isEmpty == true { Thread.sleep(forTimeInterval: 0.005) } }
            transports.append(t); return t
        }
        for (build, optIn, single, expected) in [("0.115", false, true, false), ("0.132", true, true, false),
                                                ("0.133", false, true, false), ("0.133", true, false, false),
                                                ("0.133", true, true, true), ("0.134", true, true, true)] {
            var stopped = false
            c.singleDisplay = { single }
            c.onState = { if $0 == (single ? .connected : .clipboardOnly) { c.stop { stopped = true } } }
            var settings = config; settings.build = build
            if optIn { c.start(settings, universalControl: true) } else { c.start(settings) }
            let deadline = uptime() + 3
            while !stopped && uptime() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.01)) }
            XCTAssertTrue(stopped); XCTAssertFalse(c.running)
            let offers = transports.last!.writes.filter { $0.count == 64 && $0[4] == 6 }
            XCTAssertEqual(offers.count, expected ? 1 : 0)
            if let offer = offers.first {
                let b = bytes(offer)
                try Wire.header(b, opcode: 6, used: 8)
                XCTAssertEqual(b.get(8), UInt64(helpers.last!, radix: 16)!)
            }
        }
        XCTAssertEqual(transports.count, 6); XCTAssertTrue(transports.allSatisfy { $0.closes == 1 })
        XCTAssertEqual(reader.calls, 0); XCTAssertEqual(Set(helpers).count, 6)
    }
}
