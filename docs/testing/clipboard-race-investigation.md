# L3-V intermittent failure: autonomous investigation plan

Date: 2026-09-18. Baseline source: `aac26f0`; deployed firmware: v0.128.
Latest update, 2026-09-19: the user reported another paste crash on the original
Mac B. A is live, B peer requests time out, and A's UART has framing/break
flags. The complete A event ring was captured before any recovery action.
The user subsequently confirmed `RP2 Boot` present and DeskHop absent on Mac B:
B is in ROM bootloader mode. Adjacent L3-B enters that mode, but the initiating
event was not logged. Armed failsafes block that shortcut as well as providing
recovery. See the
[incident evidence](original-host-failure-v128.md). Earlier passing trials below
do not establish that this remaining failure is fixed.

Status: recovery deadline deployed; cancellation and 20 disconnected-controller
deadline/re-enumeration cycles passed on both physical boards;
the retained recorder passed three paired deadline recoveries. The HID probe
and fixture-only helper have hardware-free tests; privileged HID capture,
OS HID capture remains deferred. Serial UART tests, sticky clipboard capture
and neutral USB submissions now provide autonomous fixture testing without
Input Monitoring. The investigation proved a stale pre-lock timestamp race
(v0.124 fix), modeled sustained receive-ring overrun (v0.126 data pacing), and
DONE overwriting a partial heartbeat (v0.127 fix). Each has an old-code witness
and fixed-code regression. v0.126 passed six long transfers plus eight no-op
cases, each with both independent recoveries; v0.127 passed six long transfers and two absent-helper cases, with all sixteen
independent recoveries. Full fast validation and both image checks passed.
The permanent helper is restored; test capture and timers are off.
v0.128 adds a short retained crash report, verified on both boards before and
after a paired watchdog recovery. Both firmware CRC checks passed; the normal
helper expects v0.128. See [report/deployment evidence](crash-brief-v128.md),
including the preserved updater startup-response failure and separate read-only
verification. B is now back on Mac B. The first guarded manual trial produced
five user-reported successful pastes with ordinary input responsive. Both boards
rebooted; A's exact retained deadline record is verified, and B's transcribed
short report also says deadline. The user confirmed extra/rapid presses,
consistent with the input cancellations in the partial event rings. A trial
with B's serial console closed remains. See
[original-host evidence](original-host-check.md).
See [paste evidence](paste-bench-v123.md). Neutral-report bench coverage and the
first manual original-host trial remain distinct acceptance evidence; the new
real-use recurrence requires B-local diagnostics.

The user reports frequent failures on B with occasional successful pastes.
The successful 2026-09-17 trial establishes one completed transfer, not a fix.
A race is plausible; CPU failure, a live CPU with stalled transport, USB trouble,
and a protocol cancellation must remain separate diagnoses.

The user can move both computer-facing USB cables to Mac A and has no spare
Pico or debug probe. No code may run on the work Mac B. Start with the existing
hardware; purchase decisions depend on a demonstrated observability or recovery
gap. Deployment and acceptance evidence is recorded separately for each slice.

## What we know, and what the current tests miss

* During the earlier failure A stayed responsive, B stopped answering peer
  queries, and the request timed out before a helper read. B recovered after a
  power cycle. This does not establish which B subsystem failed.
* `src/utils.c:uart_rx_erase_consumed` disables interrupts, pauses the reload
  DMA channel, aborts reload and RX, erases consumed bytes, and restarts RX.
  The vendored SDK's `dma_channel_abort` spins until BUSY clears. A brief erasure
  loop does not give that hardware wait a proven time bound.
* `tests/sim/node.c` completes aborts and reloads synchronously. It covers
  selected in-flight transfers but does not model UART FIFO occupancy, DREQ
  credits, delayed bus completion or arbitration. It cannot expose every race
  in that hardware sequence. This is the first hypothesis to investigate, not
  an identified root cause.
* Both cores also share firmware, runtime and history locks. Existing history
  and runtime queries themselves acquire locks. A useful last-failure recorder
  must not depend on those locks.
* `link` observes registers without changing them, but the console still needs
  core 0 and local USB service. Peer diagnostics additionally need the UART link.
* The 500 ms watchdog is fed by core 0 while core 1's loop timestamp is fresh.
  It does not establish successful UART/HID delivery. Debugger halt pauses it.
  The mass-storage firmware-write callback also feeds it directly; a recovery
  deadline must govern every feed path, not just the scheduled watchdog task.
* Firmware v0.118 has 16,900 bytes before queue allocation against a 16,384-byte
  linker minimum: only 516 bytes above that floor. Large trace buffers or a
  second CDC interface cannot be added casually.

## Proposed bench topology

```mermaid
flowchart LR
    C[Mac A: trial controller and HID collector] <-->|USB A: CDC and HID| A[Pico A]
    C <-->|USB B: CDC and HID| B[Pico B]
    A <-->|Existing UART and isolator| B
    K[Existing Sofle and mouse] --> A
```

The keyboard/mouse attachment in the diagram is illustrative; inventory their
actual attachment before testing. Pico roles stay unchanged when their USB
host changes. Pin physical board UIDs, not transient `/dev/cu.*` names.

Mac B is disconnected from DeskHop during the automated bench runs. Mac A
needs its own independent keyboard/trackpad: the controller must remain usable
if either Pico stops. Both Picos still exercise real USB devices, both cores,
UART, DMA, and the isolator. This changes the receiving host, USB topology,
power and ground conditions; a non-reproduction here does not clear the original
Mac B setup.

### Bench connection verified, 2026-09-18

The user has now connected B's computer-facing USB cable to this Mac. USB
inventory shows both known board UIDs. B's console independently confirmed its
identity and read-only status/link commands succeeded:

| Board | Physical UID | Current serial port | Firmware |
| --- | --- | --- | --- |
| A | `E6654854574C3E30` | `/dev/cu.usbmodem21203` | `0.118` |
| B | `E6654854577F2330` | `/dev/cu.usbmodem103` | `0.118` |

Both cores on both boards advanced between status snapshots, with unchanged
boot IDs and idle updaters. A's status was obtained through B's peer query;
the normal helper (PID 43350 at capture) retained ownership of A's serial port.
B's direct link snapshot showed no UART receive-error flags or cleanup in
progress. This is a baseline, not clipboard/HID acceptance or recovery proof.

Evidence: `build/tests/both-usb-baseline-20260918T210645Z/`, including full
available metadata history. A retained helper-missing and binding rejections,
physical-input cancellations and one deadline cancellation. Its ring had
already overwritten 55 older events. B's history began with its current boot
and contains no preceding failure record; these logs do not identify the crash
cause. No clipboard request, flash or reboot was issued. The recovery deadline
and captured HID destination were not part of that initial baseline. The later
[v0.119 deployment and recovery run](failsafe-v119.md) verified both images,
explicit cancellation and 20 automatic deadline/reconnection cycles.

## Ordered implementation slices and exit gates

### 1. Host controller and a captured HID destination

Create `scripts/clipboard_rig/` with a trial runner, a Swift HID collector, and
a profile mapping each board UID to its current USB services. Reuse updater
identity/manifest checks, but give each CDC device exactly one owner. Quit the
normal installed helper for a campaign, retaining its preferences; the runner
owns the fixture-helper session. Restore the prior running/paused state on exit.

The collector must exclusively open all keyboard, mouse and consumer-control
interfaces from the two pinned DeskHop devices and decode received reports.
It must not seize the built-in keyboard or unrelated hardware. Prove that test
reports are captured and do not reach the ordinary desktop before arming a run.
Account for Karabiner ownership and any macOS access prompt as setup gates;
neither a permission error nor a missing interface is an empty successful test.
Keep capture ownership until disarm is acknowledged, pending reports are drained
and all-up is observed; the collector owns that lifecycle, not a GUI's focus.
Apple documents exclusive access through
[`kIOHIDOptionsTypeSeizeDevice`](https://developer.apple.com/documentation/kernel/1644502-anonymous/kiohidoptionstypeseizedevice).

Start with fixture strings only. The runner supplies fixed bytes through the
real helper framing/handshake; it never calls the system clipboard. A test fails
if reports are lost, duplicated, misordered, emitted on the wrong output, or
leave a key down, even when firmware reports `done`.

**Exit gate:** identify and observe both boards locally, acquire the intended
HID interfaces, demonstrate report capture, and save a baseline artifact. No
unattended injection until the capture path is verified.

Implementation progress: `scripts/clipboard_rig/hid_capture.swift` identifies
exactly four interfaces with the pinned UIDs and refuses unrelated/built-in
input, missing/extra interfaces and unexpected report shapes. Its bounded probe
records report counts/release state without key values, and never enables
injection. Hardware-free selection and report-decoding checks pass. Physical
inventory identified both built-in input devices and granted Input Monitoring,
but exclusive open returned `kIOReturnNotPrivileged` (`0xe00002c1`). A standard
macOS administrator authorization was requested for the three-second probe;
no interface was seized in the rejected ordinary-user attempt. Evidence:
`build/tests/hid-inventory-v119.jsonl`, `build/tests/hid-probe-v119.jsonl`.
This is an OS privilege gate, not evidence of a DeskHop failure or a confirmed
Karabiner conflict. The approved administrator probe then found that its root
process lacked Input Monitoring. The user explicitly approved temporary Input
Monitoring for the signed local DeskHop Rig app. Its request-only mode opened
no devices; System Settings is awaiting Touch ID/password authentication.
The user then requested a different approach. The pending authentication was
cancelled and the DeskHop Rig switch was verified off. The next probe uses only
the two serial consoles and invalid clipboard UART frames, so it needs no HID
seizure or Input Monitoring. No Karabiner settings changed.

`scripts/clipboard_rig/fixture.py` reuses the real Python helper protocol with
named fixture bytes and checks a caller-supplied capture/recovery lease before
entry and response frames. It pins both UIDs/builds/boots and has no hardware
CLI until the capture controller is ready. Six integration tests pass, including
both directions, exact payloads, 1024/1025 boundaries, negative statuses, lost
capture during response, wrong UID and a changed peer before the first request.
Evidence: `build/tests/clipboard-rig-fixtures.log`. None of this establishes
physical report capture or reproduces the original failure yet.

### 2. Last-failure evidence and demonstrated recovery

#### 2a. Prearmed reboot deadline on each Pico

Implement this as the first firmware slice, before stress or fault injection.
The user requested a serial-controlled timeout that reboots both Picos unless
explicitly cancelled. Expose a small opt-in recovery facility in the console;
keep fault-injection commands bench-only. These are proposed commands, not
commands supported by v0.118; they are now deployed in v0.119:

```text
failsafe arm 30          # arm this physical Pico for 30 seconds
failsafe status          # board UID, boot ID, arm token, remaining time
failsafe cancel <boot>:<token>  # cancel only this boot/arm, before its deadline
```

Each Pico owns its deadline. With both USB cables on Mac A, the runner arms
each board directly and verifies both acknowledgements, identities and remaining
time before starting a trial. No arming acknowledgement means no trial; a lost
reply may still mean the board is armed, so resolve it with status or recovery.
Do not depend on A forwarding a later reboot command to an unresponsive B.
The two deadlines need not expire simultaneously. In the normal two-Mac setup,
direct arming on B can use its serial console; a future forwarded request must
still obtain B's acknowledgement before claiming both boards are protected.

Keep the existing 500 ms hardware watchdog active. Add an absolute monotonic
deadline that forbids **every** watchdog refresh after expiry, including
`src/ramdisk.c`'s firmware-write callback. Centralize that feed decision in a
small core-0-owned function: no locks, USB/UART calls, logging or allocation.
The normal core-liveness and reboot-request checks still apply. Expiry latches
irreversibly for that boot; late cancellation or another arm cannot revive it.
Validate bounded durations and wraparound handling. The RP2040 watchdog's
hardware interval is too short for a direct 30-second countdown; do not pass
30 seconds to the SDK and rely on its silently clamped interval.

If firmware stops executing, the hardware watchdog can reset it without running
the deadline check. If the loops remain alive but transport is broken, the
deadline stops feeding it and reset follows within the hardware interval plus
the feed-check scheduling bound. A trial controller crash or USB disconnect
must leave the deadline armed. Ordinary traffic, helper reconnects and status
queries never extend it. The runner cancels only after the trial's expected HID
output, all-up/drain and both-board health checks pass; it does not keep renewing
a failed trial. Cancellation disables only this deadline, never the ordinary
hardware watchdog. Reboot clears the one-shot arm so it cannot create a reboot
loop. Include boot ID and arm token in cancellation matching to reject stale
commands after reconnect or reboot.

Use the same operation through the binary bench framing while a fixture-helper
session owns CDC; never insert plaintext console commands into that stream.
Serialize arming against maintenance: reject arming during firmware/config
writes or recovery, and reject starting writes/automatic peer updates while
armed. A timed reset must not interrupt an intentional flash operation. Account
for the watchdog's existing debugger-pause setting; automatic bench recovery
must not accidentally pause with a halted core. Deliberate SWD postmortem mode
is a separate, explicitly recorded choice.

Record a small reset-cause/last-site record when feasible, but never postpone
reset for a lock, a log flush or a host response. Reuse the retained-record
budget below. After reset, require changed boot IDs, local USB re-enumeration,
progress on both cores, restored transport/input health and disarmed injection
on both boards before another trial. Reacquire all intended HID interfaces
before injecting again. Bound recovery attempts; reset acknowledgement alone
is not recovery evidence.

**Limits:** each hardware watchdog resets its own chip, including both CPU
cores and on-chip peripherals. It does not remove power from the external
keyboard, mouse or hub. Power/clock faults, watchdog corruption, a bad boot
image, or a peripheral requiring a real power cycle can still need independent
reset/power control from slice 7. This substantially reduces manual intervention
but does not establish that the current B failure is recoverable until tested.

**First exit gate:** prove expiry and explicit cancellation on each board, then
both together. Test stopped core 0, stopped core 1, live-loop transport stall,
host process exit, USB disconnect, stale/late cancellation, timer wraparound
and the update interlock. USB-disconnect recovery is verified after reconnect;
if disconnect removes power, classify it as power loss rather than evidence of
watchdog operation. Capture enough evidence to distinguish reset from continued
execution. No sustained stress campaign until these recovery tests pass.

Implementation now centralizes hardware watchdog refresh in
`kick_watchdog_task`, including the mass-storage write path. Native storage and
real TinyUSB tests cover the write/maintenance interlocks, strict console
grammar, stale/late cancellation, DTR loss and USB reset. Six paired simulator
scenarios cover each halted core on each board, both live cores with transport
and host loss, and cancellation retaining the ordinary watchdog. These are
model results, not physical reset proof. The ARM candidate preserves the 16 KiB
runtime reserve by compiling configuration validation for size; suspect UART/DMA
and HID compiler settings are unchanged. Record this code/layout change when
comparing failure rates with v0.118.

`scripts/clipboard_rig/recovery.py check --build 0.119` discovers both exact
USB UIDs, refuses occupied serial ports, and reads local health/deadline state.
Its explicit `selftest` mode tests cancellation and up to 20 independent
deadline-expiry/re-enumeration cycles after closing both serial sessions. It
does not inject HID, read a clipboard, flash firmware or send a post-failure
reboot request. It is the first hardware recovery check; controlled hardware
core stalls and retained first-failure capture remain additional gates.
The physical run completed all 20 cycles and the disconnected cancellation
control on v0.119; see [the evidence record](failsafe-v119.md).

#### 2b. Preserve evidence across recovery

The deployed v0.120 implements a 384-byte recorder with sealed two-slot
per-core task/phase breadcrumbs, firmware-lock and RX-cleanup observations, and
a first-failure UART/DMA snapshot. Core 0 latches deadline/core-1-stale causes
without locks. The local `crash` command exposes an immutable validated copy
after reboot. Cold/invalid records are discarded; partial slot writes preserve
the older commit. The decoder and optional `recovery.py --crash` checks bind
evidence to the exact preceding boot and image. Runtime/history lock sites,
HardFault registers and physical core-stall injection remain future work.

Sanitizer tests, the production scheduler/watchdog model and real TinyUSB
console tests pass. The ARM build retains both stacks and the 16 KiB runtime
floor by using size optimization for startup and cold flash/configuration
functions; UART/DMA/HID algorithms and their compiler settings are unchanged.
This layout/timing change may affect reproduction and is not a claimed fix.
Physical watchdog retention passed three paired deadline-expiry cycles with
records tied to the exact preceding boots/images. See [the acceptance record](recorder-v120.md).

Add an observation-only build first. Maintain single-writer per-core breadcrumbs
for task entry/exit, lock attempt/acquire/release, and the existing RX-cleanup
phases. Record core progress independently of the runtime/history locks. Snapshot
transport counters, DMA BUSY/EN/counts/DREQ/abort state, UART error/flag registers,
USB mount/completion counters and firmware-lock site IDs. Never read UARTDR as
part of observation; doing so would consume data.

Use an initial additional static-data budget of at most 384 bytes, subject to
the real linker map. Prefer last-site/first-failure records over a large ring.
Keep the 16 KiB heap floor and both 2 KiB stacks. Re-measure code and stack costs;
copy-to-RAM code also consumes the constrained memory. If it does not fit,
reduce/reuse diagnostic storage or move recording off target instead of lowering
the reserve.

The later binary bench controls also need a footprint gate. Replacing verbose
console formatting with host-side decoding in a bench profile is preferable to
shrinking runtime headroom. Keep the suspect transport/input code unchanged,
record any layout/feature differences, and compare with the minimal-observer
build before attributing a failure-rate change to a fix.

Add a first-failure latch and reset classification. A small explicitly retained
RAM record may survive a watchdog reset only after its linker/startup behavior
is validated. Cold power loss is not covered. Read reset reasons and any valid
previous record before startup clears them. Audit watchdog scratch ownership:
the SDK and existing reboot/config paths already use registers 4–7; do not
overwrite them. The hardware documentation describes scratch-register survival
across soft reset, not a persistent log across loss of power.
See the [RP2040 datasheet](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf),
watchdog register description.

A minimal HardFault handler records the core, PC/LR/SP and phase without locks,
formatting, allocation or flash writes. Use Cortex-M0+ facilities, not fault
registers that only exist on larger Cortex-M cores. Ordinary diagnostics contain
no clipboard payload; unrestricted RAM dumps are reserved for a proven
fixture-only bench session.

Verify the observer and recovery deliberately: stop core 1, stop core 0,
simulate a live-loop transport stall, and provoke a controlled fault in separate
armed trials. Preserve the first failure before recovery when possible without
delaying the watchdog. The prearmed deadline from 2a covers live stalls even
when diagnostic requests fail. A bounded bench supervisor may latch evidence
and request earlier recovery, but it is not required for expiry to reset the
board. Keep this recovery policy separate from the behavior being investigated.

**Exit gate:** the runner distinguishes these failures, retains their evidence,
and completes 20 capture/recover/re-enumerate cycles without intervention. If a
failure leaves USB silent and the watchdog does not return the board, stop and
escalate to slice 7. A USB reset is not a guaranteed power cycle.

### 3. Bench-only triggers through the production input path

Add `DH_TEST_RIG`, default OFF, with an explicit capability handshake and
short-lived arming lease. Normal builds must reject its commands. Test firmware
must be unmistakably identified and must not automatically propagate to a
normal peer through the firmware updater.

Use the existing CDC transport rather than adding another interface: a bounded
bench protocol carries scheduling/observation operations alongside the runner's
fixture-helper frames. Each port has one parser/owner; never mix plaintext
console commands into an active binary clipboard session. The existing vendor
HID API is configuration-mode-only, so it cannot simply serve as the control
path for normal clipboard tests.

Schedule full keyboard down/up reports into the production HID decoding/input
entry point on its owning core, using a reserved test interface and a bounded
cross-core mailbox. Exercise bare F23, hold/release, F24 output switching,
modifiers and cancellation. Do not write clipboard state fields or call a
synthetic “paste succeeded” shortcut. Control the physical input source role
independently of the selected output and source-helper role.

Injection executes from the owning scheduler context, never reentrantly inside
a USB callback or while holding the firmware lock. Host timing selects a test;
device-side timers/counters select the exact injection point. Emit any required
all-up, clear virtual input state and disarm after a lease expiry, disconnect,
reboot or controller failure.
This input-injection lease is distinct from the recovery deadline in 2a:
disconnect ends injection but leaves the reboot deadline armed.
On re-enumeration the board starts disarmed and waits until the HID collector
has reacquired every interface. This synthetic ingress bypasses physical
PIO-USB/keyboard transport; label that limitation in every result.

**Exit gate:** one command performs 100 fixture transfers and checks the actual
received HID sequence, in both directions, without manual key presses. Include
missing-helper no-ops and a controller-disconnect drill that ends injection.

### 4. Reproduce and classify before changing the algorithm

Run the current algorithm with observation only, then add one controlled change
per experiment. Keep the original optimization levels and clocks initially.
Compare quiet and observed runs to detect instrumentation-sensitive failures.

| Experiment | What it separates |
| --- | --- |
| F23 with no source helper; unavailable or delayed fixture response | Trigger/admission/control traffic versus payload/typing |
| One-byte, short, 1024-byte and rejected 1025-byte fixtures | Startup/control races versus sustained UART or HID pressure |
| F23 holds/releases around grant, payload-ready and cancellation | Release/commit ordering and competing input |
| Both directions and both virtual input attachment roles | Particular board versus source/destination code paths |
| Ring positions around wrap; idle periods just below/above 50 ms | RX reload and idle-scrub boundaries |
| Keyboard/mouse traffic, USB LED reports, endpoint delays, disconnects | Cross-core callbacks, lock contention and USB scheduling |
| Helper reconnect and peer reset before a new trial | Stale sessions and startup behavior |

Classify each failure as CPU/lock stall, transport stall with live cores, USB
loss, reboot/fault, legitimate protocol cancellation, output mismatch, or
harness failure. Record uncertainty when evidence is insufficient. Require at
least three occurrences of the same signature or a deterministic replay before
declaring a reproducible defect. Do not fix a transport failure by treating a
missing helper or a timeout as successful output.

### 5. Targeted timing/fault injection and a better DMA model

Use the failing trace to choose the next seam. For the leading UART/DMA
hypothesis, extend the native model with separately scheduled events for UART
arrival/FIFO capacity, DREQ credits, issued reads, completed writes, reload-chain
triggers, EN changes, abort requests, BUSY clearing and restart. Model each core
and interrupt masking separately. An abort must be able to remain pending;
instant success cannot be the only behavior.

Add bounded bench delays at named sites: before reload disable, between the two
aborts, before producer sampling, before restart, and at implicated lock/USB
boundaries. Never wait indefinitely for a host “continue” while interrupts are
disabled or a production lock is held. Log the selected schedule and actual
device timing. Such delays change the timing; a fault seen only under injection
needs comparison with the uninjected failure signature.

For protocol tests inject fragmentation, delay, duplicate/drop/corruption and
helper death through the runner. For physical DMA timing use target-side delay
hooks, not host USB timing. Sweep USB/core load and ring position independently.
Retain one-shot first-failure state even if later traffic causes secondary errors.

For an erasure-path comparison, temporarily bypassing erasure is allowed only
in a fixture-only diagnostic build. It can implicate that path; it is not a
production fix or evidence that the privacy requirement should be dropped.

**Exit gate:** a saved seed/schedule reproduces the observed failure or a
specific hardware observation falsifies the model and identifies what to add.
Keep a regression that fails on the original source. Calibrate the model from
silicon behavior rather than making it agree with a proposed fix.

### 6. Focused transport jig on the existing two Picos, if needed

If full firmware points at DMA but cannot explain the transition, temporarily
run a small transport experiment on the same hardware. One Pico produces known
bursts through the existing UART/isolator; the other runs the exact production
DMA setup and cleanup routine. Match the current clock and 3,686,400 baud.
Sweep burst phase, ring wrap, simultaneous TX/RX and competing core/bus load.
Add USB/PIO workload back incrementally. Capture received fixture bytes and
hardware state independently of the algorithm's own success flag.

Keep symbols, register configuration and source hashes for every build. Test
both physical directions. Do not replace the real DMA algorithm with a simpler
copy in this jig. This isolates silicon behavior but does not by itself validate
the complete DeskHop application. Restore the full frozen bench image and
reproduce its failure signature before accepting a micro-jig-derived fix.

### 7. Hardware escalation only for a demonstrated gap

No purchase is required to start. Two gaps justify extra hardware:

* **Cannot capture/recover a dead B:** attach an SWD debug probe to B so Mac A
  can halt/read both B cores, inspect PCs/stacks/registers, reset and reflash
  independently of B's USB and the DeskHop UART. A Raspberry Pi Debug Probe,
  or a spare Pico running the official debugprobe firmware, supports this path.
  Start with B; a second probe is needed only if simultaneous A/B capture proves
  necessary. See [Raspberry Pi's debug-probe documentation](https://www.raspberrypi.com/documentation/microcontrollers/debug-probe.html)
  and [official firmware](https://github.com/raspberrypi/debugprobe).
* **Synthetic input passes but the physical input path still fails:** add a
  programmable USB HID device jig with a separate control connection. It sends
  scheduled F23/keyboard/mouse reports through the real DeskHop host port. A
  single native-USB Pico cannot simultaneously use that same USB controller as
  the DeskHop-facing device and as a separate Mac-facing control link. Choose
  and validate the second connection explicitly. Alternatively evaluate a
  temporary QMK replay mode on the existing Sofle, acknowledging the extra
  keyboard flash and its need for a reliable arming/control path.

An external power switch is needed only if reset/SWD cannot recover the observed
failure. Verify genuinely independent port power before promising autonomous
power cycling. A logic analyzer or spare-GPIO phase trace becomes useful if
software observation masks the race; first establish pin availability and the
sample rate needed for this UART. Debug halting changes timing and pauses the
watchdog, so it is post-failure evidence, not proof of normal scheduling.

If reproducing the failure requires reconnecting the work Mac, preserve that
host and use independent observation; no scripts/helper go on Mac B. Evaluate
electrical isolation before adding a Mac-A-connected probe or analyzer to B:
ordinary shared-ground probes bridge DeskHop's isolation barrier.

### 8. Demonstrate the fix and restore the normal setup

Explain the actual failing interleaving and the ownership/progress invariant
that the fix restores. Apply the smallest production change supported by it.
Run old and fixed builds against the same minimized reproducer and seeds; then
remove timing injections and compare minimally instrumented release builds.

Acceptance requires exact HID output and continued ordinary input, not just
absence of a crash. Proposed campaign: 10,000 short transfers balanced across
directions and attachment roles, plus maximum-length, cancellation, reconnect
and induced-failure recovery cases. Include exposure substantially longer than
the measured baseline failure interval. Report counts, durations, resets and
failures; a finite soak is evidence, not proof that all races are impossible.

Run the existing deep/ARM suites and new reproducer, retain the memory limits,
verify test commands are absent from the release, then deploy and verify both
exact images/settings. Restore the installed helper and its prior login state.
Finish with a small physical Sofle test in the original two-Mac arrangement.
If the failure exists only there, return to slice 7 rather than declaring the
single-host bench a fix.

## Trial artifacts and planned commands

Every run saves immutable build/ELF/map/firmware hashes, board identities, host
topology, seed and schedules, fixture identifier, timestamped observations,
first-failure record, expected/actual HID comparison and recovery outcome under
`build/clipboard-rig/runs/<run-id>/`. Synchronize using explicit barriers and
paired timestamp samples; do not compare raw microsecond clocks across Picos.
Persist host observations incrementally so a target reset cannot erase them.

Proposed interface, **not yet implemented**:

```sh
make rig-check                         # identity, capture ownership, readiness
make rig-selftest                      # controlled failures and recovery proof
make rig-repro SEED=42 CASE=rx-restart  # bounded reproducer and evidence
make rig-replay RUN=<run-id>           # reuse a recorded schedule
make rig-soak TRIALS=10000             # measured acceptance campaign
make rig-restore                      # verified normal images and helper state
```

The runner has finite per-trial/campaign deadlines and a finite recovery budget.
It arms both independent reboot deadlines before each trial, saves evidence
incrementally without delaying reset, never retries a failed flash blindly, and
stops with the exact missing capability if recovery fails. The first deliverable
is slices 1–3: a working capture, recovery and trigger loop. Expanding the stress
matrix comes after that loop can independently detect its own failures.
