import Foundation
import IOKit

// Registry IDs bind a snapshot to one attachment, not to a reusable /dev name.
// USB descriptors are a prefilter; only diagnostic status authenticates the
// configured local board (and neither is cryptographic authentication).
public struct SerialCandidate: Hashable {
    public let port: String
    package let dialin: String, serial: String, productName: String
    package let vendor: Int, product: Int, interfaceNumber: Int, interfaceClass: Int
    package let usbID: UInt64, serviceID: UInt64

    package init(port: String, dialin: String, serial: String, productName: String,
                 vendor: Int, product: Int, interfaceNumber: Int, interfaceClass: Int,
                 usbID: UInt64, serviceID: UInt64) {
        self.port = port; self.dialin = dialin; self.serial = serial.uppercased(); self.productName = productName
        self.vendor = vendor; self.product = product; self.interfaceNumber = interfaceNumber
        self.interfaceClass = interfaceClass; self.usbID = usbID; self.serviceID = serviceID
    }
    package var isDeskHop: Bool {
        productName == "DeskHop Switch" && matches(serial, "[0-9A-F]{16}") &&
        ((vendor == 0x1209 && product == 0xc000) || (vendor == 0x2e8a && product == 0x107c))
    }
    package var isNormal: Bool { vendor == 0x1209 && product == 0xc000 }
    package var isConsole: Bool {
        matches(port, #"/dev/cu\.[A-Za-z0-9._-]+"#) &&
        dialin == "/dev/tty." + port.dropFirst(8) &&
        interfaceClass == 10 && interfaceNumber == 3 && serviceID != 0
    }
}

public enum SerialDiscovery {
    public typealias Enumerator = () throws -> [SerialCandidate]

    package static func select(_ devices: [SerialCandidate], configuration: Configuration) throws -> SerialCandidate {
        try configuration.validate()
        let known = Set(devices.filter { $0.isDeskHop })
        let matching = known.filter { $0.serial == configuration.boardID }
        guard !matching.isEmpty else { throw known.isEmpty ? HelperError.deviceMissing : .boardNotFound }
        // Never let a path hint resolve two claims to the same physical ID,
        // including two interfaces on one USB device or two attachments.
        try require(matching.count == 1, .ambiguousDevice)
        let device = matching.first!
        try require(device.isNormal, .configurationMode)
        try require(device.isConsole, .deviceMissing)
        return device
    }

    // Read-only IOKit traversal, with no /dev opens, subprocesses or USB requests.
    // Read attributes on the nearest USB device, never a hub farther up the tree.
    public static func enumerate() throws -> [SerialCandidate] {
        func properties(_ entry: io_registry_entry_t) throws -> [String: Any] {
            var value: Unmanaged<CFMutableDictionary>?
            try require(IORegistryEntryCreateCFProperties(entry, &value, kCFAllocatorDefault, 0) == KERN_SUCCESS,
                        .discoveryUnavailable)
            guard let value else { throw HelperError.discoveryUnavailable }
            return value.takeRetainedValue() as NSDictionary as? [String: Any] ?? [:]
        }
        func identifier(_ entry: io_registry_entry_t) throws -> UInt64 {
            var id: UInt64 = 0
            try require(IORegistryEntryGetRegistryEntryID(entry, &id) == KERN_SUCCESS && id != 0, .discoveryUnavailable)
            return id
        }
        func visit(_ name: String, _ body: (io_service_t) throws -> Void) throws {
            var iterator: io_iterator_t = 0
            try require(IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(name), &iterator) == KERN_SUCCESS,
                        .discoveryUnavailable)
            defer { IOObjectRelease(iterator) }
            while true {
                let entry = IOIteratorNext(iterator)
                if entry == 0 { break }
                defer { IOObjectRelease(entry) }
                try body(entry)
            }
            try require(IOIteratorIsValid(iterator) != 0, .discoveryUnavailable)
        }
        var usb: [UInt64: [String: Any]] = [:], result: [SerialCandidate] = []
        try visit("IOUSBHostDevice") { usb[try identifier($0)] = try properties($0) }
        func candidate(_ id: UInt64, port: String = "", dialin: String = "", service: UInt64 = 0,
                       interface: [String: Any] = [:]) -> SerialCandidate? {
            guard let p = usb[id] else { return nil }
            return SerialCandidate(port: port, dialin: dialin, serial: p["USB Serial Number"] as? String ?? "",
                productName: p["USB Product Name"] as? String ?? "", vendor: p["idVendor"] as? Int ?? -1,
                product: p["idProduct"] as? Int ?? -1, interfaceNumber: interface["bInterfaceNumber"] as? Int ?? -1,
                interfaceClass: interface["bInterfaceClass"] as? Int ?? -1, usbID: id, serviceID: service)
        }
        try visit("IOSerialBSDClient") { service in
            let p = try properties(service), serviceID = try identifier(service)
            var node = service, owned = false, interface: [String: Any] = [:]
            defer { if owned { IOObjectRelease(node) } }
            for _ in 0..<32 {
                if IOObjectConformsTo(node, "IOUSBHostDevice") != 0 {
                    if let device = candidate(try identifier(node), port: p["IOCalloutDevice"] as? String ?? "",
                        dialin: p["IODialinDevice"] as? String ?? "", service: serviceID, interface: interface) {
                        result.append(device)
                    }
                    break
                }
                if interface.isEmpty && IOObjectConformsTo(node, "IOUSBHostInterface") != 0 { interface = try properties(node) }
                var parent: io_registry_entry_t = 0
                if IORegistryEntryGetParentEntry(node, kIOServicePlane, &parent) != KERN_SUCCESS { break }
                if owned { IOObjectRelease(node) }; node = parent; owned = true
            }
        }
        let withPorts = Set(result.map(\.usbID))
        for id in usb.keys where !withPorts.contains(id) {
            if let device = candidate(id) { result.append(device) }
        }
        return result
    }

    package static func revalidate(_ candidate: SerialCandidate, configuration: Configuration,
                                   enumerate: Enumerator = enumerate) throws {
        let current = try select(enumerate(), configuration: configuration)
        try require(current == candidate, .deviceMissing)
    }
}

package struct RetryBackoff {
    private var failures = 0
    package init() {}
    package mutating func connected() { failures = 0 }
    package mutating func delay(after error: HelperError) -> TimeInterval? {
        let floor: TimeInterval
        switch error {
        case .io, .timeout, .peerRestarted, .deviceMissing, .boardNotFound: floor = 1
        case .portBusy, .configurationMode, .maintenance, .discoveryUnavailable: floor = 5
        default: return nil
        }
        let delay = max(floor, min(30, pow(2, Double(failures))))
        failures = min(failures + 1, 5)
        return delay
    }
}
