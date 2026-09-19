# v0.119 recovery deadline

Date: 2026-09-18. This is recovery infrastructure for the L3-V investigation,
not a reproduced clipboard failure or its fix.

Both Picos are connected to this Mac. UID A is `E6654854574C3E30`; UID B is
`E6654854577F2330`. The installed helper was stopped normally; its prior running
state and four connection preferences are in `build/tests/helper-before-v119.json`.
The Mac's built-in keyboard and trackpad were independently identified.
After the recovery run, the installed helper was restarted normally with only
its expected build changed from `0.118` to `0.119`. PID 58928 reclaimed A's
serial port; B's direct status showed both builds and a healthy peer, and its
combined history confirmed A's `helper_open`. Port, board UID, resume preference
and login registration were preserved. Evidence: `build/tests/helper-v119-restored.log`.

The firmware exposes a local `failsafe arm <5..300>` deadline, status, and
boot/arm-bound cancellation. Only core 0 owns deadline state. Arming and
cancellation take the updater lock once without waiting; every watchdog refresh
passes the lock-free deadline veto. USB loss never cancels the timer. Flash,
update-serving/receiving and maintenance entry are excluded while armed.
Expiry is sticky until reboot; startup clears the one-shot arm. Debugger halt
does not pause an armed watchdog. No clipboard input path or DMA algorithm
was changed.

Configuration validation/digest routines now compile for size in the ARM
copy-to-RAM image; UART/DMA and HID compiler flags remain unchanged. ARM RAM
usage is 245,268 bytes, leaving 16,876 bytes before dynamic queue allocation.
The 16 KiB linker reserve and both 2 KiB stacks remain intact. The resulting
layout difference must be considered when comparing races with v0.118.

Validation:

- All 75 deep checks passed, including six new paired watchdog scenarios,
  native storage/write interlocks, and real TinyUSB console/disconnect cases.
- All 63 fast checks and the ARM build passed against the final frozen image
  inputs. The earlier deep prepare correctly refused to freeze after a host
  discovery-script correction during validation; no image came from that run.
- Frozen manifest: `build/releases/deskhop-v0.119-945x5qbo/manifest.json`.
- Full-slot CRC: `237dfb22`; BIN SHA-256:
  `6ebe192038ffd63f6b9ebceeab6fd56065b37502701a87a5b25253797ff6e76b`.

Deployment completed in 23.905 seconds through B, with peer propagation to A,
fresh full-slot checks on both boards, advancing cores, and unchanged B settings.
Evidence: `build/updater/runs/20260918T213627Z-inqqnlzb/result.json`.

An initial invocation stopped before USB access because picotool was not on
PATH. The next invocation entered B's disk-free ROM and confirmed its flash
UID, then stopped before writing: the host guard incorrectly rejected bus 0.
Its retained log showed location `0x00100000`, USB address 2 and libusb `0.2`.
Darwin libusb uses the top byte of locationID as a zero-based bus number;
see the [libusb Darwin implementation](https://github.com/libusb/libusb/blob/v1.0.29/libusb/os/darwin_usb.c#L1315).
The guard now accepts bus 0 and additionally requires the bus to match that
location byte. All 156 updater tests passed, including the real bus-0 case and
wrong-bus rejection. Deployment resumed explicitly from the reverified ROM
state using the unchanged frozen firmware. The host selector correction and
the recovery runner's disconnected cancellation control are subsequent
host-only changes; they do not change the frozen firmware bytes.

The physical recovery run is recorded incrementally at
`build/clipboard-rig/runs/recovery-20260918T213702Z/`. It tests cancellation,
then 20 pairs of independently armed 5-second deadlines with both serial
sessions closed. Success requires changed boot IDs on both Picos, reopened USB
consoles, progressing cores, responsive peer communication, and cleared arms.
The run completed successfully: cancellation preserved both boot IDs, and all
20 expiry cycles verified both new boots, progressing cores, peer communication
and cleared arms. The controller's close/wait/reconnect/health sequence took
9.644–11.083 seconds per cycle, including its deliberate 5.7-second wait; these
are not measurements of reset latency. No manual reset or power cycle was
needed. This accepts disconnected-controller deadline recovery, not recovery
from the still-unreproduced clipboard fault or deliberate physical core hangs.

Controlled hardware core hangs, retained first-failure evidence, captured HID,
automatic trigger injection, and actual failure reproduction/fix remain work
in the [investigation plan](clipboard-race-investigation.md).
