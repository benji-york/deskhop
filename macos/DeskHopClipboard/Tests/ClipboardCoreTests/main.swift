// Deliberately framework-free: execute real Swift core with only fixture data.
import Foundation
import Darwin
func failure(_ file: StaticString, _ line: UInt) -> Never {
    fputs("Swift clipboard fixture assertion failed at \(file):\(line)\n", stderr); exit(1)
}
func XCTAssertEqual<T: Equatable>(_ a: @autoclosure () throws -> T, _ b: @autoclosure () throws -> T, file: StaticString = #filePath, line: UInt = #line) {
    do { if try a() != b() { failure(file, line) } } catch { failure(file, line) }
}
func XCTAssertTrue(_ a: @autoclosure () throws -> Bool, file: StaticString = #filePath, line: UInt = #line) {
    do { if try !a() { failure(file, line) } } catch { failure(file, line) }
}
func XCTAssertFalse(_ a: @autoclosure () throws -> Bool, file: StaticString = #filePath, line: UInt = #line) { XCTAssertTrue(try !a(), file: file, line: line) }
func XCTAssertLessThan<T: Comparable>(_ a: T, _ b: T, file: StaticString = #filePath, line: UInt = #line) { XCTAssertTrue(a < b, file: file, line: line) }
func XCTAssertGreaterThan<T: Comparable>(_ a: T, _ b: T, file: StaticString = #filePath, line: UInt = #line) { XCTAssertTrue(a > b, file: file, line: line) }
func XCTAssertThrowsError<T>(_ expression: @autoclosure () throws -> T, file: StaticString = #filePath, line: UInt = #line, _ handler: (Error) -> Void = { _ in }) {
    do { _ = try expression(); failure(file, line) } catch { handler(error) }
}
let tests = CoreTests()
let cases: [(String, () throws -> Void)] = [
    ("POSIX socket transport cancellation and close", tests.testPOSIXTransportWithOnlySocketFixtures),
    ("POSIX backpressure deadline", tests.testPOSIXWriteBackpressureDeadline),
    ("controller pause/resume fresh sessions", tests.testControllerPauseResumeClosesAndRenewsSessionWithoutRead),
    ("CLI serial release and verified resume", controlLifecycleTests),
    ("CLI commands, failure states and menu conflicts", controlCommandTests),
    ("CLI subprocesses over a private fixture socket", controlSocketTests),
    ("USB metadata filtering and identity selection", tests.testDiscoveryMetadataAndIdentitySelection),
    ("read-only discovery handshake and rejection", tests.testReadOnlyDiscoveryHandshakeAndFailures),
    ("port ownership and distinct open failures", tests.testOwnershipAndDistinctOpenFailures),
    ("bounded retry backoff and reset", tests.testRetryBackoffAndReset),
    ("continuous discovery and pause", tests.testControllerContinuousDiscoveryAndPause),
    ("port migration, contention, mode changes and fresh sessions", tests.testControllerPortChangesBusyModeAndFreshSessions),
    ("terminal errors and transport cleanup", tests.testControllerTerminalFailuresAndCleanup),
    ("system sleep, wake, fresh sessions and pause priority", tests.testSystemSleepAndWake),
    ("silent session expiry before heartbeat or clipboard read", tests.testSilentSessionExpiry),
    ("display readiness and loss during a session", tests.testDisplayLayoutChanges),
    ("bounded stale session recovery and wake fallback", tests.testEstablishedSessionProtocolRecovery),
    ("pause during handshake and backoff", tests.testPauseDuringHandshakeAndBackoff),
    ("all bytes and bounds", tests.testAllBytesAndExactBounds),
    ("owned buffer erasure", tests.testOwnedBuffersClearAllCapacity),
    ("canonical framing", tests.testCanonicalFramesAndBinding),
    ("pointer queries, session binding and replay", tests.testPointerWire),
    ("Universal Control ownership version and opt-in handshake", tests.testNegotiatedOwnership),
    ("Universal Control proactive ownership and stale replies", tests.testOwnershipWire),
    ("Universal Control show, retained keyboard focus and stream failure", tests.testOwnershipRecovery),
    ("display assertion throttling, held buttons and expiry", tests.testPointerDisplayLease),
    ("display assertion release on all connection exits", tests.testPointerLeaseSessionExit),
    ("Universal Control return detection", runPointerReturnTests),
    ("pointer flight diagnostics", pointerDiagnosticsTests),
    ("passive pointer monitor", runPointerMonitorTests),
    ("Universal Control diagnostics filter", universalControlMonitorTests),
    ("flight recorder retention and incident boundaries", flightArchiveTests),
    ("pointer incident hints", flightHintTests),
    ("flight recorder opt-in, race and disk errors", flightRecorderTests),
    ("golden CRC and full response", tests.testResponseFramesGoldenCRCAndWholeText),
    ("reject without partial response and wipe on failure", tests.testFailureAndUnsupportedNeverPartiallyRespond),
    ("current reads and replay/session rejection", tests.testSessionFreshCurrentReadsReplayAndAllIdentityFields),
    ("timeout cancellation and write failure", tests.testTimeoutCancellationAndWriteFailureWipeNoEnd),
    ("partial expiry and no idle read", tests.testPartialFrameExpiryAndIdleNoClipboardRead),
    ("strict identity and settings", tests.testIdentityStrictGrammarAndConfiguration),
    ("fragmented diagnostic handshake", tests.testHandshakeFragmentedExactAndNoReadOrDisruptiveCommand),
    ("explicit login changes only", tests.testLoginIsOnlyChangedByExplicitPolicyAction),
    ("native reader process bounds", tests.testNativeReaderBoundedPositiveMalformedOversizeTimeoutAndCancellation)
]
for (name, test) in cases {
    do { try test(); print("PASS \(name)") }
    catch { fputs("FAIL \(name)\n", stderr); exit(1) }
}
print("\(cases.count) Swift clipboard fixture groups passed")
