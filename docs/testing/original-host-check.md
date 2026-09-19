# Guarded check on the original Mac B

Status: a real-use failure recurred after the first guarded original-host trial.
A remains responsive; B peer queries time out and A has UART framing/break
flags. The user confirmed B appears as `RP2 Boot`, without DeskHop: it is in
ROM bootloader mode. The entry trigger is unobserved; adjacent L3-B is a lead.
Armed failsafes also block bootloader hotkeys, which affects this comparison. See the
[v0.128 failure record](original-host-failure-v128.md). The following guarded
trial remains useful prior evidence, not proof that the failure is fixed.
v0.127 passed the two-USB
neutral-report bench. v0.128 is validated and deployed on both boards, adding
a short read-only retained report for manual transcription with `crash brief`.
The reported recurrence is under investigation; its exact failure mechanism
is not established.

2026-09-19: the user power cycled B and confirmed its USB cable is still on the
development Mac. A read-only check through B verified both pinned v0.128 images
and advancing cores; B's timer and capture are off. B reports
`prev=none reset=0`, so the prior retained record was lost on power removal.
Evidence: `build/tests/b-power-cycle-20260919T143054Z/result.json`.
The original-host trial has not started; no deadline was armed in this check.

The user subsequently confirmed "B has moved", matching B's disappearance from
the development Mac's USB inventory. Read-only verification through A passed
both exact images, full-slot CRCs, and advancing cores on the original topology:
`build/updater/runs/20260919T143332Z-b2ko1usb/result.json`. A's before-test local
status/history context is in `build/tests/original-host-v128-preflight/`.
A's timer and capture were off. The normal helper was restored with unchanged
preferences. At that preflight stage, B's `screen`/`link` confirmation was still
pending and no trial was armed.

Local arm command (executed once for the trial below):
`python3 build/tests/arm-original-host-v128.py --b-console-confirmed`.
Use only after the user confirms B's console is ready. It pins the local USB
topology and both firmware identities, checks advancing cores and idle state,
preserves before-test history, journals uncertainty before its single 150-second
A arm, verifies the response/readback, and requests helper relaunch in `finally`.
Inspect its result and the helper's Connected status before asking the user to
arm B. A port owner alone is not proof of the helper's binary handshake.

Only built-in Terminal and `screen` are needed on Mac B. No helper, script,
compiled diagnostic or clipboard-reading software is installed there.

1. Reconnect B's computer-facing USB cable to its normal Mac. Keep A on the
   development Mac. Verify both exact board UIDs, firmware images and advancing
   cores through A before the test; a host change invalidates the bench-only
   acceptance assumption. Preserve the before-test boot IDs and event history.
2. On Mac B, open its serial console with `screen /dev/cu.usbmodem1203 115200`.
   That suffix is the user's previously observed port, not a current guarantee;
   `ls /dev/cu.usbmodem*` can identify it if it changed. Run `link` and confirm
   the line starts with B and the deployed build. `crash brief` at this point
   establishes whether retained evidence is absent or predates this trial.
3. The agent temporarily closes A's normal helper, pins identity/build again,
   arms A's local failsafe for 150 seconds, verifies the acknowledgement and
   remaining time, then restores the helper without changing its preferences.
   This is a separate local arm; the UART link does not arm B. If acknowledgement
   is uncertain, resolve state/readback or wait for reset, never blindly retry.
4. Once A's arm and restored helper are confirmed, the user types
   `failsafe arm 90` in B's existing screen session. Begin only if the response
   says `result=ok state=armed` with sufficient remaining time. No long token
   needs to be copied; both one-shot deadlines will be allowed to expire.
5. Copy a known short ASCII fixture such as `hello` on Mac A. On Mac B, focus
   a new empty text document, select B using the normal DeskHop shortcut, and
   press L3-V five times with a short pause between attempts. Stop at the first
   failure. Report how many completed and whether ordinary keyboard/mouse
   input stopped. Do not interpret a protocol cancellation as a proven CPU hang.
6. If input stops, allow the armed deadline to recover B. After reconnecting
   screen if necessary, run `crash brief` and transcribe its first line; the
   second line is requested only if the cause/task/DMA details are needed.
   Read this before unplugging B: power removal destroys retained SRAM.
7. Report the trial result promptly. Before A's deadline expires, if time
   permits, the agent briefly closes its helper and saves A's status and event
   history, then restores the helper. That history is volatile: a reset loses
   it, and the retained crash record does not reconstruct it. If the deadline
   already expired, record the missing pre-reset history as an evidence gap.
   Closing the helper can cancel a still-active clipboard transaction; record
   the collection time and distinguish that induced `helper_closed` event from
   the user's earlier reported failure.
8. Let A's deadline expire too. After both timers have expired/recovered, the
   agent briefly closes its helper, records A's retained crash report and
   current status, verifies current boards/builds/cores and a disarmed A timer,
   then restores the helper. The user can confirm B is disarmed with
   `failsafe status`. Keep failure and recovery records; do not turn a
   missed/uncertain arm into a passing trial.

A normal deadline record confirms recovery, not the absence of a prior input
stall. A `core1_stale` record is a stronger scheduling observation, and the
recorded task/detail plus UART/DMA snapshot direct the next investigation.
A cold boot or `unknown` result is incomplete evidence. Passing a few manual
pastes is useful original-host acceptance but does not by itself prove that
all intermittent failures have been eliminated.

## First original-host trial, 2026-09-19

The user said "go" after the readiness request; the agent explicitly treated
that as readiness to proceed. A's identity, both images, advancing cores and
idle state were checked again. Its single 150-second arm and readback succeeded:
`build/tests/original-host-arm-20260919T145738Z/result.json`.
The helper's native UI showed Connected after relaunch. The user was instructed
to copy `hello` on A, locally arm B for 90 seconds, and press L3-V up to five
times in an empty B document only after a successful B acknowledgement.

The user reported **"All five worked; input stayed responsive."** Before A's
deadline, collection preserved both event rings:
`build/tests/original-host-capture-20260919T145945Z/result.json`.
History validates against the pre-arm identities/uptimes and both boots were
unchanged. It contains eight B completion events, six A completion events,
three B peer cancellations and two visible A physical-input cancellations with
busy rejections. These windows are incomplete: A had overwritten 108 rows and
B 52. Do not equate those retained counts with exactly five user attempts.
The cancellations precede the collector's helper close by over 40 seconds;
they were not induced by that collection. The user confirmed extra/rapid
presses. Physical-input cancellation of an active transaction is intentional;
these rows are consistent with interruption and do not establish a CPU freeze.

Post-deadline capture:
`build/tests/original-host-capture-20260919T150109Z/result.json`.
Both boards have new boots and fresh core checkpoints. A's sealed retained
record matches the exact pre-trial boot/image and reports `deadline`; its timer
and capture are off. B rebooted earlier than A. The user transcribed its first
short-report line:
`B 0.128 prev=0.128 reset=1 why=deadline P=0/0 U=197/0/3`.
This reports a deadline reset, idle UART cleanup and no UART receive-error flags.
Unlike A, B's full sealed record and exact previous boot identity were not
independently read. The helper UI again showed Connected. No further arm or
injection was issued.

Aggregate evidence: `build/tests/original-host-v128-trial-1.json`.
This establishes successful real-host use and an A recovery check. It does not
reproduce the original full-input freeze or prove that all intermittent failures
are fixed. Keep user observations, partial protocol history and the different
strength of A/B recovery evidence separate.

The next useful original-host comparison closes B's `screen` session after its
deadline is acknowledged. The open CDC console changes the firmware's USB task
path and may change timing; ordinary use normally has no B console. Proposed
trial: 20 `hello` pastes spaced one second apart, stopping at the first failure,
with the same independent A/B recovery guards. The existing automatic paste
injector permits one captured tap per boot and requires both output captures;
it cannot be repurposed as a repeated real-output soak without further design.
