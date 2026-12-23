# Diagnostic console: incremental hardware validation

## Edge calibration (introduced in v0.139)

`edge left` and `edge right` are opt-in motion recordings, not passive status
queries. For five seconds A keeps automatic edge crossings local while
streaming trackball samples. The helper must release the serial port first.
The recorded crossing flag describes the original crossing opportunity.
Use the [guided capture and offline replay tools](testing/edge-calibration.md)
for labeled trials. The updater recognizes this help text but cannot send
either command through its read-only diagnostics interface.

## Retained watchdog record (v0.120 deployed)

`crash` is local and read-only. It returns the current board UID/boot, raw
watchdog reset reason and a sealed, fixed-size record from the previous boot.
Only validated fields are exposed. Cold boots and invalid retained data yield
an empty previous record. `scripts/clipboard_rig/crash.py` decodes the response.

The record contains each core's last task address/detail, first detected
deadline or stopped-core-1 cause, and a bounded UART/DMA register snapshot.
Task addresses must be resolved against the ELF for the recorded build, not
the newest source. No clipboard bytes, heap allocations, flash writes or locks
are involved. The recorder adds exactly 384 static bytes, retaining the 16 KiB
runtime floor and both 2 KiB stacks. It observes firmware-lock and RX-cleanup
phases; runtime/history locks and HardFault registers are not yet instrumented.
A stopped core 0 can preserve breadcrumbs without a terminal snapshot.

Native sanitizer, real scheduler/watchdog, and real TinyUSB readout checks pass.
Physical SRAM retention passed all three paired deadline-expiry cycles, with
records bound to the exact preceding boots/images. See the
[v0.120 acceptance record](testing/recorder-v120.md). Deliberate core-hang and
original clipboard-fault recovery remain unverified.

## Local failsafe deadline (v0.119 deployed)

Before a controlled test, `failsafe arm 30` arms a one-shot reboot deadline on
the USB-connected Pico. Durations are integer seconds from 5 through 300.
`failsafe status` reports the local board UID, boot ID, arm token, state and
remaining milliseconds. Cancel with `failsafe cancel <boot>:<token>`, using the
returned 16 lowercase hex boot digits and 8 lowercase hex token digits.
Commands apply to one physical board. Arm and verify both local USB connections
before relying on recovery of both Picos; the UART link is not the recovery path.

Disconnect, USB reset, helper traffic and repeated arm commands do not cancel
or renew an active deadline. After expiry it cannot be cancelled or rearmed
until the chip reboots. Reboot starts disarmed. The normal hardware watchdog
remains enabled after cancellation; while armed it also runs during debugger
halts. Disarm before deliberate SWD postmortem work.

Arming is rejected while firmware transfer, maintenance, configuration mode or
a reboot is active. While armed, firmware transfers, flash settings writes and
bootloader/config-mode entry are rejected. The existing 500 ms watchdog's sole
refresh path checks the deadline without locks or diagnostic/USB dependencies.
This can reset live-but-stalled firmware as well as halted cores, but is not a
power cycle of an external keyboard, mouse or USB hub.

The Python console client exposes explicit `failsafe('arm', seconds=30)`,
`failsafe('status')` and `failsafe('cancel', boot=..., token=...)` operations.
The ordinary diagnostic `command()` method remains read-only. After a lost arm
reply, assume the deadline may be active and resolve with status or verified
reboot; never blindly retry or start the test without both acknowledgements.

Both physical boards passed cancellation and 20 deadline/re-enumeration cycles
with both serial sessions closed. Each cycle verified new boot IDs, progressing
cores, peer communication and cleared arms. Controlled hardware core hangs and
recovery from the original clipboard failure remain unverified. See the
[v0.119 evidence record](testing/failsafe-v119.md).

## Local link snapshot (v0.118 deployed; both local consoles checked)

`link` reads the USB-connected board only. `link watch` prints one fresh line
per second for up to 60 seconds, without peer queries or clipboard requests.
Ctrl-C stops the watch; disconnect also cancels it. Other input is ignored
during watch. USB backpressure never queues a catch-up burst or blocks HID
tasks. It is intended for `screen` on a Mac where installing/running a helper
or copying a diagnostic log is not possible. Example (illustrative values):

```text
B 0.118 C=0/0 U=90/0/3 D=03/11/51 R=512/0 P=0/0
```

The user can transcribe just this line. `C` contains each core's checkpoint age
in milliseconds (`4294967295` means unavailable). `U` contains UART flags,
receive-error flags, and DMA-enable bits in hexadecimal. `D` contains RX,
reload and TX DMA observations, each a hexadecimal bitmask: enable `01`, busy
`02`, any bus error `04`, abort pending `08`, remaining count zero `10`, DREQ
credits nonzero `20`, reload count zero `40`. `R` contains RX remaining count
and DREQ credits in decimal. `P` contains receive-cleanup phase before/after
the register reads: idle `0`, stopping reload channel `1`, stopping RX `2`,
clearing consumed bytes `3`, restarting `4`.

These are sequential observations, not an atomic snapshot or a health verdict.
Changing RX counts alone do not prove delivery to a host; zero UART errors do
not prove a working link. Repeat an unusual snapshot. The read path neither
reads UART data/FIFO payloads nor clears errors, aborts DMA, takes the firmware
lock, or sends a peer request. Phase markers add only aligned word stores to
the existing cleanup path. No clipboard text, text length, content CRC,
request identifiers or HID payload enters this output. This command cannot
respond when the local USB/console core is itself unavailable.

For Benji's current B port, use `screen /dev/cu.usbmodem1203 115200` after
deployment, then type `link`. B's baseline and one successful A-to-B clipboard
trial are recorded in [the deployment record](testing/clipboard-deployment.md).
For a future diagnostic trial, start `link watch` before the shortcut so a
DeskHop keyboard failure does not prevent observing B. Do not power-cycle a
failed board until its available short diagnostic line has been recorded.
This is diagnostic instrumentation, not a fix for the v0.117 input-loss incident.

The agreed approach is six small firmware releases, with a hardware check after
each. Keep both RP2040 cores and their existing responsibilities. Diagnostics
use fixed memory and bounded work; input paths never format text or wait for a
terminal. The diagnostic commands remain read-only. The separately authorized
v0.104 release adds an explicitly disruptive `bootloader A|B` maintenance
command; it is not part of the original six-slice diagnostics rollout.

## Release sequence

Before the peer-status slice, v0.96 added a small maintenance prerequisite after
the Mac storage-service panic: routine A/B bootloader shortcuts enter PICOBOOT
without a USB disk. It adds no console commands. Pico A's deployment and its
physical disk-free enumeration check passed; the record is in
[maintenance-v096.md](testing/maintenance-v096.md).

1. **Serial identity (v0.95, deployed):** normal-mode USB CDC, `help`, and
   `status` with local identity, executing version, boot metadata CRC, random
   boot-session ID, and uptime. Check terminal discovery, reconnect, slow readers,
   and keyboard/mouse operation.
2. **Peer status (v0.97, deployed and input checked):** extend `status`
   to query both boards by default through request-correlated UART replies.
   Print local information immediately; report
   unavailable/unsupported peers explicitly. Check actual A/B identities and
   fresh uptimes from one terminal.
3. **Local history (v0.98 deployed and input checked):** a small fixed RAM ring, initially 64 compact records for
   boot, output selection, USB attach/detach, and errors. Add `history [count]`.
   Check recognizable interactions, wraparound, and slow readers.
4. **Peer history (v0.99 deployed and input checked):** `history` collects both boards by default in bounded chunks.
   Interleave records in one list; every row includes the originating board and
   its sequence number. Align times to a common query reference, preserve each
   board's sequence order, and disclose approximate cross-board timing. Report
   overwrites/gaps; the requested count is per board. Exact clock synchronization
   and optional board filters are deferred.
5. **Update/boot observations (v0.100 deployed and input checked):** record receiving, validation, reboot pending,
   and new executing-build observations separately. Require new boot sessions
   after an observed update, then increasing uptime and progress on both cores.
6. **Image assurance (v0.101 deployed and input checked):** `verify <build> <crc32>` checks both
   boards by default against the expected artifact. Each query freshly scans
   the complete 262,144-byte firmware slot, including metadata and padding.
   Results distinguish PASS, FAIL, and UNVERIFIED with reasons; scans that
   overlap an update cannot pass. There is no cached verification result.

Additional events and counters follow troubleshooting needs discovered during
these sessions. Histories are volatile across reboot. No peer/history/verification
commands are advertised before their implementation exists.

Starting in v0.131, `board=A ... event=bootloader_hotkey target=B` means A
accepted a keyboard request for B's disk-free bootloader. It does not confirm
transmission, peer acceptance or ROM entry. The source board records the
target letter, not the pressed keys. A local request resets that same board,
so its event cannot be recovered from the RAM ring after the reset.

## Serial maintenance (v0.104 deployed, physical command acceptance pending)

The `codex/serial-bootloader` branch implements these exact, case-sensitive
commands in normal and configuration modes:

```text
bootloader A
bootloader B
```

A/B are physical board roles, independent of output focus or which console is
open. There is no implicit target or `both` variant. Extra arguments, lowercase
targets, malformed input, and trailing spaces are rejected. **This interrupts
normal operation of the selected board.** Both boards now run v0.104, with fresh
full-slot scans and core progress verified, and Benji confirmed normal input and
switching work. The deployment used the existing
keyboard bootloader shortcut; the new serial bootloader commands were not sent
and their physical behavior still needs separate acceptance. Deployment evidence
is preserved in [the runbook](../BENJI_DESKHOP_RUNBOOK.md) and
[v0.104 record](testing/serial-bootloader-v104.md).

The operation enters the selected Pico's disk-free ROM USB bootloader, disabling
the ROM mass-storage interface with mask `1` and retaining PICOBOOT. It neither
writes flash nor uploads a file. Use picotool separately on the Mac connected to
the target's computer-facing USB cable, identify its physical UID, and follow
the existing firmware/settings backup, upload, readback, and normal-reboot
procedure. A remote command does not tunnel PICOBOOT or a firmware upload across
UART. For the ordinary update workflow, enter A, flash and verify A, reboot it,
then observe and independently verify B's compatible automatic update.

The local response is framed `BEGIN bootloader` / `END bootloader` and says
`result=accepted scope=local` with
`action=enter_disk_free_usb_rom_after_reply`. The terminal must remain open and
read the response. Core 0 waits for actual CDC IN completion, including a final
one-byte newline fence after TinyUSB's possible zero-length packet, before
authorizing entry. It additionally waits for UART queue, DMA, and FIFO/shifter
drain. A full software FIFO is not mistaken for host delivery; the callback
only records completion, and a later core-0 task performs the transition.

For a remote target, UART types 49/50 carry a dedicated versioned request/ACK
inside the existing protected UART-v1 frame. The eight-byte payload encodes
version, physical target/ACK status, a 32-bit request token, and a 16-bit
originating boot-session tag. Core 1 only copies messages into a bounded
eight-entry queue; core 0 owns maintenance state. Correlation rejects wrong
tokens, roles, and session tags. This is operational correlation, not
authentication. The target admits a safe request, queues its ACK, and waits for
that ACK to actually pass UART dequeue and for queue/DMA/UART drain before ROM
entry. No ACK or request retransmission is performed.

Response meanings:

| Result | Meaning |
| --- | --- |
| `accepted`, `peer_admitted_not_boot_proof` | The remote target accepted the request. It may still abort during drain; independently observe its USB ROM enumeration. |
| `rejected`, `busy` / `update_active` / `reboot_pending` | Local admission was refused. `peer_`-prefixed reasons report a matching negative peer ACK. |
| `not_sent`, `queue_timeout` | The request was never admitted to the local UART queue. |
| `unconfirmed`, `peer_timeout_or_unsupported` | No timely matching reply; target state is unknown, including an older peer that ignores the command. |
| `cancelled` | A local operation, or a remote operation not yet admitted to UART, was abandoned. A stalled local USB reply uses `usb_reply_timeout`. |

Admission to the UART queue and servicing an incoming queued request are bounded
to 250 ms. Once admitted, the initiator waits at most three seconds for the peer
ACK. The accepting target allows one second for ACK wire drain. Local maintenance
has a three-second overall deadline; the console cancels a stalled local reply
after two seconds and has a four-second fallback for remote completion. No
maintenance wait arms the watchdog or spins on a full queue. USB backpressure
can delay when an outcome is visible to the terminal. Ctrl-C edits/cancels an
unsubmitted command line; it is not an in-flight transaction cancellation command.

DTR close/unmount cancels local authorization and discards pending console state.
Canceled or expired maintenance packets are discarded at UART dequeue so a full
queue cannot release them long after cancellation. A request already transmitted
cannot be recalled: terminal close or an unconfirmed timeout is **not proof the
target stayed running**. Inspect the target before retrying. Likewise, a remote
ACK proves admission only, not ROM execution, upload, or firmware integrity.

Both initiating and executing boards reject an active update, a dirty running
image, an existing maintenance/config-bootloader reservation, or a pending reboot.
Successful maintenance reserves the clean image under the updater lock, blocking
new USB UF2 claims, UART pulls, firmware byte serving, and conflicting maintenance
reboot paths until completion/cancellation. A board that recently served an
accepted firmware word request refuses maintenance for three seconds. This
source-side holdoff is conservative recent activity evidence, **not a peer-health
proof**: a dirty peer that has been paused/offline longer can still exist.

v0.103 ignores the new remote message types; there is deliberately no fallback
to its legacy immediate-reset `FIRMWARE_UPGRADE_MSG`. The initial v0.104 deployment
used an existing bootloader method. The UART-v1 framing and firmware-update
protocol remain compatible for subsequent automatic propagation. No saved-config
format, QMK mapping, resident Mac helper, or macOS permission change is required.

The real TinyUSB harness tests the production parser, response framing, DTR/reset
cancellation, endpoint completion, ZLP/newline ordering, and HID progress while
CDC is blocked. Its maintenance API is a contract double; the paired simulator
exercises the actual maintenance state machine, queues, protected UART, and ROM
reset double. These are complementary hardware-free boundaries, not proof of
physical USB/UART timing or a completed hardware rollout.

## Image assurance slice (v0.101 deployed and input checked)

The unpublished v0.108 repair defers transient post-scan lock contention instead
of permanently latching `UNVERIFIED busy`. Freshness checks remain nonblocking
and bounded by the original three-second scan/peer and 3.5-second console
deadlines. Image changes and active updates still invalidate the result; remote
rows still describe their scan snapshots, not continuous verification leases.
See [the repair record](testing/verification-contention-v108.md) for tests and
the deployment boundary; the running devices are still on v0.106.

`verify 0.101 <eight-hex-digit-full-slot-crc>` adds one command. Its two board
results include executing identity, scan interval, coverage, fresh CRC, metadata,
and core progress. PASS requires both image/build matches and both cores advancing
during each scan. The checksum supplied here covers the full binary; it differs
from the payload-only checksum shown by `status` as `image_crc_at_boot`.

The [deployment record](testing/verification-v101.md) describes exact verdicts,
work bounds, and the physical results. Pico A's disk-free flash passed full
readback, unchanged-settings, and Mac USB/media checks. A live 44-status capture
observed B receiving target v0.101, reaching reboot pending, starting a new boot
session, and advancing both core counters to `update=confirmed`.

At that deployment, both boards executed v0.101. A subsequent 5.537-second serial check passed
five statuses, two combined histories, and fresh PASS/FAIL/PASS image scans using
the correct/wrong/correct full-slot CRC. The correct command is
`verify 0.101 2db89640`; the separate boot metadata CRC is `be404f8f`.
A has an independent external readback; B's full-slot CRC came from its own
firmware scanner. A result describes its scan interval. Benji confirmed
"Everything works" after typing, trackball/buttons, and Layer 3 S switching to
the other Mac and back.

## Update observations slice (v0.100 previously deployed and input checked)

`status` now includes both cores' diagnostic checkpoints and updater phase,
source, byte progress, target, and attempt. Fresh peer queries distinguish first
contact from a new boot and compare both core counters. RAM history records
sparse update milestones and peer observations. The [deployment record](testing/update-observations-v100.md)
describes the exact evidence required for target-version confirmation, legacy
protocol support, limits, and the physical flash/readback/serial results. Both boards reported
v0.100 with advancing core checkpoints; A's history captured B's old v0.99 boot,
new v0.100 boot, and later progress. Benji confirmed "Everything works" after the input and switch-and-back check
on both Macs. Observations are
query-driven and volatile; the first v0.99-to-v0.100 rollout cannot prove the
whole update retrospectively. Image integrity was the following slice.

## Wired edge rejections (v0.142)

No capture command is needed. Before rebooting, pause the Clipboard helper,
read `history 64` from the normal serial console, then close the terminal
and resume the helper. Each Pico retains its latest 64 events in RAM.
Read the interleaved history for both boards. For example:

```text
board=B seq=90 uptime_ms=240000 age_ms=150 event=edge_rejected output=B direction=left reason=zoom debt=4 overscroll=0 zoom_in=-1
```

`board` made the decision; `output` was selected at the time. They can
differ when the input source computes the crossing for a remote output.
The example is an attempted return from B to A; B still estimates four
wheel units of zoom. The sign of `zoom_in` is the learned raw wheel
direction (0 means unknown). `overscroll` counts units past the inferred
baseline. None of these fields report the actual macOS magnification.

| Reason | What prevented the hop |
| --- | --- |
| `threshold` | A report extended past the edge but did not exceed the configured jump threshold. |
| `calibration` | A timed edge trial intentionally held the crossing. |
| `zoom_scroll` | Motion arrived in the same report as a zoom gesture. |
| `recovery` | The first rightward recovery report after helper loss must stay on A. |
| `switch_lock`, `gaming` | Explicit switch lock or gaming mode. |
| `pointer_return` | Universal Control return tracking was still active. |
| `zoom_pending` | The mouse-side Pico is waiting for the zoom state from the selected output's Pico. |
| `zoom_quiet` | Zoom-out passed the exit margin but the quiet timer hasn't expired. |
| `zoom` | Zoom assist still considers this output zoomed, including insufficient overscroll. |
| `buttons` | At least one local or mirrored mouse button was held. |

Only the first applicable blocker is reported per motion report. A
continuous push keeps one sample per reason; a 500 ms gap in rejected
pushes, a selection change or a different direction starts a new group.
Landing exactly on an edge, moving between local desktops and pushing
against a non-wired outer edge are not rejected hops. Absence of an event
does not prove the pointer on the Mac never hit an edge: relative motion
and trackpads can move it independently of the Pico's logical position.
Successful selections still use `output_local` and `output_peer`. No raw
input, pointer positions or clipboard text are added to history.

## Peer history slice (v0.99 deployed and input checked)

`history [count]` now collects both boards into one list.
Each row names its originating board and sequence; the requested count is per
board. Fixed snapshots merge by approximate age while preserving each board's
event order. A missing peer still permits local history. Capturing continues
under serial backpressure, and peer replies remain available while the local
terminal is paused. See the [deployment record](testing/peer-history-v099.md)
for the format, clock limitations, protocol, work bounds, and validation.

Pico A was flashed through disk-free PICOBOOT and reboot requested at
2026-09-15 00:09:48 UTC (September 14 locally). All 262,144 firmware bytes
matched an independent readback, and all 4,096 saved-configuration bytes were
unchanged. Only the vendor bootloader interface appeared; Mac checks found five
active, nonbusy media clients before and after, with no RP2 boot object after
reboot. Seven status snapshots confirmed both boards executing `0.99`, boot
CRC metadata `ce70e3d6`, stable distinct sessions, and increasing uptimes.

Four successful combined-history responses preserved the same five A records
and three B records across terminal reopen, with no gaps or overwrites. These
were boot, PC USB mount, and peripheral HID enumeration events; B's later boot
placed its events after A's in these particular responses. This establishes
live peer history retrieval, without independently verifying B's flash.
Benji confirmed "Everything works" after the requested typing, trackball/buttons,
and Layer 3 S switch-and-back check on both Macs. Replugging was not separately
reported. A subsequent `history 16` capture returned 13 A and 11 B records,
including eight output changes per board, with both directions and both local
and peer events on each. These physical rows interleaved without gaps or
overwrites. Their approximate ages do not establish cross-board causality or
identify the particular input action responsible for every transition.

## Local history slice (introduced and input checked in v0.98)

In v0.98, `history [count]` reads the connected board's recent RAM events, with a default
of 16 and a maximum of 64. Every event and gap row names its board. The command
header identifies the local scope and boot session; peer retrieval is the next
slice. A fixed sequence window and per-record reads let producers continue
while the terminal drains. Overwritten records are reported as gaps. The
[deployment record](testing/history-v098.md) describes event meanings, short
critical sections, limits, and interactive acceptance.

Pico A was flashed through disk-free PICOBOOT at 21:28 UTC on 2026-09-14.
All 262,144 firmware bytes matched an independent readback and all 4,096 saved
settings bytes were unchanged. Mac checks found no mass-storage interface
during maintenance and no retained RP2 object after reboot; five media clients
were active and not busy before and after. All seven serial status checks
confirmed both boards executing `0.98` with boot CRC metadata `4e15626f`,
stable distinct sessions, and increasing uptime. This confirms B's executing
identity, without an independent B flash readback or flash-integrity check.

Four local history reads returned the same six A-tagged records across terminal
reopen: boot, PC-facing USB mount, three peripheral HID interfaces, and an
accepted peer output change from A to B. The standard macOS `screen` terminal
also passed help, history, and two-board status. Benji confirmed "looks good"
after the requested input/switch/history check. The assistant did not capture
those later history rows independently. Peer history
retrieval is not implemented in this slice.

## Peer status slice (introduced in v0.97)

`status` now queries both boards by default. It opens one response frame and
prints the connected board immediately. A successful peer reply adds a second
`board=` block with that board's own identity, executing build, boot session,
boot metadata CRC, and uptime. For example:

```text
deskhop> status
BEGIN status
board=A
board_id=<A's physical flash UID>
build=0.97
image_crc_at_boot=<A's boot metadata>
boot_session=<A's session>
uptime_ms=<A's sampled uptime>

board=B
board_id=<B's physical flash UID>
build=0.97
image_crc_at_boot=<B's boot metadata>
boot_session=<B's session>
uptime_ms=<B's sampled uptime>
peer=ok
verification=not_implemented
END status
deskhop>
```

The placeholders illustrate the format introduced in v0.97. Its 2026-09-14
deployment confirmed both boards executing that version, as recorded below;
the later deployment observations are recorded above. With a terminal
on B, B prints first. Builds may differ during propagation. The peer snapshot
is taken when it accepts the request; the local snapshot is taken when the
command is processed. Their uptimes have independent boot origins and are not
timestamps on a shared clock.

An absent, old, or silent peer produces `peer=timeout_or_unsupported` without a
fabricated board block. A malformed matching reply produces `peer=invalid`;
an occupied request queue produces `peer=busy`. The frame still ends normally.
Each status uses a new token; closing/reopening the terminal discards that
terminal's partial output, and late replies cannot complete a later query.
No extra `both` command variant or board filter is needed.

Core 0 formats the console and communicates with core 1 through one-entry SDK
request/result queues. Core 1 owns all protocol state and services the new
task at 1 kHz. It emits at most one diagnostic UART packet per millisecond,
using a nonblocking enqueue. Each peer request has a 500 ms lifetime, including
time waiting in the cross-core request queue. A 600 ms console fallback avoids
waiting forever for a result; USB backpressure can still delay when text is
actually delivered. Commands queued by the terminal wait until the current
response finishes. There are no automatic retries after a request is queued.

The server accepts at most one new request per 200 ms and captures a fixed
snapshot for the entire reply. The client waits 200 ms after completion before
starting a queued query, so fast consecutive status commands remain valid.
The server transfer also expires after 500 ms if its TX queue cannot progress.
The peer service remains available when the local USB console is disabled.

UART types 36/37 carry a request token and 13 three-byte response chunks. The
39-byte snapshot encodes fields explicitly in little endian, with a protocol
version, board role, CRC32 over the first 34 bytes, and zero padding. Chunk
indices, duplicate consistency, role, token, padding, and CRC are checked before
accepting a result. This CRC protects diagnostic transport; it is not the flash
integrity check still planned for the later `verify` slice.

Pico A was flashed at 21:03 UTC on 2026-09-14 through the verified v0.96
PICOBOOT-only entry. All 262,144 firmware bytes matched an independent readback;
all 4,096 saved-configuration bytes were unchanged. The Mac's post-reboot check
found no retained RP2 object or inactive/busy media client. The first status
returned A immediately with an explicit peer timeout; a later query returned B.
Six subsequent status snapshots all returned `peer=ok`, both executing build
0.97, stable distinct sessions, increasing uptimes, and boot metadata CRC
`9a2b3827`. A's UID is `E6654854574C3E30`; B's is `E6654854577F2330`.

The physical serial check also passed fragmented and queued commands, a brief
application read pause, and terminal close/reopen. These observations confirm
B's executing identity and boot metadata, without an independent B flash
readback or flash-integrity check. Benji confirmed the ordinary input/switching
check on both Macs: "Working great. No replug needed." The terminal open/closed
phases were not separately reported. That accepted release preceded the v0.98
local-history deployment above. See the [v0.97 deployment record](testing/peer-status-v097.md) for
the sessions, evidence, and remaining checks.

## Console use and first-slice interpretation

The default firmware enables `DH_CONSOLE`, independently of `DH_DEBUG`. The
normal USB device retains its VID/PID, serial number, and HID report interfaces,
and adds a CDC ACM serial function. Configuration mode also includes the console.
The device descriptor advertises the composite IAD class for the CDC function.
macOS enumeration passed in the deployed releases. The v0.97 interactive
input and switching check passed with no replug needed.

On macOS, find the new `/dev/cu.usbmodem*` device and open it with the existing
terminal program (replace the example path with the discovered one):

```sh
ls /dev/cu.usbmodem*
screen /dev/cu.usbmodemEXAMPLE 115200
```

Use a terminal that asserts DTR, with local echo disabled (the firmware echoes).
The CDC line rate does not change the board-to-board UART baud rate.
`Ctrl-A`, then `K`, then `Y` exits `screen`. Closing the terminal does not reset
the Pico. USB suspend/resume or closing/reopening starts a fresh console session.

The first, local-only v0.95 release produced the following format; v0.97 uses
the two-board status shown above.

```text
deskhop> help
deskhop> status
BEGIN status
board=A
board_id=<physical flash UID>
build=0.95
image_crc_at_boot=<eight hex digits>
boot_session=<sixteen hex digits>
uptime_ms=<milliseconds since boot>
peer=not_implemented
verification=not_implemented
END status
deskhop>
```

The version is compiled into the executing code; UID, session, and image CRC are
captured before USB and core 1 start. The CRC is **metadata copied at boot**, not
a newly calculated checksum or evidence that either Pico has verified flash.
It is deliberately separate from the updater's version cache, which may already
describe newly written flash while the old firmware still executes in RAM.
The random 64-bit boot session is an operational identifier, not an attestation.

Commands accept CR, LF, or CRLF; Backspace/DEL edits and Ctrl-C cancels the line.
The maximum command length is 63 printable ASCII characters. Invalid/overlong
lines are discarded through a line ending, then reported; suffixes cannot become
commands. A close/unmount discards partial input and output still held by the
console/FIFO. Bytes already submitted to USB may still arrive at the host.

One core 0 task runs after input/UART tasks, at most once per millisecond. Each
invocation reads at most 32 bytes, completes at most one command, and writes at
most 64 bytes to TinyUSB. A fixed 1,280-byte response buffer applies backpressure when
the host stops reading. There is no USB wait loop or recursive `tud_task()` call.
Debug printf output is suppressed while the console owns CDC. The legacy debug
bootloader command requires `DH_DEBUG=ON`, `DH_CONSOLE=OFF`, and
`DH_DEBUG_CDC_FLASH=ON`; it remains absent from the production console. The
v0.104 `bootloader A|B` command above is a separate guarded maintenance path,
not an alias for that debug-only reset.

## Hardware acceptance for the first slice

After native regressions and an ARM build pass, flash Pico A with the higher
version and let peer propagation settle. Record the artifact hashes, direct
firmware/config readback, and observed device identity using the existing runbook
procedure. Then:

1. Find the serial device and run `help` and `status`.
2. Query repeatedly: boot session stays fixed and uptime increases.
3. Close/reopen: partial commands disappear and boot identity remains unchanged.
4. Type and move the mouse on both outputs while requesting status; pause reading
   and check that keyboard, buttons, pointer motion, and switching still work.
5. Once updates have settled, perform the existing coordinated reboot gesture;
   reconnect and confirm a new session with low uptime.

The first slice can inspect B through B's own host serial port; querying B from
A's terminal starts in slice 2. An A-only status or readback never verifies B.

## Automated coverage

The real TinyUSB device harness exercises the CDC descriptors and class/control
requests along with the production parser, serial buffers, and HID endpoints.
The paired simulator retains its modeled USB boundary with CDC disabled: the
new console task is inert there, representing operation without a terminal.
It extracts task grouping and names from production tables so the additional
core 0 task does not shift the meaning of core 1 regression steps or older
baseline comparisons. Actual host drivers, USB bus timing, and perceived input
smoothness remain hardware checks.


## Short retained report for a screen session (v0.128)

`crash brief` prints at most two short lines from the same startup-validated,
immutable previous-boot record as `crash`. It does not inspect live registers,
query the peer, take firmware locks, arm timers or modify retained evidence.
An illustrative report is:

```
B 0.128 prev=0.128 reset=1 why=deadline P=2/2 U=197/0/3
I=12345678 T=20001201/100,20004501/402 D=2b/11/11 R=17/2
```

`prev` is the recorded firmware build; `reset` is the watchdog reason in hex.
`why` is `deadline`, `core1_stale`, or `unknown` if no complete terminal snapshot
survived. `P`, `U`, `D` and the second-line `R` have the same meanings and numeric
bases as `link`, but describe the retained failure snapshot. `I` is the previous
boot's metadata CRC in hex. `T` gives core 0 then core 1's most recent sealed
task address/detail in hex; `-` means no valid breadcrumb. Missing terminal
fields are `?`, never synthetic zeroes. A cold boot prints `prev=none` and no
stale details.

Transcribe the first line initially. The second line allows task addresses to
be resolved against the frozen ELF matching both `prev` and `I`; do not use a
newer image's symbols. This summary is for human triage. The full `crash` record
still carries complete boot identities, seals and DMA registers for machine
verification. SRAM evidence is lost on power removal, so read it after watchdog
recovery before unplugging B or power-cycling it.
