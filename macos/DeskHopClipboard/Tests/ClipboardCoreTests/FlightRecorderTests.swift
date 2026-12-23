import Foundation
import ClipboardCore

private func tempFlightFolder() -> URL {
    FileManager.default.temporaryDirectory.appendingPathComponent("deskhop-fixture-" + UUID().uuidString)
}

func flightArchiveTests() throws {
    let root = tempFlightFolder(), fm = FileManager.default
    defer { try? fm.removeItem(at: root) }
    let recent = root.appendingPathComponent("Recent")
    let t = Date(timeIntervalSince1970: 1_700_000_002)
    func row(_ offset: TimeInterval, _ signal: FlightEvent) -> FlightRow {
        FlightRow(date: t.addingTimeInterval(offset), signal: signal)
    }
    let first = try FlightArchive(root: root)
    try first.write([row(-61, .sleep), row(-60, .wake), row(-1, .uc(.hide))], at: t)
    let next = try FlightArchive(root: root) // Launch with prior recent history.
    try next.write([row(0, .mark)], at: t)
    let incident = try next.mark(at: t)
    let initial = try String(contentsOf: incident, encoding: .utf8)
    XCTAssertTrue(initial.contains("incident.mark"))
    XCTAssertFalse(initial.contains("system.sleep"))
    XCTAssertTrue(initial.contains("system.wake"))
    XCTAssertTrue(initial.contains("uc.hide"))
    let another = try next.mark(at: t)
    XCTAssertFalse(another == incident)
    try fm.removeItem(at: another)
    try next.write([row(15, .uc(.show)), row(15.001, .pointer(.query))], at: t.addingTimeInterval(16))
    let final = try String(contentsOf: incident, encoding: .utf8)
    XCTAssertTrue(final.hasPrefix(initial))
    XCTAssertTrue(final.contains("uc.show"))
    XCTAssertFalse(final.contains("pointer.query"))
    XCTAssertFalse(fm.fileExists(atPath: another.path))
    XCTAssertEqual(try fm.attributesOfItem(atPath: incident.path)[.posixPermissions] as? Int, 0o600)
    XCTAssertEqual(try fm.attributesOfItem(atPath: root.path)[.posixPermissions] as? Int, 0o700)
    let unrelated = recent.appendingPathComponent("notes.txt")
    try Data().write(to: unrelated)
    try next.prune(at: t.addingTimeInterval(3_660))
    XCTAssertEqual(try fm.contentsOfDirectory(atPath: recent.path), ["notes.txt"])
    XCTAssertEqual(try String(contentsOf: incident, encoding: .utf8), final)

    // Existing links must never redirect diagnostic writes or old-log removal.
    let link = recent.appendingPathComponent("events-2023-11-14T22-13Z.log")
    try fm.createSymbolicLink(at: link, withDestinationURL: unrelated)
    XCTAssertThrowsError(try next.write([row(0, .started)], at: t))
    XCTAssertEqual(try Data(contentsOf: unrelated).count, 0)
}

func flightHintTests() {
    var hints = FlightHints()
    func check(_ signal: FlightEvent, _ time: Double) -> String? {
        let row = FlightRow(date: Date(timeIntervalSince1970: time), signal: signal)
        return hints.observe(row).map { String(describing: $0) }
    }
    XCTAssertEqual(check(.uc(.show), 0), nil)
    XCTAssertEqual(check(.pointer(.query), 0.4), nil)
    XCTAssertEqual(check(.pointer(.pollGap), 0.55), nil)
    XCTAssertEqual(check(.pointer(.query), 1.5), nil)
    XCTAssertEqual(check(.uc(.show), 2), nil)
    for i in 0..<30 {
        let time = 2 + Double(i) * 0.03
        XCTAssertEqual(check(.pointer(.query), time), nil)
        XCTAssertEqual(check(.pointer(.skipRemoteFocus), time), i == 29 ? "repeatedSkips" : nil)
    }
    XCTAssertEqual(check(.pointer(.query), 3.01), "pollingAfterShow")
    XCTAssertEqual(check(.pointer(.query), 3.04), nil)
    XCTAssertEqual(check(.pointer(.disconnected), 3.1), "disconnectDuringHandoff")
    XCTAssertEqual(check(.pointer(.disconnected), 6), nil)
}

func flightRecorderTests() throws {
    let fm = FileManager.default, root = tempFlightFolder()
    defer { try? fm.removeItem(at: root) }
    let recorder = FlightRecorder(root: root)
    recorder.record(.sleep) // Off by default.
    recorder.setEnabled(true)
    recorder.record(.connection(.connected))
    recorder.record(.monitor(.cursorTopRight))
    recorder.record(.pointer(.skipRemoteFocus))
    var marked = false
    var url: URL?
    recorder.mark { url = $0; marked = true }
    recorder.finish()
    let end = Date().addingTimeInterval(2)
    while !marked && Date() < end {
        RunLoop.current.run(until: Date().addingTimeInterval(0.01))
    }
    guard let url else { failure(#file, #line) }
    let snapshot = try String(contentsOf: url, encoding: .utf8)
    XCTAssertTrue(snapshot.contains("connection.connected"))
    XCTAssertTrue(snapshot.contains("local.cursorTopRight"))
    XCTAssertTrue(snapshot.contains("pointer.skipRemoteFocus"))
    XCTAssertTrue(snapshot.contains("incident.mark"))
    XCTAssertFalse(snapshot.contains("system.sleep"))

    let blocked = root.appendingPathComponent("not-a-directory")
    try Data().write(to: blocked)
    var failed = false
    let bad = FlightRecorder(root: blocked) { failed = $0 }
    bad.setEnabled(true)
    bad.record(.uc(.hide))
    bad.finish()
    RunLoop.current.run(until: Date().addingTimeInterval(0.05))
    XCTAssertTrue(failed)
}
