# Benji's DeskHop setup and maintainer runbook

This is the durable record of Benji's two wired Macs and the third Mac
connected through Universal Control.
It describes the physical installation, the behavior added to the DeskHop fork,
the coupled Sofle/QMK firmware, how to build and deploy both, and the failure
modes already diagnosed. It is intentionally more specific than the upstream
README.

## Pause and resume the helper for serial diagnostics

On Mac A, use the installed **DeskHop Clipboard 0.2.8** CLI as Benji.
Codex can do this in the background without asking Benji to use the menu.
The helper owns the Pico's serial port exclusively. Keep pauses short
because clipboard sharing and Universal Control handoff detection stop
while paused. Reading existing flight recorder files needs no pause.

```sh
ctl="$HOME/Applications/DeskHop Clipboard.app/Contents/Helpers/deskhopctl"
"$ctl" status
```

This `status` reports the helper's connection state. The Pico's own
`status` and `history 64` commands require a serial session.
Run `"$ctl" pause` and **check both the exit code and the output**.
Only exit 0 confirms the helper has released the port. Let the foreground
diagnostic close its serial descriptor before reconnecting.

| Pause result | After diagnostics, including on failure |
| --- | --- |
| `paused` | This call initiated the pause. Run `"$ctl" resume`, then `"$ctl" status`. |
| `already-paused` | Leave the helper paused. Someone else paused it or was already pausing it. |
| Nonzero exit | Do not open the port. Check `"$ctl" status` and resolve the error. |

For a single command, define this function in the same shell and run
`with_deskhop_paused` followed by the diagnostic command and its arguments.
Use the result of `pause` to decide whether to restore, since the state
can change after the initial `status` check.

```sh
with_deskhop_paused() (
    action=$("$ctl" pause) || exit $?
    if [ "$action" = paused ]; then
        restore_helper() {
            result=$?
            trap - EXIT
            "$ctl" resume >&2 || exit $?
            "$ctl" status >&2 || exit $?
            exit "$result"
        }
        trap restore_helper EXIT
        trap 'exit 129' HUP
        trap 'exit 130' INT
        trap 'exit 143' TERM
    elif [ "$action" != already-paused ]; then
        exit 1
    fi
    "$@"
)
```

- Run one diagnostic at a time. Confirm A's current USB port and board ID.
  Check both the `/dev/cu.*` and `/dev/tty.*` aliases for other owners with
  `lsof`. A successful pause releases the helper's descriptor but does not
  reserve the port for you.
- A successful resume confirms a fresh or existing verified connection.
  Expect `connected` on A. `clipboard-only` means serial is connected but
  Universal Control is waiting for a suitable display. `waiting` means
  automatic retries are active. Report a failed restore.
- Commands default to 15 seconds. To allow longer for the handshake,
  use `"$ctl" resume --timeout 25`.
  A timeout or lost reply can leave a change in progress. Check status
  before acting again. Pause survives app restarts. The CLI never starts
  a stopped helper. Exit 3 means the CLI could not reach it. If the Codex
  sandbox blocks the same-user Unix socket, request permission to run the
  command outside the sandbox. See [exit codes and states](macos/DeskHopClipboard/README.md#command-line-control).
- Use the wrapper for diagnostics on unchanged firmware only. After an
  upgrade, verify both boards and match the helper's firmware setting to
  the new version before resuming a previously active connection.

**Live check, 2026-12-23.** Clipboard 0.2.8 (build 10) on Mac A with
v0.143 released both serial aliases. A separate process opened the port
exclusively and closed it without transferring data. The same helper
process reacquired the port and stayed `connected`. Universal Control,
flight recording and resume on launch remained enabled.

## Universal Control ownership (2026-12-23, v0.143 + Clipboard 0.2.7)

Deployed in 24 seconds. A updated B automatically, both images verified
against CRC32 `ce5744b1`, all four cores advanced and A's settings were
unchanged. Backups and checks: `build/updater/runs/20261223T191731Z-z81w_kge/`.
The installed Clipboard 0.2.7 passed signature verification and reconnected
to A with pointer return, HID counters, Universal Control monitoring and
the flight recorder online. Physical handoff tests are still pending.

Two incidents on v0.142 had A ↔ B round trips while Universal Control
had hidden A's cursor. In the first, the helper reported an interior
position before the show. In the second, the helper was paused throughout.
The Picos cannot observe macOS ownership without the connected helper.

Use **Use Universal Control at the left edge** on A with the exact firmware
version. The helper watches for Universal Control hiding and showing the
cursor even when recording is off. A hide can start relative motion
without another leftward push. A show must last 100 ms. A fresh position
and the next physical input complete the return. If the event stream
breaks, roll from A's left edge into its interior and pause briefly.
Without a connected helper, use L3-G for the far-left trip as before.

Hardware acceptance after installing both parts:

1. With A selected, leave to the left first by trackball, then by trackpad.
   On the far-left Mac, pause and roll right. The Sofle should still show A
   until the pointer returns across A and you push through its right edge.
2. Return by either trackpad. Try a quick back-and-forth at A's left edge.
   Check for no snap to B, no stuck buttons and normal A ↔ B afterwards.
3. Pause the helper while away. After two seconds (up to five for a silent
   failure), with zoom, gaming mode and switch lock off, roll right without
   clicking or scrolling. That roll re-anchors on A, never B. Check normal
   wired switching, then **Connect / Resume**. L3-S remains a manual escape.
4. With recording enabled, correlate `uc.hide` with `pointer.ownershipTaken`,
   and `uc.show` with `pointer.ownershipReleased` and fresh position replies.
   `pointer.ownershipRecovered` is the interrupted-stream path. These are
   helper observations and sends, not proof of delivery. Compare the two
   Picos' output histories before rebooting.

## Wired edge rejection diagnostics (2026-12-22, v0.142)

If the trackball stops switching from B back to A, **do not reboot**.
Pause motion for half a second, push left once more, and use L3-S to
return if necessary. Use the [helper CLI procedure](#pause-and-resume-the-helper-for-serial-diagnostics)
to read `history 64` on A, close the console and restore the prior helper
state. Each Pico keeps only its last 64 events in RAM. The Mac's
flight recorder is separate. For a disappearing pointer, also mark the
incident in the helper.

Look on either board for `event=edge_rejected output=B direction=left`.
The reason is the first blocker for that attempted hop. A missing entry
can mean the trackball never crossed DeskHop's logical edge. See
[rejection reasons and zoom fields](docs/diagnostics.md#wired-edge-rejections-v0142).
This adds logging, not a new switching policy.

All 80 release checks passed. A propagated v0.142 to B automatically.
Both 256 KiB scans matched CRC32 `01388b8c`, all four cores advanced, and
A's saved settings were unchanged. Clipboard reconnected with the new
version pin, flight recorder and Universal Control enabled. Backups and
verification: `build/updater/runs/20261222T200208Z-sbqyb_bw/`.

## Pointer flight recorder (2026-12-20, Clipboard 0.2.5)

Installed on center Mac A with **Record Pointer Diagnostics** enabled.
The new helper reconnected with Universal Control enabled and the same
board and version settings. Verified the HID counters and Universal Control
log stream came online. No changes to the Picos (still v0.141).

If the cursor disappears, use **Mark Incident** in DeskHop Clipboard's
menu once you can reach it. Note which Mac you were aiming for and whether
you used a trackpad to recover. **Show Flight Recorder Folder** opens
`~/Library/Application Support/DeskHop Clipboard/FlightRecorder/`.
Look in `Incidents/` for the minute before the mark and 15 seconds after,
or in `Recent/` for the last hour if there was no mark. Times are UTC.
Only marked incidents survive rotation. Delete those manually when done.

Compare any `uc.hide`/`uc.show` pair with pointer replies or skips, local
motion and connection events. A top-right position can simply mean DeskHop
parked the cursor when switching to B. Neither a corner nor a lack of
Universal Control events proves the cursor was invisible. See the
[recorder guide](macos/DeskHopClipboard/README.md#pointer-flight-recorder).

## Trackball edge rollback (2026-12-20, v0.141)

Benji reported problems during real use of v0.140 and requested a rollback.
The normal two-Pico updater only propagates newer versions. v0.141 restores
the archived v0.139 sources with only the firmware version and capture
tool's expected version changed. There is no minimum speed to leave A.
Keep the helper set to the exact version running on the device.

The v0.141 image differed from v0.139 only in version fields and checksum.
All 80 release checks passed. A updated B automatically in the 24-second
deployment. Both 256 KiB scans matched CRC32 `9adfee2f`, all four cores
advanced, and A's saved settings were unchanged. Clipboard 0.2.3 reconnected
with Universal Control enabled. Backups and verification:
`build/updater/runs/20261220T222221Z-4sm40mae/`.

## Trackball edge velocity experiment (2026-12-20, v0.140 only)

A updated B automatically. Both 256 KiB scans matched CRC32 `232477b6`,
all four cores advanced, and A's saved settings were unchanged. Backups
and checks: `build/updater/runs/20261220T173241Z-tefnbwd4/`. The installed
Clipboard 0.2.3 reconnected to A with expected version `0.140` and Universal
Control enabled.

The experiment required 900 raw counts/second (18 horizontal counts in
20 ms) for both exits from A. The four-trial pilot only measured the
extremes, not ordinary rolls. The source and test are preserved under
`build/releases/deskhop-v0.140-iltqqn42/source.tar.gz`.

## Trackball edge trials (2026-12-20, v0.139)

Both Picos ran v0.139 (CRC32 `c1afbece`) for the four-trial pilot.
The recorder captured 251 reports with no drops. The v0.140 paired simulator
kept both slow stops on A and let both flicks through on the same reports
as v0.139. The recordings stay in the ignored `build/edge-lab/` directory.
Preview the short pilot without a device:

```sh
python3 -B scripts/edge_capture.py --plan --gesture flick --gesture precise --repeats 1
```

To repeat on matching firmware, check the actual A port and ID,
[pause DeskHop Clipboard](#pause-and-resume-the-helper-for-serial-diagnostics)
and start with those four trials. The recorder
holds the center Mac's automatic edges for five seconds per trial. **Clicks
still go through.** Enter starts each trial; wait for the cue and don't
reposition until it finishes. Keep captures under the ignored build folder.
Resume afterward only if this session paused the helper.

## Wake and left-edge recovery (2026-12-18, candidate)

DeskHop Clipboard 0.2.3 was still running on A after sleep, but showed
“Connection rejected an invalid or stale response.” The console logged a
helper disconnect around sleep. That fits a dropped serial session; the
exact failed response wasn't captured. Both Picos were on v0.137. A separate
v0.137 simulator test reproduced indefinite relative mode when the helper
was lost **during** a leftward trip.

- **Clipboard 0.2.4 on A:** sleep closes the old session. Wake rediscovers
  the saved board and checks its ID and firmware before opening a new one.
  If USB wakes first, the helper waits for one active local display. A
  stalled worker reconnects. Invalid data from an established session gets
  one fresh attempt, then waits for wake or Pause and Resume. Pause sticks.
- **No helper:** normal automatic A ↔ B switching is the priority. For the
  far-left Mac, press **L3-G before going left** and **L3-G again back on A**.
  Neither Pico can tell when a trackpad has brought the cursor home.
- **Firmware v0.138, helper lost mid-trip:** allow two seconds for a new
  connection after loss is detected (up to three more seconds to notice
  missing heartbeats). The next plain rightward roll resumes absolute
  tracking from A's left edge, even if the helper never restarts. That first
  report cannot switch to B. Release buttons and stop scrolling; turn off
  gaming mode, zoom and switch lock before testing. L3-S remains available
  with switch lock off. No new saved setting or keyboard firmware is needed.

After installing, verify a real sleep/wake followed by a trip left and back
without touching the helper. Then pause it on A, test A ↔ B and manual L3-G.
Resume, go left, stop the helper mid-trip and test rightward recovery.
Reconnect with Universal Control enabled and the exact installed version.

## Desktop zoom updates v0.136–v0.137 (2026-12-17)

Both Picos upgraded from v0.134 to v0.136 (two extra wheel units, 150 ms
pause), then to v0.137 (115-unit cap on each Mac). See
[zoom assist calibration](#inferred-zoom-assist). After a reboot, make the
first Command-scroll on each Mac a zoom-in from 1x.

A updated B automatically. Both full-slot scans matched CRC32 `50d59b52`
on v0.137 and all four cores advanced. A's settings matched byte for byte.
The v0.136 backup, settings and deployment checks are in
`build/updater/runs/20261217T172708Z-fhpsvcpv/`. DeskHop Clipboard 0.2.3
reopened A's port with expected firmware `0.137`, Universal Control and
resume on launch enabled.

## Right-edge update v0.134 (2026-12-16)

Both Picos upgraded from v0.133 to v0.134 to address the
[missed switch from A to B](#missed-switch-from-a-to-b).
Pico A received the tested image over USB and updated B. Both boards passed
the full-slot CRC32 check (`cfcf5c4b`) and core progress checks. A's saved
settings were unchanged. The 24-second update, prior firmware and settings
backups are under `build/updater/runs/20261216T183347Z-ya2yt_17/`.
The firmware source for that image is in commit `86ebfa5`.

DeskHop Clipboard 0.2.1 on A reconnected on `/dev/cu.usbmodem21303`.
Only the expected firmware version changed to 0.134. Universal Control
and resume on launch stayed enabled. The physical right-edge failure
recurred on v0.134. Layer 3 + S still worked. The first
[retest with Clipboard 0.2.3](#keyboard-focus-can-stay-on-the-left-mac)
passed on the same firmware.

## Universal Control deployment v0.133 (2026-12-16)

Both Picos upgraded from v0.131 to v0.133. A received the verified image
over PICOBOOT and B updated through A. Both full-slot scans matched CRC32
`1cf4bdba` and both boards passed the core progress checks. A's saved
settings were byte-for-byte unchanged. The 24-second update, previous image
and settings backups are recorded under
`build/updater/runs/20261216T163608Z-l9x8l_ue/` (see `result.json`).

DeskHop Clipboard 0.2.0 (build 2) was installed in `~/Applications` on A.
The signature verified, the installed executable matched the packaged app
and the helper saved firmware 0.133 with Universal Control enabled. The
session worker was listening on `/dev/cu.usbmodem21303` with one active
local display. All three physical return methods worked. Two observations
worth tracking are the [left trackpad pointer jump](#left-trackpad-pointer-jump)
and a later [missed switch from A to B](#missed-switch-from-a-to-b).

The December 14 settings backup puts A on the **left** of B. With the new Mac
connected through Universal Control, the order is now **Universal Control Mac
↔ A (center) ↔ B (right)**. The trackball is still plugged into Pico B and
the Sofle into Pico A. The left and right labels on the PCB describe sockets.
The output positions in settings determine where DeskHop switches.

Gaming mode (Layer 3 + G) worked in the user's live test. Absolute mode pins
X at zero, losing the continued push needed at A's outer left edge. Gaming
mode is also a fallback on older firmware. Toggle it back off for the new
feature.

- Use matching firmware on both boards and DeskHop Clipboard 0.2.3 or later on A. Keep A
  set to macOS, left, one screen. The new Mac needs no DeskHop software.
- Pause the helper before maintenance. After both boards verify, enter the
  exact new firmware version, check **Use Universal Control at the left edge**
  and resume a previously active helper. The option defaults to off. The app retains
  USB discovery from the December 14 Swift archive. See the
  [helper guide](macos/DeskHopClipboard/README.md#universal-control).
- Roll to the left edge and keep going without holding a button. The first
  report lands on the edge. Further leftward motion sends raw deltas to A.
  The keyboard remains routed to A and macOS handles Universal Control.
- Return with the trackball, the left Mac's trackpad or A's trackpad. Stop
  briefly at least 16 points inside A. The helper updates both Picos' cursor
  position through A until the next DeskHop input. This also covers moving a
  trackpad again after a pause. Switching to B by pushing right resumes once
  the return position is known and DeskHop takes over.
- Through v0.137, if the helper quits mid-trip, relative motion continues. Reconnect it or
  use Layer 3 + S to change outputs. Clear switch lock first if necessary.
  Disable the feature by pausing the helper, clearing the checkbox and
  reconnecting. There is no new flash setting or QMK shortcut.

**Keep-awake on A** uses a timed macOS display sleep assertion during the
trackball handoff. No Jitter or Pong reports go to A during this period.
Protection starts on the first status update because even continuous input
could go to the left Mac. B keeps its normal Jitter schedule. Layer 3 + X
disables the request and Layer 3 + J restores it. The existing system-wide
timeout (1,800 seconds in the December 14 backup) ends the request after
30 minutes without physical input through DeskHop. Neither app polling nor
either Mac's built-in trackpad restarts this timer. Returning by trackpad
leaves the request subject to that timeout until the next DeskHop mouse
event completes the handoff. A trackpad-only departure cannot begin one.

Use `pmset -g assertions` on A to look for `DeskHop Universal Control`.
The helper drops it on session exit or when status updates stop for 350 ms.
Each renewal also has a five-second macOS timeout. Once released, macOS
applies normal idle sleep rules. This does not change lock settings.

With the option enabled on a compatible output, byte 2 of the mouse button
sync requests raw motion on UART message 64. Its payload has the mouse report
layout with signed relative axes. The selected Pico then integrates both
sources, arbitrates the edge and mirrors X/Y. Buttons and wheels without
motion retain their position-neutral transport. The
[DHC2 extension](docs/clipboard-keyboard.md#cdc-protocol-v2) uses a fresh
session, trip and query to reject delayed observations. The Mac infers
return from its local pointer and foreground app. It cannot directly confirm
Universal Control's routing.

The December 16 candidate passed all 77 commands in the fast tier, including
22 paired handoff cases and 27 Swift test groups. A separate simulated
C-to-Swift exchange exercised the real request and response bytes with
fixture cursor positions. On A, `pmset` showed one real assertion at 1,799.9
seconds of simulated inactivity and none at 1,800 seconds. Fresh Sofle input
restarted it. The same check covered a drag, Layer 3 + X/J, trackpad return
and resumption of absolute movement. A separate timed check confirmed that
macOS expires the assertion after renewals stop.
Both the normal ARM build and the test-rig build linked with the full 16 KiB
runtime reserve. The normal release uses `-O2` for mouse processing and
`-Os` for descriptor parsing and pointer return.

| Candidate | Local artifact | Verification |
| --- | --- | --- |
| Firmware, normal build | `build/releases/deskhop-v0.133-s8m0pupj/manifest.json` | Full-slot CRC32 `1cf4bdba` |
| Helper, universal build | `build/clipboard-app/DeskHop-Clipboard-0.2.0.zip` | SHA-256 `58a8cec01eba2ff3e3129c624426a54889af15b20f47f7c9656123cbc4374703` |

The ZIP passed strict code signature verification after extraction and a
temporary test installation. Use that package or the updated install target.
The synced Documents folder adds Finder metadata to loose app bundles.
The hardware-free flash plan used A's matching USB identity on
`/dev/cu.usbmodem21303`. Recheck the port before deploying. The profile
still lists an older device path.

### Left trackpad pointer jump

**Observed with v0.133 and Clipboard 0.2.0.** On 2026-12-16 Benji
decided to revisit the jump if it becomes disruptive. He saw a jump but
could not tell which screen it appeared on or exactly when it happened.

In the 11:11 CST test, the trackball pushed through A's left edge on all
three trips. The return devices below follow the agreed test order. The
times come from Universal Control hiding and finally restoring A's cursor.

| Return device | Time away | What the center Mac recorded |
| --- | ---: | --- |
| Trackball | 2.26 s | Smooth return. The display assertion cleared about 0.4 s later. |
| Left Mac's trackpad | 6.51 s | Two large position changes, from the edge to the interior and back to the edge, before the pointer moved inside A. |
| Center Mac's trackpad | 1.87 s | Smooth return. The display assertion cleared about 0.4 s after the next trackball movement. |

The keep-awake request stayed active across both trackpad trips. During
the second return, Universal Control logged a source change at 11:11:15.856,
then `Warp Location` at 11:11:15.859 and 11:11:16.117, **258 ms apart**.
It briefly showed and hid the cursor at the first warp and showed it again
at 11:11:16.149. The first large movement preceded the monitor's first
return-ready sample. The foreground app stayed local throughout the test,
so checking it alone would have missed the handoffs.

The timing points to Universal Control repositioning the cursor when the
left Mac takes over input. We did not capture live USB mouse reports.
The replay modeled 258 ms at a temporary interior position, 32 ms at the
edge, then movement to a new resting point. We varied the start time in
1 ms steps across the helper's 30 ms polling interval. In every
run, the helper accepted the temporary interior position after 60–89 ms,
but neither Pico sent mouse movement during the return. The first trackball
movement after settling used the final position. A longer wait could guard
against a trackball movement during that transient window. It would not
prevent macOS's own cursor relocations.

**If it recurs**, repeat the trackball-out, left-trackpad-back trip with
Layer 3 + G enabled before departure, then turn gaming mode off. This
keeps movement relative and bypasses automatic return. Compare Universal
Control's `Warp Location` timestamps with DeskHop's absolute and relative
USB reports (IDs 2 and 5) and the first trackball movement. Check whether
the jump happens on first touching the trackpad, crossing the edge or
resuming the trackball. The original local evidence is in
`build/awake/monitor/ordered-1110.log` and `build/awake/jump/check.py`.
These files are outside Git.

### Missed switch from A to B

Later on December 16, Benji could not roll from the center Mac (A) to the
right Mac (B). **Layer 3 + S (F24) switched outputs and restored normal
operation.** If this happens again, release the buttons, pause briefly
on A and push right again. If the edge still fails, use Layer 3 + S.

Universal Control restored A's cursor at 11:33:21.747 and 11:33:39.719 CST.
The corresponding DeskHop display requests ended around 11:33:32 and
11:33:44. This is consistent with a handoff remaining active after macOS
returned the pointer. The logs do not identify the keystroke or show
whether the firmware received a usable position at the time of the failure.

**Reproduced on v0.133 at 12:04 CST.** Benji pushed right with the
trackball and used Layer 3 + S to reach B. Universal Control restored A's
cursor at 12:04:02.343. From 12:04:04.868 until the display assertion
cleared at 12:04:16.189, the pointer stayed at or very near A's right
edge. Buttons were up. The independent monitor reported local focus and
repeated intervals when its return check would pass. Later Universal
Control logs show keyboard focus stayed remote. The monitor
recorded neither the raw trackball reports nor the actual serial replies.

In v0.133, a trackball report can cancel a position query while the reply
is in transit or discard the reply before the 5 ms return task runs.
macOS can hold the cursor at the edge while these reports keep arriving.
DeskHop then stays in relative mode and `do_screen_switch` suppresses the
crossing. In simulation, a 180 ms pause followed by another push worked.
F24 also switched immediately and cancelled the handoff.

**Firmware v0.134, deployed.** While the
trackball keeps moving right with no buttons or scrolling, accept only
the exact right edge from a matching query answered within 30 ms. Another
physical push within 30 ms of that reply can switch to B. The helper cannot
switch outputs on its own. Clipboard 0.2.0 and 0.2.1 both support this
change with the expected version set to 0.134.

The paired simulator used the real Swift return detector, the observed
cursor regions and synthetic trackball reports. In three of four timing
cases v0.133 stayed on A for the full 11.32 seconds until F24. The candidate
crossed on the first push after a valid reply in all four cases. A second
pass checked all 24 timing offsets for reports spaced 1, 5, 8 and 10 ms
apart with replies delayed 3, 15, 26 and 29 ms. All 96 cases crossed.
These results support the timing explanation without proving the cause
on hardware. The local log and reconstruction are in
`build/awake/right/repro-1203.log` and `build/awake/right/compare.py`
outside Git. The repeatable firmware cases are in
`tests/sim/test_pointer_return.py`.

All 77 fast-tier checks passed, including 28 pointer-return scenarios.
Both ARM builds retained the 16 KiB runtime reserve. The installed image
matches `build/releases/deskhop-v0.134-0szba_om/manifest.json`
with full-slot CRC32 `cfcf5c4b`.

**December 16 retest on v0.134 with Clipboard 0.2.1.** Benji returned
with the trackball and needed Layer 3 + S to reach B again. In the
12:47 CST window, Universal Control hid A's cursor at 12:47:39.926,
warped it at 12:47:43.181 and showed it at 12:47:43.188. Clipboard's
DeskHop display assertion began at 12:47:39 and ended at 12:47:47.
Another return at 12:48:01.458 had no corresponding DeskHop assertion.
These logs do not timestamp the shortcut or establish whether the helper
sent a usable position. The passing simulation did not resolve the live
failure.

**Six successful handoffs at 12:53:16–12:53:42 CST.** Benji reported
normal operation with the same firmware, settings and running helper.
On each return the independent position check saw a stable point inside
A. Relative mouse reports stopped and primary USB traffic resumed
354–1,063 ms before the pointer first reached the right edge. This is
consistent with ordinary absolute tracking resuming in the middle of A.
These trips did not exercise the new recovery for a pointer that reaches
the right edge while still in relative mode.

The passive trace is in `build/awake/live134/roll.log` and the summary
in `build/awake/live134/trips.log` outside Git. It records cursor regions,
keep-awake state, USB report counts and total serial bytes. The primary
interface carries other reports too. Byte counts alone cannot confirm
that a position reply reached the firmware. If this recurs, compare
relative activity at the right edge with a two-second hands-off pause
there and a fresh push before using Layer 3 + S.

### Keyboard focus can stay on the left Mac

On December 16 Benji reported that pressing a keyboard key let him cross
from A to B again. The 13:42 CST log shows Universal Control taking
keyboard focus at 13:42:43.069 and showing the pointer on A at
13:42:47.880. macOS recorded a local button click at 13:42:57.049 and
Universal Control lost foreground status 5 ms later. The DeskHop display
assertion ended that second. The log does not identify the physical key.

The failures around 12:04, 12:47 and 13:42 all followed a transfer of
keyboard focus to the left Mac. None of the six successful 12:53 trips
included that transfer. The older monitor ran a plain run loop and could
disagree with macOS about the foreground app. In the 13:47 check using
the AppKit event loop, relative reports continued on A after the cursor
returned. Serial traffic rose from about 37 to 69 frames per second after
a local click released focus. That is consistent with position replies
resuming. The monitor saw byte counts only. Local evidence is under
`build/awake/key134/` in `focus.log`, `retake.log` and `trial.log`.

An ordinary key had no special effect in the paired firmware simulation.
In Clipboard through 0.2.2, the return detector rejected every position
while Universal Control was frontmost. The 0.2.3 test build accepts a
stable return in that case only after sampling A's left margin and then
the interior on the same display without interruption. It leaves keyboard
focus alone. A gap over 120 ms, a held button or a new handoff resets the
check. The original helper stalled under remote focus with and without a
pause. The revised helper passed 24 simulated crossings with v0.134.

The local test package `build/clipboard-app/DeskHop-Clipboard-0.2.3.zip`
combines the pointer change with the 0.2.2 clipboard work from
`codex/clipboard-keyboard`. The staging files are in
`build/awake/key134/candidate/`. The ZIP passed strict signature checks
after extraction. Its clipboard reader matched the installed 0.2.2 reader
byte for byte. The combined sources are now in this checkout.
Run `make package-helper-app` to build the universal ZIP without installing.

**Installed on A at 14:17 CST on December 16.** Clipboard 0.2.3 (build 5)
replaced 0.2.2 in `~/Applications`. The installed signature verified and
the executable matched the package. One helper reconnected to
`/dev/cu.usbmodem21303` with one active display. Settings were unchanged,
including firmware 0.134, Universal Control and automatic resume. The
previous app and preference backups are in `build/awake/key134/install-023/`.
Neither Pico was reflashed.

**Physical retest passed at 14:19 CST on December 16.** With Clipboard
0.2.3 and firmware 0.134, Benji rolled left with the trackball, clicked
there and confirmed a clean crossing through A to B without a click or
keystroke on A. Universal Control took keyboard focus at 14:19:03.959,
showed A's cursor at 14:19:04.492 and kept focus until 14:19:16.332.

The last relative report was observed at 14:19:04.917. Sustained primary
USB reports resumed at 14:19:05.070 while the pointer was inside A,
about 380 ms before it reached the right edge. The display assertion
had cleared by then. This is consistent with normal tracking resuming
while keyboard focus was still on the left Mac. The passive trace and
focus events are in `build/awake/key134/live023/` outside Git.
This was one successful trial. Layer 3 + S remains the fallback.

Repeat the crossing without pausing on A and after using each trackpad.
Check that resting at the edge alone never changes outputs. Also try a
diagonal push. The crossing uses the height from the Mac's last sample
plus the new movement, so watch for a vertical offset on B.
If it recurs, note the return device and whether a pause helps. On A check
`pmset -g assertions` for `DeskHop Universal Control` before the shortcut.
Compare the last position reply, the next physical input and the selected
output. Also check for zoom assist, gaming mode and a held mouse button.

### Remaining physical checks

Verify scrolling and clicking on the
left Mac, the first Sofle right-click after repositioning with a trackpad,
both wired edge switches, Layer 3 + S, Command-scroll zoom and returning
when the left Mac is unavailable. Check B's Jitter and an actual 30-minute
idle interval on this setup.

## Firmware baseline: v0.130 (2026-12-14)

The baseline preceding v0.131 was **v0.130 on both Picos**. On 2026-11-22 the
updater verified both complete 262,144-byte slots against CRC32 `2b0247f9`
(metadata CRC32 `d8253f2d`, encoded version 230). A's saved settings were
unchanged. The journal records normal verification, not a second host readback.
It leaves manual input acceptance pending; it does not establish that the
hour-long LED check was performed.

The `v0.130` tag reproduces the flashable C firmware, including the
[one-hour onboard LED timeout](#physical-led-idle-timeout-v0130). The
original build included uncommitted changes on top of `91836e8`; that commit
alone is v0.128. The tag excludes the experimental Zig updater changes and
untracked duplicate files. See [reproduction instructions](#reproducing-v0130)
for the build flags and exact image hashes.

**Previous Mac A companion:** DeskHop Clipboard 0.1.0 (build 1) had serial
discovery and was set to firmware `0.131`. The signed app matched the local
build bundle. The matching distribution is
`build/clipboard-app/DeskHop-Clipboard-0.1.0.zip` (SHA-256
`12fbb41b354d1e380750d4ba1787adf5e8ba8713b078e1957d0389ef36542c19`).
The firmware archive did not capture the Swift sources. Do not use the
firmware tag to reinstall this helper: its Swift sources lack serial discovery.

## v0.132: temporary keep-awake modes

Through v0.131, L3-X or L3-J followed by L3-Y could save a temporary mode on
only one Pico. Starting in v0.132, calibration saves the border on both boards
without persisting or cancelling the hotkey override. The same applies to
the native Pong shortcut. No settings migration is needed.

If an older calibration save already left the modes out of sync, the firmware
cannot infer which mode you wanted. In Web Config, explicitly change the
affected mode, select the desired value again, then Save and check that both
Picos confirm it. A plain Save may not resend an unchanged field.

## v0.131 deployment: guarded maintenance shortcuts

On 2026-12-14, A was flashed over serial-initiated PICOBOOT and B updated
automatically. Both full-slot CRC32 scans matched `fac9ff96`, both boards'
cores advanced, and A's saved settings were byte-for-byte unchanged.
The updater took 24 seconds. Journal:
`build/updater/runs/20261214T184222Z-x2wnmr04/result.json`.
Afterward Benji repeated the both-Shifts + B test and reported normal
operation. A and B both answered on v0.131 with the same boot sessions as
immediately after the flash. Neither Pico entered the bootloader.

Through v0.130, one keyboard report containing both Shifts and A or B could
enter the bootloader without F12, even with other keys held. Overlapping the
two Shift keys while typing a capital letter was enough. This is reproducible
in simulation, not a diagnosis of the v0.128 incident.

On this Sofle, the right-click key doubles as Left Shift and Enter as Right
Shift. With QMK's `HOLD_ON_OTHER_KEY_PRESS`, another key can turn a pending
tap into a hold before the 120 ms tapping term expires. Overlapping both
keys with A or B can therefore send the old trigger even on the base layer.
Neither a right-click alone nor a single Shift plus a letter is enough.
Replaying both Shift press orders for A and B in the paired simulator sent
the target to PICOBOOT on v0.130 and delivered the letter to the host on
v0.131. The deliberate Layer 3 shortcut worked on both versions.

During the v0.130 hardware B test, the trackball froze and A lost contact
with B without restarting. Both capital Bs appeared in the editor. This is
consistent with releasing either Shift before B: in simulation the old
firmware sends the boot request, then forwards Shift+B on that release.
The letter alone is not a reliable test; check the trackball and peer status.

The Sofle gesture stays **Layer 3 + either physical Shift + A or B**. The
keymap already sends both Shifts, F12 and the chosen letter. The new firmware
requires that exact report on a fresh press. It checks for an update or other
maintenance in progress before accepting a request, again before forwarding
it, and on the receiving Pico. If refused, release and retry when idle.

## Unresolved incident: recurring L3-V failures on B (v0.128)

Latest update, 2026-09-19: another paste failure occurred on the original Mac B
after the successful guarded trial. A remains live, B's peer diagnostics time
out, and A reports UART framing/break flags. A's complete event ring is saved.
B's USB tree shows `RP2 Boot` with no DeskHop and its LED is on, confirming ROM
bootloader mode. At the time, adjacent L3-B entered that mode; the trigger was not
logged. Armed failsafes block that shortcut, so guarded tests differ here. See the
[v0.128 incident record](docs/testing/original-host-failure-v128.md). Do not treat
the earlier passing trials as closure of this issue.

On 2026-09-18 the user reports frequent B failures with occasional successful
pastes. The earlier successful v0.118 trial is not a reliability acceptance or
a confirmed fix. The user requested an autonomous harness/jig/observability and
injection plan. Both computer-facing USB cables can move to Mac A; no spare
Pico or debug probe is available, and no code may run on Mac B. The staged
[investigation plan](docs/testing/clipboard-race-investigation.md) starts with
the existing hardware and specifies explicit capture/recovery gates. It is a
staged investigation; the first deployed recovery slice is recorded below.

The user additionally requested a serial-armed reboot timeout to reduce manual
power cycles. The first firmware slice in the plan is now an independent,
one-shot deadline on each Pico, verified before a trial and enforced through
every hardware-watchdog feed path. USB/link/controller loss must not cancel it;
successful trials explicitly cancel it. Deployed v0.119 implements this facility.
Both boards passed cancellation and 20 automatic deadline/reconnection cycles
with both serial sessions closed; no manual reset or power cycle was needed.
Deliberate hardware core hangs and recovery from the original fault remain
unverified. Its ARM build and all
75 deep checks pass, including the new native/USB/paired failsafe contracts.
This is recovery infrastructure, not a fix for the clipboard failure.

Both computer-facing USB cables are now connected to this Mac. On 2026-09-18,
B's direct console at `/dev/cu.usbmodem103` confirmed UID `E6654854577F2330`;
A remains at `/dev/cu.usbmodem21203`, UID `E6654854574C3E30`. Both initially reported v0.118
and advancing cores, with peer communication available. The helper retained
ownership of A while B supplied the read-only baseline and full available
history: `build/tests/both-usb-baseline-20260918T210645Z/`. This check did not
flash, reboot or trigger clipboard input. Subsequently both boards were upgraded
to v0.119, with fresh full-slot CRC `237dfb22` verified on both and B settings
unchanged. See [deployment and recovery evidence](docs/testing/failsafe-v119.md).
Both were subsequently upgraded to v0.120 (full-slot CRC `ac8213e5`), adding a retained task/UART/DMA
recorder. All 83 deep checks and the ARM build passed. Cancellation plus three
paired deadline recoveries preserved valid records from the exact preceding
boots/images. See [the recorder acceptance record](docs/testing/recorder-v120.md).
The helper was restored with expected build `0.120`; PID 75145 owns A and peer
history confirms its handshake. Existing port/UID/resume preferences and login
registration were preserved. Original-fault reproduction remains outstanding.

The v0.122 image had full-slot CRC `2f3f6f9c`, metadata CRC
`3bb6ea59`. The normal helper was restarted with expected build `0.122` at that stage.
The Input Monitoring approach was abandoned at the user's request; DeskHop Rig
remains off in that permission pane. Serial-only UART trials passed 1000 and
8000 frames in both directions. Denser traffic lost exactly one receive ring
while both cores stayed live; it did not reproduce the original crash. All six
trials recovered automatically. See [the UART evidence](docs/testing/uart-bench-v121.md).
The image at the time was v0.128 (slot CRC `a2bb9aa6`, metadata CRC
`aad534c1`). The serial paste bench uses sticky capture and neutral USB reports,
so no Input Monitoring permission is required. It has found two deterministic
protocol races: stale pre-lock timestamps falsely expired fresh heartbeats,
and completion overwrote partly transmitted heartbeats. Both now have fixes
and old/fixed regression witnesses. Bulk data also has 250 us minimum spacing
to limit sustained receiver load. v0.126 passed six maximum-length transfers
and eight no-op cases with both recoveries after each; v0.127 passed six long transfers and two absent-helper no-ops, including all
sixteen automatic recoveries. Capture and timers are off. The permanent helper
is running again with expected build `0.128`, existing UID/port/resume settings
and login registration preserved; its new handshake was verified.
See [paste evidence](docs/testing/paste-bench-v123.md). The original total input
freeze remains unreproduced on this two-USB bench.
v0.128 adds `crash brief`, a two-line retained report suitable for transcription
from `screen` on Mac B. Both boards passed image verification and a paired
watchdog recovery; the short output matched the sealed records exactly.
See [v0.128 evidence](docs/testing/crash-brief-v128.md), including the updater's
transient startup-response failure and successful separate read-only check.
The [guarded original-host check](docs/testing/original-host-check.md) has now
run once after B moved back to Mac B. The user reports five successful pastes
and responsive ordinary input. Both boards rebooted; A's retained deadline
record is verified and the helper is connected. B's transcribed short report
also says deadline. The user confirmed extra/rapid presses, consistent with
the physical-input cancellations. A trial with B's serial console closed
remains; the original total freeze remains unproven fixed. Read retained evidence
before power removal.

## v0.118 deployment and one confirmed A-to-B paste

At that stage both boards ran image-verified v0.118 (slot CRC `cbe34825`) after all 74
deep checks and the ARM build passed. Deployment completed in 24.718675 seconds;
both cores progress on both boards, and A's saved settings are unchanged. This
adds `link` and a bounded `link watch` for independent USB observation; it does
not fix or reproduce the input-loss incident below. A's command was checked
three times: fresh cores, no UART receive errors, RX DMA active, cleanup idle.
Evidence: `build/updater/runs/20260917T154452Z-sb68kj2w/result.json` and
`build/tests/link-v118-live-20260917T154538Z/`.

The user cannot run code/helper software on Mac B, but can use built-in `screen`
and transcribe one short line. B's port is `/dev/cu.usbmodem1203`. They have
opened `screen /dev/cu.usbmodem1203 115200` and reported
`C=0/0 U=197/0/3 D=03/31/31 P=0/0` from `link` (R was not transcribed).
The user confirmed the controlled `hello`/L3-V paste into blank TextEdit on B
worked. Metadata history confirms trigger, admission, helper request/result,
payload readiness, release, typing and completion. Both boards retained their
boots, both cores were fresh, and neither history had overwritten entries or
clipboard rejection/cancellation. Evidence:
`build/tests/clipboard-v118-trial-20260917T155400Z/`.
The helper was briefly stopped for that capture and restored on A; PID 35710
owns the port and its sample shows `Session.run()`/`SerialTransport.read` after
the handshake: `build/tests/clipboard-app-v118-restored.sample.txt`.
This verifies one A-to-B paste, not reverse-direction hardware acceptance or
long-term reliability. The earlier v0.117 freeze remains unexplained.
That trial added no new QMK flash, OS helper installation or login item. The helper
read the user-triggered clipboard; the diagnostic capture contains no text.
See [the compact field legend](docs/diagnostics.md) and
[the deployment record](docs/testing/clipboard-deployment.md).

### Permanent helper installation

At the user's request, the existing verified helper is now installed at
`/Users/benji/Applications/DeskHop Clipboard.app`. The build-folder instance was
quit and replaced by the installed instance (PID 37733 at verification). The
installed executable, reader and Info.plist match the tested build, and its
strict deep code-signature verification passed. It launched without arguments,
loaded the saved A port/board ID/build `0.118` and resume preference, and owns
`/dev/cu.usbmodem21203`. The UI confirms it is connected and listening.

The app's **Launch at login** checkbox is enabled through `SMAppService.mainApp`,
with no pending approval shown. This is user-session startup; no logout/reboot
was performed to test it. Future firmware changes still require updating the
helper's expected build. No custom LaunchAgent or root daemon was installed.
Evidence: `build/tests/clipboard-permanent-install.json`.

Build or update the installed helper from the repository root with
`make helper-app` or `make install-helper-app`. Both commands build a ZIP,
verify a staged bundle, quit a running copy normally, replace it in
`~/Applications`, refresh the launcher entry and restart the helper
with its saved preferences. A stopped helper
stays stopped. `HELPER_INSTALL_DIR=/Applications` selects another writable
location. Existing login registration is preserved; the target does not enable
it for a new user or change firmware. Both commands have been exercised, and
the installed helper reconnected with Launch at login still checked.

Clipboard 0.2.2 converts common punctuation, spaces, arrows, math symbols
and ligatures to ASCII before L3-V types the text. It keeps the `?` fallback
from 0.2.1 for other non-ASCII code points, including emoji. The source clipboard
stays unchanged. The helper converts CR/CRLF to LF and keeps tabs. Unsupported
ASCII controls and text over 1024 bytes after conversion still skip the paste.
See the [translation table](scripts/clipboard/README.md#data-and-timing-contract).

The earlier helper from 2026-09-19 converted common typography to ASCII
equivalents and rejected the whole paste for other non-ASCII characters.
All 33 helper tests (including compiled native-reader fixtures) passed, followed
by the Swift app tests, universal bundle checks and `make install-helper-app`.
The installed app showed Connected to A on v0.128 with Launch at login enabled.
Logs: `build/tests/clipboard-translation.log` and
`build/tests/helper-translation-install.log`. DeskHop and QMK firmware did not
change for this helper update.

## Historical v0.117 incident: input restored after B power cycle

The user confirms normal input returned after power cycling only B. A read-only
capture shows both exact board identities on v0.117, fresh checkpoints on both
cores and idle updaters. A retains boot `f271f9ee6cf3a917`; B has new boot
`cdf2839c7cc4f189`. Recovery evidence:
`build/tests/clipboard-v117-recovery-20260917T150357Z/`.

During the failure A remained responsive while B was unreachable over the link.
A's full retained history shows the F23 request and a deadline cancellation,
but no grant or helper read. Evidence: `build/tests/clipboard-crash-v117/` and
the deployment record. The root cause is still unknown; B's old volatile history
was lost at power cycle. The helper was stopped during recovery. An independent
way to observe B and bounded UART/DMA diagnostics were required before another
trial; v0.118 supplies that path, with the successful trial recorded above.
Version 0.117 is not physically accepted for clipboard use despite passing image
verification. Ordinary input recovery is confirmed separately.

## Historical clipboard deployments and pending keyboard startup check

Benji authorized running the app and flashing. Both boards ran v0.117 and
passed fresh full-slot CRC `ffde8f66`, exact identity, progressing-core and idle
updater checks. A's saved settings are unchanged. The native menu-bar app was
connected to A but was stopped after the incident above; Launch at login
remains unregistered. The Sofle
Layer 3 V firmware was written to both user-selected Sofle halves on 2026-09-17.
The first re-enumerated normally. The second returned Sofle VID/PID and product
name, but its configured USB/HID interfaces did not appear. The user deferred
the requested keyboard power cycle/reconnect until later; its startup and
physical input/clipboard acceptance remain pending. No reflash is needed merely
to complete that check.

The v0.114 rollout exposed a DMA abort-counter bug, fixed in v0.115 after all
73 deep validation steps and the ARM build passed. Both slow recovery transfers
completed without a manual reset or power cycle. The original host runs remain
failed at peer monitoring; separate read-only both-board verification passed in
3.455363 seconds. Physical input and clipboard acceptance remain pending.
See [the live deployment record](docs/testing/clipboard-deployment.md).

The v0.116 log confirmed F23 admission on A and `led_unknown` rejection on B.
The user cannot toggle their remapped Caps key; more fundamentally, an absent
LED report does not mean Caps is on. Version 0.117 now assumes Caps off until a
valid report from the current USB session says otherwise. Reported Caps on
still blocks/cancels typing. Actual but unreported Caps on can alter letter case.
All 61 fast release checks and 116 clipboard scenarios passed; both-board
update/verification completed in 24.41706 seconds. The subsequent physical retry
caused the incident above; the helper was stopped. No further QMK flash was needed.

The v0.116 follow-up adds metadata-only clipboard stage/rejection events after
that no-op report. All 73 deep steps pass, including 113 paired clipboard
scenarios, and both-board deployment/verification completed in 23.964188 seconds.
The helper is connected with the new version setting. The user has been asked
to retry `hello`/L3-V with their Caps remapping unchanged; that subsequent history established the cause described above; physical
clipboard acceptance remains pending the v0.117 retry.

The user subsequently reported that Layer 3 V on B produces no text. A fresh
event-log capture shows both v0.115 boards healthy, the keyboard interfaces
mounted, synchronized output changes and no retained UART/descriptor errors.
B had restarted about two minutes before that capture; its cause is unknown.
The helper is reconnected. Current history does not record clipboard admission
or rejection reasons, so the cause of the no-op is not yet established. A
controlled ASCII retry with a fresh target Caps Lock report is pending.

## Clipboard development candidate

`codex/clipboard-keyboard` now includes published, accepted v0.113 commit
`6ac4d6080dfcc39030c7232a3631fd8ec933a39c`. Version 0.118 adds bounded,
on-demand clipboard typing from either Mac to the other, with full validation, physical-release gating,
paced HID reports and cancellation. UART 56–61 retain confirmed configuration;
clipboard uses 62. The guarded local `config` and `bootloader A|B` remain intact.

The shipping helper is an all-Swift macOS 13+ menu-bar app with connection status,
Pause/Resume, Quit and explicit Launch at login using `SMAppService.mainApp`.
A universal `.app` and ZIP are built locally; no app installation or login-item
registration is performed by the build. Either or both Macs may run the helper; only the source needs one.
The Python CLI remains a development protocol reference, not an app dependency.

The Sofle shortcut is Layer 3 V (bare F23, held until actual key release). Its
patch is applied in the canonical QMK checkout and the same built UF2 was written
to both user-selected halves. The second half's normal USB startup check awaits
the user-deferred reconnect.
Supported text is 1–1024 bytes of US ANSI printable ASCII plus LF/TAB. No real
clipboard was read by the agent; the helper served the user's successful test.
Hardware deployment and permanent helper installation are tracked above. The
user subsequently authorized committing, merging and pushing both the DeskHop
feature and its matching QMK shortcut. Combined validation and packaging evidence are in
[the clipboard record](docs/testing/clipboard-keyboard.md). See the
[workflow](docs/clipboard-keyboard.md), [native app](macos/DeskHopClipboard/README.md)
and [QMK proposal](docs/clipboard-qmk.patch).

## Clipboard task requirements and original scope

Latest direction: make the feature symmetric. Pressing the shortcut while either
Mac is selected requests the opposite Mac’s current text only while its helper
is connected; otherwise it is a no-op. The keyboard may attach to either Pico.
The original one-way setup below is a supported subset of this design.

Benji requested a new task to implement fixed-size, on-demand text transfer from
personal Mac A to work Mac B. A shortcut on B requests A's current clipboard;
accept the entire supported text only if it fits in 1024 bytes, otherwise reject
it. No truncation, unlimited streaming or old-cache fallback. Validate the full
message before emitting paced, cancellable keystrokes on B. No software is to be
installed on B, and B's clipboard is neither read nor changed.

**Latest explicit helper decision:** Benji chose **Swift**, not Zig, and wants a
native macOS **menu-bar app**, easy installation, and automatic startup. Provide
a normal `.app` bundle and convenient packaging/install instructions, plus a
user-visible **Launch at login** option using the supported macOS login-item
mechanism. A user-session login item is appropriate for clipboard access; do not
make a root/system boot daemon. Include connection status, Pause/Resume and Quit
without displaying or logging clipboard contents. The later “run the app and
flash” instruction authorizes this hardware deployment and normal app launch;
the later “Make the helper permanent” request authorizes installing it in
Applications and enabling its login item. Pin the
supported macOS version and document signing/notarization
limitations honestly; do not disable Gatekeeper or alter security settings.

The new task was requested as `Implement one-way 1 KiB clipboard typing`, in its
own worktree based on main. These requirements supersede the earlier exploratory
discussion of a Zig CLI helper. Keep that feature on its own branch; integrate
the published v0.113 baseline there. The later deployment instruction supersedes
the original development-only scope.

## v0.113: confirmed saves and serial config

On the connected Pico's USB serial console, type `config` and Enter. This is a
separate, local-only command: no A/B parameter, firmware upload or change to
`bootloader A|B`. It reboots that Pico into the same configuration mode as L3-C;
open the newly mounted DESKHOP `CONFIG.HTM` in Chrome and connect to DeskHop.
The other Pico remains in normal mode and can receive confirmed settings writes
over UART. Use the config page's Exit action to return to normal operation.

The command waits for actual USB completion of its response and UART drain,
rejects active/dirty updates and competing maintenance, and cancels on a stalled
reply or terminal disconnect before authorization. `accepted` is permission to
reboot, not proof that config USB enumerated; observe the configuration device.
In configuration mode another `config` returns `already_active` without exiting
or rebooting. Invalid arguments are rejected. Unsaved RAM edits can be lost on
entry, as with the keyboard shortcut. The command does not save settings.

This follow-up includes v0.112 confirmed saves. Validation and physical evidence
are tracked in [the v0.113 record](docs/testing/serial-config-v113.md). Benji
separately authorized commit, merge and push after successful verification.

All deep-tier checks passed in 427.151 seconds and the ARM build passed. The
normal upgrade completed in 23.625701 seconds without a retry or power cycle;
both Picos passed fresh full-slot CRC `f530270f`, and A's saved settings were
unchanged. Actual serial `config` on A mounted `/Volumes/DESKHOP` with the exact
current config page. A second command returned `already_active`; neither Pico
rebooted. After a safe disk unmount, the existing configuration Exit report
returned A to normal USB mode. Final status confirmed both v0.113 builds, idle
updaters and an unchanged B boot session. Benji has now accepted typing,
right-click, switching, focus arrows and zoom assist, and authorized commit,
merge and push once verified. Benji then reported **"Save looks good"**, completing
the release acceptance gate. The requested Save check made no settings edits;
this is user-observed acceptance, not an agent-captured browser receipt or an
edited-value persistence test. The device is back in normal mode. The clipboard
feature is being implemented in its separate task, not in this release.

## Previous deployment: v0.112 confirmed two-Pico configuration saves

Branch `codex/confirmed-config-saves` implements acknowledged per-Pico apply and
verified persistence. All 66 deep-test steps and the ARM build passed. The first
two guarded attempts hit the ROM read hang before writing; a checked normal
reboot also failed. Benji power-cycled the pair, then the fresh normal-mode retry
succeeded in 23.728236 seconds. Both Picos then ran verified v0.112 (full-slot CRC
`e49caa16`), with both cores progressing and A's saved settings byte-identical.
B auto-propagated using 1024 pages, zero words and zero retries. Evidence:
`build/updater/runs/20260916T214920Z-zzaryspy/` in
`/private/tmp/deskhop-confirmed-saves.X8z0OT`.
Physical input and configuration-page acceptance were completed on the
superseding v0.113 release above, which includes this implementation. See the
[protocol, UI and validation record](docs/testing/confirmed-config-saves-v112.md).

The updated page probes both Picos before new writes. Ordinary changes report
RAM application separately from Save; border pairs apply together on Save.
Successful Save explicitly reports **A and B saved to flash and verified**.
Timeouts mean unknown, not failed or saved. Partial outcomes identify each
physical board. Retry Save explicitly after connectivity is restored; unconfirmed
edits survive Read so the peer is not skipped. Read itself still shows only the
connected board's values. A warning means both boards saved but their settings
digests differ; untouched historical differences are not silently synchronized.

Use the newly embedded page after upgrading both Picos. An old page retains the
old unacknowledged behavior; a new page refuses writes if either board does not
support confirmation. Save is not atomic across boards or power-loss-safe.

## Previous accepted device release: v0.111 firmware-advertisement startup guard

Benji authorized the narrow follow-up implementation. Firmware metadata
advertisements are now suppressed until monotonic uptime reaches one second;
the heartbeat task continues activity, button, modifier, zoom and selection
synchronization during that grace. There is no sleep, USB-presence requirement,
protocol change, timeout extension or new configuration setting. Existing
config/maintenance and in-progress UF2-drop behavior is preserved.

This is a bounded mitigation for the observed direct-device startup pattern,
not a guarantee that every USB device/hub has finished enumerating. It does not
address later hotplug stalls. At acceptance both Picos ran verified v0.111, and
Benji confirmed "Everything works normally" for the full functional checklist.
The accepted change set was developed on `codex/firmware-transfer-profiling`.
Benji subsequently authorized merging it into main and pushing the fork. See the
[implementation and validation record](docs/testing/firmware-startup-guard-v111.md).

All 64 deep-tier steps (including 141 updater tests) and the ARM build passed.
The prepared candidate is `build/releases/deskhop-v0.111-yq5wa62e/manifest.json`
in `/private/tmp/deskhop-transfer-profile.Zi4FBl`, full-slot CRC `54001839`.
Complete modeled transfers to the exact frozen v0.110 receiver passed in both
directions, with 1024 pages and no words/retries.

The authorized hardware upgrade completed in **23.740171 seconds**, versus
47.821911 seconds for v0.110. A served 1024 pages with zero word requests and
zero page retries. Peer wait/settle fell from 37.759860 to 13.481009 seconds;
source-profile elapsed fell from 36.129854 to 10.746857 seconds. These are two
observed upgrades, not a repeated controlled benchmark or universal speed promise.
Backups, stock `load -v` byte verification, unchanged saved settings, automatic
B propagation/reboot, both fresh full-slot CRCs and progressing cores passed.
Evidence: `build/updater/runs/20260916T202228Z-1oc8iom4/` in that worktree,
including a separate `user-acceptance.json`; the original result is unchanged.

## Previous accepted device release: v0.110 transfer profiling

`codex/firmware-transfer-profiling` investigates the approximately 37-second
peer-propagation phase. It adds sparse sender-side history observations that
survive the receiving Pico's reboot; it does not change transfer policy.
The authorized upgrade completed in 47.821911 seconds using normal verification.
Both Picos passed fresh full-slot CRC checks and Benji confirmed "Everything
works normally" for the full input/switching/arrows/zoom-assist checklist.
The profiling source is included in the accepted v0.111 change set above.
See [the timing baseline and diagnostic plan](docs/testing/transfer-profiling.md)
and [the revised future-project priorities](docs/future-projects.md).

All 61 deep-tier steps (including 141 updater tests) and the ARM build passed.
Frozen candidate: `build/releases/deskhop-v0.110-2ifjuswm/manifest.json` in
`/private/tmp/deskhop-transfer-profile.Zi4FBl`; full-slot CRC `56cf6a40`.
Evidence: `build/updater/runs/20260916T194457Z-1lktwwdf/` in that worktree,
including separate `user-acceptance.json`. Stock byte verification and unchanged
settings passed; B propagated/rebooted without a retry or power cycle.
Use its matching updater for the new history-event names; older host parsers
reject them. The v0.111 publication includes this matching updater.

The new events confirm A served legacy words: zero accepted page requests,
65,537 word requests, 36.129854 seconds from capability-response queueing to the
last word request. The 37.759860-second peer wait remains dominant. USB-host
startup blocks core 1 for 500 ms and is a timing lead, but does not by itself
explain the missing accepted page requests. See the investigation for the
next targeted negotiation/startup diagnostics; no transfer fix is claimed.

The initial hardware-free follow-up reproduced the source's words-only
history using a 500 ms core-1 pause plus real mouse-report traffic. Quiet
traffic alone did not produce that signature. A delayed-advertisement fixture
then completed all 1,024 pages without word fallback or page retries, with
exact image/settings checks. The new startup witness suite and real USB-host
timing assertions are retained in the tests; that investigation did not change
firmware policy. It recommended deferring only the firmware advertisement until
one second after boot, preserving the heartbeat task's other state synchronization.
This is a bounded direct-device startup mitigation, not universal USB readiness.
The now-authorized v0.111 implementation is described above.

## Current host updater policy: normal verification by default

The host-only updater simplification introduces `VERIFY_MODE=normal` (default)
and opt-in `VERIFY_MODE=thorough`; direct CLI calls use
`--verification-mode normal|thorough`. It does not change DeskHop firmware,
bump its version, reflash either Pico, or accelerate peer propagation.

Normal flashing retains the full firmware backup, all 4096 saved-settings
backup bytes, stock `picotool load -v` full byte verification, exact settings
readback, identity/USB/session/media gates, bounded peer rollout, core/history
checks, and one fresh expected-CRC scan on each Pico after reboot. It omits only
the duplicate host firmware readback and the wrong-CRC/repeated-correct-CRC
diagnostic scans. Thorough flashing retains the former complete sequence.

Use `make verify` for the normal read-only health check, or
`make verify VERIFY_MODE=thorough` for correct/wrong/correct CRC testing.
Neither read-only mode enters ROM, writes settings/firmware, requests a reboot,
or performs a ROM firmware readback. The mode does not relax failure handling:
no automatic retry, power cycle, device reselection or recovery bypass.

The original 134 updater tests passed (141 with v0.110 history coverage).
A normal read-only verification passed on both
installed v0.109 Picos in 3.367517 seconds, with one fresh CRC scan each and no
reboot or flash. The v0.110 upgrade above now validates actual-write normal mode
on hardware: 47.822 seconds versus the earlier v0.109 thorough run's 50.628.
Readback/diagnostic phase costs fell about 3.159 seconds; the peer phase did not
improve. This is a comparison across releases, not a controlled same-image trial.
The accepted v0.109 deployment below retains its original sequence and evidence.
See [the updater guide](docs/updater.md) and
[the normal-mode verification record](docs/testing/normal-upgrade-verification.md).

## Previous accepted release: v0.109

Implemented on `codex/configuration-validation-v0.109`, based on accepted v0.108,
in `/private/tmp/deskhop-config-validation.I4A81W`. It resumes the preserved old
draft without replacing the current USB, timer UI, verification, keyboard or
update fixes. All 61 deep-tier steps and the ARM build passed. Benji then
authorized an AFK deployment: both Picos now run firmware-verified v0.109.
After returning, Benji confirmed "Looks good; please merge and push" in response
to the requested typing, mouse/right-click, switching and config-page Read/Save
checks, accepting the release and authorizing publication. The contract and evidence are in
[the configuration-validation record](docs/testing/configuration-validation-v109.md).
Frozen manifest: `build/releases/deskhop-v0.109-6wekbwwa/manifest.json`
(in the canonical repository); full-slot CRC `9ea98c93`.
Deployment evidence: `build/updater/runs/20260916T181039Z-t7wuxvw8/` in the
canonical repository. The single maintained-updater run took 50.627909 seconds;
A's exact firmware readback and all 4096 saved-settings bytes passed, B propagated
and rebooted automatically, and both boards passed fresh correct/wrong/correct
CRC checks with progressing cores. No retry or power cycle was needed.
The automatic journal retains its original `input_acceptance=pending`; a separate
`user-acceptance.json` records Benji's later confirmation. The frozen deployed
image is unchanged by committing or publishing the source. The following v0.108
record is historical and does not supersede this release.

## Previous accepted release: v0.108

Both Picos were upgraded and verified on 2026-09-16 using the frozen v0.108
candidate. Benji then confirmed "Everything works normally" for typing and
modifiers, trackball and keyboard-generated right-click on both Macs, switching
both ways, focus arrows and zoom assist, and authorized merging/pushing to main.
This release includes the four v0.107 upstream fixes and the v0.108 diagnostic
freshness-contention repair. Configuration format 10 and UART frame version 1
are unchanged; QMK was not modified.

Evidence: `build/updater/runs/20260916T173830Z-j3n0vqi7/`. The ordinary maintained
updater completed in 50.815672 seconds, with stock picotool and no debugger,
retry, power cycle or cable move. A's full 262144-byte independent readback
matched the candidate and all 4096 settings bytes were unchanged. B's automatic
receive/reboot was observed, then both boards passed fresh correct/wrong/correct
CRC checks with advancing cores, stable new boot sessions and idle updates.
Full-slot CRC is `80c1302f`; boot metadata CRC is `c60094e1`.

See [the v0.108 deployment record](docs/testing/verification-contention-v108.md)
for exact identities, timing and acceptance limits. The USB-ROM hang remains
unresolved and is parked at Benji's request; this successful upgrade does not
prove it fixed. Batch transfer acceleration remains unproven. Configuration
validation is addressed by the accepted v0.109 release above; broad
reboot/power-loss safety is still outstanding.

The following development/deployment sections are historical. Statements there
that v0.108 was uninstalled, or that main/devices remained at v0.106, describe
those earlier checkpoints and do not override this current release record.

## v0.108 development and pre-deployment history

`codex/upgrade-reliability-v0.108` extends the uninstalled v0.107 upstream
integration with bounded asynchronous retries of the post-scan freshness check.
Transient lock contention must defer a result, not permanently turn it into
`UNVERIFIED busy`; real image changes and expired deadlines still fail closed.
The source investigation also separates this firmware bug from the earlier ROM
USB backup timeout. The repair was built/tested without hardware; the later
approved no-flash experiment is recorded below. Both stored images and `main`
remain v0.106; the old frozen v0.107 image is retained as historical evidence,
not replaced or relabeled. No main merge or push has occurred.

Implementation commit `34ed079` passed all 57 deep-tier steps (119 updater tests)
and the ARM build. The new frozen candidate is
`build/releases/deskhop-v0.108-07hkmacr/manifest.json`, full-slot CRC `80c1302f`.
This is the pending repair candidate, superseding v0.107 for future deployment.
It has not been installed or hardware-accepted. The production ROM transport
is unchanged. The approved one-shot no-flash experiment
`build/updater/runs/20260916T152856Z-uid-first-c26huglr/` read A's exact v0.106
image in 0.573 seconds without preceding `info`, then timed out during the sole
normal-reboot command. No firmware/settings writes or retries occurred. A's
serial port was absent afterward. Following the user's manual power cycle,
read-only recovery `build/updater/runs/20260916T153320Z-el69g00x/` passed the
complete correct/wrong/correct CRC sequence on both boards, plus sampled core
progress, identities, history, idle update and media checks. Both are back on
accepted v0.106. The original experiment remains failed; its reboot process
stalled on a preliminary four-byte ROM identification read before sending the
actual reboot command. This is not a validated workaround or permission to
retry flashing, and v0.108 remains uninstalled.

A subsequent approved debugger diagnostic
`build/updater/runs/20260916T155413Z-observe-stock-_3__pscp/` stopped at picotool's
`main+0` because the observer rejected extra shared-library breakpoint matches.
It never resumed picotool or sent a ROM command: this was a diagnostic setup
failure, not another hardware hang. A had already entered disk-free ROM, so the
user power-cycled both boards. Read-only recovery
`build/updater/runs/20260916T155907Z-392krms2/` passed the full verification
sequence on both unchanged v0.106 images. No firmware/settings writes or ROM
retries occurred. The corrected observer passed synthetic multi-location and
late-entry rejection tests plus exact entry/arming on stock picotool's non-USB
`help` path. The underlying intermittent hang remains unresolved.

The separately approved corrected diagnostic
`build/updater/runs/20260916T163257Z-observe-stock-andjfs10/` then passed its
exact v0.106 read, normal A reboot and application health checks. Independent
`verification/` passed the full correct/wrong/correct CRC sequence on both boards.
No firmware/settings writes or power cycle were needed. The capture showed no
halted endpoint or failed transfer, so it contains no failure-status reply.
The debugger slowed the read to about 2.2 seconds versus the earlier 0.57-second
uninstrumented read and may have masked a timing issue. This is not a hang fix
or acceptance of v0.108. No further live test or flash was attempted.

The subsequently approved failure-only diagnostic
`build/updater/runs/20260916T165604Z-error-only-69_ewv92/` also passed the exact
read (0.546 seconds), normal reboot and both-board application health without
triggering an error breakpoint. Its independent verifier passed both correct
CRCs, then A returned the known `UNVERIFIED busy` on the deliberate wrong-CRC
query; B correctly rejected that wrong CRC. The verifier stopped before the
final scan and remains failed. No firmware/settings writes, automatic retries
or power cycle followed. Both still run v0.106; the pending v0.108 contention
fix is not installed, and the USB-ROM hang remains unresolved.

The next explicitly approved batch
`build/updater/runs/20260916T171133Z-error-batch-9x5q9iao/` completed all five
no-flash exact reads, normal A reboots and both-board health checks. Ten stock
processes exited zero without triggering the error observer; reads took
0.544–0.555 seconds. A's final boot is `eadf5e163654fec3`; B stayed
`8d9032bbb7032771` throughout. The separate final verification then passed A's
correct CRC but stopped on B's `UNVERIFIED busy`, with no retry. All five ROM
cycles are complete, but verification and the overall batch remain failed.
No firmware/settings writes or power cycle occurred; no extra cycle or hardware
command followed. This is additional successful diagnostic evidence, not a
USB-hang fix or hardware acceptance of v0.108. The five-cycle authorization is
exhausted.

See [the v0.108 repair record](docs/testing/verification-contention-v108.md)
and [the ROM backup investigation](docs/testing/rom-backup-timeout-investigation.md)
for validation, boundaries and the no-flash experiment evidence.

## Historical candidate: upstream fixes for v0.107 (released in v0.108)

`codex/upstream-fixes-v0.107` is a separate candidate based on accepted `main`
`1da1af2`, incorporating upstream through `c220d0c` selectively: #369's
byte-safe USB DPRAM copies, #370's PIO USB transaction retries, the remaining
#359 per-report keyboard layouts, and #364's screensaver timer units in seconds.
The USB vendor fixes are unchanged from upstream; keyboard capacity guards and
exact timer conversion are adapted to this fork. The custom hotkeys, keyboard
LED indication, zoom assist, keep-awake controls, UART framing and updater are
retained. Existing timer durations are not migrated or rewritten.

This is not a new hardware-accepted publication: `main` and both stored images
remain v0.106. The authorized flash attempt failed before writing, during the
first ROM backup read. After a power cycle both applications returned and passed
a fresh full-slot CRC scan, but the complete verification sequence remains
blocked by A's intermittent post-scan `busy` verdict.
No firmware write, retry, main merge or push has been performed for this candidate.
The integration scope, test evidence, protocol limits and required physical
acceptance checks are recorded in
[the v0.107 integration record](docs/testing/upstream-fixes-v107.md).
All 55 deep-tier steps and the ARM build pass. Frozen candidate:
`build/releases/deskhop-v0.107-607q82je/manifest.json`, full-slot CRC `6579b48f`.
Use this explicit manifest for a subsequently authorized flash; the canonical
checkout's earlier `latest.json` pointer is not this candidate.

Failed attempt: `build/updater/runs/20260916T144538Z-wt0lug3l/`, first backup
timeout after 10.127 seconds (picotool exit 157). Identity/session pinning passed;
`write_started=false`, `reboot_requested=false`. CDC retention, libusb debug and
pinned selection did not eliminate the intermittent ROM read failure.

Recovery checks `20260916T144742Z-mkmywcjh` and `20260916T144841Z-8bmnj2nl`
under `build/updater/runs/` issued no write/reboot. The second run passed both
v0.106 images against CRC `68eba065`, then both negative controls, but A's final
correct-CRC scan returned `UNVERIFIED busy`; both journals remain failed. Both
applications have stable new boot sessions and advancing cores. Source review
identified a post-completion nonblocking-lock recheck that latches transient
BUSY as a terminal verification failure. This is distinct from the ROM backup
timeout. No further flash or verification loop was attempted; v0.107 remains
uninstalled. See the detailed integration record above before further writes.

## Previous publication: accepted v0.106

Benji confirmed "looks good" after the requested physical input checks and
authorized committing, merging and pushing. `main` now includes the operationally
accepted v0.105 batch implementation plus the version-only v0.106 bump actually
running on both Picos, and the hardware-exercised pinned stock-picotool updater.
The source firmware is unchanged from the frozen v0.106 candidate. No extra
flash accompanies publication. Batch use/speedup remains unproven; this merge
does not convert successful deployment into a performance claim.

The detailed current evidence is in
[the v0.106 hardware record](docs/testing/batched-transfer-hardware-v106.md).
Clean integration validation passed all 42 fast-tier steps (118 updater tests
included) and a fresh ARM build. Rebuilt BIN and UF2 match the installed frozen
v0.106 candidate byte-for-byte. The host fix is `b1d1c8b`; the accepted version
bump/hardware record is `40d4c8a`.
Earlier deployment/publication sections below are historical; their then-current
version, acceptance and branch statements do not override this section.

Still outside this integration: unfinished configuration-validation changes
in its worktree; broader reboot/power-loss safety work; the v0.107 upstream
candidate described above; and proposed batch-mode,
negotiation/retry/fallback diagnostics. The old upstream replay/selective
branches are superseded alternatives, not additional fixes to merge. Seventy
untracked ` 2` copies match historical `03d85db` blobs exactly and remain
untouched; they are not unique work and were excluded from validation/publication.

## v0.106: pinned updater succeeded; both Picos verified

Benji subsequently authorized integrating the successful no-flash procedure
into the maintained updater, adding safety regression tests, and retrying the
prepared v0.106 upgrade. This supersedes the earlier diagnostic-only boundary
below. After deployment and verification, Benji confirmed "looks good" and
authorized committing, merging and publishing the device-tested changes.
The host change establishes physical identity with one command, binds the
observed USB session, uses stock bus/address selection for later commands, checks the pin
before every operation and after reads/writes, and expires it on failure or
reboot. It preserves backups, independent readback, unchanged-settings checks,
fresh both-board diagnostics, disk-free mode and the no-retry policy. All **118
updater tests** pass, including 36 platform tests for malformed/ambiguous identity,
changed connections, expired sessions, transport failures and no retries. An
independent safety review found no blocker. The frozen version-only v0.106
candidate remained unchanged; no firmware rebuild was needed for host edits.

The authorized upgrade, `build/updater/runs/20260916T011723Z-s6a3wjja/`, completed
one serial ROM entry, one identity command, firmware/settings backups, verified
load, exact independent readback, unchanged settings and normal reboot. Every
post-identity ROM command used pinned bus/address selection. Firmware backup
took 0.559 seconds, load/verify 3.948 seconds, independent firmware readback
0.558 seconds, and reboot 0.011 seconds. The normal application/peer-watch phase
began 7.567 seconds after preflight. No power cycle, cable move or ROM retry was
needed. A's settings SHA256 stayed
`aa816af793193a7ce487d391b49bf45d514dde09bd77d28255eb782e82a85464`.

B automatically propagated v0.106 and rebooted. The first full-slot scan
passed on both boards, but A returned `UNVERIFIED busy` during the intentionally
wrong-CRC scan (B correctly returned `FAIL crc_mismatch`). The original run
therefore remains **failed at diagnostics**, elapsed 48.332 seconds, not
relabeled as a fully successful run. Separate read-only verification in
`build/updater/runs/20260916T011840Z-krk7l5zw/` passed in **5.860 seconds**:
fresh correct/wrong/correct checks on both boards, full-slot CRC `68eba065`,
metadata/boot CRC `2cd31c9d`, exact identities, stable boot sessions and advancing
cores. It issued no flash or reboot. Current sessions are A `3ad7279fab2beea7`
and B `3da3479a30e83d0f`. Benji confirmed "looks good" after the requested input
checks. This is operational acceptance, not evidence of a batching speedup.

**Batch acceleration is not yet demonstrated.** The 64 same-attempt receiving
samples span 255,744 bytes in 34,478 ms (about 7.4 kB/s). None of their 2,016
ordered sample pairs exceeds the conservative legacy bound below; even the
largest margin is negative (-4,976 bytes). This is inconclusive about actual
batch use or fallback, not positive evidence of either. B's complete settle
phase took 37.347 seconds. Investigate negotiation and/or pacing before claiming
a speedup. Benji has now authorized merging the operationally accepted v0.106
implementation despite this explicitly documented performance uncertainty.
The host fix is being committed separately before firmware integration.

Read-only source review found no intentional version/role gate excluding this
105-to-106 transfer. Possible silent fallback paths are an unanswered single
capability probe after 100 ms or exhaustion of three page attempts. Normal
queued UART traffic takes priority over batch data, and source lock/flash timing
also affects throughput. These are hypotheses, not diagnosed causes. The next
useful firmware test should expose batch mode, negotiation, page retries and
fallback reason/counters in status; another uninstrumented version bump would
not distinguish them. No such firmware change or further flash was performed.

## Prior hardware diagnostic: pinned USB read and reboot succeeded once

Benji approved one no-flash experiment using stock picotool: identify A by its
physical flash UID, pin that ROM USB session, then select its bus/address for
one full-slot read and one normal reboot. The one-shot helper is retained at
`build/updater/probe_bus_address_once.py` (SHA256
`6de617deba82b2031627bad10dc8cedb5e2f14b011e0dc50398acb47939a911d`).
This is an experiment, not a change to the maintained updater. It retains CDC,
child-only `LIBUSB_DEBUG=4`, identity/media checks and the deployment lock.

Evidence: `build/updater/runs/bus-address-once-20260916/`. After one
`info -a --ser E6654854574C3E30`, stock picotool read all 262,144 firmware bytes
using `--bus 2 --address 5` in **0.557 seconds**. The read exactly matches frozen
v0.105, SHA256
`f4ac4870a80e0b7fc405cfe03bde67c4a117e75154e6710e12592f28b8443580`.
Normal reboot with the same selector succeeded in **0.011 seconds**. Registry
ID `0x100010224`, session `2306720922114`, location `34734080` and USB address
`5` remained unchanged in all four pin snapshots. These values apply only to
this USB session and must never be reused as persistent board identities.
There was no load, firmware/settings write, ROM-command retry or power cycle.

The original experiment remains marked failed because its final recovery
verification returned A `UNVERIFIED busy`, not a checksum mismatch; B passed.
A separate read-only verification,
`build/updater/runs/20260916T010755Z-uqvk8ve1/`, completed in **5.821 seconds**.
Both v0.105 images passed fresh correct/wrong/correct full-slot checks with CRC
`e4843d6a`, metadata CRC `6bffee14`, exact identities and advancing cores.
A's boot session changed to `e5a19899118972cf`; B's remained
`bdc0c71e9600a24b`. Both applications are restored and firmware-verified;
physical input acceptance remains separate.

This is promising evidence for identifying once and pinning the USB session,
not proof of a reliable fix. The probe also inserted identity/media checks:
identity completion to read start was about 87 ms, versus about 1 ms in the
failed attempt below. Thus this experiment does not isolate selector choice
from timing effects. Pins are checked observations, not an atomic held USB
handle; changed enumeration must abort. No production updater modification
or further flash is implied by the experiment's approval. Safely integrating
and testing session selection would precede a separately authorized upgrade.
The v0.106 candidate has **not** been installed, physical batching remains
untested, and published `main` remains limited to v0.104.

## Previous hardware test: backup timeout; unchanged v0.105 recovered and verified

Benji requested testing v0.105's batch path after publishing only v0.104.
Fresh read-only verification of both v0.105 images passed in
`build/updater/runs/20260916T004627Z-vpogrmr5/` (5.907 seconds). An isolated
worktree, `/private/tmp/deskhop-v105-hwtest.gUovwq`, on
`codex/test-v105-batch` changes only the version from 105 to 106 relative to the
batching branch. This makes the native newer-version rule trigger propagation;
it adds no feature, instrumentation, downgrade or safety bypass. Fast validation
and ARM build passed. The frozen candidate is
`build/releases/deskhop-v0.106-m7cxjizq/manifest.json`, full-slot CRC `68eba065`.

The authorized test attempt, `build/updater/runs/20260916T004919Z-9jsqm65k/`,
accepted one serial `bootloader A`, observed disk-free ROM and independently
matched A's physical UID. Its first backup then timed out after 10.074 seconds,
exit 157 (`RP2040 unknown error`), despite retaining CDC and child-only
`LIBUSB_DEBUG=4`. Total run time was 10.746 seconds. The journal records
`write_started=false`, `reboot_requested=false`, and failure at `backing_up`.
No firmware/settings write, load, propagation or retry occurred.

After failure A remained in disk-free ROM and `/dev/cu.usbmodem21203` was absent;
read-only USB inspection confirmed one vendor interface and active/nonbusy Mac
media clients. No automatic software restoration or flash retry was attempted.
Neither Pico was upgraded to v0.106, and the batch feature has still not been
exercised on hardware. **The stock-debug invocation is not a reliable remedy
for the intermittent ROM transfer timeout.**

Benji subsequently power-cycled and reconnected both sides. Initial read-only
recovery run `build/updater/runs/20260916T005106Z-r9_fwn_7/` stopped with B
`UNVERIFIED busy`, not a checksum mismatch. A separate fresh read-only run,
`build/updater/runs/20260916T005207Z-6rnyatsw/`, passed in 5.844 seconds: both
v0.105 images still match full-slot CRC `e4843d6a`, metadata CRC `6bffee14`,
correct/wrong/correct expectations, exact identities and progressing cores.
No firmware write or reboot was issued in either recovery check. New boot
sessions are A `614c4ce949545922` and B `bdc0c71e9600a24b`. Recovery is now
firmware-verified; physical input acceptance remains separate. Do not blindly
repeat the unchanged failed upgrade sequence.

For a future successful run, retain B's pre-reboot status samples from the
updater journal. With matching boot session, update attempt, peer source,
target version and receiving phase, an interval satisfying
`delta_received > 16 * (delta_uptime_ms + 2) + 512` exceeds the legacy protocol's
maximum progress and proves actual batch use. This follows from one four-byte
request per 250-microsecond updater task, no scheduler catch-up, page-rounded
progress and a frozen same-core status snapshot. It does not prove every page
used batching or that no fallback occurred. No additional serial observer is
needed. Keep `main` at v0.104 pending hardware results and user input acceptance.

## Historical publication boundary: main was v0.104; devices ran v0.105

Benji requested merging only physically tested changes and explicitly limited
`main` to v0.104. The completed dependency chain through `2509929` is included:
hardware-free testing and input fixes, keyboard-state recovery, UART integrity
and its v0.102 migration, the Bootloader button fix, serial bootloader commands,
and the reusable updater. Firmware/build/vendor/disk inputs match the accepted
v0.104 snapshot exactly (full-slot CRC `befb208b`, metadata CRC `4f648cd9`).

The host-only stock-picotool workaround is included as `499ee96`, cherry-picked
from `07fa0b4`. It retains CDC through ROM operations/reboot and enables
`LIBUSB_DEBUG=4` only for stock picotool children. It has been exercised on the
physical devices; no firmware changes are required. All 105 updater tests pass.

v0.105 batching (`0245392`) remains on `codex/batched-firmware-transfer`, not
merged into `main`. Although both Picos have v0.105 installed and verified, the
first upgrade used the old v0.104 receiver's legacy transfer path. The new
batch-transfer behavior still needs a physical new/new upgrade before merging.
The branch retains the detailed deployment record in
`docs/testing/batched-transfer-v105.md`.

This publication does not flash or downgrade either Pico. Both still run
v0.105, full-slot CRC `e4843d6a`, metadata CRC `6bffee14`. The normal updater
refuses a v0.104 downgrade; do not bypass that guard. Latest flash evidence is
`build/updater/runs/20260916T003027Z-v6d93apw/`: backup, verified write, independent
readback, unchanged settings, normal reboot and automatic peer propagation
completed. Its final diagnostic stopped on A `UNVERIFIED busy`; the separate
read-only run `build/updater/runs/20260916T003133Z-r795gjiq/` then passed fresh
correct/wrong/correct full-slot checks on both Picos. The original failed result
is preserved, not relabeled. Physical input acceptance remains separate.

Also excluded: unfinished configuration-validation work in its own worktree,
broad reboot-safety work, superseded selective/replay integration alternatives,
and newly fetched upstream `bff4d0c` (the integrated upstream baseline remains
`ce8abb6`). These are not hardware-tested additions to this publication.

Duplicate files with ` 2` suffixes appeared during the earlier branch operation;
70 were byte-identical to their corresponding files when inspected. They were
left untracked and untouched, not included in any commit. Review them before
preparing a new release, because source snapshots include untracked inputs.

The deployment notes below retain historical evidence; this section supersedes
their then-current branch, hardware and acceptance statements.

## Repository-owned updater (verification remains mandatory)

Use the root Makefile and `scripts/update_firmware.py` for future upgrades;
release-specific scripts under `build/flashing/` are retained historical evidence,
not the maintained entry point. `make` shows help. `make release` tests/builds
and freezes a validated candidate; `make flash-plan` previews without touching
USB. An explicitly requested `make flash` performs serial ROM entry, UID-targeted
backups, stock verified load, unchanged-settings checks, normal reboot, bounded
peer propagation and fresh both-board verification. Normal mode is now the
default; `make flash VERIFY_MODE=thorough` also retains the duplicate firmware
readback and correct/wrong/correct diagnostic sequence. `make verify` is read-only
in both modes and needs the serial port.

The profile in `config/updater.json` pins A/B's physical UIDs. Its callout
port can be stale. Check A's current path and pass `PORT=...` if needed.
Use the [helper CLI procedure](#pause-and-resume-the-helper-for-serial-diagnostics)
before live serial access. Offline tests and `make flash-plan` need no pause.
See [the updater guide](docs/updater.md) for tool paths, explicit
frozen-manifest selection, manual disk-free entry, compatibility limits and
failure recovery. Do not use mass-storage ROM, `reboot -u`, or automatic retries.
Normal upgrades require a candidate newer than both boards; an already-current
pair is verified without rewriting. UART framing changes require a separate
migration, not this automatic workflow.

Evidence is retained under `build/releases/` and `build/updater/runs/`, including
the selected verification mode. Both modes keep the backups and programmed-image,
settings, identity and health checks described above; thorough mode collects
additional diagnostic evidence. Preparation can reuse the same validated
candidate when inputs are unchanged. Historical live upgrades exercised the
sequence now called thorough, including independent firmware readback. Offline
test doubles alone are not evidence of physical USB/ROM behavior. Ask Benji to
check normal input after any future successful device verification.

Host-only validation on 2026-09-15 passed all 99 updater tests, all 40 fast-tier
steps, ARM configuration/build, default Make help, and hardware-free preview.
A second preparation reused the validated candidate. The frozen
`build/releases/deskhop-v0.104-0x2bs1w1/manifest.json` still identifies full-slot
CRC `befb208b` and BIN SHA-256
`32ebaeada1de04f5bc347caa0f4b5d6173e1afe433a9a86dc2d1d7c00ad241e8`,
identical to the accepted deployment. No USB inspection, serial command or
picotool invocation against hardware occurred in this validation.

On this Mac, picotool is currently not on `PATH`; pass `PICOTOOL` explicitly
for a future authorized flash/verify. The previously used installation is
`/Users/benji/.codex/worktrees/9235/DeskHop/build/tools/picotool-2.3.1/picotool/picotool`.
That external tool dependency is not hardcoded in the maintained Python scripts.

### First live updater run: already-current pair, 2026-09-15

On Benji's subsequent "Flash" request, `make flash PICOTOOL=…` reused the frozen
v0.104 candidate and correctly took the already-current verification path. No
bootloader command, flash write, or reboot occurred. The first run stopped on
A's `UNVERIFIED reason=busy` after reading all 262,144 bytes; B passed. Evidence:
`build/updater/runs/20260915T210348Z-a826uiym/`. The post-scan firmware recheck can
conservatively invalidate a complete scan on a single failed nonblocking lock
acquisition. This was not a reported checksum mismatch, and no safety check was
bypassed or flash command retried.

A separate read-only `make verify PICOTOOL=…` then completed in 5.617 seconds.
Both boards passed the full correct/wrong/correct verification sequence with
CRC `befb208b`, unchanged boot sessions and advancing cores. Combined history
checks and unchanged active/nonbusy Mac media checks passed. Evidence:
`build/updater/runs/20260915T210433Z-y3kn8rst/result.json`, with
`firmware_verified=true`, `write_started=false`, and `reboot_requested=false`.
At this stage only the live diagnostic path had been exercised; serial ROM
entry, upload and auto-propagation were tested subsequently as recorded above.
No firmware or QMK changes were needed for this diagnostic run, and no new
user-input acceptance was claimed.

## Accepted v0.104: serial bootloader entry (physical command check pending)

`codex/serial-bootloader` adds `bootloader A` and `bootloader B` to the production
USB serial console. These commands select the **physical Pico role**, not the
focused Mac or the console's local/remote position. No keyboard gesture is needed
once this firmware is running. Both boards now execute v0.104. A was flashed after
the user pressed Layer 3 A; full external readback matched and saved settings were
unchanged. B automatically updated from v0.103 without a power cycle or cable
move. Fresh full-slot scans on both boards match `befb208b`, with both cores
advancing. Benji confirmed "Everything is working fine" after the requested
typing, trackball-button and switching checks. Actual serial-command bootloader
entry remains separately untested; no `bootloader` command was sent during this
deployment.

The command only enters disk-free USB ROM/PICOBOOT (`reset_usb_boot` interface
disable mask `1`). It does not transfer firmware. Picotool must upload through
the selected Pico's computer-facing USB cable on that cable's Mac. In particular,
`bootloader B` from A's console does not make B flashable through A's UART.
The usual path is to enter A, flash/verify/reboot A, then observe and verify B's
automatic update. The initial v0.103-to-v0.104 update used the existing keyboard
bootloader entry method; v0.103 does not understand the new console command or
its new remote request. There is no fallback to the legacy immediate-reset packet.

Local entry waits for actual USB completion of the reply and UART drain. Remote
entry uses a dedicated, correlated request/ACK; `peer_admitted_not_boot_proof`
means acceptance, not observed ROM enumeration. An absent, old, or silent peer
can produce `unconfirmed`. A timeout or terminal close cannot retract a request
already transmitted, so inspect the target before retrying. The command rejects
active/dirty updates, existing reservations/reboots, and recently served firmware
word requests (a conservative three-second source-side holdoff). The holdoff is
not proof that an offline or long-paused peer has a clean image. Reservations
exclude new firmware-update claims while the bounded maintenance operation waits.

See [serial maintenance details](docs/diagnostics.md#serial-maintenance-v0104-deployed-physical-command-acceptance-pending)
for response meanings, timing, cancellation, compatibility, and coverage boundaries.
The [v0.104 deployment record](docs/testing/serial-bootloader-v104.md) records tests,
artifact identity, readback/propagation evidence and pending hardware acceptance.
The flashed source was an uncommitted snapshot on `codex/serial-bootloader`, based
on `216a7f8`; it is not attributed to that base commit alone. This changeset
publishes the unchanged runtime/build sources from that snapshot. Exact files,
including new source files, and the patch are retained with the frozen image.
Saved configuration, UART-v1 framing, QMK, and ordinary diagnostic commands are
unchanged; the original config-validation and broad reboot-safety work remains separate.

## Previous deployment v0.103: Bootloader-button fix (input acceptance pending)

`codex/bootloader-button-fix` corrects the Web Config Bootloader button's boolean
payload and the missing firmware command allowlist entry. The firmware retains
the peer request through a full queue and defers local ROM entry until queued
UART traffic, DMA and the UART FIFO/shifter have drained. An active update or
dirty firmware image on the initiating Pico blocks this path. Actual-click/mock-HID
and 20 paired-production regressions cover the complete path in both test tiers;
generated pages and the embedded image are updated together. No remote execution
acknowledgement is added.
See the [v0.103 fix record](docs/testing/bootloader-button-v103.md) for validation,
artifact identity and safe hardware acceptance steps. UART/configuration formats,
settings and QMK are unchanged. Both Picos now run v0.103 from source `bbac34f`.
A's full external readback matched the artifact and its saved settings were
unchanged. B automatically updated from v0.102 without a power cycle. Fresh
full-slot scans on both boards matched `0c2fdeb0`; both-core progress passed.
User input/switching checks and a controlled physical Bootloader-button test
remain pending. v0.102 below is the previous user-accepted deployment;
the config-validation and reboot-safety fixes remain separate unfinished work.

## Previous accepted firmware: v0.102 completed fixes

The user requested publication and deployment of the completed fixes. The
`codex/release-v0.102` branch contains keyboard recovery `b8992dc`, followed by
UART integrity `5499e8f`, plus a release version bump. Both fix branches have
been pushed separately to the fork. Configuration validation (#4) and reboot
safety (#1) are **not included**. Main is unchanged.

See the [v0.102 release record](docs/testing/release-v102.md) for validation,
artifact identity, known limitations, and the required two-board migration.
Fresh release validation passed: fast 38/38, deep 46/46, ARM 2/2. The frozen
artifact's full-slot CRC is `dabb9b75` (boot metadata CRC `d9e9f64d`); the
hardware check is `verify 0.102 dabb9b75`.
**Both Picos were independently programmed, readback-verified, and normally
rebooted on 2026-09-15.** All firmware bytes matched; saved settings were unchanged.
The paired console check passed: both execute v0.102, have fresh stable boot
sessions and advancing cores, and pass fresh full-slot scans over the new UART
link. A repeat check passed after B's host cable was returned to its original
Mac. Benji confirmed "Working great" in response to the requested typing,
trackball/right-click, and switching checks on both Macs. v0.102 is now the
user-accepted deployment. LEDs/arrows, zoom assist, keep-awake soak and future
automatic firmware updates were not separately accepted in this check.

The draft notes below describe the original unversioned commits; v0.102 supplies
their required release version. Release source/artifact commit: `fea46a8`.

## Historical UART command integrity draft (released in v0.102)

The second ordered bug-fix draft branches from keyboard draft
`b8992dc16370bbb1ce00a238463ec6e8207d0883` on `codex/uart-command-integrity`.
See the [transport/migration note](docs/testing/uart-integrity-draft.md).
UART now protects version, length, type and payload with CRC32 and resynchronizes
after malformed frames. There is no legacy UART fallback. Initial rollout must
deliberately program both boards independently; subsequent compatible releases
retain protected automatic peer updates. The Web Config page uses a separate
12-byte CRC8 format. This draft preserves the keyboard state envelope and keeps
firmware 0.101/configuration 10: **UNFLASHABLE as a release** until the stack's
explicit version/migration plan. The v0.102 release above completes that migration.
Validation passed: fast 38/38, deep 46/46, ARM 2/2, 12 UART integrity scenarios,
72 inherited keyboard cases, and the additional queue/remount scheduling checks.

## Historical keyboard reliability draft (released in v0.102)

The first bug-fix-stack draft starts at `af100bc` on
`codex/keyboard-state-recovery`. See the [design and test note](docs/testing/keyboard-reliability-draft.md).
Ordinary releases now have a durable USB tail and session/focus-checked peer
snapshots. A 500 ms peer lease bounds remote holds during link outages; a 20 ms
synthetic lease repairs a lost lock-shortcut all-up. Keyboard backpressure no
longer requests a reboot. Mouse timeout/reboot safety is a later stack task.
This RAM-only draft keeps version 0.101/configuration 10 and is **not for rollout**;
its keyboard protocol requires both upgraded boards and a deliberate release
version bump. The v0.102 release above supplies both.

## Previous accepted deployment: v0.101 full-slot verification

Both boards ran v0.101 and completed input acceptance before v0.102. The
[deployment record](docs/testing/verification-v101.md) documents the new
`verify <build> <crc32>` command, native validation, and physical evidence.
It checks both boards using fresh incremental flash scans, executing-build
metadata, and both-core progress. Use the **full-slot CRC** from the artifact
manifest; the boot metadata CRC in `status` covers a different range. Results
explicitly describe scan snapshots.

Frozen artifact: `build/flashing/deskhop-v0.101-verification.uf2`, SHA-256
`571e1b24d59e36da1dfce58a05c26bdefdb4c2312e5a4982424f1c0b31c3ec87`.
The command is `verify 0.101 2db89640`; separate boot metadata CRC is
`be404f8f`. The source/artifact manifest is `build/flashing/v101-candidate.json`.
All 46 deep steps, six coverage layers, final affected checks, and ARM build
passed.

Pico A was flashed through disk-free PICOBOOT and normal reboot requested at
2026-09-15 09:07:13.250085 UTC. All 262,144 firmware bytes matched an independent
readback, and all 4,096 saved-settings bytes were unchanged. Only the vendor
bootloader interface (class 255) appeared. No RP2 boot object remained after
reboot, and the same 20 Mac media clients including subclasses (five direct
clients) were active and nonbusy.

A 44-status rollout capture over 23.223 seconds observed B receiving target
v0.101, reaching `reboot_pending`, then starting a new boot and advancing both
core counters to `update=confirmed`. There was one bounded peer timeout during
the transition. A's session is `37dad6e6dd90a647`; B changed from
`67023817d0aa5245` to `049fe6e4d5d3495e`. UIDs remain `E6654854574C3E30` (A)
and `E6654854577F2330` (B).

The subsequent serial smoke check passed in 5.537 seconds (11,448 bytes): five
statuses, two combined histories retaining nine A and three B rows without gaps
or overwrites, and three fresh image checks. Correct/wrong/correct expected CRCs
produced PASS/FAIL/PASS on both boards; every full-slot scan measured `2db89640`
with stable generations and both cores advancing. Scan durations were
1.046346–1.067426 seconds. B's complete flash was measured by its own firmware;
it was not read externally with picotool.

Benji confirmed "Everything works" after the requested typing, trackball/buttons,
and Layer 3 S switch to the other Mac and back check. Replugging was not separately
reported. No push has been performed.

## Previous accepted deployment: v0.100 update and core observations

The [deployment record](docs/testing/update-observations-v100.md) describes new
status rows for both core checkpoints and updater state, sparse history events,
and query-derived boot/update observations. The existing dual-core roles remain.
All 41 deep-tier steps, all six native coverage layers, final affected-suite
rechecks, and the ARM build passed. The frozen UF2 is
`build/flashing/deskhop-v0.100-update-observations.uf2`, SHA-256
`70f7d258d66e804ecd32596f70e42fbf00f052d67b2d7eaf55619dcf3ad16565`,
with boot metadata CRC `8397b53c`. Its source/artifact manifest is
`build/flashing/v100-candidate.json`. Pico A was flashed and normally rebooted
at 2026-09-15 00:46:02 UTC. Full independent A firmware readback matched;
all saved settings were unchanged. Disk-free enumeration and Mac media checks
passed. Two early serial snapshots showed B's old v0.99 session through legacy
status fallback; seven subsequent snapshots showed both running v0.100 with
stable new sessions and both core counters advancing. A session is
`e37cfda649031433`; B changed from `5b8f298bd669b78a` to `67023817d0aa5245`.
Both report boot metadata CRC `8397b53c`. Four combined histories retained eight
A and three B rows, including the new peer boot/progress observations, without
gaps or overwrites. The checker passed in 5.906 seconds (13,385 bytes).
Benji confirmed "Everything works" after the typing/trackball/buttons and
Layer 3 S switch-and-back check on both Macs. The initial
rollout correctly reports `update=not_observed`: v0.99 supplied no pre-update
runtime/target information. This does not independently verify B's flash.
That release was locally checkpointed as `989192b`; it did not independently
verify the full images. The v0.101 deployment above adds that assurance.

## Previous accepted deployment: v0.99 peer history

`history [count]` collects both boards by default and interleaves their fixed
snapshots, labeling every row A or B. Timing across boards is approximate;
each board's sequence stays ordered. A missing peer still permits local
history. The [deployment record](docs/testing/peer-history-v099.md) describes
the format, bounds, protocol, and validation. v0.98 was accepted and locally
checkpointed as `8560d5f`; it is the previous accepted release.
v0.99 passed all 39 deep-tier steps, six native coverage layers, and
the ARM build. The frozen UF2 is
`build/flashing/deskhop-v0.99-peer-history.uf2`, SHA-256
`0aa74de576024944c7c8195be922bd5dcc48c7f9826b5c528884381f127db9d7`,
with boot CRC metadata `ce70e3d6`.

Pico A was flashed and normal reboot requested at 2026-09-15 00:09:48 UTC
(September 14 locally), after Layer 3 A entered disk-free PICOBOOT. Only the
vendor interface (class 255) appeared, with no mass-storage interface. Its old
image exactly matched v0.98; all 262,144 new firmware bytes matched an
independent readback and all 4,096 saved-settings bytes were unchanged. Mac
checks before and after found five active, nonbusy media clients and no RP2
boot object after reboot.

Seven serial status snapshots all returned `peer=ok`:

| Board | Physical flash UID | Executing build | Boot session | Sampled uptime range |
| --- | --- | --- | --- | --- |
| A | `E6654854574C3E30` | `0.99` | `bf0cb9dbdd5d6c39` | 34,948–39,868 ms |
| B | `E6654854577F2330` | `0.99` | `5b8f298bd669b78a` | 14,192–19,112 ms |

Both reported boot CRC metadata `ce70e3d6`. Four combined-history responses
across default/16/64 counts and terminal reopen returned the same five A
records and three B records, with matching boot sessions and no overwrites or
gaps. A recorded boot at 17 ms, USB mount at 295 ms, and HID interfaces at
543/548/555 ms. B recorded boot at 35 ms, USB mount at 443 ms, and its trackball
HID interface at 576 ms. B's later boot put these A events before its B events
in these initial merged lists. B's own history
and executing identity are now read remotely, while its flash integrity remains
independently unverified.

The checker passed in 5.731 seconds with 8,577 received bytes, including
fragmented/queued commands, invalid-count rejection, brief read pauses, and
reconnect. Benji confirmed "Everything works" after the requested typing,
trackball/buttons, and intentional Layer 3 S switch-and-back check on both Macs.
Replugging was not separately reported. A subsequent read-only status/history
capture at 00:12:17 UTC passed with the same builds and sessions. `history 16`
returned 13 A and 11 B records, including eight output changes per board:
both directions and both local and peer events on each. These physical rows
interleaved with no overwrites or gaps; the peer capture bound was 24,320
microseconds. Approximate ages do not prove cross-board causality or attribute
every transition to a particular input action. Evidence is in
`build/flashing/console-v099-switch-check.json` and its `.txt` transcript.
The v0.95–v0.99 changes remain unpushed.

## Previous accepted deployment: v0.98 local RAM history

Pico A was flashed and rebooted on 2026-09-14 at 21:28 UTC using frozen
`build/flashing/deskhop-v0.98-history.uf2` (SHA-256
`2214e8a1e206f3e6b7e14c7b69f0b4560842cbd1f8c6bab7ee8d6644b917bf55`).
Layer 3 A entered disk-free PICOBOOT: vendor interface class 255, no
mass-storage interface. All 262,144 firmware bytes matched an independent
readback, and all 4,096 saved-settings bytes remained unchanged. The Mac had
five media clients, all active and not busy, before and after; no RP2 boot
object remained after reboot.

All seven serial status snapshots returned `peer=ok` and increasing uptimes:

| Board | Physical flash UID | Executing build | Boot session | Sampled uptime range |
| --- | --- | --- | --- | --- |
| A | `E6654854574C3E30` | `0.98` | `4d718a3937cb36d7` | 31,765–35,140 ms |
| B | `E6654854577F2330` | `0.98` | `19877e4a63cdaeae` | 11,086–14,461 ms |

Both reported boot CRC metadata `4e15626f`. B's executing identity/build is
confirmed; there was no independent B flash readback or integrity check.

This slice adds `history [count]` for the connected board, backed by 64
compact records in RAM. Each event/gap row names its board; closing the
terminal preserves the history, and reboot clears it. Peer history follows
in the next slice. Four serial history responses, including after reconnect,
returned the same six A-tagged records: boot at 17 ms, USB mount at 268 ms,
HID interfaces 0/1/2 at 543/548/555 ms, and a peer output change A to B at
841 ms. The overwrite count was zero. No B history was retrieved.

Fragmented and queued status commands, invalid count rejection, brief read
pauses, and terminal close/reopen passed. Standard macOS `/usr/bin/screen` at
115200 also displayed help, the same local history, and two-board status with
the same sessions, then closed normally. Benji confirmed "looks good" after
the requested typing, trackball/buttons, and Layer 3 S switch-and-back/history
check. Those later history rows were user-reviewed; replugging was not
separately reported.
See the [deployment record](docs/testing/history-v098.md).

The 36-step deep tier, all six native coverage layers, and ARM build passed;
v0.98 has completed user input acceptance.
The v0.95–v0.98 changes have not been pushed.

## Previous accepted deployment: v0.97 peer status

Pico A was flashed and rebooted on 2026-09-14 at 21:03 UTC using frozen
`build/flashing/deskhop-v0.97-peer-status.uf2` (SHA-256
`dfd8ea758d430dd2683186de12b69006b4543d0410e88d74dcc2de20cea5c375`).
Layer 3 A entered the disk-free PICOBOOT path: only the vendor interface
appeared, with no mass-storage interface or additional media client. Official
picotool 2.3.1 selected A's flash UID. Its old firmware matched v0.96; after
loading, all 262,144 new firmware bytes matched an independent readback, and
all 4,096 saved-configuration bytes remained unchanged. The post-reboot Mac
check found no retained RP2 object or inactive/busy media client.

`status` now queries both boards through a bounded, request-correlated UART
exchange. The connected board prints first, followed by the peer's own
identity/build/session/uptime or an explicit error. The first query reported
A running v0.97 and `peer=timeout_or_unsupported`. A subsequent query returned
B running v0.97. At 21:06 UTC, all six serial smoke snapshots returned
`peer=ok` with these stable identities and increasing uptimes:

| Board | Physical flash UID | Executing build | Boot session | Sampled uptime range |
| --- | --- | --- | --- | --- |
| A | `E6654854574C3E30` | `0.97` | `4d4f8996e257d47d` | 187,376–189,571 ms |
| B | `E6654854577F2330` | `0.97` | `2440d7c7e9f8cd10` | 166,601–168,796 ms |

Both reported boot CRC metadata `9a2b3827`. Fragmented commands, two queued
status commands, a brief application read pause, and close/reopen passed on
`/dev/cu.usbmodem21203`. B's fresh executing identity/build is now confirmed;
there was no independent readback of B's flash. The CRC field is boot metadata,
and every status correctly reports `verification=not_implemented`.

The standard `/usr/bin/screen` terminal at 115200 also passed `help` and
two-board `status`, retaining the same sessions, and closed normally. No
special client software is required to use the console.

Benji confirmed typing, trackball movement/buttons, and Layer 3 S switching
on both Macs: "Working great. No replug needed." The v0.97 slice passed its
interactive input check before the v0.98 local-history deployment above. See
the [deployment record](docs/testing/peer-status-v097.md) for evidence and
[diagnostics.md](docs/diagnostics.md) for the protocol and planned slices.
The v0.95–v0.97 changes have not been pushed.

## Previous deployment: v0.96 disk-free maintenance

Pico A was flashed and rebooted on 2026-09-14 at 20:39 UTC using frozen
`build/flashing/deskhop-v0.96-maintenance.uf2` (SHA-256
`4e36e037ebb30c03c1707b8cd04c59bc79b227051aff4980285f7e732e17402e`).
Its old firmware exactly matched the v0.95 artifact. The new firmware passed
picotool verification and independent comparison of all 262,144 bytes; all
4,096 saved-configuration bytes remained unchanged. Configuration format is 10.

The local serial check confirms executing build `0.96`, boot CRC metadata
`d4fdee05`, fresh boot session `13d7da4d302c9de8`, and uptime increasing from
15,282 to 17,021 ms. UID remains `E6654854574C3E30`, port
`/dev/cu.usbmodem21203`. This transition used the old disk-enabled bootloader,
but it disappeared cleanly: no retained RP2 object and no inactive/busy media
clients were present after reboot. This does not establish that the earlier
Mac panic cannot recur. See the [deployment record](docs/testing/maintenance-v096.md).

The A/B maintenance entry points now request PICOBOOT without USB mass storage.
Physical BOOTSEL and invalid-image recovery still provide the UF2 disk.
Benji reported "Works well" after the input check. A second Layer 3 A entry
was inspected at 20:41 UTC: only the vendor interface (class 255), no mass
storage interface, and no additional media clients. Direct picotool access
worked. Pico A returned to normal operation without a flash; its subsequent
serial check passed and no stale USB/media state remained. This verifies the
disk-free maintenance path on A. At this stage, Pico B's executing version
remained independently unverified, and the serial console was read-only and
local-only. The v0.97 deployment above subsequently added and verified peer
status. A successful local flash or local-only response does not establish
peer propagation.

## Previous deployment: v0.95 first serial-console slice

After v0.95 the Mac panicked on an inactive `IOMediaBSDClient` timeout two
minutes after wake. An older bootloader disk had already remained inactive/busy
for hours. A flashing-related storage teardown issue is a credible suspect,
not proven attribution. See the [panic investigation](docs/testing/macos-panic-20260914.md).
The subsequent 20:33 UTC health check found no retained RP2 object or inactive/
busy media clients; Pico A's serial checks passed with session
`3152032dc4f341dd` and uptime 2,336,528–2,338,263 ms. Its reset cause is unknown.
Benji confirmed typing, trackball movement/buttons, and Layer 3 S switching on
both Macs before the v0.96 transition.

The v0.95 firmware added a read-only USB
serial console in normal and configuration modes. `help` and `status` report
the connected board's identity, compiled version, metadata CRC captured at boot,
random boot session, and uptime. Peer queries, history, and flash verification
were later slices; v0.95 explicitly reported them as unimplemented.
The [incremental design and hardware checks](docs/diagnostics.md) record the
agreed sequence, including both-board defaults and interleaved A/B histories.
Pico A was flashed and rebooted on 2026-09-14 at 19:35 UTC using the frozen
`build/flashing/deskhop-v0.95-console.uf2` artifact. Its SHA-256 is
`c08d7237d442ef23465b2e7ab1ba7517152c02a19ca6089c801c464e55ff1cf5`.
All 262,144 firmware bytes matched the independent readback; all 4,096 saved
configuration bytes remained unchanged. Configuration format remains 10.

macOS bound the new CDC function to its built-in AppleUSBACM driver and exposed
`/dev/cu.usbmodem21203`. Read-only physical serial checks passed for fragmented
help/status, stable identity, increasing uptime, a brief paused reader, and
close/reopen discarding a partial command without changing the boot session.
The standard `/usr/bin/screen` terminal also displayed help/status correctly;
the same session was observed at 77 seconds uptime. The executing version was
`0.95`, boot metadata CRC `237a0b65`, and physical UID `E6654854574C3E30`.
See the [validation/deployment record](docs/testing/console-v095.md).

Pico B's propagated version was not independently verified at this stage.
Initially the trackball was completely dead on both outputs while typing worked. Unplugging
and reconnecting only the trackball restored normal operation; Benji reported
"Works great after replug." This suggests a peripheral re-enumeration issue,
but its cause is not established. Repeat the check on the next update; the
passing serial checks alone do not establish input correctness.
The v0.94 entry below is retained
as deployment history. The remote branch has not yet been updated for v0.95.

## Previous deployment: v0.94 regression fixes

On 2026-09-14 at 18:41 UTC, Pico A was flashed from commit `6ddc1e1` on
`codex/hardware-free-test-framework`, using
`build/arm-validation/deskhop.uf2` in this task's worktree. Its SHA-256 is
`8e1471c435f38feebf1e4f9bb48e1eb9e07cc9fff4e807fbd748ee183e3be507`.
All 262,144 firmware bytes were read back and matched the validated v0.94 binary;
all 4,096 saved-configuration bytes were unchanged. Pico A then rebooted and
re-enumerated as `DeskHop Switch`, serial `E6654854574C3E30`.

The previous image was independently read as v0.92 (192), CRC `0x92f56c36`.
Firmware/config backups and readback logs are retained under `build/flashing`
in the isolated worktree. The main checkout remains at its prior version;
no QMK firmware or target-Mac settings were changed. Pico B is expected to pull
v0.94 automatically, but its version has not been independently read back.
Benji reported "Looks good" after the post-flash input/switching check. This is
a basic hardware smoke result, not an independent readback of Pico B's version
or an extended test of every mode.

The user entered A's bootloader with Layer 3 A. macOS retained a stale busy
`RPI-RP2` disk and failed to mount the new one, so the update used Raspberry Pi's
official picotool v2.3.1 via direct USB. `picotool --ser` selected the flash ID
`E6654854574C3E30`; the ROM USB serial `E0C9125B0D9B` does not select this device.
The tool was unpacked temporarily, without a system installation.

## Hardware-free validation framework (v0.94)

The `codex/hardware-free-test-framework` branch adds the executable framework
in [docs/testing/README.md](docs/testing/README.md). It builds v0.94 with
configuration format 10. Fast, deep, six-layer coverage and ARM validation all
passed before the Pico A deployment above. The v0.92 notes below retain the
previous main-branch/hardware snapshot; the deployment note above supersedes
their version status.

Run `python3 tests/run.py fast` before ordinary changes, `python3 tests/run.py deep`
for generated workloads, bounded core orders and source mutations, and
`python3 tests/run.py arm` for a hardware firmware build. `python3 tests/coverage.py`
produces source coverage. All commands run on the development computer/CI with
no software installed on either target Mac.

Read the [architecture decision](docs/testing/architecture.md) and
[coverage/fidelity matrix](docs/testing/coverage.md). Two isolated production-C
Picos, actual SDK queues and UART framing run under virtual time; separate tests
execute the real TinyUSB device/host stacks and production storage/update code.
An executable two-emulator UART experiment confirms that topology is feasible,
but current emulator peripheral/core limitations prevent full firmware boot.

The new tests drove fixes for HID/input bounds, mouse-button aggregation and
handoff/detach, lost selection-message recovery, and configuration save races.
Both Picos need v0.94 for the full new protocol semantics. Arbitrary update
power-cut recovery and multiple keyboard report collections remain limitations.
A passing software tier does not establish macOS/Karabiner behavior or physical
PIO USB timing. See the [validation record](docs/testing/validation.md).

## Source of truth

| Component | Local repository | Remote | Source / verified state |
| --- | --- | --- | --- |
| DeskHop | `/Users/benji/Documents/ChatGPT/DeskHop` | `git@github.com:benji-york/deskhop.git` | `main`: accepted v0.104 firmware plus the hardware-exercised host updater workaround; upstream `ce8abb6` integrated. Devices remain on verified v0.105 from the separate batching branch. See the publication boundary above. |
| Sofle/QMK | `/Users/benji/qmk_firmware` | `git@github.com:benji-york/qmk_firmware.git` | `master` at `469f5dc815` (`Map DeskHop reboot to Layer 3 Q`) |
| Physical carrier project | n/a | [jfedor2/screen-hopper](https://github.com/jfedor2/screen-hopper) | The installed two-Pico board shown in the setup photo |

Both remotes use SSH for fetch and push. The numbered QMK checkouts under
`/Users/benji/projects/qmk_firmware/` are superseded; do not build from them.
The full upstream merge was adopted on `main` on 2026-09-13. Alternative selective
and replay branches remain for comparison; they are not deployment targets.
The previous DeskHop clone at
`/Users/benji/Documents/Codex/2026-08-13/i/work/deskhop-benji` is retained at the
v0.91 state; build current firmware from the project path in the table above.

Known-good archived binaries are:

- `/Users/benji/Documents/Codex/2026-08-13/i/outputs/deskhop-v0.90-triple-q-reboot.uf2`
- `/Users/benji/Documents/Codex/2026-08-13/i/outputs/sofle-rev1-benji-deskhop-triple-q-reboot-rp2040.uf2`

The hardware-verified auto-start build is:

- `/Users/benji/Documents/Codex/2026-08-13/i/outputs/deskhop-v0.91-auto-start-jitter.uf2`

The v0.92 build flashed on 2026-09-14 was produced at this mutable build path
(which does not necessarily still contain that image):

- `/Users/benji/Documents/ChatGPT/DeskHop/build/deskhop.uf2`

Its SHA-256 is
`5f7a6703dab1e0ccb65eba71861ea7fd78c5ca03c435953ff859eab4ba41728d`.
The local Pico rebooted and re-enumerated as `DeskHop Switch` after the UF2
transfer, despite macOS copy warnings as the bootloader drive disconnected.
After a settling period, Benji reported normal operation in response to checks
of the trackball, switching, and keyboard right-click on both Macs. This is a
basic deployment smoke test, not an independent readback of both Pico versions.
Extended v0.92 zoom assist, timed jitter, and coordinated reboot tests have not
yet been recorded.

The current `main` snapshot builds v0.104; both Picos remain on the separate
v0.105 batching branch's image. The v0.92/v0.94 notes above are historical.
To reproduce hardware-verified v0.91,
use commit `c1e9420` or its archived binary. For the older hardware-tested v0.90
state, use commit `6d1cd12` or its archived binary.

## What the box is doing

The installed hardware comes from the `screen-hopper` project; the firmware in
this repository is Benji's fork of `hrvach/deskhop`. DeskHop is a hardware USB
KVM made from two Raspberry Pi Picos. Each Pico is a USB device to one computer
and a PIO-USB host for attached input devices. The Picos exchange fixed-size,
checksummed UART messages across the board's digital isolator. The computer sees
a `DeskHop Switch` composite device, not the original keyboard or trackball
directly.

Normal pointer output is absolute HID. DeskHop accumulates the relative deltas
from a physical mouse/trackball into a logical `pointer_x`/`pointer_y`, emits the
corresponding absolute position, and swaps outputs when that logical position
crosses the configured shared edge. Keyboard focus follows pointer focus.

This is deliberately not a software KVM:

- Nothing needs to run on either computer for normal operation.
- Clipboard and arbitrary data are never shared between computers.
- The host-facing sides are galvanically isolated.
- Before v0.95, normal host input to DeskHop was the standard one-byte
  keyboard LED report. v0.95 also accepts read-only serial
  diagnostic commands; those commands do not control the keyboard or mouse.
- Both computers normally need to power their respective Pico. If one side is
  unpowered, cross-Pico input routing, coordinated reboot, and firmware
  propagation cannot work.

Both Picos default to output A at a cold start. With v0.94 on both sides, a
rebooted Pico can rejoin the surviving peer's selected output.

## Physical topology

In the installed screen-hopper/DeskHop board, viewed in the same orientation as
the setup photo:

```text
               host USB                 host USB
             computer B               computer A
                  |                         |
          +-------+-------------------------+-------+
          |   Pico B       UART       Pico A        |
          |   (left)    <isolator>    (right)       |
          |      |                         |         |
          |  mouse-marked             keyboard-     |
          |  USB-A input              marked USB-A  |
          +------+--------------------------+--------+
                 |                          |
              trackball                  Sofle
```

The working arrangement is keyboard/Sofle on board A and trackball on board B.
There is one keyboard-marked input port and one mouse-marked input port; A and B
name the two output/Pico roles, not two keyboard sockets. The firmware currently
has `ENFORCE_PORTS=0`, so it can parse HID devices on either side, including the
Sofle's composite keyboard-and-mouse interfaces. From v0.131 the bootloader
letters identify physical Picos even if the keyboard is connected to B.

The firmware defaults place B left of A. The December 14 saved configuration
reverses those positions. Moving off A's right edge selects B and moving off
B's left edge selects A. A's left edge is free for Universal Control.

Board role is auto-probed from the isolator wiring at boot, rather than compiled
into separate A and B images. The same DeskHop UF2 is used for both Picos.

## Daily-use controls

### Native DeskHop hotkeys

These are the chords recognized by the v0.131 firmware. Except for slow
mouse, recognized chords are consumed and should not reach the computer.

| Keyboard input | Action | Notes |
| --- | --- | --- |
| bare `F24` | Switch A/B | Preferred explicit switch command. |
| Left Control + Caps Lock | Switch A/B | Legacy compatibility only; do not use in new keyboard mappings. |
| Right Control + Right Option/Alt | Toggle slow mouse | Deliberately also passes through to the OS. Speed is approximately quartered. |
| Right Control + K | Toggle edge-switch lock | Also prevents explicit F24 switching. |
| Right Control + L | Lock both computers | Uses each output's configured OS; both must be set to macOS in this installation. |
| Left Control + Right Shift + G | Toggle gaming mode | Relative mouse; pointer-edge switching disabled. F24 still works. |
| Left Control + Right Shift + Z | Reset zoom assist | Clears the active output's inference and relearns wheel direction. |
| Left Control + Right Shift + S | Enable Pong | Changes only the currently selected output's runtime keep-awake mode. |
| Left Control + Right Shift + J | Enable Jitter | Changes only the currently selected output's runtime keep-awake mode. |
| Left Control + Right Shift + X | Disable Pong/Jitter | Changes only the currently selected output's runtime mode. |
| Right Shift + F12 + D | Erase saved configuration | Destructive; the Sofle mapping adds triple-tap protection. |
| Right Shift + F12 + Y | Save vertical edge calibration | Use at the top/bottom alignment point described below. |
| Left Control + Right Shift + C + O | Enter/exit configuration mode | Reboots the local/keyboard-side Pico. |
| Left Shift + Right Shift + F12 + A | Enter disk-free PICOBOOT on A | Physical board, independent of focus. |
| Left Shift + Right Shift + F12 + B | Enter disk-free PICOBOOT on B | Physical board, independent of focus. |
| exact Left Control + Right Shift + Q, three taps | Reboot both Picos | Three complete press/release taps from one keyboard within one second. |

Ordinary shortcuts such as F24 tolerate extra keys. All four F12 maintenance
shortcuts (A, B, D, Y) require exactly the listed keys and modifiers. A held
report or releasing an extra key cannot trigger them. The coordinated reboot
also requires exactly Left Control, Right Shift, and Q.

### Sofle Layer 3 mappings

Hold both tri-layer thumb keys (`TL_UPPR` + `TL_LOWR`), then tap the physical key:

| Layer 3 key | DeskHop action | HID report emitted by QMK |
| --- | --- | --- |
| `Shift+A` | Boot DeskHop board A | Left Shift + Right Shift + F12 + A |
| `Shift+B` | Boot DeskHop board B | Left Shift + Right Shift + F12 + B |
| `C` | Enter/exit config mode | Left Control + Right Shift + C + O |
| `D`, `D`, `D` | Erase DeskHop config | Right Shift + F12 + D, emitted only after QMK accepts the third tap |
| `G` | Toggle gaming mode | Left Control + Right Shift + G |
| `J` | Enable jitter on selected output | Left Control + Right Shift + J |
| `L` | Lock both computers | Right Control + L |
| `Q`, `Q`, `Q` | Reboot both Picos | Three separate Left Control + Right Shift + Q taps |
| `S` | Switch computers | bare F24 |
| `X` | Disable Pong/Jitter on selected output | Left Control + Right Shift + X |
| `Y` | Save cursor-height calibration | Right Shift + F12 + Y |

Important distinctions:

- The Shift guard was built on 2026-09-19 and the first Sofle half received
  the UF2 successfully. The user explicitly skipped the other half and device
  readback/startup validation. Use the flashed half as the USB-connected master;
  the other half retains its previous keymap. Hold either Shift before tapping
  A/B. Plain Layer 3 A/B are consumed without emitting the boot chord;
  one-shot/weak Shift alone does not arm it.
- Shift+A/B boot the DeskHop Picos, not the two Sofle halves.
- QMK supplies F12 automatically. Do not press a separate F12 key on the Sofle.
- D is guarded in QMK: three uninterrupted taps, each no more than one second
  after the previous one. Another key cancels it, and the first two taps send
  nothing to DeskHop.
- Q is guarded in DeskHop, not QMK. Every Layer 3 Q tap emits one full chord;
  DeskHop counts three completed taps within one second.
- The keyboard right-click key is `LSFT_T(MS_BTN2)`: tap for button 2, hold for
  Left Shift. That button event travels through the Sofle's composite mouse
  interface and exercises the remote non-motion fix described below.

QMK's `tap_deskhop_hotkey()` constructs the whole chord in a single HID press
report, holds it for 20 ms, and sends a single release report. It preserves weak
modifiers. This atomic shape is intentional: incrementally sending modifiers and
keys caused macOS/Karabiner to observe partial combinations or leave modifiers
latched. Avoid holding unrelated physical keys while invoking maintenance
commands, because physical state can still accompany the synthesized report.

## Output switching and stuck-key safety

Bare F24 replaced Left Control + Caps Lock because an escaped F24 is inert,
whereas an escaped modifier or Caps Lock event can poison Karabiner's virtual HID
state. The old Ctrl+Caps chord remains accepted only for transition compatibility.

On every output change, the initiating Pico updates its state, restores LEDs,
blocking-queues `OUTPUT_SELECT_MSG`, and clears keyboard state on its locally
attached host. In v0.94, versioned generation/origin tokens reject older
selections; accepted changes are mirrored and periodically reconciled through
the heartbeat. Duplicate synchronization does not repeatedly release held keys.
Actual focus changes also release both mouse HID interfaces while retaining
physical source button masks for subsequent input on the new host.

The immediate output-selection message uses a blocking queue; periodic
reconciliation repairs lost wire messages when both upgraded peers resume
delivery. In the accepted v0.101 deployment, critical keyboard and switch/detach mouse
releases wait up to 100 ms for a queue slot. If one cannot be enqueued, that
version requests a watchdog reboot. The deployed v0.102 keyboard recovery replaces
the keyboard wait with durable state; the mouse path is unchanged.

If Caps-like behavior remains after DeskHop is physically unplugged and clears
only after restarting Karabiner, the bad state is in the Mac's virtual input
stack. Restarting Karabiner is the recovery. F24 switching, atomic QMK chords,
and critical all-up reports are the firmware-side prevention.

Because the Macs see DeskHop's identity (`1209:c000`, product `DeskHop Switch`)
rather than the Sofle's identity, Karabiner rules with device filters must match
DeskHop or be device-agnostic. Configuration mode enumerates under a different
VID/PID (`2e8a:107c`).

## Pointer correctness and the keyboard right-click fix

There are four related but distinct protections.

### Composite-device zero-motion filtering

QMK exposes a mouse interface even when a keyboard action contains no mouse
change. DeskHop drops reports with zero X/Y, zero wheel/pan, and unchanged button
state. Without that filter, ordinary keyboard activity could emit spurious
absolute pointer reports.

### Cross-Pico cursor synchronization (PR #357)

Each Pico stores coordinates, but there is only one visible cursor. Previously,
movement handled locally by the active Pico never updated the other Pico. Using a
pointing interface on the other side could therefore restore its stale position,
often the corner used to park the cursor while switching, and immediately jump
back across the edge.

The fork sends `POINTER_SYNC_MSG` after local active-side movement and after an
output switch. The peer adopts that authoritative X/Y. This makes alternating
between the B-side trackball and the A-side Sofle mouse interface stable.

### Position-neutral remote buttons and wheels

A keyboard-generated right-click contains a changed button but no real position.
When it originates on the inactive Pico, forwarding a full absolute report would
attach that Pico's cached/bogus coordinates and jump the pointer to a corner. The
fork instead sends `MOUSE_NONMOTION_MSG`, containing only buttons, wheel, pan, and
mouse mode. The active Pico attaches its current coordinates in absolute mode or
zero deltas in relative mode.

This is the fix for: physical trackball right-click works everywhere, but Sofle
right-click jumps to the upper-right or works only on A. If that symptom returns,
the first suspicion should be that the two Picos are running different firmware;
`MOUSE_NONMOTION_MSG` must be understood by both.

`Force Mouse Boot Mode` only simplifies parsing a physical mouse descriptor. It
does not fix stale coordinates on a QMK-generated button event.

### Lost mouse-button releases (v0.147)

The v0.145 test build was never deployed. Use v0.147 or later for this fix
alongside the v0.146 USB input header checks.

If a button-up message is lost between the Picos, the next successful one-second
button sync can release the stuck button on the original Mac. This works even
if gaming mode or zoom assist has changed since the press. A button still held
on the other device stays down. A missed press is never replayed by the sync.

Repairs follow any queued presses, use the last absolute position or zero
relative movement, and never repeat scrolling. A repair alone does not wake a
sleeping host. Reconnecting USB discards the previous host's queued input.
Recovery needs a working link and a USB host that accepts reports; a full click
lost between two syncs cannot be reconstructed.

## Mouse modes and macOS zoom assist

### Normal and gaming modes

Normal mode uses accumulated absolute coordinates so DeskHop can know when the
pointer crosses an output edge. Gaming mode uses an ordinary relative mouse and
disables pointer-edge switching. It fixed macOS Accessibility Zoom immediately,
but manually toggling it for every zoom session was undesirable.

Manual gaming mode remains independent from zoom assist. F24 is available in
both modes even when pointer-edge switching is disabled.

### Why fast macOS zoom used to stutter

With Accessibility Zoom configured to move the zoomed view when the pointer
reaches its edge, slow motion appeared to work, but fast motion stuttered and the
viewport stopped once the logical cursor reached the physical display edge.
DeskHop was repeatedly clamping/reasserting an absolute coordinate at that edge;
macOS needs continuing relative deltas to pan a zoomed viewport beyond it.

### Inferred zoom assist

On an output configured as macOS, the firmware watches for a nonzero wheel event
while either USB GUI modifier is down—that is macOS Command, not Control at the
HID level. The first qualifying Command-scroll direction after boot is assumed to
be zoom-in, which automatically accommodates Natural Scrolling.

While inferred zoom is active:

- Mouse reports use the separate relative HID interface.
- Pointer-edge computer switching is disabled.
- Explicit F24 switching remains available.
- Logical pointer coordinates continue to be mirrored between Picos so returning
  to absolute mode does not reveal stale state.

Each output tracks how far to scroll back out. Starting in v0.137, its estimate
stops growing at **115 raw wheel units**. DeskHop still sends all wheel input
to the Mac. Command-scroll back out by the tracked amount, then **two extra
units** and pause for **150 ms** (the v0.136 exit rule). More zoom-out input
restarts the timer; zooming in cancels it. Only the next outward push can
cross the shared edge. The timeout itself never switches computers.

Calibration on Mac A, 2026-12-17: the slow, normal and fast Command-scroll
round trips measured +168/−120, +132/−123 and +127/−117. macOS reported 1x
after each. v0.136 would have accumulated 67 unmatched units. The shortest
return was 117, so the cap is 115 plus the two-unit exit margin. To recalibrate,
measure the raw wheel travel from maximum back to 1x at several speeds, not
how far the wheel turned past maximum on the way in.

The state is runtime-only and separate for A and B. The owning Pico mirrors it to
the peer; mirrored modifier state expires after 2.5 seconds so a stale Command
cannot classify a later scroll as zoom. The cap applies only to the owner's
estimate; older firmware may still send a larger value during an upgrade.

Limitations of the no-host-software heuristic:

- It cannot know whether macOS Accessibility Zoom is actually enabled.
- Both outputs use Mac A's calibration. With a different zoom range or wheel,
  switching could resume slightly early or require extra scrolling.
- An application-specific Command-scroll can falsely activate it.
- If the first Command-scroll after boot is zoom-out, the learned direction is
  backwards. Use the native chord (`Left Ctrl + Right Shift + Z`) manually to
  clear and relearn; Z is not presently mapped on the Sofle Layer 3 table.
- Stopping exactly at the inferred 1x position still leaves zoom assist active.
  If macOS is already at 1x, Command-scroll out a little farther, pause, then
  push again. L3-S (F24) switches immediately without clearing the inference.

The Sofle maps Command/Control in its own Mac-oriented layout, so reason about
the actual HID GUI modifier when debugging the gesture rather than only the
keycap label.

## Keep-awake behavior

DeskHop calls this feature `screensaver`, but it generates harmless mouse motion
to prevent a computer's screensaver/lock from starting.

| Mode | Generated motion |
| --- | --- |
| Disabled | None |
| Pong | Absolute bouncing pointer; a 5 ms gate, currently capped by the 120 Hz task loop |
| Jitter | Relative Y movement alternating +2/-2, once every 10 seconds |

Configuration has two layers:

- Per output: mode, activation idle time, maximum run time, and
  `Only If Inactive`.
- System-wide: stop synthetic motion after neither output has seen real input for
  a configured number of seconds.

Current compile-time defaults are mode Jitter on both outputs, 240-second
per-output activation delay, no per-output maximum, `Only If Inactive=0`, and a
300-second system-wide real-idle cutoff. Saved web configuration on the Picos can
and does override these defaults. “Auto-start” means Jitter is selected when the
firmware boots; motion still waits for the configured per-output idle delay.

As of v0.144, holding any mouse button on the trackball or Sofle pauses Jitter
and Pong on the focused Mac, so a stationary drag stays held. Releasing the last
button starts the usual idle delay. The other Mac remains eligible for
keep-awake throughout the drag.

Real keyboard, mouse, consumer-control, and system-control traffic counts as
activity. Synthetic Pong/Jitter movement does not. Each Pico broadcasts the age
of real activity it physically observed once per second, without re-broadcasting
the peer's copy; this prevents synthetic timestamp creep.

The system-wide policy means real activity delivered to either machine keeps
both machines eligible for their configured keep-awake behavior. Web Config's
`Auto-start Jitter on both outputs` checkbox is a single control over the two
persisted output modes: checked saves both as Jitter, while unchecked saves both
as Disabled. If the advanced per-output Mode controls disagree, the checkbox is
shown indeterminate. On the Sofle, L3-J and L3-X override the selected
output's mode; L3-S switches focus. The native Left Control + Right Shift + S
chord selects Pong. As of v0.132, these overrides survive focus switches and
calibration saves but not a reboot, configuration reload, or explicit mode
edit for that output. Web Config reads the configured mode, not the override.

Auto-start was verified on the installed hardware on 2026-09-12 without using
Layer 3 J. Output A's idle delay was temporarily shortened to 5,000,000 µs, the
Pico was restarted, and focus was switched to B. macOS's `HIDIdleTime` on A
reset at approximately 10, 20, 30, and 40 seconds, exactly matching Jitter's
ten-second cadence. The ordinary 240,000,000 µs delay should be restored after
this accelerated test.

After no real input on either output for the system timeout (300 seconds by
default), all synthetic motion stops so the machines may sleep. Set the system
timeout to `0` for the old unlimited behavior. Input attached directly to a Mac,
rather than through DeskHop, is invisible to this policy.

The host must still be ready to receive HID. This feature is intended to prevent
suspend, not recover a host that has already suspended.

## LED focus indication and Sofle arrows

`KBD LED as Indicator` repurposes the Caps Lock LED bit as the selected-output
signal:

| Selected DeskHop output | Caps LED bit sent to keyboard | Sofle offhand OLED |
| --- | --- | --- |
| A / personal | Off | `<---` |
| B / work | On | `--->` |

DeskHop still caches each host's genuine LED state independently. When indicator
mode is enabled, it overrides only the physical Caps bit for focus; other LED
bits retain the active host's request. During ordinary use the selected Pico's
onboard LED is on and the other Pico's LED is off.

### Physical LED idle timeout (v0.130)

After 60 minutes without input through DeskHop, both onboard LEDs are dark.
Focus stays on the selected Mac. The next key press or release, trackball
movement, button change, scroll, pan, or consumer/system control change brings
back its Pico LED. The Sofle continues to receive the selected host's LED bits
while the Picos are dark, including the Caps bit that drives the OLED arrow.

Even one count of trackball motion wakes the light. A trackball that sends
deltas at rest can therefore keep it lit. A stationary report with the same
buttons and a keyboard repeating its current state leave the timer alone.
DeskHop treats the physical clipboard
hotkey as input. Generated clipboard keystrokes, pointer parking, Pong, Jitter,
host LED requests and USB suspend/resume do not extend the hour.

Each Pico starts a one-hour timer at boot and records physical changes in RAM.
On the first change after an hour of local quiet it queues a wake notification.
The ordinary LED refresh runs at 30 Hz. A once-per-second update repairs lost
notifications when the link has capacity. It carries the age of the original
input, measured at transmission. The peer never echoes it. USB suspend and
reconnect leave the clock running. Both Picos need this firmware to share
activity for blanking. The fixed timeout is `LED_IDLE_TIMEOUT_SEC` in
`src/include/screensaver_policy.h`.

The last reported keep-awake profile starts Jitter on both outputs after ten
seconds, including the focused output, with unlimited per-output runtime and a
1,800-second system cutoff. With that profile, Jitter stops at 30 minutes and
the focused Pico stays lit until 60 minutes. v0.130 leaves that profile
and the saved configuration format intact.

Peripheral attachment, identify requests, hotkey acknowledgements and config
mode keep their visible blinks. After a blink the steady light reflects the
current focus and idle time. Firmware-copy progress takes priority on the
receiving Pico. Recovery and bootloader indications belong to the RP2040 ROM.

For a hardware check, select B, leave the
Sofle on A and the trackball on B untouched for just over an hour, then check
that both Pico LEDs are dark. Tap a key on A and verify B lights promptly, the
key reaches B, and B's arrow is still correct. Switch to A, repeat the idle
interval, and wake A with a small trackball movement on B. The paired simulator
exercises these paths with a virtual clock. Run
`python3 tests/sim/run.py --scenario idle_led_paired_wake` for the wake check.

### Keyboard acknowledgement and OLED timing

Hotkey acknowledgements blink the Pico LED and the keyboard LED state together:
five transitions, 80 ms apart. During the blink, DeskHop sends all three standard
lock bits as `0x07`/`0x00`, then restores the focus/host state. A 30 Hz retry task
keeps attempting a failed keyboard LED update but does not overwrite an active
acknowledgement blink. This mirroring applies to acknowledgement blinks; direct
`toggle_led()` progress flashes during a firmware copy affect only the Pico GPIO.

The Sofle's USB/master half receives the Caps bit through QMK's standard LED
callback. A value must remain stable for 250 ms before QMK treats it as focus, so
the faster acknowledgement blink does not make the arrow flicker. QMK retries the
accepted state across its split link every 100 ms until the offhand half accepts
it. Only the offhand OLED draws the arrow.

On USB initialization/reconnect the arrow starts blank. A 2.5-second claim window
allows either the DeskHop LED signal or the optional Raw HID personal-host helper
to identify the host; otherwise it falls back to work/B. Once a stable DeskHop LED
state arrives, it is authoritative for that USB session and later Raw HID claims
are ignored. Synthetic all-off during suspend is ignored and state is sampled
again on wake.

The optional Raw HID fallback in the QMK repo uses Sofle VID/PID `FC32:0287`,
usage page/usage `FF60:61`, and a 32-byte claim beginning `42 01 01`. Its helper is
`util/qmk_kvm_host_claim.py`, with an optional LaunchAgent beside it. It is no
longer required for the LED-primary arrangement and is unsuitable for the work
Mac if arbitrary helper software is prohibited.

Important recovery fact: `KBD_LED_AS_INDICATOR` is compiled as `0` in DeskHop's
defaults. The working installation enabled it in persisted Web Config. Erasing
configuration therefore turns the signal off until it is re-enabled. If the
offhand OLED remains constantly `--->`, verify this setting and verify that both
Picos are actually running the LED fix.

When the Sofle is plugged straight into a computer, QMK cannot distinguish real
Caps Lock from DeskHop's focus bit while `DESKHOP_LED_FOCUS_ENABLE` is compiled
in. Remove that define for a Raw-HID-only/direct-connect build. If A/B roles ever
change, update `DESKHOP_OUTPUT_A_HOST` and `DESKHOP_OUTPUT_B_HOST` in QMK; changing
only the displayed strings is not enough.

## Locking both Macs

Right Control + L loops over both configured outputs and emits an OS-specific
lock chord:

- macOS: Control + Command + Q
- Linux/Windows: GUI/Super + L

The compiled DeskHop defaults are A = macOS and B = Linux. Both attached machines
in this installation are Macs, so persisted config must set both A and B to
macOS. If only one Mac locks, inspect B's OS setting first. This exact mismatch
has happened after configuration/default changes.

## Coordinated reboot

The reboot gesture is intentionally hard to trigger accidentally. DeskHop
requires three complete exact Left Control + Right Shift + Q taps from the same
keyboard source within one second of the first completed tap. The modifiers may
stay held between Q taps. A Q press containing an extra modifier, another
non-modifier, an overlong Q hold, or changing keyboard source cancels progress;
a modifier-only report between taps does not.

Consumed Q reports remain suppressed until physical release, so a malformed
follow-up report or another keyboard cannot recombine and leak Q/modifiers to the
host. Each accepted tap blinks the LEDs.

On the third tap, the initiating Pico:

1. Locks firmware-update state and refuses the reboot if an update is active or
   the running image is known dirty.
2. Successfully queues `REBOOT_MSG` to the peer before arming its own reboot.
3. Releases all host-visible keys.
4. Stops feeding its 500 ms watchdog while HID and UART queues continue draining.

The peer does the same without echoing the command. Both return on output A. This
is reliable queue ordering, not a two-phase acknowledgement protocol; a broken
physical UART link can still prevent the peer from receiving it. Once reboot is
armed, UF2 writes, update replies/pulls, and new heartbeat-triggered pulls are
blocked so a partial image cannot be booted. Outbound heartbeat advertisements
may continue during the short watchdog grace period.

## Configuration mode

Use Layer 3 C or native Left Control + Right Shift + C + O. The keyboard-side Pico
reboots and mounts a synthetic `DESKHOP` drive containing `config.htm`.

1. Open `config.htm` in Chrome/Chromium; Firefox lacks the required WebHID path.
2. Click Connect and select DeskHop.
3. Make changes.
4. Click Save to write the configuration.
5. Click Exit to reboot safely into normal mode. Configuration mode otherwise
   times out after five minutes.

Save has no success toast, so apparent silence is normal. It sends changed fields
to the peer first and then saves locally. `Read` reports only the connected Pico,
not both. If a side appears to have missed a setting, simply clicking Save again
is insufficient because unchanged fields are not retransmitted. Change each
affected field to a temporary value and Save, then restore the desired value and
Save again before Exit—or wipe and reconfigure. Independently reading the peer
requires entering config through that side or purpose-built proxy tooling.

The drive is a synthetic interface, not general storage. The HTML is local and
does not load code from the Internet.

Settings that matter for this installation after a config wipe:

- Output A operating system: macOS.
- Output B operating system: macOS.
- Set A to the left of B. Give A one local screen. The Universal Control
  Mac sits beyond A's left edge and does not count as a DeskHop screen.
- `KBD LED as Indicator`: enabled.
- `Auto-start Jitter on both outputs`: enabled for hands-off keep-awake.
- `Only If Inactive`: disabled on both outputs in the last reported profile.
- Per-output idle time: 10,000,000 µs (ten seconds) in that profile. Maximum time: 0.
- System idle timeout: 1,800 seconds in the saved installation configuration;
  the compiled default is 300 seconds and 0 means unlimited keep-awake.
- Screen count, speed, jump threshold, and edge calibration as appropriate.

Saved settings live only in Pico flash and can differ from `user_config.h`.
Config format v9 reused the reserved v8 word for the system idle timeout.
Format v10 keeps the same binary layout and migrates valid v8/v9 data in place;
it preserves HID, LED, OS, calibration, and timeout values while deliberately
setting both startup screensaver modes to Jitter once during this upgrade. This
also replaces an explicitly saved Disabled or Pong mode from v8/v9; use the new
checkbox or advanced Mode controls and Save if that is not desired.

### Erasing config

Use Layer 3 D three times. This erases both Picos' saved configuration and reloads
the compiled defaults. Re-enter Web Config afterward to restore both-mac OS
selection, LED focus, keep-awake preferences, and any calibration.

### Vertical edge calibration

For monitors with different heights, place the pointer on the larger screen at
the vertical height corresponding to the smaller screen's top or bottom edge,
then use Layer 3 Y. DeskHop treats a point above screen center as the top boundary
and a point below center as the bottom boundary, synchronizes it, and saves it.

## Building and testing DeskHop

### Reproducing v0.130

Use a clean checkout of tag `v0.130` with Git history for the mixed-version
tests. Use a **new build directory**: CMake can cache the wrong compiler, and
changing the date alone does not force a rebuild. The deployed image includes
the serial test rig and the Pico SDK's embedded build date of 2026-11-20.
The normal build omits the rig. A version number alone cannot distinguish them.

These commands rebuild and test without accessing hardware. The original
build used Arm GNU 14.3.Rel1 and CMake 4.4.2. CMake 4.5.1 also reproduced
both flashable files with that toolchain.

```sh
python3.14 tests/run.py fast
env SOURCE_DATE_EPOCH=1795132800 PATH="/opt/homebrew/opt/arm-gcc-bin@14/bin:$PATH" \
  cmake -S . -B build/baseline-130 -DCMAKE_BUILD_TYPE=Release \
  -DDH_CONSOLE=ON -DDH_DEBUG=OFF -DDH_DEBUG_CDC_FLASH=OFF \
  -DDH_TEST_RIG=ON -DDH_CRASH_RECORD=ON
env SOURCE_DATE_EPOCH=1795132800 PATH="/opt/homebrew/opt/arm-gcc-bin@14/bin:$PATH" \
  cmake --build build/baseline-130 --parallel 4
shasum -a 256 build/baseline-130/deskhop.bin build/baseline-130/deskhop.uf2
```

Expected SHA-256 values, verified byte for byte against the frozen release
and the updater's deployment copies:

```text
bb277324d168c0a240d4d2180b9827750cf843d624deb6b6874c921825e7ecc6  deskhop.bin
8be563dd3e4967dfd5d2734bef0beeaf6642576a684ba7556658564d8d47e510  deskhop.uf2
```

Only six bytes differed in the ELF: a compiler-generated temporary object name
in the symbol string table. That name is not flashed. Compare the BIN and UF2.
Original evidence on Mac A (local, not needed to rebuild):

- Frozen source, images and validation: `build/releases/deskhop-v0.130-06801wlv/manifest.json`.
- Deployment checks and candidate copies: `build/updater/runs/20261122T125716Z-93q64gsv/result.json`.

### Standard development build

```sh
cd /Users/benji/Documents/ChatGPT/DeskHop
export PATH=/opt/homebrew/opt/arm-gcc-bin@14/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
cmake -S . -B build
cmake --build build --parallel
```

The artifact is `build/deskhop.uf2`. The current Mac has Homebrew's
`arm-none-eabi-gcc` and binutils available under `/opt/homebrew`.

Every behavior change intended to auto-propagate must also raise
`VERSION_MINOR` in `CMakeLists.txt`. Internally v0.92 is encoded as 192. A healthy
peer starts an automatic pull only when it sees a strictly newer numeric version;
an equal-version rebuild with different code/checksum will not normally replace
the peer.

Six original host-native suites cover the custom state machines, configuration migration,
and configuration UI:

```sh
node tests/test_webconfig_autostart.js
node tests/test_webconfig_bootloader.js

cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -Isrc/include tests/test_zoom_tracker.c src/zoom_tracker.c -o /tmp/deskhop-zoom-tracker-test
/tmp/deskhop-zoom-tracker-test

cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -Isrc/include tests/test_fw_update.c src/fw_update.c -o /tmp/deskhop-fw-update-test
/tmp/deskhop-fw-update-test

cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -Isrc/include tests/test_screensaver_policy.c src/screensaver_policy.c -o /tmp/deskhop-screensaver-policy-test
/tmp/deskhop-screensaver-policy-test

cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -Isrc/include tests/test_reboot_hotkey.c src/reboot_hotkey.c -o /tmp/deskhop-reboot-hotkey-test
/tmp/deskhop-reboot-hotkey-test

cc -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -Isrc/include tests/test_config_migration.c src/config_migration.c -o /tmp/deskhop-config-migration-test
/tmp/deskhop-config-migration-test
```

The adopted v0.92 full merge adds a seventh native HID regression suite for
parser usage carry/bounds, full report-ID dispatch, consumer/system payload and
activity guards, and split NKRO extraction. Run the sanitizer command documented
in [tests/hid_stubs/README.md](tests/hid_stubs/README.md); CI runs it after the
six original suites. See [UPSTREAM_FULL_MERGE_NOTES.md](UPSTREAM_FULL_MERGE_NOTES.md)
for its integration decisions, build results, and remaining hardware checks.

The test-framework branch now adds paired production-code regression coverage
for pointer-sync, remote non-motion transport, button ownership and handoff,
selection reconciliation and other behaviors. See `tests/sim` and the detailed
[coverage matrix](docs/testing/coverage.md).

If configuration fields/UI change, update the generated web configuration and
the embedded disk image as well as C source. CI runs `make` in `webconfig/`, then
`disk/create.sh`, then the native tests and ARM build. The disk script uses Linux
mount tooling and `sudo`, so the repository's Docker/CI path is usually easier
than invoking it directly on macOS.

## Flashing DeskHop and peer propagation

### Preferred update path after v0.96 is installed

1. Build and test a firmware with a higher version number.
2. Keep both DeskHop Picos powered and UART-connected.
3. Use Layer 3 Shift+A/B for the selected Pico's PICOBOOT-only ROM bootloader
   after installing the guarded QMK build (older keymaps use unshifted A/B). Once
   v0.104 has been deployed, `bootloader A` or `bootloader B` on its serial console
   is the keyboard-free alternative; keep the terminal open and reading the reply.
   A remote target must also support the new command. No `RPI-RP2` volume should
   appear. Identify the physical flash UID before writing; remote ACK acceptance
   alone does not establish ROM entry. Upload on the Mac wired to the target Pico.
4. Prefer the maintained updater, which uses official picotool to back up the
   firmware/settings, load and byte-verify the frozen candidate, verify unchanged
   settings, and reboot normally. Add `VERIFY_MODE=thorough` for a second full
   firmware readback and the extra diagnostic scans; normal mode retains one
   fresh expected-CRC scan per Pico after peer propagation.
5. Leave both sides powered for several one-second heartbeat cycles. The older
   peer should pull and install the 256 KiB running image automatically.
6. Check the trackball, keyboard right-click on both Macs, F24 switching, Pico
   LEDs, and Sofle arrow direction. On v0.97+, use repeated `status` commands
   from one console to confirm both executing builds, distinct identities,
   stable boot sessions, and increasing uptimes. Require a fresh peer reply;
   a timeout leaves its build unverified. v0.95/v0.96 `status` is local-only
   and requires each board's console. Input checks alone do not establish the
   peer's version, and status CRC metadata does not verify flash integrity.

This path is unavailable on a board still running v0.95 or older. Do not use
`picotool reboot -u` to obtain disk-free mode: on RP2040 it enables the disk.
Physical BOOTSEL, automatic invalid-image recovery, and the Layer 3 C
configuration drive still expose mass storage. They remain recovery/configuration
facilities, not the routine flashing path on this Mac after the storage panic.

With the keyboard on A, Layer 3 Shift+A enters the local Pico's bootloader,
while Shift+B asks the peer over UART. The initiating Pico's volatile history
records `event=bootloader_hotkey target=B` for a B request. The event records
intent, not delivery. It does not survive a local reset. If the topology or
UART is broken, use the Pico BOOTSEL button while reconnecting that board.

### How automatic propagation works

Each Pico sends a heartbeat once per second with its version, a protocol marker,
and full-image checksum. A compatible older peer pulls four bytes at a time,
writes complete 256-byte pages, verifies the full image, and reboots. The current
protocol includes these safeguards:

- Responses for old or unexpected addresses are ignored.
- An unanswered word is retried after 100 ms.
- The transfer is pinned to one source version and checksum to prevent hybrids.
- No progress for 30 seconds abandons a still-clean pull, restarts a dirty pull
  from a live peer, or pauses a dirty pull if the peer disappeared.
- A paused dirty board keeps executing safely from RAM and resumes repair when a
  compatible peer returns.
- A completed invalid image erases its first sector and enters deterministic ROM
  bootloader recovery.
- Host UF2 drop and UART pull cannot run concurrently. The first valid host UF2
  block claims the updater.
- Duplicate/out-of-order UF2 blocks are accepted safely: each of 1,024 expected
  blocks is programmed once and each sector erased once.
- A board receiving a host UF2 stops advertising its changing image until reboot.
- Config save/wipe and flash reads/writes are protected across both RP2040 cores.
- A new receiver will not pull from an old peer lacking the checksum protocol
  marker. Direct ROM/config-drive flashing remains the compatibility escape hatch.

Firmware before v0.85 could hang forever on a dropped transfer response. Current
responses are blocking-enqueued for compatibility with such old receivers, while
current receivers have retry/stall recovery. The v0.82 boundary fix also answers
the legacy sentinel request at exactly the end of the image without reading past
it.

### If propagation fails

Symptoms include a dead B-side trackball, no LED after reconnecting B, or a Sofle
right-click that works on A but never appears on B. Leave both sides powered for
at least the 30-second stall/recovery interval. If it remains bad, identify B's
version and use the appropriate direct flashing/recovery procedure; an older B
may still expose `RPI-RP2` when its hotkey is used. Do not casually remove power from a
current receiver that may be executing from RAM with a partial flash image. A
plain power cycle historically fixed the pre-v0.85 case in which every page had
already arrived but finalization was waiting forever; it is not the generic
recovery for the current updater. Verify both boards before changing unrelated
Karabiner or mouse settings.

## Building and flashing the Sofle

Build only from the canonical QMK checkout:

```sh
cd /Users/benji/qmk_firmware
qmk compile -kb sofle/rev1 -km benji -e CONVERT_TO=rp2040_ce
```

Output is `sofle_rev1_benji_rp2040_ce.uf2` under the checkout/build output. If
Homebrew toolchain selection fails, explicitly put the current unversioned
toolchain prefixes first:

```sh
env PATH=/opt/homebrew/opt/arm-none-eabi-gcc/bin:/opt/homebrew/opt/arm-none-eabi-binutils/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin \
  qmk compile -kb sofle/rev1 -km benji -e CONVERT_TO=rp2040_ce
```

Flash both Sofle halves separately with the same UF2. The RP2040 CE conversion
uses a 500 ms double-tap-reset window; enter each half's `RPI-RP2` volume and copy
the file. Layer 3 Shift+A/B boots the DeskHop Picos; use the Sofle's physical
reset button for the keyboard update.

For a coupled change, deploy DeskHop first, allow/verify peer propagation, then
flash both Sofle halves. This prevents the keyboard from emitting a chord or
interpreting an LED convention the DeskHop firmware does not yet understand.

After QMK flashing, test:

- Both physical halves type normally.
- Base-layer right-click works on A and B without pointer movement.
- Layer 3 S switches via F24.
- Offhand arrows change A `<---` / B `--->` without flicker during hotkey ACKs.
- Karabiner remappings, including Alt-Tab, still work.
- No modifier remains logically down after every Layer 3 command.
- Triple D does nothing on the first two taps and triple Q reboots both Picos.

## Troubleshooting matrix

| Symptom | Most likely cause | First response |
| --- | --- | --- |
| Serial diagnostics on Mac A report a busy port | DeskHop Clipboard or another terminal owns the port | [Pause via deskhopctl](#pause-and-resume-the-helper-for-serial-diagnostics), check both aliases and restore the previous state when done. |
| Keyboard always types on A, mouse stays on B, cursor disappears at the edge, only B LED changes | Picos are not sharing correct state: stale/mismatched firmware, failed UART, or incorrect host/input cabling | Confirm the physical topology, power both hosts, reconnect both Picos, then explicitly flash both with the same current UF2 if needed. |
| Neither LED reacts and a keyboard plugged "in line" with one side only types on that side | The keyboard is bypassing DeskHop's intended input/routing path or one/both Picos are not running | Use the single keyboard-marked USB-A input and both host-facing Pico USB ports; check both boards power and blink on peripheral enumeration. |
| Trackball is dead immediately after a one-sided flash | Peer did not complete propagation or cannot parse the new UART messages | Keep both powered for at least 30 seconds; then explicitly flash B if still stale. Avoid interrupting a current partial repair. |
| Trackball causes B to watchdog/restart continuously | Old HID parser overflows on the Gameball's large vendor report count | Use v0.84+ / commit `3f25461` or newer on both Picos. |
| Keyboard right-click jumps to upper-right | Full absolute report carried stale coordinates | Ensure both Picos contain pointer sync and `MOUSE_NONMOTION_MSG` (v0.82+); let propagation settle or flash the peer explicitly. |
| Pointer jumps on return from the left Mac's trackpad | Universal Control logged two cursor relocations 258 ms apart | See [left trackpad pointer jump](#left-trackpad-pointer-jump) for the test and when to revisit it. |
| Right edge fails to switch from A to B after Universal Control | DeskHop may still be waiting for a stable return position | Pause briefly with buttons up, push right again or use Layer 3 + S. See [missed switch from A to B](#missed-switch-from-a-to-b). |
| Keyboard right-click works on A but B's Karabiner EventViewer sees nothing | B is running firmware too old to understand the position-neutral message | Let propagation settle or explicitly update B; do not change the QMK mapping first. |
| Physical trackball right-click works on both, keyboard right-click does not | Same cross-Pico composite-button path as above | Verify both DeskHop versions and UART propagation. `Force Mouse Boot Mode` is unrelated. |
| Pointer snaps to a corner when alternating pointing devices or immediately switches back | Peer has stale X/Y or lacks PR #357 | Install `c68078f` or newer on both Picos. |
| Zoomed viewport stutters or stops panning at the display edge | Absolute coordinates are clamped at the edge; zoom assist is not active | Confirm output OS is macOS and zoom is initiated with Command-scroll; test gaming mode G, then reset zoom assist direction with Z if necessary. |
| Edge switching stays disabled after zooming out | Not enough zoom-out input, or manual gaming mode is still on | Command-scroll farther out and pause 150 ms (250 ms before v0.136), then push again. Use L3-S to switch or Left Ctrl + Right Shift + Z to reset the inference. Toggle L3-G separately if gaming mode was enabled. |
| Other Mac does not stay awake | Auto-start Jitter is off, its per-output idle conditions are not met, the host suspended USB before Jitter began, or the configured global real-idle cutoff was reached | Enable `Auto-start Jitter on both outputs`; inspect idle/max/Only If Inactive/system timeout. Temporarily use a 5,000,000 µs idle time and monitor macOS `HIDIdleTime` to test it quickly. |
| Layer 3 L locks only one Mac | The other output is still configured Linux/Windows | Set both output OS values to macOS, Save, Exit, and retry. |
| Sofle arrow is constantly `--->` | Caps focus signal is absent, unstable, or treated as B fallback | Enable `KBD LED as Indicator`, confirm current firmware on both Picos and QMK, then reconnect/power-cycle. |
| Arrow flickers during every DeskHop acknowledgement | QMK LED debounce is missing/too short | Use current QMK with 250 ms settle time; DeskHop ACK transitions are 80 ms. |
| Alt-Tab or other Karabiner rules stop matching | Device filter still names the physical keyboard rather than DeskHop | Match `DeskHop Switch` / `1209:c000` or make the rule appropriately device-agnostic. |
| All keyboard input dies after a synthetic chord | Partial HID reports left Karabiner's virtual keyboard in bad modifier state | Immediate recovery: restart Karabiner. Permanent fix: current atomic 20 ms QMK reports plus current DeskHop all-up handling. |
| Caps behavior persists after DeskHop is unplugged | Stuck state is in macOS/Karabiner, not either Pico | Restart Karabiner; retain F24 switching and current all-up protection. |
| Config Save seems ineffective | Settings were not saved/exited, a peer missed a changed SET, or a firmware update was in progress | Read the connected Pico. To force retransmission, save a temporary value and then the desired value before Exit; alternatively wipe/reconfigure. Runtime SETs may apply during an update, but flash persistence is intentionally refused. |
| Coordinated reboot resets only one Pico | Peer unpowered, UART broken/full on obsolete firmware, or update guard refused the peer | Ensure both powered/current and no update active; test UART via dual LED blink on peripheral reconnect, then retry. |
| v0.104 `bootloader A/B` says `unconfirmed` | Peer is absent, old, busy/stalled, or its ACK did not arrive | Do not assume nothing happened. Inspect the selected Pico's USB/console state before retrying; an already-transmitted request cannot be recalled. |
| v0.104 `bootloader A/B` says `update_active` after propagation | This board is updating/dirty, or recently served firmware words to its peer | Let propagation and verification finish. Recent source service causes a three-second holdoff; expiration alone does not establish peer health. |

When a USB peripheral enumerates, the local Pico blinks and asks the peer to
blink. Seeing the two LEDs blink in succession is a useful power/USB/UART smoke
test before deeper debugging.

## What is custom in this fork

The current branch is upstream v0.78 plus 17 commits. In chronological order:

| Commit | Purpose |
| --- | --- |
| `59577cc` | Upstream ramdisk mount fix; ignore ordinary filesystem writes before validating UF2 block metadata. |
| `c68078f` | PR #357: synchronize cursor coordinates between Picos. |
| `a2d641f` | Correct keyboard LED focus overrides, retry behavior, and acknowledgement restoration. |
| `b061c99` | Position-neutral remote clicks/wheels plus peer updater end-boundary/queue fixes. |
| `daff1d6` | Inferred macOS zoom assist and cross-Pico modifier/state synchronization. |
| `066bc20` | PR #358-style fix: consumer/system controls without report IDs. |
| `c7ebc73` | PR #359: retain multiple keyboard bitmap sections and bound short reports. |
| `ac3cea0` | PR #359: recognize valid short key bitmap sections. |
| `3f25461` | PR #361: bound HID usage-array access for very large report counts/Gameball. |
| `a90a0cd` | Adapt PR #329: compute config CRC through `offsetof(checksum)`. |
| `4093479` | Firmware-version bump for the HID-hardening bundle. |
| `c020c34` | Self-recovering, checksummed, cross-core-safe peer firmware propagation. |
| `08db0d1` | Firmware-version bump proving propagation of the prior release. |
| `329761d` | Decide NKRO from total bitmap size, avoiding false classification of small bitfields. |
| `6367f9c` | System-wide real-activity policy for keeping both configured outputs awake. |
| `1e90719` | F24 switching, reliable selection packets, and critical all-keys-up handling. |
| `6d1cd12` | Guarded triple-Q coordinated reboot of both Picos. |

The corresponding QMK history begins with host-arrow support and then adds the
configuration chord, complete Layer 3 controls, atomic 20 ms reports, triple-D
safety, DeskHop LED focus as the primary signal, F24 switching, and triple-Q
reboot. The key milestones are `32c100bda9`, `a65d54f1f2`, `4d24e8ae81`,
`6438cfe0ea`, `7f2dcabfef`, and `469f5dc815`.

Do not blindly re-apply similarly named upstream PRs during a future sync. This
fork already contains equivalent or extended implementations, often with later
interaction fixes layered on top.

### Upstream relationship at this snapshot

As of 2026-09-11, upstream `hrvach/deskhop` had advanced to `1e31d10`, so it and
this fork diverge after `59577cc`. Upstream has merged PR #360's original updater
boundary fixes and PR #361's Gameball bounds fix. This fork already contains
their equivalents in `b061c99`/`c020c34` and `3f25461`, respectively;
`329761d` is separate follow-on NKRO-classification hardening. Those upstream
commits will overlap during a future merge.

PRs [#357](https://github.com/hrvach/deskhop/pull/357),
[#358](https://github.com/hrvach/deskhop/pull/358),
[#359](https://github.com/hrvach/deskhop/pull/359), and
[#329](https://github.com/hrvach/deskhop/pull/329) were still open. The fork
contains selected commits or adaptations from all four, but PR #359 has since
grown additional multi-keyboard-collection work that is not in this snapshot.
Review by behavior and diff, not PR number, before importing anything.

## HID compatibility work carried by the fork

- Consumer and system-control handlers skip byte zero only when that HID
  interface actually uses report IDs. This fixes media/system keys on devices
  such as the Cherry KC 6000.
- Multiple NKRO key bitmap sections are retained, including a valid eight-bit
  section, fixing Wooting Two HE layouts.
- A keyboard is classified as NKRO from aggregate bitmap width, not one small
  keyboard-page bitfield.
- The fixed 128-entry HID usage array is bounds-checked, and the final usage is
  reused for oversized report counts per HID semantics. This prevents the
  Gameball gesture descriptor from corrupting memory and watchdog-looping B.
- Configuration CRC ends at the actual checksum field rather than assuming no
  compiler tail padding.
- Keyboard unmount clears only that source, recombines remaining keyboards, and
  republishes modifiers instead of spuriously releasing unrelated held keys.

Known parser limits remain: only four NKRO blocks are represented; the parser is
not a general-purpose HID implementation; and sufficiently pathological report
descriptors may still exceed its representation or watchdog time budget. The
later PR #359 change that assigns separate `keyboard_t` state to multiple
report-ID keyboard collections is not present, so devices such as the 8BitDo
Retro Mechanical Keyboard remain a candidate for that future fix.

## Maintenance rules

- For serial diagnostics on Mac A, [use deskhopctl to pause and restore the helper](#pause-and-resume-the-helper-for-serial-diagnostics).
  Leave a previously paused helper paused.
- Keep the DeskHop hotkey table, QMK `process_record_user()` cases, Layer 3
  layout, and both repositories' documentation synchronized.
- Bump the DeskHop firmware version for every deployable behavior change, or the
  peer will not auto-update.
- Run all host-native regression suites and an ARM build before flashing.
- If a config field changes, update its struct layout/version/migration, API map,
  Web Config source, generated HTML, and embedded disk image together.
- Preserve position-neutral button/wheel transport. Buttons do not contain
  coordinates.
- Preserve logical pointer synchronization through every relative-mode path.
- Preserve the distinction between manual gaming mode and inferred zoom assist.
- Never let synthetic keep-awake traffic refresh real activity.
- Never silently drop output-selection or key-release state transitions.
- Do not allow host UF2 writes, peer pulls, config writes, or coordinated reboot
  to race over the same flash image.
- In QMK, keep DeskHop chords atomic. `tap_deskhop_hotkey()` currently supports at
  most two simultaneous non-modifier keys.
- Keep the 250 ms QMK LED settle interval shorter than the 2.5-second fallback
  window and longer than DeskHop's 80 ms acknowledgement transitions.
- Test on both output directions. The important edge cases occur when an input
  device is physically attached to the Pico opposite the active computer.

## Code map

| Area | Files |
| --- | --- |
| DeskHop hotkeys and keyboard routing | `src/keyboard.c`, `src/handlers.c` |
| Mouse coordinates, switching, non-motion transport | `src/mouse.c`, `src/handlers.c` |
| Universal Control and trackpad return | `src/pointer_return.c`, `src/clipboard_cdc.c`, `macos/DeskHopClipboard/Sources/ClipboardCore/PointerReturn.swift` |
| macOS zoom assist | `src/zoom.c`, `src/zoom_tracker.c`, `src/include/zoom_tracker.h` |
| Keep-awake policy | `src/tasks.c`, `src/screensaver_policy.c`, `src/include/screensaver_policy.h` |
| LED state/focus | `src/led.c`, `src/usb.c` |
| UART protocol | `src/uart.c`, `src/include/protocol.h`, `src/include/packet.h` |
| Serial bootloader maintenance | `src/console.c`, `src/maintenance.c`, `src/include/maintenance.h` |
| Peer update/recovery | `src/fw_update.c`, `src/tasks.c`, `src/handlers.c`, `src/ramdisk.c`, `src/utils.c` |
| Config/defaults/API | `src/include/structs.h`, `src/include/config.h`, `src/include/user_config.h`, `src/defaults.c`, `src/protocol.c` |
| Native regression tests | `tests/test_zoom_tracker.c`, `tests/test_fw_update.c`, `tests/test_screensaver_policy.c`, `tests/test_reboot_hotkey.c`, `tests/test_config_migration.c`, `tests/test_webconfig_autostart.js`, `tests/test_hid_regressions.c` |
| Web Config | `webconfig/form.py`, `webconfig/templates/`, generated `webconfig/config*.htm`, `disk/disk.img` |
| Sofle integration | `/Users/benji/qmk_firmware/keyboards/sofle/keymaps/benji/keymap.c`, `config.h`, `rules.mk`, `readme.md` |
