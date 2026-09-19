# Physical clipboard investigation rig

Both DeskHop computer-facing USB cables connect to one Mac. Pin their physical
UIDs using `config/updater.json`; never identify a board by a transient port.
An independent built-in keyboard and trackpad must remain available.

These are incremental tools, not yet an unattended clipboard stress runner.
No tool in this directory reads the system clipboard. The paste bench generates a firmware-local F23 tap only after both clipboard output sinks are verified; test reports never reach desktop HID.

## Recovery deadline

Quit the ordinary helper normally first, preserving its running state and
connection preferences. `recovery.py` refuses occupied serial ports.

```sh
python3 scripts/clipboard_rig/recovery.py check --build 0.119
python3 scripts/clipboard_rig/recovery.py selftest --build 0.119 --cycles 20
```

`check` only reads identity, health and deadline status. `selftest` deliberately
arms both boards independently, closes both serial connections, and verifies
automatic reboot and recovery, plus a disconnected cancellation control.
It records incremental evidence in `build/clipboard-rig/runs/`. It never flashes
or retries an uncertain arm/reset. Restore the helper after taking back its port.

## HID destination probe

```sh
xcrun swiftc -module-cache-path build/clipboard-module-cache -O \
  scripts/clipboard_rig/hid_capture.swift -o build/tests/hid-capture
build/tests/hid-capture selftest
build/tests/hid-capture inventory config/updater.json
sudo build/tests/hid-capture probe config/updater.json 3
```

`selftest` uses synthetic descriptors and reports without enumerating hardware.
`inventory` does not open any interface for input. `probe` takes exclusive access
to exactly four UID-pinned interfaces for 1–10 seconds, then releases them.
It rejects a missing/extra interface, unexpected descriptor, missing independent
input, access denial, malformed input or device removal. Partial acquisition
closes any interfaces already opened. The collector reports counts and last
observed release state; it does not log key values or clipboard contents.
Unobserved report IDs have unknown release state, not an assumed all-up.

Input Monitoring and exclusive keyboard access are separate checks. Apple's
[IOHID user-client implementation](https://github.com/apple-oss-distributions/IOHIDFamily/blob/main/IOHIDFamily/IOHIDLibUserClient.cpp)
requires a privileged client to seize keyboards. The initial ordinary-user probe
returned `kIOReturnNotPrivileged` (`0xe00002c1`) despite granted Input Monitoring.
Use standard macOS administrator authorization; do not change TCC or device
permissions. An ownership conflict such as Karabiner is a separate failure.

For a stable macOS permission identity, build the signed local app with
`python3 scripts/clipboard_rig/build_capture.py`. Its executable is
`build/clipboard-rig/DeskHop Rig.app/Contents/MacOS/DeskHopRig`, with the same
CLI. After explicit user approval, launch the app through Launch Services with
`--args request-access`; that mode only requests Input Monitoring and opens no
devices. Enable the named app in System Settings using normal authentication.
Run the same signed executable for the privileged probe. Remove this temporary
permission when the investigation ends. Do not substitute a root daemon or
modify TCC storage to avoid authorization.

The bounded probe **never authorizes injection**. It cannot prove desktop
isolation or end-to-end reports without a controlled fixture. Before an actual
trial, the collector needs a longer lifecycle covering verified disarm, drained
reports/all-up or reset/re-enumeration, and the controller needs a fixture-only
helper, automatic trigger ingress and first-failure capture. See
[the staged plan](../../docs/testing/clipboard-race-investigation.md).

## Fixture-only helper library

`fixture.py` reuses the production Python helper's DHC2 framing and heartbeat,
with named fixture bytes instead of a native clipboard reader. It pins both
UIDs, both boots and both builds before binary entry, including the peer boot
on the first request. The controller supplies an already-owned transport and a
continuously checked capture/recovery lease. A lost lease stops responses; there
is no reconnect/retry and no plaintext command inserted into the binary stream.
Runs are bounded to 1–60 seconds. The future controller must close the transport
on every exit and keep HID capture until disarm/recovery is verified.

The library has no hardware CLI, because that capture lifecycle and automatic
trigger path are not ready yet. Hardware-free integration tests exercise both
directions, exact fixture reconstruction, 1024-byte success/1025-byte rejection,
negative results with no payload, lost capture during a response, wrong UID,
and a peer restart before the first request:

```sh
python3 -m unittest discover -s tests -p clipboard_rig_test.py -v
```

## Retained watchdog observations (v0.120 deployed)

The local read-only `crash` command returns the previous watchdog boot's task
and UART/DMA observations. `crash.py` validates its bounded word format, seals,
role, boot and commit ordering without opening a port. It never reads payloads.
After deploying v0.120, use `recovery.py selftest --build 0.120 --cycles 3 --crash`
to require records from each exact preceding boot and image, with two task
breadcrumbs and an independently expired deadline cause. Validation failures
stop the run; they do not trigger another arm or reset.

The recorder has hardware-free coverage through the real scheduler, watchdog
and TinyUSB console. Physical retention passed three paired deadline recoveries
on v0.120. A core-0 stop can leave task breadcrumbs without a
terminal register snapshot; there is no HardFault PC/LR capture in this slice.

## UART cleanup bench (v0.122 deployed)

After the user requested a different approach to the Input Monitoring gate,
the investigation switched to serial-only traffic. No Input Monitoring or
administrator HID seizure is required. The pending macOS permission prompt
was cancelled and DeskHop Rig remains off in Input Monitoring.

Prepare an explicit bench candidate with `update_firmware.py prepare --test-rig`.
Normal preparation explicitly sets `DH_TEST_RIG=OFF`. Bench commands require
the current boot/arm token and a local recovery deadline with adequate margin.
`bench uart` sends CRC-valid UART packets whose clipboard kind is invalid;
they exercise the production parser and consumed-byte eraser but cannot admit
a paste. Normal traffic has priority. Counts are bounded, scheduling has no
catch-up burst, and CDC disconnect stops traffic without cancelling recovery.

After deploying and quitting the helper normally:

```sh
python3 scripts/clipboard_rig/uart_bench.py --build 0.121 --source A --count 1000 --interval-us 1000
```

The runner pins both UIDs/boots, arms both five-second deadlines, checks exact
TX/RX counts and sequence gaps, then closes both sessions and verifies both
automatic recoveries. It saves retained records even after a traffic failure
and stops at the first failure, without retrying an uncertain arm/start.
Restore the helper afterward. This is a transport cleanup probe, not an
end-to-end clipboard reproduction or HID acceptance test.

The bench ARM image places the 704-byte immutable configuration field table
in previously unused scratch Y below the existing 2 KiB core-0 stack. Linker
assertions reject overlap with either stack; the 16 KiB main-RAM reserve and
UART ring location/size are retained. Cold firmware/configuration paths use
size optimization. Record these layout/code-generation changes when comparing
reproduction rates; they are not a claimed race fix.

The first physical v0.121 A-to-B test delivered all 1000 frames with no sequence
gaps and both boards recovered. Acceptance correctly stopped because A's
recorder reported an older, recovered core-1 stall instead of the later deadline.
Its timestamp preceded the trial and both cores subsequently progressed. The
v0.122 correction resumes recording when the existing watchdog policy feeds
again after a transient stall; a deadline record remains irreversible. This
fixes observation accuracy, not the original clipboard race.

## Captured paste protocol bench (v0.127 and later)

`paste_bench.py --build 0.128 --source A --fixture one` arms both boards for
ten seconds, latches a clipboard-only report sink on each, schedules a single
F23 press/release through the production raw admission function on core 1, and
serves the production binary helper protocol with named fixture bytes. The tap
selects the opposite output through the normal selection protocol. `--trigger B`
exercises a destination-originated pull; `--source B` reverses transfer direction.
Both USB CDC connections and the fixture helper are owned by one process.

The sink accepts paced reports at the normal clipboard USB call site, records
only a count, rolling report hash and last-down flag, and submits neutral USB
reports through the real endpoint. Capture advances only after USB accepts.
It survives disarm, expiry and CDC loss, and only reboot clears it. Ordinary
physical input is preserved, including cancellation releases. It bypasses the
physical keyboard descriptor/input path and substitutes neutral key values;
passing it is not final host acceptance of actual text. It does exercise the real trigger, helper, UART, parser, cleanup,
locks and clipboard state machine. Never restore the normal helper until both
boards have rebooted and the sink/status checks have passed.

Every trial ends in automatic reset, verifies both previous-boot crash records,
and requires exact expected report counts/hashes for `one`, `hello` or `long` (1024 bytes), or zero
reports for `empty`, `oversize` and `unsupported`. Both directions and both
trigger origins pass paired production-code tests, including sticky capture,
neutral USB output, endpoint rejection/backpressure, unchanged physical input
and disconnect/cancelled taps.
The real TinyUSB console covers boot/token/grammar checks.

`--fixture no-helper` leaves both ports in plaintext, never opens DHC2, and
requires a source-side missing-helper rejection plus zero reports and no helper
access. Its 15-second deadline permits a destination-originated pull to expire.
Use `--trigger` with the destination to exercise that path. Each trial still
ends in both resets, and an explicit rejected arm is reported separately from
an uncertain or partial arm; neither is retried within the trial.

The final v0.127 bench acceptance and restored-helper checks are recorded in
`build/tests/clipboard-v127-acceptance.json`. This covers six long transfers and
two absent-helper no-ops, with both deadline recoveries after each. It does not
prove the original Mac B full-input freeze fixed; that host is outside the
two-USB bench. See `docs/testing/paste-bench-v123.md` for differential witnesses,
failed trials, image identities and remaining verification.
