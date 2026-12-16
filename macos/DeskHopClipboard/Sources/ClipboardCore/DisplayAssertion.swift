import Foundation
import IOKit.pwr_mgt

package protocol DisplayAssertion: AnyObject {
    func hold()
    func release()
}

// Session owns this on the serial worker. The OS timeout still applies if
// that worker stalls. A power-management error must never stop input or paste.
package final class TimedDisplayAssertion: DisplayAssertion {
    private let timeout: TimeInterval = 5
    private var id: IOPMAssertionID?

    package init() {}

    package func hold() {
        if let id {
            if IOPMAssertionSetProperty(id, kIOPMAssertionTimeoutKey as CFString,
                                        NSNumber(value: timeout)) == kIOReturnSuccess { return }
            // It may already have expired during sleep.
            release()
        }
        var created = IOPMAssertionID()
        let result = IOPMAssertionCreateWithDescription(
            kIOPMAssertPreventUserIdleDisplaySleep as CFString, "DeskHop Universal Control" as CFString,
            nil, nil, nil, timeout, kIOPMAssertionTimeoutActionRelease as CFString, &created)
        if result == kIOReturnSuccess { id = created }
    }

    package func release() {
        guard let id else { return }
        self.id = nil
        _ = IOPMAssertionRelease(id)
    }

    deinit { release() }
}
