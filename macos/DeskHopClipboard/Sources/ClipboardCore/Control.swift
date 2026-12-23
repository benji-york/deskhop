import Foundation

package enum ControlCommand: String, Codable {
    case status, pause, resume
}

// Only this closed set of state and error codes crosses the local socket.
package struct ControlReply: Codable {
    package let state: ConnectionState
    package let didPause: Bool

    package init(_ state: ConnectionState, didPause: Bool = false) {
        self.state = state
        self.didPause = didPause
    }
}

package protocol ControlTarget: AnyObject {
    var state: ConnectionState { get }
    var running: Bool { get }
    func connect()
    func pause()
}

extension ControlTarget {
    // Decide who initiated a pause in the same main-queue turn as the action.
    // A separate status check followed by pause would race the menu.
    package func handle(_ command: ControlCommand) -> ControlReply {
        precondition(Thread.isMainThread)
        let didPause = command == .pause && running && state != .stopping
        if didPause { pause() }
        if command == .resume && !running { connect() }
        // stop() publishes .stopping synchronously. Only the worker's final
        // main-queue callback publishes .paused after close and clears running.
        return ControlReply(state == .paused && running ? .stopping : state, didPause: didPause)
    }
}

extension ConnectionState {
    package var token: String {
        switch self {
        case .paused: return "paused"
        case .stopping: return "stopping"
        case .connecting: return "connecting"
        case .connected: return "connected"
        case .clipboardOnly: return "clipboard-only"
        case .waiting: return "waiting"
        case .sleeping: return "sleeping"
        case .waitingForWake: return "waiting-for-wake"
        case .failed: return "failed"
        }
    }
}

package struct ControlResult {
    package let code: Int32
    package let output: String

    init(_ code: Int32, _ output: String) {
        self.code = code
        self.output = output
    }
}

package enum ControlError: Error { case unavailable, timeout, alreadyListening }

package enum ControlCLI {
    private static let usage = """
    Usage: deskhopctl status|pause|resume [--timeout SECONDS]
      status   Print the running helper's connection state.
      pause    Wait for serial release. Prints paused or already-paused.
      resume   Wait for a verified connection. Prints connected or clipboard-only.
    Timeout is 1–60 seconds (default 15). A timeout does not undo a request.
    Exits 0 on success, 2 for usage, 3 if helper unavailable, 4 on timeout,
    5 if disconnected or failed, 6 if interrupted by a conflicting action.
    """

    package static func run(_ arguments: [String],
                            request: (ControlCommand, TimeInterval) throws -> ControlReply) -> ControlResult {
        if arguments == ["--help"] || arguments == ["-h"] { return ControlResult(0, usage) }
        guard let first = arguments.first, let command = ControlCommand(rawValue: first),
              arguments.count == 1 || (arguments.count == 3 && arguments[1] == "--timeout"),
              let seconds = Int(arguments.count == 1 ? "15" : arguments[2]), (1...60).contains(seconds)
        else { return ControlResult(2, usage) }

        let deadline = uptime() + Double(seconds)
        do {
            var reply = try request(command, deadline)
            let didPause = reply.didPause
            // Mutate once. While waiting, never override a subsequent menu action.
            while (command == .pause && reply.state == .stopping) ||
                  (command == .resume && reply.state == .connecting) {
                let remaining = deadline - uptime()
                guard remaining > 0 else { throw ControlError.timeout }
                Thread.sleep(forTimeInterval: min(0.05, remaining))
                guard uptime() < deadline else { throw ControlError.timeout }
                reply = try request(.status, deadline)
            }
            guard uptime() < deadline else { throw ControlError.timeout }
            let state = reply.state
            switch (command, state) {
            case (.status, _), (.resume, .connected), (.resume, .clipboardOnly):
                return ControlResult(0, state.token)
            case (.pause, .paused):
                return ControlResult(0, didPause ? "paused" : "already-paused")
            case (_, .failed), (.resume, .waiting), (.resume, .waitingForWake), (.resume, .sleeping):
                return ControlResult(5, "\(state.token): \(state.label)")
            default:
                return ControlResult(6, "\(first) interrupted. Helper state is \(state.token).")
            }
        } catch where error as? ControlError == .timeout || uptime() >= deadline {
            return ControlResult(4, "\(first) timed out. Check status before continuing.")
        } catch {
            return ControlResult(3, "Cannot reach DeskHop Clipboard. Check that version 0.2.8 or later is running as this user.")
        }
    }
}
