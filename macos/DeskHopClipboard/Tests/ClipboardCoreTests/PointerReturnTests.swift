import Foundation
import ClipboardCore

func runPointerReturnTests() throws {
    let detector = PointerReturn()
    var time: TimeInterval = 0
    let screen = CGRect(x: 0, y: 0, width: 1001, height: 501)
    func poll(_ x: CGFloat = 500, _ y: CGFloat = 250, after: TimeInterval = 0.030,
              displays: UInt32 = 1, buttons: Int = 0, frontmost: String? = "local.app",
              bounds: CGRect? = nil) -> (x: UInt16, y: UInt16)? {
        time += after
        return detector.observe(point: CGPoint(x: x, y: y), bounds: bounds ?? screen,
                                displays: displays, buttons: buttons, frontmost: frontmost, now: time)
    }

    // A fast return can come to rest before the first request.
    XCTAssertTrue(poll() == nil)
    XCTAssertTrue(poll() == nil)
    let center = poll()
    XCTAssertEqual(center?.x, 16384)
    XCTAssertEqual(center?.y, 16384)
    for _ in 0..<100 {
        let next = poll()
        XCTAssertEqual(next?.x, 16384)
        XCTAssertEqual(next?.y, 16384)
    }

    // Every ambiguous observation discards earlier evidence of a return.
    for invalid in [
        { poll(0) }, { poll(15.99) }, { poll(-1) }, { poll(1001) },
        { poll(30, -1) }, { poll(30, 501) }, { poll(.nan) }, { poll(50, .infinity) },
        { poll(displays: 0) }, { poll(displays: 2) }, { poll(bounds: .zero) },
        { poll(buttons: 1) }, { poll(buttons: 8) }, { poll(frontmost: nil) },
        { poll(frontmost: "") }, { poll(frontmost: "com.apple.universalcontrol") }
    ] {
        XCTAssertTrue(invalid() == nil)
        XCTAssertTrue(poll() == nil)
        XCTAssertTrue(poll() == nil)
        XCTAssertTrue(poll() != nil)
    }

    // Avoid returning from a moving trajectory, a burst of buffered polls,
    // a worker stall or a previous session.
    for x in stride(from: 50, through: 300, by: 10) {
        XCTAssertTrue(poll(CGFloat(x)) == nil)
    }
    XCTAssertTrue(poll(300, after: 0.001) == nil)
    XCTAssertTrue(poll(300, after: 0.001) == nil)
    XCTAssertTrue(poll(300, after: 0.5) == nil)
    XCTAssertTrue(poll(300) == nil)
    detector.reset()
    XCTAssertTrue(poll(300) == nil)
    XCTAssertTrue(poll(301) == nil)
    XCTAssertEqual(poll(302)?.x, 9896)

    let changed = CGRect(x: 100, y: 100, width: 501, height: 401)
    XCTAssertEqual(poll(302)?.x, 9896)
    XCTAssertTrue(poll(302, bounds: changed) == nil)
    for _ in 0..<2 { XCTAssertTrue(poll(116, 100, bounds: changed) == nil) }
    let top = poll(116, 100, bounds: changed)
    XCTAssertEqual(top?.x, 1049)
    XCTAssertEqual(top?.y, 0)
    for _ in 0..<2 { XCTAssertTrue(poll(600, 500, bounds: changed) == nil) }
    let corner = poll(600.5, 500.5, bounds: changed)
    XCTAssertEqual(corner?.x, 32767)
    XCTAssertEqual(corner?.y, 32767)

    // Clicking on the left Mac can leave keyboard focus there after the
    // pointer has crossed back. No local key or click should be necessary.
    let uc = "com.apple.universalcontrol"
    detector.reset()
    for _ in 0..<8 { XCTAssertTrue(poll(500, frontmost: uc) == nil) }
    for _ in 0..<12 { XCTAssertTrue(poll(0, frontmost: uc) == nil) }
    XCTAssertTrue(poll(15, frontmost: uc) == nil)
    XCTAssertTrue(poll(170, frontmost: uc) == nil)
    XCTAssertTrue(poll(500, frontmost: uc) == nil)
    XCTAssertTrue(poll(500, frontmost: uc) == nil)
    XCTAssertEqual(poll(500, frontmost: uc)?.x, 16384)
    XCTAssertTrue(poll(1000, frontmost: uc) == nil)
    XCTAssertTrue(poll(1000, frontmost: uc) == nil)
    XCTAssertEqual(poll(1000, frontmost: uc)?.x, 32767)

    // A previous trip, a button hold, a gap or a changed display must not
    // authorize a position that might be parked on the center Mac.
    for interrupt: () -> Void in [
        { detector.reset() },
        { _ = poll(50, buttons: 1, frontmost: uc) },
        { _ = poll(50, after: 0.2, frontmost: uc) },
        { _ = poll(150, frontmost: uc, bounds: changed) },
        { _ = poll(50, displays: 2, frontmost: uc) },
        { _ = poll(50, frontmost: nil) },
    ] {
        XCTAssertTrue(poll(0, frontmost: uc) == nil)
        interrupt()
        for _ in 0..<5 { XCTAssertTrue(poll(500, frontmost: uc) == nil) }
    }
}
