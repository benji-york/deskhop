import Foundation
import ClipboardCore

func universalControlMonitorTests() throws {
    var decoder = UniversalControlDecoder()
    var events = [UniversalControlDiagnostic]()
    func row(_ message: String, category: String = "pointer", process: String = "UniversalControl",
             subsystem: String = "com.apple.universalcontrol") throws -> Data {
        try JSONEncoder().encode(["processImagePath": "/fixture/" + process, "subsystem": subsystem,
                                  "category": category, "eventMessage": message]) + Data([10])
    }
    func feed(_ data: Data) { decoder.consume(data) { events.append($0) } }
    feed(Data("Filtering the log data\n{}\n".utf8))
    feed(try row("Hide cursor 17", process: "NotUniversalControl"))
    feed(try row("Hide cursor 17", subsystem: "different"))
    feed(try row("Hide cursor 17", category: "EVNT"))
    feed(try row("Unrelated data: Hide cursor 17"))
    // An oversized or malformed row cannot inject an event, even if its
    // tail is a complete valid row. Resume on the next newline.
    feed(Data(repeating: 32, count: 9000))
    feed(try row("Hide cursor 17"))
    XCTAssertTrue(events.isEmpty)
    let hide = try row("Hide cursor 17")
    for byte in hide.dropLast() { feed(Data([byte])) }
    XCTAssertTrue(events.isEmpty)
    feed(Data([10]))
    feed(try row("P2P hidden FocusMove pointer=true keyFocus=false device=hidden", category: "EVNT")
         + row("Warp Location: <private>") + row("Show cursor 17"))
    XCTAssertEqual(events, [.hide, .focusMove, .warp, .show])

    let state = UniversalControlState()
    func phase(_ t: TimeInterval) -> UniversalControlState.Phase { state.snapshot(now: t).phase }
    state.observe(.unavailable, now: 0)
    XCTAssertEqual(phase(0), .local)
    state.observe(.available, now: 1)
    state.observe(.hide, now: 2)
    let first = state.snapshot(now: 2).generation
    state.observe(.focusMove, now: 3)
    state.observe(.warp, now: 4)
    // Elapsed time alone is not evidence of a local return.
    XCTAssertEqual(phase(305), .hidden)
    XCTAssertFalse(state.recover(generation: first))

    // The incident showed A for only 64 ms, then hid it again. A
    // serial poll missing both events must still see the new generation.
    state.observe(.show, now: 306)
    state.observe(.hide, now: 306.064)
    let second = state.snapshot(now: 306.15)
    XCTAssertEqual(second.phase, .hidden)
    XCTAssertGreaterThan(second.generation, first)
    state.observe(.show, now: 307)
    XCTAssertEqual(phase(307.099), .settling)
    XCTAssertEqual(phase(307.100), .local)

    // A gap in the event stream can hide a return. Reopening the stream
    // is not evidence of a return; a fresh observation is required.
    state.observe(.hide, now: 310)
    let lost = state.snapshot(now: 310).generation
    state.observe(.unavailable, now: 311)
    state.observe(.available, now: 371)
    XCTAssertEqual(phase(372), .uncertain)
    XCTAssertFalse(state.recover(generation: second.generation))
    XCTAssertTrue(state.recover(generation: lost))
    XCTAssertEqual(phase(373), .local)
    XCTAssertFalse(state.recover(generation: lost))

    state.observe(.hide, now: 380)
    state.observe(.show, now: 381)
    state.observe(.unavailable, now: 381.050)
    XCTAssertEqual(phase(382), .uncertain)
    let stale = state.snapshot(now: 382).generation
    state.observe(.show, now: 383)
    XCTAssertFalse(state.recover(generation: stale))
    XCTAssertEqual(phase(383.101), .local)
    state.observe(.hide, now: 384)
    let previousConnection = state.snapshot(now: 384).generation
    state.reset()
    XCTAssertEqual(phase(385), .local)
    state.observe(.hide, now: 386)
    state.observe(.unavailable, now: 387)
    XCTAssertFalse(state.recover(generation: previousConnection))
    XCTAssertEqual(phase(388), .uncertain)
}
