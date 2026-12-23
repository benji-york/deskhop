import Foundation
import ClipboardCore

// All callbacks in this fixture are synchronous on the test thread.
private final class DiagnosticLog: @unchecked Sendable {
    var events: [PointerDiagnostic] = []
}

private final class DiagnosticPointer: PointerSampling {
    var point: (x: UInt16, y: UInt16)?
    var skipReason: PointerDiagnostic { .skipRemoteFocus }
    func sample() -> (x: UInt16, y: UInt16)? { point }
    func reset() {}
}

private final class DiagnosticDisplay: DisplayAssertion {
    func hold() {}
    func release() {}
}

func pointerDiagnosticsTests() throws {
    // Exercise the real sampler's decision tree without accessing the OS pointer.
    let detector = PointerReturn()
    let screen = CGRect(x: 0, y: 0, width: 1001, height: 501)
    func reject(_ expected: PointerDiagnostic, x: CGFloat = 200, displays: UInt32 = 1,
                buttons: Int = 0, front: String? = "fixture") {
        detector.reset()
        XCTAssertTrue(detector.observe(point: CGPoint(x: x, y: 10), bounds: screen,
                                       displays: displays, buttons: buttons,
                                       frontmost: front, now: 2) == nil)
        XCTAssertEqual((detector as PointerSampling).skipReason, expected)
    }
    reject(.skipLeftMargin, x: 0)
    reject(.skipDisplay, displays: 2)
    reject(.skipLocation, x: -1)
    reject(.skipFocus, front: nil)
    reject(.skipButtons, buttons: 4)
    reject(.skipRemoteFocus, front: "com.apple.universalcontrol")
    reject(.skipUnstable)

    let transport = FakeTransport(), reader = FixtureReader(), pointer = DiagnosticPointer()
    let log = DiagnosticLog()
    var clock = 1.0
    let session = Session(transport: transport, reader: reader, cancellation: Cancellation(),
                          boot: 1, helper: 3, now: { clock })
    session.onPointerEvent = { log.events.append($0) }
    try session.enablePointerReturn(pointer, display: DiagnosticDisplay())
    func query(_ seq: UInt64, flags: UInt8 = 0) throws {
        let b = Wire.frame(7)
        b.put(1, at: 8); b.put(3, at: 16)
        b.put(42, at: 24, width: 4); b.put(seq, at: 28, width: 4)
        b[32] = flags
        try session.handle(b)
    }
    // Unvalidated queries must not generate handoff events.
    XCTAssertThrowsError(try query(1, flags: 4))
    try query(1, flags: 3)
    XCTAssertThrowsError(try query(1))
    try query(2)
    pointer.point = (1234, 5678)
    try query(3)
    pointer.point = (32767, 5678)
    try query(4)
    clock += 0.150
    try session.heartbeat()
    XCTAssertEqual(log.events, [.enabled, .excursion, .query, .statusOnly, .displayHold,
                                .query, .skipRemoteFocus, .displayRelease,
                                .query, .replyInterior, .query, .replyRightEdge, .pollGap])

    log.events.removeAll()
    try session.handle(request())
    XCTAssertEqual(reader.calls, 1)
    XCTAssertTrue(log.events.isEmpty)
    transport.failOpcode = 8
    XCTAssertThrowsError(try query(5))
    transport.whenRead = { throw HelperError.io }
    XCTAssertThrowsError(try session.run())
    XCTAssertEqual(log.events, [.query, .disconnected]) // No reply logged for a failed write.
}
