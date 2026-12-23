import Foundation

public enum ConnectionState: Equatable, Codable {
    case paused, connecting, connected, clipboardOnly, waiting(HelperError), stopping, failed(HelperError)
    public var label: String {
        switch self {
        case .paused: return "Paused — serial port released"
        case .connecting: return "Connecting to this Mac’s DeskHop…"
        case .connected: return "Connected locally — listening for the shortcut"
        case .clipboardOnly: return "Clipboard connected. Reconnect with one local display for Universal Control."
        case .waiting(let error): return error.message + " Retrying automatically."
        case .stopping: return "Pausing and releasing the serial port…"
        case .failed(let error): return error.message
        }
    }
}
public protocol LoginService {
    var state: LoginState { get }
    func register() throws
    func unregister() throws
}
public enum LoginState: Equatable { case disabled, enabled, approvalRequired, unavailable }
public enum LoginPolicy {
    // Reading/launching the app never calls this. Only a user action may change
    // ServiceManagement state; preference storage is not registration authority.
    public static func userSelected(_ enabled: Bool, service: LoginService) throws {
        if enabled {
            if service.state != .enabled && service.state != .approvalRequired { try service.register() }
        } else if service.state == .enabled || service.state == .approvalRequired { try service.unregister() }
    }
}
public final class ConnectionController {
    public typealias Factory = (SerialCandidate, Configuration, Cancellation) throws -> Transport
    package typealias Wait = (TimeInterval, Cancellation) throws -> Void
    private let factory: Factory, reader: TextReader
    private let enumerate: SerialDiscovery.Enumerator
    private let wait: Wait
    private let queue = DispatchQueue(label: "org.deskhop.clipboard.connection", qos: .userInitiated)
    // The owner calls public methods on the main thread. Worker owns transport;
    // stop cancels it and waits for its defer to drop DTR before another start.
    private var cancellation: Cancellation?
    private var completion: (() -> Void)?
    public var onState: (ConnectionState) -> Void = { _ in }
    package var singleDisplay: () -> Bool = { PointerReturn.activeDisplayCount == 1 }
    public var onPort: (String) -> Void = { _ in }
    public convenience init(reader: TextReader, enumerate: @escaping SerialDiscovery.Enumerator = SerialDiscovery.enumerate,
                            factory: @escaping Factory = { try SerialTransport(candidate: $0, configuration: $1, cancellation: $2) }) {
        self.init(reader: reader, enumerate: enumerate, wait: Self.waitForRetry, factory: factory)
    }
    package init(reader: TextReader, enumerate: @escaping SerialDiscovery.Enumerator,
                 wait: @escaping Wait, factory: @escaping Factory) {
        self.reader = reader; self.enumerate = enumerate; self.wait = wait; self.factory = factory
    }
    package static func waitForRetry(_ delay: TimeInterval, _ token: Cancellation) throws {
        try token.wait(for: delay)
    }
    public var running: Bool { cancellation != nil }
    public func start(_ configuration: Configuration, universalControl: Bool = false) {
        precondition(Thread.isMainThread)
        guard cancellation == nil else { return }
        do { try configuration.validate() } catch { onState(.failed(.configuration)); return }
        let token = Cancellation(); cancellation = token; onState(.connecting)
        queue.async {
            var outcome: ConnectionState = .paused
            var backoff = RetryBackoff()
            while !token.isCancelled {
                do {
                    try token.check()
                    let candidate = try SerialDiscovery.select(self.enumerate(), configuration: configuration)
                    try token.check()
                    let transport = try self.factory(candidate, configuration, token)
                    defer { transport.close() }
                    let helper = UInt64.random(in: 1...UInt64.max)
                    let boot = try Handshake.open(on: transport, configuration: configuration, helper: helper)
                    try token.check()
                    let session = Session(transport: transport, reader: self.reader, cancellation: token, boot: boot, helper: helper)
                    let requested = universalControl && configuration.supportsUniversalControl
                    let enabled = requested && self.singleDisplay()
                    if enabled {
                        try session.enablePointerReturn(PointerReturn())
                    }
                    backoff.connected()
                    DispatchQueue.main.async {
                        if !token.isCancelled {
                            self.onPort(candidate.port)
                            self.onState(requested && !enabled ? .clipboardOnly : .connected)
                        }
                    }
                    try session.run()
                } catch {
                    let failure = (error as? HelperError) ?? .io
                    if token.isCancelled || failure == .cancelled { outcome = .paused; break }
                    guard let delay = backoff.delay(after: failure) else { outcome = .failed(failure); break }
                    DispatchQueue.main.async { if !token.isCancelled { self.onState(.waiting(failure)) } }
                    do { try self.wait(delay, token) }
                    catch { outcome = token.isCancelled ? .paused : .failed((error as? HelperError) ?? .io); break }
                }
            }
            let final = outcome
            DispatchQueue.main.async {
                self.cancellation = nil; self.onState(token.isCancelled ? .paused : final)
                let done = self.completion; self.completion = nil; done?()
            }
        }
    }
    public func stop(completion: (() -> Void)? = nil) {
        precondition(Thread.isMainThread)
        guard let cancellation else { completion?(); return }
        if let completion { self.completion = completion }
        onState(.stopping); cancellation.cancel()
    }
}
