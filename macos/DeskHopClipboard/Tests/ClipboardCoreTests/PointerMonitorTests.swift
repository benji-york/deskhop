import Foundation
import ClipboardCore

// Feed synthetic observations only: no HID discovery, AppKit or cursor reads.
func runPointerMonitorTests() {
    let state = MonitorTransitions()
    let bounds = CGRect(x: 50, y: 0, width: 1001, height: 501)
    var time: TimeInterval = 0
    var composite: UInt64 = 0, relative: UInt64 = 0
    func poll(_ x: CGFloat = 500, _ y: CGFloat = 250, primary: UInt64 = 0,
              rel: UInt64 = 0, focus: String? = "some.local.app",
              online: Bool = true, delay: TimeInterval = 0.2) -> [MonitorDiagnostic] {
        time += delay
        composite += primary
        relative += rel
        return state.observe(point: CGPoint(x: x, y: y), bounds: bounds, frontmost: focus,
                             counts: online ? MonitorCounts(composite: composite, relative: relative) : nil,
                             now: time)
    }
    XCTAssertEqual(poll(), [.cursorInterior, .focusLocal, .hidCountersOnline])
    XCTAssertEqual(poll(primary: 7, focus: "another.local.app"), [])
    XCTAssertEqual(poll(505), [.cursorMovedWithoutHID])
    XCTAssertEqual(poll(500, primary: 1), [.hidCompositeWithMotion])
    XCTAssertEqual(poll(50, rel: 3, focus: "com.apple.universalcontrol"), [
        .cursorLeft, .focusUniversalControl, .hidRelativeActivity])
    for _ in 0..<8 {
        XCTAssertEqual(poll(50, rel: 9, focus: "com.apple.universalcontrol"), [.hidRelativeActivity])
    }
    XCTAssertTrue(poll(1040).contains(.cursorNearRight))
    XCTAssertTrue(poll(1050).contains(.cursorRight))
    XCTAssertTrue(poll(1050, 0).contains(.cursorTopRight))
    XCTAssertTrue(poll(1050, 500).contains(.cursorBottomRight))
    XCTAssertTrue(poll(1051).contains(.cursorOutside))
    XCTAssertEqual(poll(.nan, focus: nil), [.cursorUnknown, .focusUnknown])
    XCTAssertEqual(poll(online: false), [.cursorInterior, .focusLocal, .hidCountersUnavailable])
    XCTAssertEqual(poll(primary: 40, rel: 90), [.hidCountersOnline])
    composite = 0; relative = 0
    XCTAssertEqual(poll(), []) // Counters reset rather than jumping forward.
    XCTAssertEqual(poll(510, primary: 60, rel: 30, delay: 1),
                   [.cursorInterior, .focusLocal, .hidCountersOnline])
    for _ in 0..<4 { XCTAssertEqual(poll(510, rel: 4), [.hidRelativeActivity]) }
    XCTAssertEqual(poll(510, rel: 4), [.hidRelativeActivity, .possibleRelativeStall])
    XCTAssertEqual(poll(510, rel: 4), [.hidRelativeActivity])
    XCTAssertEqual(poll(510), [])
    for _ in 0..<6 {
        XCTAssertFalse(poll(510, rel: 5, focus: "com.apple.universalcontrol").contains(.possibleRelativeStall))
    }
}
