# DeskHop Clipboard for either Mac

A native Swift menu-bar app for **macOS 13 Ventura or later**, on Apple Silicon
and Intel. Run it on either or both Macs to make their current clipboard text
available to the other Mac. A receiving Mac needs no helper: DeskHop types ordinary
keyboard events and leaves its clipboard unchanged. With no connected helper on
the opposite Mac, the shortcut produces no typing. Firmware v0.118 and this
helper have completed one physical A-to-B paste; see the
[deployment record](../../docs/testing/clipboard-deployment.md) for validation
and remaining hardware acceptance.

## Build and install

Run this from the repository root with Xcode Command Line Tools and Python 3 installed.

```sh
make helper-app
```

`make helper-app` and `make install-helper-app` both build the universal ZIP,
replace `~/Applications/DeskHop Clipboard.app` and refresh its launcher entry.
The installer expands the ZIP in a private temporary directory and verifies
the source and staged app before replacing an existing copy. A running helper
quits normally to release its serial port, then restarts from the installed copy.
If it cannot quit, installation stops without replacing it. A stopped helper
stays stopped. Open it from Applications when ready. Saved connection settings
and the existing Launch at login choice are preserved. Installation does not
enable login startup for a new user or flash DeskHop firmware.

For a different writable destination, use `make helper-app HELPER_INSTALL_DIR=/Applications`.
Keep using the same destination for updates so macOS sees just one copy.

## Package without installing

`make package-helper-app` or `python3 scripts/build_clipboard_app.py` produces
`build/clipboard-app/DeskHop-Clipboard-0.2.8.zip`, including `INSTALL.txt`.
Keep older builds zipped. Loose app bundles in a checkout can appear in the
launcher, and a synced Documents folder can add metadata that breaks signature
verification. Packaging keeps the app in temporary storage until it is zipped.

Packaging runs offline Swift tests, builds the app, CLI and clipboard reader for
both architectures, draws the icon, signs the bundle and checks its signature,
contents and architectures. Reader tests use only `--fixture`. Packaging never
installs the app, opens a serial device, reads a clipboard or registers a login
item. Select the build interpreter with `PYTHON=python3`. The shipped Swift
executables have no third-party runtime dependencies.

The default build uses an **ad-hoc local-development signature**, not a Developer
ID signature or notarization. For distribution, rebuild with an explicitly
selected Developer ID Application identity, then notarize and staple through
Apple's supported tooling before making a new ZIP. Signing alone is not
notarization. No certificate or Apple account is selected automatically.

```sh
make package-helper-app HELPER_SIGN_IDENTITY='Developer ID Application: YOUR IDENTITY'
```

Downloaded unnotarized apps may be rejected by Gatekeeper. Do not disable
Gatekeeper or strip quarantine. Local reviewed-source builds and a properly
signed/notarized release have different acceptance paths. See Apple's
[Developer ID guide](https://developer.apple.com/developer-id/) and
[notarization workflow](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow).

## Use and startup

After firmware deployment, run `make install-helper-app`, or drag the packaged
app into `/Applications` or your user's `~/Applications`, then open it on each
Mac that should supply text. The first launch is paused
and displays settings. Enter the verified local physical 16-hex-digit board ID
and exact installed firmware version (0.115 or later). The serial-port hint is
optional. Choose **Connect / Resume**. The saved board ID identifies the device
even if its USB port name changes. Existing settings work even when their
saved port has disappeared. A successful connection updates that hint.

Discovery reads macOS IOKit metadata before opening anything. It requires the
normal-mode DeskHop VID/PID `1209:c000`, product `DeskHop Switch`, the saved
physical ID in the USB serial descriptor, and the normal CDC data interface
(class 10, interface 3). It never probes other serial devices or other DeskHop
board IDs, even if the saved path points to one. Configuration mode
(`2e8a:107c`) is detected without opening its console; ROM bootloader devices
are excluded. Missing USB metadata blocks the connection. Two attachments
claiming the same identity also block it, even if one matches the port hint.

The chosen attachment is rechecked before and after acquiring the port, with
registry IDs and device-node identity checks to detect path reuse. The helper
checks for existing callout **and** dial-in owners before opening and again after
`TIOCEXCL`, before changing termios, flushing input or toggling DTR. An occupied
port is left to its owner. Descriptors are close-on-exec. These are unprivileged
macOS ownership checks. Privileged tools can bypass OS exclusivity.
Continue to Pause before maintenance.

Only then does the bounded diagnostic handshake send `status`. The exact
greeting, full status grammar, **local** board ID, both reported builds, idle
update state and boot session must validate before sending `clipboard` to start
a fresh binary session. The binary hello must match both boot and helper session
IDs. USB metadata alone never authorizes clipboard service. Identity checks are
not cryptographic authentication against a malicious USB device.

Copy on either Mac with a connected helper, select the other Mac in DeskHop,
and press/release the proposed Sofle
**Layer 3 V / bare F23** shortcut. Only a fresh request reads the clipboard.
The helper converts common punctuation, spaces, arrows, math symbols and
ligatures to ASCII. Other non-ASCII code points become `?`. For example,
`“It’s ﬁne…” — 🙂` becomes `"It's fine..." - ?`.
The source clipboard stays unchanged. Printable ASCII, tabs and line breaks
are preserved, with CR/CRLF converted to LF. Other ASCII controls or more
than 1024 bytes after conversion skip the entire paste. See the
[translation table](../../scripts/clipboard/README.md#data-and-timing-contract).
Caps must be off for
correct case. Firmware v0.117 uses Caps-off as the default when the host omits LED
reports; a reported Caps-on state still blocks typing. Unreported Caps-on state
cannot be corrected. Older v0.115–116 firmware requires a fresh local LED report
and may refuse the shortcut when a host/remapper omits it. The ordinary US input
source, composition and remapper restrictions in the
[firmware workflow](../../docs/clipboard-keyboard.md) still apply.

The menu and settings expose connection status, **Pause & release serial port**,
**Connect / Resume**, **Launch at login**, and Quit. Pause closes the exclusive
serial descriptor before reporting “serial port released”; Quit waits for the
same cleanup. Pause before diagnostics, configuration or the updater, then
resume with the new exact build afterward. While resumed, disconnection or a
missing board triggers fresh discovery with delays of 1, 2, 4, 8, 16, then 30
seconds, capped at 30 seconds for as long as the board is absent. Busy ports,
configuration mode, maintenance and unavailable discovery have a minimum
five-second delay. Waiting uses a cancellable condition.
A successful fresh handshake resets the backoff. This covers unplug/replug,
hub/USB path changes and returning from configuration mode without restarting
the helper. Restarted destination sessions also require a new identity
handshake. No old clipboard response is retried.

Status distinguishes a missing board, other attached board IDs, an occupied
port, configuration mode, denied access, duplicate identities, a wrong local
identity, an incompatible build and malformed/stale protocol data. Missing/busy
and mode states retry automatically. Duplicate identities, wrong identity,
incompatible firmware, invalid handshakes and permission errors stop the connection.
Correct the device settings and choose **Connect / Resume**. Pause stops discovery
and retries until Resume. Settings remain editable
after Pause or a terminal error. Launch at login is independent of discovery.

On system sleep, the helper cancels the serial worker. On wake, it waits
for the old port to close, rediscovers the board and verifies a fresh session.
A long gap in heartbeats also forces a new session: a successful serial write
doesn't mean the firmware is still listening. An invalid frame **after**
verification gets one fresh connection attempt after one second. If it
happens again, the helper waits for the next wake or **Pause** followed by
**Connect / Resume**. Pause and Quit cancel pending reconnects.

**Launch at login** changes only through an explicit user action and uses
[`SMAppService.mainApp`](https://developer.apple.com/documentation/servicemanagement/smappservice/mainapp),
Apple's macOS 13+ user-session login-item API. The app reads its current status
on launch/menu open; it does not silently re-register a disabled item. A pending
approval is shown with an **Open Login Items** action. Enablement is refused from
a build folder or installer: move the app to Applications first. No root daemon,
handwritten LaunchAgent, privileged helper or privileged operation is used.

An explicit Connect choice is remembered for later app launches; an explicit
Pause is also remembered, so login startup does not undo Pause. Quit releases
the port but retains the chosen resume preference for the next launch. Uncheck
Launch at login before removing the app. UserDefaults stores the port, board ID,
expected version, Universal Control choice and resume preference.

## Command-line control

Use the bundled `deskhopctl` on the Mac running DeskHop Clipboard **0.2.8 or
later**. Version 0.2.7 has no CLI. Run as the same user who launched the app.
For a system-wide install, replace `$HOME/Applications` with `/Applications`.

```sh
ctl="$HOME/Applications/DeskHop Clipboard.app/Contents/Helpers/deskhopctl"
"$ctl" status
"$ctl" --help
```

- `status` prints one state. A verified session is `connected` or
  `clipboard-only` (waiting for a suitable display for Universal Control).
  Other states are `paused`, `stopping`, `connecting`, `waiting` (automatic
  retries), `sleeping`, `waiting-for-wake` and `failed`.
- `"$ctl" pause` stops discovery and waits for the helper to close its serial
  descriptor. It prints `paused` if this call initiated the pause or
  `already-paused` if another caller already paused it or was pausing it.
  **Resume only after `paused`** when borrowing the port. Other programs
  can still own the port. Serialize diagnostics and check the result of opening it.
- `"$ctl" resume --timeout 25` uses the same settings and discovery as
  **Connect / Resume**. Close the diagnostic tool first.
  It succeeds only with `connected` or `clipboard-only`. If the board is
  missing or busy, the command reports why and exits 5 while automatic
  retries continue. Repeated commands leave an existing connection alone.

For scripts, use the result of `pause` directly to avoid a race between
checking status and pausing. This shell function also attempts to restore
the helper if the diagnostic command fails or is interrupted.

```sh
with_deskhop_paused() (
    action=$("$ctl" pause) || exit $?
    if [ "$action" = paused ]; then
        restore_helper() {
            result=$?
            trap - EXIT
            "$ctl" resume >&2 || exit $?
            exit "$result"
        }
        trap restore_helper EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM
    fi
    "$@"
)
# Call with_deskhop_paused followed by your foreground diagnostic command and arguments.
```

All commands accept `--timeout SECONDS` (1–60, default 15). Success writes
one line to stdout. Errors go to stderr.

| Exit | Meaning |
| --- | --- |
| 0 | Status read successfully, requested state confirmed, or help shown |
| 2 | Invalid command or arguments |
| 3 | Running helper unavailable or control connection failed |
| 4 | Deadline expired |
| 5 | Connection unavailable or failed |
| 6 | Conflicting action, such as resume during shutdown of a session |

A lost reply or timeout can leave the action in progress. Check `status`
before continuing. Pause and Resume persist across launches just like the
menu actions. If a script is killed after pausing, the helper stays paused
until resumed. The CLI never launches the app or opens a serial port itself.
It uses a private Unix socket with same-user checks on both ends. The
commands exchange only control requests and connection state. They cannot
request clipboard text, read recordings or change login registration.

## Universal Control

For a Universal Control Mac on the left, this Mac in the center and a wired
DeskHop computer on the right, use firmware 0.133 or later on both Picos.
The center Mac needs one active local display. Set its DeskHop output to
macOS, left, one screen. Leave the screen count at one even when the neighbor
is connected. Only the center Mac needs the helper for this feature.

1. In Settings, pause the connection and enter the installed firmware version.
2. Select **Use Universal Control at the left edge**, then **Connect / Resume**.
   The option defaults to off. While enabled, the helper checks the local
   display count once a second. Clipboard sharing can start before the display
   wakes. If the count stays different from one for two consecutive checks
   after activation, the helper opens a fresh session to drop pointer support.
   It re-enables the feature when one display is available again.
3. With gaming mode and zoom off, roll to the left edge and continue left
   with no button held. On a first connection, follow
   [Apple's push-through instructions](https://support.apple.com/102459).
4. Come back with either trackpad or the trackball. Move at least 16 points
   inside the screen and pause briefly with the buttons up. If you continue
   using a trackpad, the app keeps the position current until DeskHop input
   resumes. F24 (Sofle Layer 3 + S) switches outputs unless switch lock is on.

With **0.143 or later on both Picos and Clipboard 0.2.7 or later**, the
helper also watches Universal Control's cursor hide/show events on Mac A.
This runs whenever the feature is connected, even with pointer recording
off. No log messages, device names or coordinates are saved by this check.
It depends on macOS emitting those events; if monitoring is unavailable
at startup the ordinary trackball edge detector still works.

When Universal Control hides A's cursor, the helper asks DeskHop to stay
on A and send relative movement, even if a trackpad started the trip.
It ignores apparently valid positions on A until the cursor has been shown
for 100 ms without another hide. DeskHop then needs a fresh stable position
and physical input to resume absolute mode. If monitoring is interrupted
mid-trip, a new left-margin-to-interior movement followed by a stable
position can also establish return. A stationary point alone cannot.
If a handoff is missed, use F24 or pause the helper and recover as below.

While the board requests a position, the app checks the local cursor, display
bounds, button state and foreground app. It infers return from three almost
stationary local samples over at least 50 ms. After a click on the left Mac,
Universal Control may keep keyboard focus even though the pointer is back.
In that case, the helper also requires a recent sequence of samples from
the center display's leftmost 16 points into its interior. A button hold,
display change, new trip or sampling gap over 120 ms clears that evidence.
The helper never clicks or changes keyboard focus.
It sends only normalized coordinates, ownership and protocol identifiers to the local
Pico. DeskHop mirrors its pointer position to its peer as usual. The app
never saves exact positions. These requests never read the clipboard. While
the helper is online but the return position is ambiguous, motion stays
relative. To disable future handoffs, pause, clear the option and reconnect.

Without the helper, wired A ↔ B switching remains automatic. To visit the
far-left Mac, toggle gaming mode (Sofle Layer 3 + G) on before going left
and off when back on A. If the helper disappears mid-trip, firmware 0.138
allows two seconds to reconnect after detecting the disconnect (a silent
stall can take three seconds to detect). The next rightward roll with no
buttons, scrolling, zoom, gaming mode or switch lock resumes absolute
tracking from A's left edge. That roll cannot switch to B. No timeout moves
the cursor by itself. Earlier firmware needs a reconnect or F24.

### Keeping the center Mac awake

When you push through with the trackball, the helper asks macOS to keep
the center display and system awake without moving the cursor. This replaces
Jitter or Pong on that output for the duration of the handoff. It starts
immediately because Universal Control can route your input to the other Mac.
The other wired computer keeps its own Jitter or Pong schedule.

DeskHop controls the request using its existing system-wide idle timeout,
including changes made in Web Config. With a 30-minute setting, the request
ends after 30 minutes without real input through DeskHop. Using the built-in
trackpads, sampling the cursor and checking the connection never extend that
timer. The app asks again if real DeskHop input resumes during the handoff.
The local keep-awake mode, inactive-only setting and maximum runtime still
apply. On a Sofle, Layer 3 + X turns off the request and Layer 3 + J enables
it again.

When you return with a trackpad, protection follows the handoff until you
resume using the DeskHop mouse or reach the idle limit. Switching outputs,
pausing or quitting also releases the request. If communication stalls,
macOS can expire it independently after five seconds. Once released, normal
macOS sleep settings apply. This feature does not override a screen lock or
change power settings. Before ownership support, a trip started with a
built-in trackpad alone is invisible to DeskHop.

## Pointer flight recorder

Turn on **Record Pointer Diagnostics** in the menu bar (off by default).
If the pointer disappears, select **Mark Incident** as soon as practical,
even if you already recovered it. The helper saves the preceding minute
immediately and adds the next 15 seconds while recording continues.
**Show Flight Recorder Folder** opens
`~/Library/Application Support/DeskHop Clipboard/FlightRecorder/`:

* `Recent/` rotates by UTC minute, keeping the current and previous 59
  minutes as the app runs. Missed cleanup runs when the app starts again.
* `Incidents/` contains the snapshots you marked. Delete these manually.
  Turning recording off does not delete saved incidents.

The files contain UTC receipt times and event names. While connected,
the helper samples coarse pointer regions, local vs. Universal Control
focus and available DeskHop HID activity counters. It also filters this
user's Universal Control log stream for hide, show, warp and focus changes.
It saves no raw logs, app names, exact coordinates, key values, clipboard
contents or screenshots. Pausing stops the pointer and log monitors.
With diagnostics enabled, connection and sleep/wake events still record.

Compare `uc.hide` and `uc.show` with `pointer.*` queries, skipped replies,
sent positions and `local.*` activity. Hints such as `hint.repeatedSkips`
are leads, not proof of a lost cursor. A sent reply doesn't prove firmware
accepted it. Universal Control and HID counters may be unavailable, and
the helper cannot see the other Macs' screens or detect every hidden cursor.

## Data handling

The app retains text in one bounded, uniquely owned mutable Swift-core buffer;
`memset_s` clears its full capacity after use and on failure. Outgoing frames
are separately owned 64-byte buffers, cleared after each send. UI state and
errors contain fixed operational messages, not payloads. No content is displayed,
logged, written to a temporary file or kept as history.

A fresh validated request launches the bundled short-lived Swift/AppKit reader
once. The result pipe is bounded to 1028 bytes including an overflow sentinel;
the native read has a two-second budget. The response deadline is 2.5 seconds
from receiving REQUEST, with 250 ms heartbeats while the child runs. The source has a three-second response deadline from admitting the trigger;
the destination has a separate three-second assembly deadline from admission.
A destination-originated PULL also expires after three seconds if no grant arrives. Failure never produces END or a
partial application “paste.” A response is typed only after the destination's full validation
and actual shortcut release, at about 100 characters/sec.

AppKit can materialize a larger immutable NSString before translation; the
accepted/transmitted limit is 1024 bytes after conversion, not a bound on OS-owned clipboard
storage. Native mutable buffers are cleared on normal exit. A killed child
relies on OS reclamation. Both processes disable core dumps, and child stderr is
discarded. OS/runtime copies, pipe/serial buffers, swap and OS diagnostics cannot
be securely erased by this app. The wire's CRC/session checks are not
cryptographic authentication against a malicious source Mac.

## Offline checks and visual preview

```sh
python3 scripts/build_clipboard_app.py --test-only
```

This runs a framework-free Swift test executable, so full Xcode/XCTest is not
needed. It exercises production framing, identity parsing, actual POSIX I/O over
Unix socket pairs, native process bounds with explicit fixtures, session freshness,
cancellation, Pause/Resume cleanup, USB metadata filtering, wrong/duplicate board
selection, port migration, contention, configuration mode, bounded retry backoff
and reset, sleep/wake races, display readiness, expired sessions and fake
login services. CLI tests run the debug executable against a private temporary
Unix socket and hold fake serial reads and handshakes open to check completion.
The test environment must allow binding local Unix sockets. No test connects
to an installed app. Real ownership lookups use an owned temporary
file; transport I/O uses Unix socket pairs. Discovery tests inject metadata and
never enumerate or open live serial hardware.
No test opens `/dev/cu.*`, invokes `--read-current` or calls ServiceManagement
registration. The older Python helper is a development protocol reference and
additional fixture oracle, not a runtime component of the shipping app.

After the offline checks, preview the native menu and settings with the debug executable.

```sh
build/clipboard-swift/debug/DeskHopClipboard --ui-fixture
```

Fixture mode uses in-memory settings, a fake login service and simulated
connection state. It creates no connection controller or pasteboard reader.
Connect/Pause and Launch at login can be exercised without devices, clipboard
reads, preferences writes or login-item registration. Quit closes the preview.
Actual login registration, Gatekeeper on a distribution build, macOS 13/Intel
execution and physical serial/clipboard acceptance remain separate manual tests.

For discovery acceptance after installing the new build: verify the saved board
reconnects after unplug/replug on another hub port; temporarily enter/leave
configuration mode; hold either tty alias in a diagnostic tool and confirm the
helper waits without sending data; and verify Pause stays paused through replug
and app relaunch. Check that an unrelated USB modem is never opened. These steps
do not require a clipboard shortcut or a real clipboard transfer. They have not
been performed by the offline harness.
