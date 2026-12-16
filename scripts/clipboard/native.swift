// One on-demand plain-text read; never logs payload or writes files.
// Build: xcrun swiftc -O scripts/clipboard/native.swift -o build/clipboard-reader
import AppKit
import Darwin

let maxText = 1024
let ok: UInt8 = 0, empty: UInt8 = 1, nonText: UInt8 = 2
let oversize: UInt8 = 3, unsupported: UInt8 = 4, unavailable: UInt8 = 5

// Only printable, nonempty ASCII replacements. Leave unfamiliar symbols visible.
func asciiEquivalent(_ scalar: Unicode.Scalar) -> String {
    switch scalar {
    case "‘", "’", "‚", "‛", "‹", "›", "′": return "'"
    case "“", "”", "„", "‟", "«", "»", "″": return "\""
    case "‐", "‑", "‒", "–", "—", "―", "−": return "-"
    case "…": return "..."
    case "•": return "*"
    case "←": return "<-"
    case "→": return "->"
    case "↔": return "<->"
    case "×": return "x"
    case "÷": return "/"
    case "±": return "+/-"
    case "≤": return "<="
    case "≥": return ">="
    case "≠": return "!="
    case "ﬀ": return "ff"
    case "ﬁ": return "fi"
    case "ﬂ": return "fl"
    case "ﬃ": return "ffi"
    case "ﬄ": return "ffl"
    default: return scalar.properties.generalCategory == .spaceSeparator ? " " : "?"
    }
}

// Each scalar except the LF in CRLF emits at least one byte. Stop after at
// most 2049 scalars and never grow the output past 1 KiB.
func translate(_ text: String, into output: inout Data) -> UInt8 {
    var previousWasCR = false
    for scalar in text.unicodeScalars {
        if scalar.value == 10 && previousWasCR {
            previousWasCR = false
            continue
        }
        previousWasCR = scalar.value == 13
        guard output.count < maxText else { return oversize }
        switch scalar.value {
        case 9, 10, 32...126: output.append(UInt8(scalar.value))
        case 13: output.append(10) // CRLF and bare CR both become LF.
        case 0x80...:
            let bytes = asciiEquivalent(scalar).utf8
            guard bytes.count <= maxText - output.count else { return oversize }
            output.append(contentsOf: bytes)
        default: return unsupported // Other ASCII controls, including DEL.
        }
    }
    return output.isEmpty ? empty : ok
}

func emitTranslated(_ text: String) {
    var output = Data(capacity: maxText)
    defer { output.resetBytes(in: 0..<output.count) }
    let status = translate(text, into: &output)
    emit(status, status == ok ? output : nil)
}

func emit(_ status: UInt8, _ input: Data? = nil) {
    var output = Data([status])
    let count = status == ok ? (input?.count ?? 0) : 0
    output.append(UInt8(count & 255))
    output.append(UInt8(count >> 8))
    if status == ok, let input = input { output.append(input) }
    output.withUnsafeBytes { raw in
        var offset = 0
        while offset < raw.count {
            let written = Darwin.write(STDOUT_FILENO, raw.baseAddress!.advanced(by: offset), raw.count - offset)
            if written <= 0 { break }
            offset += written
        }
    }
    output.resetBytes(in: 0..<output.count)
}

// Limits are established before any pasteboard API. Core dumps are disabled;
// AppKit/OS-owned immutable storage and swap cannot be securely erased here.
var core = rlimit(rlim_cur: 0, rlim_max: 0)
if setrlimit(RLIMIT_CORE, &core) != 0 { exit(2) }

let args = CommandLine.arguments
if args.count == 2 && args[1] == "--fixture" {
    // Hardware-free path: a bounded byte fixture on stdin; no AppKit
    // pasteboard calls. Every accepted input uses at most four UTF-8 bytes
    // per output byte, including CRLF; one extra byte detects overflow.
    let maxFixtureBytes = maxText * 4
    var input = FileHandle.standardInput.readData(ofLength: maxFixtureBytes + 1)
    if input.count > maxFixtureBytes {
        emit(oversize)
    } else if let text = String(data: input, encoding: .utf8) {
        emitTranslated(text)
    } else {
        emit(unsupported)
    }
    input.resetBytes(in: 0..<input.count)
} else if args.count == 2 && args[1] == "--read-current" {
    autoreleasepool {
        let pasteboard = NSPasteboard.general
        let generation = pasteboard.changeCount
        guard let types = pasteboard.types, !types.isEmpty else { emit(empty); return }
        guard types.contains(.string) else { emit(nonText); return }
        // Public AppKit has no size-limited clipboard retrieval API. It may
        // materialize a larger string; translation emits at most 1024 bytes.
        guard let text = pasteboard.string(forType: .string) else { emit(unavailable); return }
        guard pasteboard.changeCount == generation else { emit(unavailable); return }
        emitTranslated(text)
    }
} else {
    exit(2)
}
