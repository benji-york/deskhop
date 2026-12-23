import Foundation
import Darwin

/// A minute per text file keeps rotation independent of event rate. Only the
/// recorder's own timestamped files in Recent rotate; incidents never do.
package final class FlightArchive {
    private let recent: URL, incidents: URL
    private var lastPrune: Int?
    private var captures: [(file: URL, until: Date)] = []
    private let stamp: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    package init(root: URL) throws {
        recent = root.appendingPathComponent("Recent", isDirectory: true)
        incidents = root.appendingPathComponent("Incidents", isDirectory: true)
        let fm = FileManager.default
        for folder in [root, recent, incidents] {
            try fm.createDirectory(at: folder, withIntermediateDirectories: true,
                                   attributes: [.posixPermissions: 0o700])
            let attrs = try fm.attributesOfItem(atPath: folder.path)
            guard attrs[.type] as? FileAttributeType == .typeDirectory,
                  (attrs[.ownerAccountID] as? NSNumber)?.uint32Value == geteuid() else {
                throw CocoaError(.fileWriteNoPermission)
            }
            try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: folder.path)
        }
    }

    private func bucket(_ date: Date) -> Int { Int(date.timeIntervalSince1970 / 60) }
    private func file(_ minute: Int) -> URL {
        let time = Date(timeIntervalSince1970: Double(minute) * 60)
        let prefix = stamp.string(from: time).prefix(16).replacingOccurrences(of: ":", with: "-")
        return recent.appendingPathComponent("events-\(prefix)Z.log")
    }

    package func prune(at now: Date) throws {
        let minute = bucket(now)
        guard lastPrune != minute else { return }
        let fm = FileManager.default
        // The current UTC minute plus the preceding 59 minute buckets.
        let earliest = file(minute - 59).lastPathComponent
        let current = file(minute).lastPathComponent
        for name in try fm.contentsOfDirectory(atPath: recent.path) {
            guard name < earliest || name > current,
                  name.wholeMatch(of: #/events-[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}-[0-9]{2}Z\.log/#) != nil else { continue }
            let url = recent.appendingPathComponent(name)
            if try fm.attributesOfItem(atPath: url.path)[.type] as? FileAttributeType == .typeRegular {
                try fm.removeItem(at: url)
            }
        }
        lastPrune = minute
    }

    private func append(_ text: String, to url: URL, create: Int32 = O_CREAT) throws {
        let flags = O_WRONLY | O_APPEND | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK
        let fd = open(url.path, flags | create, 0o600)
        if fd < 0 && create == 0 && errno == ENOENT { return } // Deleted a marked incident.
        guard fd >= 0 else { throw CocoaError(.fileWriteUnknown) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_nlink == 1, info.st_uid == geteuid(), fchmod(fd, 0o600) == 0
        else { throw CocoaError(.fileWriteNoPermission) }
        try handle.write(contentsOf: Data(text.utf8))
    }

    package func write(_ rows: [FlightRow], at now: Date) throws {
        try prune(at: now)
        var batches = [Int: String]()
        var tails = [URL: String]()
        for row in rows {
            guard bucket(row.date) >= bucket(now) - 59 else { continue }
            let line = stamp.string(from: row.date) + " " + row.event + "\n"
            batches[bucket(row.date), default: ""] += line
            for capture in captures where row.date <= capture.until {
                tails[capture.file, default: ""] += line
            }
        }
        for (minute, text) in batches { try append(text, to: file(minute)) }
        for (url, text) in tails { try append(text, to: url, create: 0) }
        captures.removeAll { $0.until <= now }
    }

    /// Save immediately so quitting or a crash during the tail cannot lose the lead-in.
    package func mark(at now: Date) throws -> URL {
        let start = now.addingTimeInterval(-60)
        let cutoff = stamp.string(from: start)
        var body = ""
        for index in bucket(start)...bucket(now) {
            let url = file(index)
            guard FileManager.default.fileExists(atPath: url.path) else { continue }
            let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
            guard attrs[.type] as? FileAttributeType == .typeRegular,
                  let size = attrs[.size] as? NSNumber, size.intValue <= 4_194_304
            else { throw CocoaError(.fileReadCorruptFile) }
            for line in try String(contentsOf: url, encoding: .utf8).split(separator: "\n")
                where line.prefix(cutoff.count) >= cutoff[...] {
                body += line + "\n"
            }
        }
        let title = stamp.string(from: now).replacingOccurrences(of: ":", with: "-")
        let url = incidents.appendingPathComponent("incident-\(title)-\(UUID().uuidString.prefix(8)).log")
        try append(body, to: url, create: O_CREAT | O_EXCL)
        captures.append((url, now.addingTimeInterval(15)))
        return url
    }
}
