import Foundation
import Darwin
import ClipboardCore

func candidate(_ port: String = config.port, serial: String = config.boardID, vendor: Int = 0x1209,
               product: Int = 0xc000, productName: String = "DeskHop Switch", interface: Int = 3,
               interfaceClass: Int = 10, usbID: UInt64 = 1, serviceID: UInt64 = 2) -> SerialCandidate {
    SerialCandidate(port: port, dialin: "/dev/tty." + port.dropFirst(8), serial: serial, productName: productName,
                    vendor: vendor, product: product, interfaceNumber: interface, interfaceClass: interfaceClass,
                    usbID: usbID, serviceID: serviceID)
}
func pump(until done: () -> Bool) {
    let deadline = uptime() + 4
    while !done() && uptime() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.005)) }
    XCTAssertTrue(done())
}
func diagnosticFixture(_ response: String = status(), onHelper: @escaping (String) -> Void = { _ in }) -> FakeTransport {
    let t = FakeTransport()
    t.input = Array("\r\nDeskHop diagnostic console. Type help.\r\ndeskhop> ".utf8)
    t.onWrite = { [weak t] data in
        guard let t, data.count != 64 else { return }
        let command = String(decoding: data, as: UTF8.self)
        if command == "status\n" { t.input += Array(response.utf8) }
        else if command.hasPrefix("clipboard ") {
            let helper = String(command.dropFirst(10).dropLast()); onHelper(helper)
            let h = Wire.frame(0); h.put(1, at: 8); h.put(UInt64(helper, radix: 16)!, at: 16)
            t.input += Array((command.dropLast() + "\r\n").utf8) + Array(h.readView())
        }
    }
    return t
}

extension CoreTests {
    func testDiscoveryMetadataAndIdentitySelection() throws {
        let unrelated = candidate("/dev/cu.usbmodemSN234567892", serial: "SN23456789", vendor: 0x291a, product: 0x8355,
                                  productName: "USB BillBoard")
        let moved = candidate("/dev/cu.usbmodemNEW")
        let other = candidate("/dev/cu.other", serial: "FEDCBA9876543210", usbID: 9, serviceID: 10)
        let hint = Configuration(port: unrelated.port, boardID: config.boardID, build: config.build)
        XCTAssertEqual(try SerialDiscovery.select([unrelated, other, moved], configuration: hint), moved)
        XCTAssertEqual(try SerialDiscovery.select([moved, moved], configuration: config), moved)
        XCTAssertEqual(try SerialDiscovery.select([moved], configuration: Configuration(boardID: config.boardID)), moved)
        XCTAssertEqual(try SerialDiscovery.select([candidate(serial: config.boardID.lowercased())], configuration: config), candidate())
        let rejected: [([SerialCandidate], HelperError)] = [
            ([], .deviceMissing), ([unrelated], .deviceMissing), ([other], .boardNotFound),
            ([moved, candidate()], .ambiguousDevice),
            ([candidate(), candidate(usbID: 3, serviceID: 4)], .ambiguousDevice),
            ([candidate(), candidate(serviceID: 4)], .ambiguousDevice),
            ([candidate(vendor: 0x2e8a, product: 0x107c, interface: 5)], .configurationMode),
            ([candidate(vendor: 0x2e8a, product: 3)], .deviceMissing),
            ([candidate(vendor: 0x1209, product: 3)], .deviceMissing),
            ([candidate(serial: "")], .deviceMissing),
            ([candidate(productName: "Other")], .deviceMissing),
            ([candidate(interface: 5)], .deviceMissing),
            ([candidate(interfaceClass: 2)], .deviceMissing),
            ([candidate("/dev/tty.FIXTURE")], .deviceMissing),
            ([candidate("/tmp/serial")], .deviceMissing),
            ([candidate("", serviceID: 0)], .deviceMissing)
        ]
        for (devices, error) in rejected {
            XCTAssertThrowsError(try SerialDiscovery.select(devices, configuration: config)) { XCTAssertEqual($0 as? HelperError, error) }
        }
        try SerialDiscovery.revalidate(moved, configuration: config, enumerate: { [moved] })
        for replacement in [candidate(), candidate(moved.port, usbID: 8), other, unrelated] {
            XCTAssertThrowsError(try SerialDiscovery.revalidate(moved, configuration: config, enumerate: { [replacement] }))
        }
    }

    func testReadOnlyDiscoveryHandshakeAndFailures() throws {
        let good = diagnosticFixture()
        XCTAssertEqual(try Handshake.query(on: good, configuration: config), 1)
        XCTAssertEqual(good.writes, [Array("status\n".utf8)])
        for (response, expected) in [(status("FFFFFFFFFFFFFFFF"), HelperError.wrongBoard),
                                     (status(build: "0.128"), .incompatibleFirmware),
                                     (status().replacingOccurrences(of: "seen=0 source=none phase=idle received=0 total=262144 progress_age_ms=unavailable target=unknown attempt=0",
                                                                   with: "seen=1 source=usb phase=receiving received=256 total=262144 progress_age_ms=1 target=0.128 attempt=1"), .maintenance),
                                     (status().replacingOccurrences(of: "phase=idle", with: "phase=invalid"), .identity),
                                     (status().replacingOccurrences(of: "verification=available", with: "verification=unknown"), .identity)] {
            let t = diagnosticFixture(response)
            XCTAssertThrowsError(try Handshake.open(on: t, configuration: config, helper: 3)) { XCTAssertEqual($0 as? HelperError, expected) }
            XCTAssertEqual(t.writes, [Array("status\n".utf8)])
        }
        for greeting in ["", "Other console\r\ndeskhop> ", String(repeating: "x", count: 129)] {
            let t = FakeTransport(); t.input = Array(greeting.utf8)
            XCTAssertThrowsError(try Handshake.open(on: t, configuration: config, helper: 3))
            XCTAssertTrue(t.writes.isEmpty)
        }
        for boot in [UInt64(0), 99] {
            let t = FakeTransport(), h = Wire.frame(0); h.put(boot, at: 8); h.put(3, at: 16)
            t.input = Array(("\r\nDeskHop diagnostic console. Type help.\r\ndeskhop> " + status() + "clipboard 0000000000000003\r\n").utf8) + Array(h.readView())
            XCTAssertThrowsError(try Handshake.open(on: t, configuration: config, helper: 3))
        }
    }

    func testOwnershipAndDistinctOpenFailures() throws {
        XCTAssertEqual(SerialTransport.failure(ENOENT), .deviceMissing)
        XCTAssertEqual(SerialTransport.failure(ENXIO), .deviceMissing)
        XCTAssertEqual(SerialTransport.failure(EBUSY), .portBusy)
        XCTAssertEqual(SerialTransport.failure(EACCES), .portPermission)
        XCTAssertEqual(SerialTransport.failure(EIO), .io)
        var paths: [String] = []
        try SerialOwnership.requireFree(paths: ["callout", "dialin"], excluding: 10) { paths.append($0); return [10] }
        XCTAssertEqual(paths, ["callout", "dialin"])
        for occupied in ["callout", "dialin"] {
            XCTAssertThrowsError(try SerialOwnership.requireFree(paths: ["callout", "dialin"], excluding: 10) {
                $0 == occupied ? [10, 20] : [10]
            }) { XCTAssertEqual($0 as? HelperError, .portBusy) }
        }
        XCTAssertThrowsError(try SerialOwnership.requireFree(paths: ["callout"]) { _ in throw HelperError.discoveryUnavailable })
        // Exercise the real libproc API against an owned temporary file, never a
        // serial device; verify same-process occupancy and close/release.
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let fd = Darwin.open(url.path, O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
        XCTAssertTrue(fd >= 0)
        defer { try? FileManager.default.removeItem(at: url) }
        XCTAssertTrue(try SerialOwnership.owners(url.path).contains(getpid()))
        XCTAssertThrowsError(try SerialOwnership.requireFree(paths: [url.path]))
        Darwin.close(fd)
        try SerialOwnership.requireFree(paths: [url.path])
    }

    func testRetryBackoffAndReset() throws {
        var retry = RetryBackoff()
        XCTAssertEqual((0..<8).map { _ in retry.delay(after: .deviceMissing)! }, [1, 2, 4, 8, 16, 30, 30, 30])
        retry.connected(); XCTAssertEqual(retry.delay(after: .io), 1)
        retry.connected(); XCTAssertEqual(retry.delay(after: .portBusy), 5)
        retry.connected(); XCTAssertEqual(retry.delay(after: .configurationMode), 5)
        retry.connected(); XCTAssertEqual(retry.delay(after: .discoveryUnavailable), 5)
        for error in [HelperError.wrongBoard, .incompatibleFirmware, .identity, .ambiguousDevice, .protocolViolation, .portPermission] {
            XCTAssertEqual(retry.delay(after: error), nil)
        }
        let token = Cancellation(); token.cancel()
        let start = uptime()
        XCTAssertThrowsError(try ConnectionController.waitForRetry(30, token)) { XCTAssertEqual($0 as? HelperError, .cancelled) }
        XCTAssertLessThan(uptime() - start, 0.1)
    }

    func testControllerContinuousDiscoveryAndPause() {
        let reader = FixtureReader(); var scans = 0, opens = 0, delays: [Double] = [], done = false
        let c = ConnectionController(reader: reader, enumerate: { scans += 1; return [] }, wait: { delay, token in
            delays.append(delay); if delays.count == 8 { token.cancel() }; try token.check()
        }, factory: { _, _, _ in opens += 1; throw HelperError.io })
        c.onState = { if $0 == .paused { done = true } }
        c.start(config); pump { done }
        XCTAssertEqual(scans, 8); XCTAssertEqual(opens, 0); XCTAssertFalse(c.running); XCTAssertEqual(reader.calls, 0)
        XCTAssertEqual(delays, [1, 2, 4, 8, 16, 30, 30, 30])
        let stoppedScans = scans
        RunLoop.main.run(until: Date().addingTimeInterval(0.04)); XCTAssertEqual(scans, stoppedScans)
    }

    func testControllerPortChangesBusyModeAndFreshSessions() {
        var scans = 0, opens = 0, delays: [Double] = [], helpers: [String] = [], transports: [FakeTransport] = []
        var connectedPorts: [String] = [], done = false
        let moved = candidate("/dev/cu.MOVED", usbID: 3, serviceID: 4), reader = FixtureReader()
        let c = ConnectionController(reader: reader, enumerate: {
            scans += 1
            switch scans {
            case 1: return []
            case 3: return [candidate(vendor: 0x2e8a, product: 0x107c, interface: 5)]
            case 5: return []
            case 6...: return [moved]
            default: return [candidate()]
            }
        }, wait: { delay, token in delays.append(delay); try ConnectionController.waitForRetry(0.01, token) }, factory: { device, _, token in
            opens += 1
            if opens == 1 { throw HelperError.portBusy }
            let t = diagnosticFixture(onHelper: { helpers.append($0) })
            t.whenRead = { [weak t] in
                if t?.input.isEmpty == true {
                    if device.port == config.port { throw HelperError.io }
                    Thread.sleep(forTimeInterval: 0.005); try token.check()
                }
            }
            transports.append(t); return t
        })
        c.onPort = { connectedPorts.append($0) }
        c.onState = { if $0 == .connected && connectedPorts.count == 2 { c.stop { done = true } } }
        c.start(config); pump { done }
        XCTAssertEqual(opens, 3); XCTAssertEqual(scans, 6)
        XCTAssertEqual(connectedPorts, [config.port, moved.port])
        XCTAssertEqual(delays, [1, 5, 5, 1, 2]) // successful handshake resets failure history
        XCTAssertEqual(helpers.count, 2); XCTAssertTrue(helpers[0] != helpers[1])
        XCTAssertTrue(transports.allSatisfy { $0.closes == 1 }); XCTAssertEqual(reader.calls, 0)
    }

    func testControllerTerminalFailuresAndCleanup() {
        for failure in [HelperError.wrongBoard, .incompatibleFirmware, .ambiguousDevice, .protocolViolation] {
            let reader = FixtureReader(); var opens = 0, waits = 0, done = false, transports: [FakeTransport] = []
            let c = ConnectionController(reader: reader, enumerate: {
                failure == .ambiguousDevice ? [candidate(), candidate("/dev/cu.other")] : [candidate()]
            }, wait: { _, _ in waits += 1 }, factory: { _, _, _ in
                opens += 1
                let t = diagnosticFixture(failure == .wrongBoard ? status("FFFFFFFFFFFFFFFF") : status(build: "0.128"))
                if failure == .protocolViolation { t.input = Array("incorrect\r\ndeskhop> ".utf8) }
                transports.append(t); return t
            })
            c.onState = { if case .failed(let error) = $0 { XCTAssertEqual(error, failure); done = true } }
            c.start(config); pump { done }
            XCTAssertEqual(opens, failure == .ambiguousDevice ? 0 : 1); XCTAssertEqual(waits, 0)
            XCTAssertTrue(transports.allSatisfy { $0.closes == 1 }); XCTAssertEqual(reader.calls, 0); XCTAssertFalse(c.running)
        }
    }

    func testPauseDuringHandshakeAndBackoff() {
        for handshake in [false, true] {
            var done = false, scans = 0, transport: FakeTransport?
            let reader = FixtureReader()
            let c = ConnectionController(reader: reader, enumerate: { scans += 1; return handshake ? [candidate()] : [] }) { _, _, token in
                let t = FakeTransport()
                t.whenRead = { while !token.isCancelled { Thread.sleep(forTimeInterval: 0.005) }; try token.check() }
                transport = t; return t
            }
            c.onState = { if case .waiting = $0 { c.stop { done = true } } }
            c.start(config)
            if handshake { DispatchQueue.main.asyncAfter(deadline: .now() + 0.03) { c.stop { done = true } } }
            pump { done }
            XCTAssertFalse(c.running); XCTAssertEqual(scans, 1); XCTAssertEqual(reader.calls, 0)
            if handshake { XCTAssertEqual(transport?.closes, 1); XCTAssertTrue(transport?.writes.isEmpty == true) }
        }
    }
}
