// Hardware-free selftest, read-only inventory, or bounded exclusive HID probe.
// No clipboard access, USB output reports, event injection, or key logging.
import Foundation
import IOKit
import IOKit.hid
import IOKit.hidsystem
import Darwin

struct RigError: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}
func require(_ condition: Bool, _ message: String) throws {
    if !condition { throw RigError(message) }
}
func emit(_ object: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
    FileHandle.standardOutput.write(data + Data([10]))
}

struct Identity {
    let registryID: UInt64
    let uid: String
    let vendor, product, page, usage, maxReport: Int
    let builtIn: Bool
    var json: [String: Any] {
        ["registry_id": String(registryID), "uid": uid, "vendor": vendor,
         "product": product, "page": page, "usage": usage,
         "max_report": maxReport, "built_in": builtIn]
    }
}

func select(_ all: [Identity], _ uids: [String: String]) throws -> [Identity] {
    try require(Set(uids.keys) == Set(["A", "B"]) && Set(uids.values).count == 2,
                "Profile must pin two distinct A/B UIDs")
    for uid in uids.values {
        try require(uid.range(of: "^[0-9A-F]{16}$", options: .regularExpression) != nil,
                    "Invalid physical UID")
    }
    let found = all.filter { uids.values.contains($0.uid) }
    try require(found.count == 4 && Set(found.map { $0.registryID }).count == 4,
                "Expected exactly four distinct pinned HID interfaces")
    for uid in uids.values {
        let pair = found.filter { $0.uid == uid }
        try require(pair.count == 2 && Set(pair.map { $0.usage }) == Set([2, 6]),
                    "Expected one keyboard/composite and one relative-mouse interface per board")
        try require(pair.allSatisfy {
            $0.vendor == 0x1209 && $0.product == 0xc000 && $0.page == 1 &&
            !$0.builtIn && $0.maxReport == 9
        }, "Unexpected pinned HID descriptor/identity")
    }
    return found.sorted { $0.registryID < $1.registryID }
}

struct Report {
    let id: UInt32
    let payload: [UInt8]
    var allUp: Bool {
        switch id {
        case 1: return payload[0] == 0 && payload[2...7].allSatisfy { $0 == 0 }
        case 2, 5: return payload[0] == 0
        default: return payload.allSatisfy { $0 == 0 }
        }
    }
}

func decode(_ id: UInt32, _ bytes: [UInt8], usage: Int) throws -> Report {
    let lengths: [UInt32: Int] = [1: 8, 2: 8, 3: 4, 4: 1, 5: 8]
    guard let length = lengths[id] else { throw RigError("Unknown HID report ID") }
    try require(usage == 2 ? id == 5 : (usage == 6 && id != 5), "Report on wrong HID interface")
    // IOHID callbacks may include the numbered-report prefix; require an exact
    // length and matching ID before stripping it. Never guess/truncate a report.
    var payload = bytes
    if payload.count == length + 1 {
        try require(payload.first == UInt8(id), "HID report prefix mismatch")
        payload.removeFirst()
    }
    try require(payload.count == length, "HID report length mismatch")
    if id == 1 {
        try require(payload[1] == 0, "Keyboard reserved byte is nonzero")
        try require(!payload[2...7].contains(where: { (1...3).contains($0) }),
                    "Keyboard error/rollover report")
    }
    return Report(id: id, payload: payload)
}

func inventory() throws -> [(Identity, IOHIDDevice)] {
    var iterator: io_iterator_t = 0
    try require(IOServiceGetMatchingServices(kIOMainPortDefault,
                IOServiceMatching("IOHIDDevice"), &iterator) == KERN_SUCCESS, "HID enumeration failed")
    defer { IOObjectRelease(iterator) }
    var items: [(Identity, IOHIDDevice)] = []
    while true {
        let service = IOIteratorNext(iterator)
        if service == 0 { break }
        defer { IOObjectRelease(service) }
        guard let device = IOHIDDeviceCreate(kCFAllocatorDefault, service) else { continue }
        func property(_ key: String) -> Any? { IOHIDDeviceGetProperty(device, key as CFString) }
        func integer(_ key: String) -> Int { (property(key) as? NSNumber)?.intValue ?? -1 }
        var registryID: UInt64 = 0
        try require(IORegistryEntryGetRegistryEntryID(service, &registryID) == KERN_SUCCESS,
                    "HID registry ID unavailable")
        items.append((Identity(registryID: registryID, uid: property(kIOHIDSerialNumberKey) as? String ?? "",
            vendor: integer(kIOHIDVendorIDKey), product: integer(kIOHIDProductIDKey),
            page: integer(kIOHIDPrimaryUsagePageKey), usage: integer(kIOHIDPrimaryUsageKey),
            maxReport: integer(kIOHIDMaxInputReportSizeKey),
            builtIn: (property("Built-In") as? NSNumber)?.boolValue == true), device))
    }
    return items
}

final class Channel {
    let identity: Identity
    let device: IOHIDDevice
    let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: 64)
    var opened = false
    var reports: [UInt32: Int] = [:]
    var lastAllUp: [UInt32: Bool] = [:]
    var failure: String?
    init(_ identity: Identity, _ device: IOHIDDevice) { self.identity = identity; self.device = device }
    deinit { buffer.deallocate() }
    func receive(_ result: IOReturn, _ type: IOHIDReportType, _ id: UInt32,
                 _ bytes: UnsafeMutablePointer<UInt8>, _ count: Int) {
        do {
            try require(result == kIOReturnSuccess && type == kIOHIDReportTypeInput,
                        "HID input callback failed: \(result)")
            try require((0...64).contains(count), "HID input exceeded buffer")
            let report = try decode(id, Array(UnsafeBufferPointer(start: bytes, count: count)),
                                    usage: identity.usage)
            reports[id, default: 0] += 1
            lastAllUp[id] = report.allUp
        } catch { failure = String(describing: error) }
    }
    func open() throws {
        let status = IOHIDDeviceOpen(device, IOOptionBits(kIOHIDOptionsTypeSeizeDevice))
        if status != kIOReturnSuccess {
            // ExclusiveAccess can still create a blocked client connection.
            _ = IOHIDDeviceClose(device, IOOptionBits(kIOHIDOptionsTypeSeizeDevice))
        }
        try require(status == kIOReturnSuccess,
                    "Exclusive HID open failed for \(identity.uid)/\(identity.usage): \(String(format: "0x%08x", status))")
        opened = true
        let context = Unmanaged.passUnretained(self).toOpaque()
        IOHIDDeviceRegisterInputReportCallback(device, buffer, 64, { context, result, _, type, id, bytes, count in
            guard let context = context else { return }
            Unmanaged<Channel>.fromOpaque(context).takeUnretainedValue().receive(result, type, id, bytes, count)
        }, context)
        IOHIDDeviceRegisterRemovalCallback(device, { context, _, _ in
            guard let context = context else { return }
            Unmanaged<Channel>.fromOpaque(context).takeUnretainedValue().failure = "HID interface removed"
        }, context)
        IOHIDDeviceScheduleWithRunLoop(device, CFRunLoopGetCurrent(), CFRunLoopMode.defaultMode.rawValue)
    }
    func close() -> IOReturn {
        guard opened else { return kIOReturnSuccess }
        IOHIDDeviceUnscheduleFromRunLoop(device, CFRunLoopGetCurrent(), CFRunLoopMode.defaultMode.rawValue)
        IOHIDDeviceRegisterInputReportCallback(device, buffer, 64, nil, nil)
        IOHIDDeviceRegisterRemovalCallback(device, nil, nil)
        opened = false
        return IOHIDDeviceClose(device, IOOptionBits(kIOHIDOptionsTypeSeizeDevice))
    }
    var summary: [String: Any] {
        ["identity": identity.json,
         "reports": Dictionary(uniqueKeysWithValues: reports.map { (String($0.key), $0.value) }),
         "last_all_up": Dictionary(uniqueKeysWithValues: lastAllUp.map { (String($0.key), $0.value) }),
         "failure": failure as Any? ?? NSNull()]
    }
}

func selftest() throws {
    let uids = ["A": "0000000000000001", "B": "0000000000000002"]
    let valid = uids.values.sorted().enumerated().flatMap { offset, uid in
        [2, 6].enumerated().map { i, usage in Identity(registryID: UInt64(offset * 2 + i),
            uid: uid, vendor: 0x1209, product: 0xc000, page: 1, usage: usage, maxReport: 9, builtIn: false) }
    }
    func rejected(_ action: () throws -> Void) throws {
        do { try action() } catch { return }
        throw RigError("Negative fixture unexpectedly accepted")
    }
    try require(try select(valid, uids).count == 4, "Selection failed")
    try rejected { _ = try select(Array(valid.dropLast()), uids) }
    try rejected { _ = try select(valid + [valid[0]], uids) }
    try rejected { _ = try select(valid, ["A": uids["A"]!, "B": uids["A"]!]) }
    let foreign = Identity(registryID: 99, uid: "", vendor: 1452, product: 1, page: 1,
                           usage: 6, maxReport: 64, builtIn: true)
    try require(try select(valid + [foreign], uids).count == 4, "Unrelated keyboard was selected")
    let impersonator = Identity(registryID: 99, uid: valid[0].uid, vendor: 1452, product: 1,
                               page: 1, usage: valid[0].usage, maxReport: 9, builtIn: true)
    try rejected { _ = try select([impersonator] + valid.dropFirst(), uids) }
    let down: [UInt8] = [2, 0, 4, 0, 0, 0, 0, 0]
    try require(try !decode(1, down, usage: 6).allUp, "Lost held key")
    try require(try decode(1, [1] + down, usage: 6).payload == down, "Numbered report decoding failed")
    try require(try decode(1, Array(repeating: 0, count: 8), usage: 6).allUp, "Release decoding failed")
    try require(try decode(5, [0, 12, 0, 21, 0, 0, 0, 1], usage: 2).allUp,
                "Mouse coordinates are not held buttons")
    try require(try !decode(3, [1, 0, 0, 0], usage: 6).allUp, "Lost consumer key")
    try require(try !decode(4, [0x81], usage: 6).allUp, "Lost system key")
    try rejected { _ = try decode(1, [2] + down, usage: 6) }
    try rejected { _ = try decode(1, Array(down.dropLast()), usage: 6) }
    try rejected { _ = try decode(1, [0, 0, 1, 1, 1, 1, 1, 1], usage: 6) }
    try rejected { _ = try decode(5, down, usage: 6) }
    try rejected { _ = try decode(1, down, usage: 2) }
    try rejected { _ = try decode(6, down, usage: 6) }
    emit(["event": "selftest_passed"])
}

func main() throws {
    let args = Array(CommandLine.arguments.dropFirst())
    if args == ["selftest"] { try selftest(); return }
    if args == ["request-access"] {
        // Launch as the logged-in user through Launch Services so macOS can
        // authorize this app identity, including its privileged capture process.
        // No device enumeration or open occurs in this mode.
        let granted = IOHIDRequestAccess(kIOHIDRequestTypeListenEvent)
        emit(["event": "access_requested", "granted": granted,
              "listen_access": IOHIDCheckAccess(kIOHIDRequestTypeListenEvent).rawValue])
        return
    }
    try require(args.count == 2 || args.count == 3,
                "Usage: hid-capture selftest | request-access | inventory PROFILE | probe PROFILE SECONDS(1..10)")
    let mode = args[0]
    try require(mode == "inventory" || mode == "probe", "Unknown command")
    let object = try JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[1]))) as? [String: Any]
    guard let uids = object?["uids"] as? [String: String] else { throw RigError("Profile needs uids") }
    let all = try inventory()
    let selected = try select(all.map { $0.0 }, uids)
    let independentKeyboard = all.contains { $0.0.builtIn && $0.0.page == 1 && $0.0.usage == 6 }
    let independentPointer = all.contains { $0.0.builtIn && $0.0.page == 1 && $0.0.usage == 2 }
    emit(["event": "inventory", "interfaces": selected.map { $0.json },
          "independent_keyboard": independentKeyboard, "independent_pointer": independentPointer,
          "listen_access": IOHIDCheckAccess(kIOHIDRequestTypeListenEvent).rawValue])
    if mode == "inventory" { try require(args.count == 2, "Unexpected inventory argument"); return }
    guard args.count == 3, let seconds = Int(args[2]), (1...10).contains(seconds) else {
        throw RigError("Probe requires 1..10 seconds")
    }
    try require(independentKeyboard && independentPointer, "Independent built-in input was not identified")
    try require(IOHIDCheckAccess(kIOHIDRequestTypeListenEvent) == kIOHIDAccessTypeGranted,
                "Input Monitoring access is not granted; no HID interfaces opened")
    let channels = selected.map { identity in
        Channel(identity, all.first { $0.0.registryID == identity.registryID }!.1)
    }
    defer { for channel in channels { _ = channel.close() } }
    for channel in channels { try channel.open() }
    emit(["event": "all_interfaces_seized", "count": channels.count, "seconds": seconds,
          "injection_authorized": false])
    let deadline = ProcessInfo.processInfo.systemUptime + Double(seconds)
    while ProcessInfo.processInfo.systemUptime < deadline {
        CFRunLoopRunInMode(.defaultMode, 0.025, false)
        if let failed = channels.first(where: { $0.failure != nil }) { throw RigError(failed.failure!) }
    }
    // This probe sends no input and cannot certify all-up if a report was never
    // observed. A future injection controller must keep capture through disarm,
    // reset/re-enumeration or a verified all-up/drain; this bounded probe isn't it.
    let summaries = channels.map { $0.summary }
    for channel in channels {
        try require(channel.close() == kIOReturnSuccess, "HID close failed")
    }
    emit(["event": "probe_complete", "interfaces": summaries,
          "capture_gate_passed": false, "reason": "No injected fixture/desktop-isolation proof yet"])
}

do { try main() }
catch { emit(["event": "error", "message": String(describing: error)]); exit(1) }
