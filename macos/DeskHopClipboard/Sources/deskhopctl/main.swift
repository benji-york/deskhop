import ClipboardCore
import Foundation

var arguments = Array(CommandLine.arguments.dropFirst())
#if DEBUG
// Exercise the actual CLI in a subprocess against a private fixture listener.
// A release binary rejects the extra arguments before contacting any helper.
var fixture: ControlEndpoint?
if arguments.first == "--fixture-directory", arguments.count >= 2 {
    fixture = ControlEndpoint(directory: URL(fileURLWithPath: arguments[1], isDirectory: true))
    arguments.removeFirst(2)
}
#endif
let result = ControlCLI.run(arguments) { command, deadline in
    #if DEBUG
    if let fixture { return try fixture.request(command, deadline: deadline) }
    #endif
    return try ControlEndpoint.local().request(command, deadline: deadline)
}
let stream = result.code == 0 ? FileHandle.standardOutput : FileHandle.standardError
stream.write(Data((result.output + "\n").utf8))
exit(result.code)
