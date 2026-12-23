import AppKit
import SwiftUI
import ServiceManagement
import ClipboardCore
import Darwin

// No crash dump may include the on-demand response. This precedes app startup.
var coreLimit = rlimit(rlim_cur: 0, rlim_max: 0)
guard setrlimit(RLIMIT_CORE, &coreLimit) == 0 else { exit(2) }
let fixtureMode = CommandLine.arguments.contains("--ui-fixture")

final class SystemLogin: LoginService {
    var state: LoginState {
        switch SMAppService.mainApp.status {
        case .enabled: return .enabled
        case .requiresApproval: return .approvalRequired
        case .notRegistered: return .disabled
        case .notFound: return .unavailable
        @unknown default: return .unavailable
        }
    }
    func register() throws { try SMAppService.mainApp.register() }
    func unregister() throws { try SMAppService.mainApp.unregister() }
}
final class PreviewLogin: LoginService {
    var state: LoginState = .disabled
    func register() { state = .enabled }
    func unregister() { state = .disabled }
}
final class AppModel: ObservableObject, ControlTarget {
    @Published var port = ""
    @Published var boardID = ""
    @Published var build = "0.115"
    @Published var universalControl = false
    @Published var state: ConnectionState = .paused
    @Published var loginState: LoginState = .disabled
    @Published var notice = ""
    @Published private(set) var recording = false
    private var recorder: FlightRecorder?
    private var monitor: PointerMonitor?
    private var ucMonitor: UniversalControlMonitor?
    private let ucState = UniversalControlState()
    private var writeFailed = false
    private var lastMark = ""
    var recorderStatus: String { writeFailed ? "Recorder can’t write to disk" : lastMark }
    var changed: (() -> Void)?
    private let login: LoginService = fixtureMode ? PreviewLogin() : SystemLogin()
    private var controller: ConnectionController?
    private var powerObservers: [NSObjectProtocol] = []
    private let defaults: UserDefaults? = fixtureMode ? nil : .standard
    var connected: Bool { state == .connected || state == .clipboardOnly }
    var running: Bool { fixtureMode ? connected : controller?.running == true }
    var configured: Bool { (try? configuration.validate()) != nil }
    var status: String { state.label }
    var configuration: Configuration { Configuration(port: port, boardID: boardID, build: build) }
    init() {
        if fixtureMode {
            port = "/dev/cu.usbmodem-DEMO"; boardID = "0123456789ABCDEF"; build = "0.133"
            notice = "Fixture preview — no serial, clipboard or login-item access."
        } else {
            port = defaults?.string(forKey: "port") ?? ""
            boardID = defaults?.string(forKey: "boardID") ?? ""
            build = defaults?.string(forKey: "build") ?? "0.115"
            universalControl = defaults?.bool(forKey: "universalControl") ?? false
            recording = defaults?.bool(forKey: "flightRecorderEnabled") ?? false
            let flight = FlightRecorder { [weak self] failed in
                self?.writeFailed = failed
                self?.changed?()
            }
            recorder = flight
            flight.setEnabled(recording)
            let reader = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/DeskHopClipboardReader")
            controller = ConnectionController(reader: NativeTextReader(executable: reader))
            controller?.universalControlState = ucState
            controller?.onPointerEvent = { flight.record(.pointer($0)) }
            controller?.onState = { [weak self] state in
                flight.record(.connection(state))
                self?.state = state
                self?.updateMonitors()
                self?.changed?()
            }
            controller?.onPort = { [weak self] in
                self?.port = $0; self?.defaults?.set($0, forKey: "port")
            }
            // System sleep only: display sleep must not interrupt a handoff.
            let center = NSWorkspace.shared.notificationCenter
            powerObservers = [
                center.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) { [weak self] _ in
                    flight.record(.sleep)
                    self?.controller?.systemWillSleep()
                },
                center.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
                    flight.record(.wake)
                    self?.controller?.systemDidWake()
                }
            ]
        }
        refreshLogin()
    }
    deinit {
        for observer in powerObservers { NSWorkspace.shared.notificationCenter.removeObserver(observer) }
    }
    private func updateMonitors() {
        guard let recorder else { return } // No real monitors in the UI fixture.
        if !recording || !connected {
            monitor?.stop(); monitor = nil
        } else if monitor == nil {
            monitor = PointerMonitor(boardID: boardID) { recorder.record(.monitor($0)) }
            monitor?.start()
        }

        // A single stream feeds ownership and (only when enabled) diagnostics.
        // Toggling recording must not drop an in-progress handoff.
        let ownership = universalControl && configuration.supportsUniversalControlOwnership
        if !connected || (!ownership && !recording) {
            ucMonitor?.stop(); ucMonitor = nil // Drain callbacks before reset.
            // The controller announces stopping just before cancelling the
            // serial worker. Don't signal a return to that outgoing session.
            if state != .stopping { ucState.reset() }
        } else if ucMonitor == nil {
            ucMonitor = UniversalControlMonitor { [ucState] event in
                if ownership { ucState.observe(event) }
                recorder.record(.uc(event))
            }
            ucMonitor?.start()
        }
    }
    func toggleRecorder() {
        guard let recorder else { return }
        recording.toggle()
        defaults?.set(recording, forKey: "flightRecorderEnabled")
        recorder.setEnabled(recording)
        recorder.record(.connection(state))
        updateMonitors()
        changed?()
    }
    func markIncident() {
        recorder?.mark { [weak self] url in
            self?.lastMark = url == nil ? "Couldn’t save incident" :
                "Incident saved at " + Date().formatted(date: .omitted, time: .standard)
            self?.changed?()
        }
    }
    func stopRecorder() {
        monitor?.stop()
        ucMonitor?.stop()
        recorder?.finish()
    }
    func autoStartIfRequested() {
        if defaults?.bool(forKey: "resumeOnLaunch") == true { connect() }
    }
    func connect() {
        let settings = configuration
        do { try settings.validate() }
        catch { state = .failed(.configuration); changed?(); return }
        if fixtureMode { state = .connected; changed?(); return }
        universalControl = universalControl && settings.supportsUniversalControl
        defaults?.set(port, forKey: "port"); defaults?.set(boardID.uppercased(), forKey: "boardID"); defaults?.set(build, forKey: "build")
        defaults?.set(universalControl, forKey: "universalControl")
        defaults?.set(true, forKey: "resumeOnLaunch")
        controller?.start(settings, universalControl: universalControl)
    }
    func pause() {
        if fixtureMode { state = .paused; changed?(); return }
        defaults?.set(false, forKey: "resumeOnLaunch"); controller?.stop()
    }
    func quit(_ done: @escaping () -> Void) {
        if fixtureMode { done() } else { controller?.stop(completion: done) }
    }
    func refreshLogin() { loginState = login.state; changed?() }
    func setLogin(_ enabled: Bool) {
        // Keep login registration tied to the app's permanent user-selected
        // Applications location, never a build folder or mounted installer.
        let path = Bundle.main.bundleURL.standardizedFileURL.path
        let userApps = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications").path + "/"
        if enabled && !fixtureMode && !path.hasPrefix("/Applications/") && !path.hasPrefix(userApps) {
            notice = "Move DeskHop Clipboard to Applications, then enable Launch at login."; return
        }
        do {
            try LoginPolicy.userSelected(enabled, service: login)
            notice = fixtureMode ? "Fixture preview — login setting is simulated." : ""
        } catch { notice = "macOS could not change the login item. Review Login Items in System Settings." }
        refreshLogin()
    }
    func openLoginSettings() { if !fixtureMode { SMAppService.openSystemSettingsLoginItems() } }
}
struct SettingsView: View {
    @ObservedObject var model: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                Image(systemName: "keyboard.badge.ellipsis").font(.system(size: 30)).foregroundStyle(.blue)
                VStack(alignment: .leading, spacing: 3) {
                    Text("DeskHop Clipboard").font(.title2.bold())
                    Text("Share this Mac’s text with the other Mac").foregroundStyle(.secondary)
                }
            }
            Label(model.status, systemImage: model.connected ? "checkmark.circle.fill" : "pause.circle")
                .font(.callout).foregroundStyle(model.connected ? Color.green : Color.secondary)
                .accessibilityIdentifier("connection-status")
            GroupBox("Connect to this Mac’s DeskHop") {
                Grid(alignment: .leading, verticalSpacing: 10) {
                    GridRow { Text("Port hint (optional)"); TextField("Found automatically", text: $model.port).accessibilityIdentifier("serial-port") }
                    GridRow { Text("Local board ID"); TextField("16 hexadecimal characters", text: $model.boardID).accessibilityIdentifier("board-id") }
                    GridRow { Text("Firmware version"); TextField("0.115", text: $model.build).accessibilityIdentifier("firmware-version") }
                }.textFieldStyle(.roundedBorder).padding(8).disabled(model.running)
            }
            Text("DeskHop finds the saved board after USB port changes. Pause to edit settings.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 4) {
                Toggle("Use Universal Control at the left edge", isOn: Binding(
                    get: { model.configuration.supportsUniversalControl && model.universalControl },
                    set: { model.universalControl = $0 }
                )).toggleStyle(.checkbox).accessibilityIdentifier("universal-control")
                    .disabled(model.running || !model.configuration.supportsUniversalControl)
                Text(model.configuration.supportsUniversalControlOwnership
                     ? "Watches Universal Control’s cursor events even when recording is off, reports the return position and follows DeskHop’s keep-awake timer. Requires one local display."
                     : "This app reports where the pointer returns and follows DeskHop’s keep-awake timer without moving the pointer. Requires one local display and firmware 0.133 or later.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Button(model.running ? "Pause & release serial port" : "Connect / Resume") {
                    if model.running { model.pause() } else { model.connect() }
                }.keyboardShortcut(.defaultAction).accessibilityIdentifier("pause-resume")
                Spacer()
                Toggle("Launch at login", isOn: Binding(get: { model.loginState == .enabled || model.loginState == .approvalRequired }, set: model.setLogin))
                    .toggleStyle(.checkbox).accessibilityIdentifier("launch-at-login")
            }
            if model.loginState == .approvalRequired {
                HStack { Text("Approval required in System Settings."); Button("Open Login Items", action: model.openLoginSettings) }.font(.callout)
            }
            if model.loginState == .unavailable { Text("Login startup is unavailable for this bundle.").font(.callout).foregroundStyle(.secondary) }
            Divider()
            Text("Copy on this Mac, switch to the other Mac, then press and release the DeskHop clipboard shortcut. DeskHop converts common punctuation and symbols to ASCII. Other non-ASCII characters become question marks. The limit is 1024 bytes after conversion.")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            Text("Pause before using diagnostics, configuration or the updater. No clipboard history is stored. This app never displays clipboard contents.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !model.notice.isEmpty { Text(model.notice).font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true) }
        }.padding(24).frame(width: 540).onAppear { model.refreshLogin() }
    }
}
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private lazy var model = AppModel()
    private var control: DispatchSourceRead?
    var item: NSStatusItem!, window: NSWindow?
    func applicationDidFinishLaunching(_ notification: Notification) {
        if !fixtureMode {
            do {
                control = try ControlEndpoint.local().listen { [weak self] command in
                    guard let self, self.control != nil else { return nil }
                    return self.model.handle(command)
                }
            } catch ControlError.alreadyListening {
                // A second copy must not reclaim the first one's port on pause.
                exit(0)
            } catch {
                NSLog("DeskHop Clipboard command-line control unavailable.")
            }
        }
        NSApp.setActivationPolicy(.accessory)
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "keyboard", accessibilityDescription: "DeskHop Clipboard")
        model.changed = { [weak self] in self?.refreshMenu() }
        refreshMenu()
        if fixtureMode || !model.configured { settings() }
        model.autoStartIfRequested()
    }
    func refreshMenu() {
        guard item != nil else { return }
        let menu = item.menu ?? NSMenu(); menu.removeAllItems(); menu.delegate = self
        let status = NSMenuItem(title: model.status, action: nil, keyEquivalent: ""); status.isEnabled = false; menu.addItem(status)
        menu.addItem(.separator())
        for (title, action, key) in [(model.running ? "Pause & release serial port" : "Connect / Resume", #selector(toggle), ""), ("Settings…", #selector(settings), ",")] {
            let entry = NSMenuItem(title: title, action: action, keyEquivalent: key); entry.target = self; menu.addItem(entry)
        }
        let login = NSMenuItem(title: "Launch at login", action: #selector(toggleLogin), keyEquivalent: ""); login.target = self
        login.state = model.loginState == .enabled ? .on : (model.loginState == .approvalRequired ? .mixed : .off); menu.addItem(login)
        if model.loginState == .approvalRequired {
            let approval = NSMenuItem(title: "Review Login Items…", action: #selector(loginSettings), keyEquivalent: ""); approval.target = self; menu.addItem(approval)
        }
        if !fixtureMode {
            menu.addItem(.separator())
            let recording = NSMenuItem(title: "Record Pointer Diagnostics", action: #selector(toggleRecorder), keyEquivalent: "")
            recording.toolTip = "Keep one hour of local pointer and connection events. No text, keystrokes or exact coordinates."
            recording.target = self
            recording.state = model.recording ? .on : .off
            menu.addItem(recording)
            if model.recording {
                let mark = NSMenuItem(title: "Mark Incident", action: #selector(markIncident), keyEquivalent: "")
                mark.toolTip = "Keep the preceding minute and the next 15 seconds until you delete the file."
                mark.target = self
                menu.addItem(mark)
                if !model.recorderStatus.isEmpty {
                    menu.addItem(NSMenuItem(title: model.recorderStatus, action: nil, keyEquivalent: ""))
                }
            }
            if model.recording || FileManager.default.fileExists(atPath: FlightRecorder.directory.path) {
                let folder = NSMenuItem(title: "Show Flight Recorder Folder", action: #selector(showRecorder), keyEquivalent: "")
                folder.target = self
                menu.addItem(folder)
            }
        }
        menu.addItem(.separator())
        let quit = NSMenuItem(title: "Quit DeskHop Clipboard", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"); menu.addItem(quit)
        item.menu = menu; item.button?.toolTip = "DeskHop Clipboard — \(model.status)"
    }
    func menuWillOpen(_ menu: NSMenu) { model.refreshLogin() }
    @objc func toggleRecorder() { model.toggleRecorder() }
    @objc func markIncident() { model.markIncident() }
    @objc func showRecorder() { NSWorkspace.shared.open(FlightRecorder.directory) }
    func applicationWillTerminate(_ notification: Notification) { model.stopRecorder() }
    @objc func toggle() { if model.running { model.pause() } else if !model.configured { settings() } else { model.connect() } }
    @objc func toggleLogin() { model.setLogin(!(model.loginState == .enabled || model.loginState == .approvalRequired)); if !model.notice.isEmpty { settings() } }
    @objc func loginSettings() { model.openLoginSettings() }
    @objc func settings() {
        if window == nil {
            let host = NSHostingController(rootView: SettingsView(model: model))
            let w = NSWindow(contentViewController: host); w.title = "DeskHop Clipboard"
            w.styleMask = [.titled, .closable, .miniaturizable]; w.isReleasedWhenClosed = false
            w.center(); window = w
        }
        NSApp.activate(ignoringOtherApps: true); window?.makeKeyAndOrderFront(nil)
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool { settings(); return true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        control?.cancel()
        control = nil
        if !model.running || fixtureMode { return .terminateNow }
        model.quit { sender.reply(toApplicationShouldTerminate: true) }; return .terminateLater
    }
}
if CommandLine.arguments.contains("--bundle-check") {
    // Offline packaging check: no NSApplication, preferences, serial, login API
    // or pasteboard is instantiated on this path.
    guard Bundle.main.bundleIdentifier == "org.deskhop.clipboard",
          FileManager.default.isExecutableFile(atPath: Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/DeskHopClipboardReader").path),
          FileManager.default.isExecutableFile(atPath: Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/deskhopctl").path) else { exit(1) }
    print("DeskHop Clipboard bundle check passed"); exit(0)
}
let app = NSApplication.shared
let delegate = AppDelegate(); app.delegate = delegate; app.run()
