# Original-host paste failure on v0.128, 2026-09-19

Status: **B is confirmed in RP2040 ROM bootloader mode.** The user reports
`RP2 Boot` present, `DeskHop` absent, and B's LED on. This explains the stopped
input, absent serial console and silent peer link. The event that entered ROM
is not logged. The adjacent L3-B bootloader shortcut is a concrete leading
explanation, not a proven physical keypress or proof about earlier incidents.

The user reported "I just caused a crash on paste; troubleshout." B is attached
to its original Mac, with no helper installed there. No test arm, injection,
flash or reset was issued for this incident. The earlier trial's deadlines had
already expired and both boards had rebooted.

## Evidence collected before any recovery action

Raw capture: `build/tests/original-host-capture-20260919T153121Z/result.json` and
`console.log`. The collector normally terminated A's helper, collected metadata
history and diagnostics, and requested relaunch with unchanged preferences.
Its close event is timestamped and occurs after the failed requests.

```text
A 0.128 C=0/0 U=197/5/3 D=03/31/31 R=894/0 P=0/0
```

A's UID is `E6654854574C3E30`, boot `5c8e83f6fc4ed433`, metadata CRC
`aad534c1`, uptime 1872645 ms. Both core checkpoint ages are zero and the updater
is idle. Both status and history report `peer=timeout_or_unsupported`.
A's deadline is disarmed and paste capture is off/inactive.

`U=197/5/3` contains hexadecimal register values, not error counts. RSR `5`
means framing and break flags (`FE=1`, `BE=4`), with no parity or overrun flag
in this snapshot. These are new relative to the earlier healthy capture. They
do not by themselves prove a DMA stall or identify the electrical/firmware
cause. The RX DMA is enabled/busy; its observed credit count is zero. UART
flags `197` indicate an empty receive FIFO and an empty transmit FIFO, with
the transmit shifter not busy. Cleanup is idle at both ends of the snapshot.

The A retained `crash` record belongs to the **earlier trial**: previous boot
`c52cc029bc90a0f7`, cause `deadline`. A's current boot is unchanged. That retained
record must not be attributed to this new failure.

## A event sequence

The capture contains all 40 A events with `overwritten=0`; B history could not
be fetched. Times below are A uptime, not wall clock.

| Uptime (ms) | Observed event |
| --- | --- |
| 1791019–1791157 | Trigger, grant, helper request, then `unsupported` result and cancellation. |
| 1795924–1796036 | Another trigger, grant, helper request, then `unsupported` cancellation. |
| 1807059 | Last recorded peer output-selection event, A to B. |
| 1809889 | New trigger admitted. No subsequent grant or helper request appears. |
| 1810002 | Physical shortcut release. |
| 1810941 | Another trigger; the existing request is cancelled for physical input and the new one is rejected as busy. |
| 1869162 | Collector closes A's helper, over 58 seconds after the last trigger. |
| 1869541 | History snapshot; B query times out. |

The two `unsupported` requests should not have emitted clipboard text. The
later physical-input cancellation follows the request that received no grant;
it is not evidence that cancellation caused the peer link loss. The collector's
helper close also cannot explain the earlier event sequence.

## Independent B observation

The user reports that `screen` immediately returns without opening its UI and
`ls /dev/cu.usbmodem*` returns no matches on Mac B. The broader USB-tree check
(`ioreg -p IOUSB`) returned **RP2 Boot, no DeskHop**, and B's LED is on. This
identifies ROM mode independently of the broken application transports.

A follow-up capture at `build/tests/original-host-capture-20260919T153747Z/`
has the same A boot, both core counters advancing, the identical `link` line
including RX remainder 894, and another B timeout. Status uptime advanced by
385299 ms. A history still has no overwritten rows; its only additions are the
collector-related helper reopen/close. There is no observed RX progress between
these captures, over six minutes apart.

The ROM does not expose the DeskHop console or service DeskHop peer messages,
so those channels cannot retrieve B's old application state. No custom code or
PICOBOOT utility is permitted on Mac B. After preserving the available evidence,
the user was asked to power cycle only B's computer-facing USB cable, reconnect
normally without holding a button, and report input recovery. Recovery and
post-recovery checks are recorded below. A has not been reset.

## Recovery and separate mouse-detection problem

The user power cycled B and reported keyboard input working on B, but the mouse
still inoperative. Capture:
`build/tests/original-host-capture-20260919T161138Z/result.json`.
B has new boot `cbd1e0bc35637b56`; A retains `5c8e83f6fc4ed433`. Both boards'
cores advance, both updaters are idle and peer diagnostics work. A's UART
error register is now zero and receive progress has resumed.

Fresh read-only full-image verification passed on both pinned UIDs, with
v0.128 slot CRC `a2bb9aa6` and metadata CRC `aad534c1`:
`build/updater/runs/20260919T161140Z-6luowcvo/result.json`.
No firmware/settings writes or software reboot were issued. The normal helper
was restored and its UI showed Connected, with launch at login still enabled.
This rules out a currently damaged or changed image as the cause of remaining
input trouble; it does not prove the original path into ROM.

B's entire post-boot history contains just boot, USB device mount, and peer
output selection to B. At over 102 seconds uptime it has **no HID mount event**
and no overwritten history rows. The remaining mouse symptom therefore
coincides with missing mouse enumeration, while B's USB device and peer paths
work. The user was asked to disconnect/reconnect only the mouse/trackball at
DeskHop's mouse-marked input, leaving both board power connections untouched.
The post-replug capture at
`build/tests/original-host-capture-20260919T161852Z/result.json` shows B's mouse
HID interface mounted at uptime 430103 ms, followed by a local output switch
from B to A. B's boot is unchanged and both boards' cores advance. This confirms
mouse enumeration and subsequent activity after the peripheral reconnect.

## Leading explanation: adjacent bootloader shortcut

The installed-layout source in
`/Users/benji/qmk_firmware/keyboards/sofle/keymaps/benji/keymap.c` maps L3-V to
`DH_PASTE` and the adjacent L3-B to `DH_BOOT_B`. The latter immediately emits
both Shifts plus F12 plus B. `src/handlers.c:fw_upgrade_hotkey_handler_B` sends
`FIRMWARE_UPGRADE_MSG`, whose B handler enters disk-free ROM boot. This would
remove the application serial port and stop UART/input until recovery. No
history event currently records this hotkey or the B admission, so the complete
A event ring cannot exclude it.

Both hotkey initiation and B's admission reject this action while their local
failsafe is armed. Thus the earlier guarded acceptance trials also changed
bootloader admission, not just recovery timing. Their success does not exclude
an unintended bootloader request during ordinary use. The mapping alone does
not prove the user pressed B. ROM entry is now confirmed by B's USB identity;
its initiating path remains unobserved. Failed normal boot, deliberate
maintenance, and the keyboard shortcut can all lead to ROM. Verify the
unchanged image after recovery.

The current firmware hotkey table checks both Shifts plus B without requiring
the F12 mentioned in its comment. QMK does include F12. This is another exposure
to audit if bootloader entry is confirmed; no firmware or keymap was changed
as part of this evidence capture.

## Requested keyboard safeguard

The user requested L3-Shift-A and L3-Shift-B instead of the unshifted boot keys.
The canonical QMK keymap now checks `get_mods() & MOD_MASK_SHIFT` at the A/B
press. Either held Shift is accepted; unshifted presses and all releases are
consumed without sending the boot macro. The emitted DeskHop chord and its
modifier restoration are unchanged. Weak/one-shot Shift alone does not qualify.
The existing `HOLD_ON_OTHER_KEY_PRESS` configuration allows the physical Shift
mod-taps to resolve as holds before another key is processed.

`qmk compile -kb sofle/rev1 -km benji -e CONVERT_TO=rp2040_ce` passed. A native
check compiled the actual boot cases and existing HID-report helper, exercising
both keys across every real/weak modifier combination, releases, and preservation
of an existing key/modifiers. The old code emitted an unguarded chord; the new
code passed. This checks the handler/report boundary, not the physical scanner.
Evidence: `build/tests/check-qmk-boot-shift.py` and
`build/tests/qmk-boot-shift/`.

The frozen build, ELF, source snapshot, diff and manifest are in
`build/keyboard-shift-boot-20260919/`. UF2: 83968 bytes, SHA-256
`d3d7f2168e72502cc9e32c57b8a2fc3db9be157d9ad50d95985d4846c6bf6b8d`.
Its 164 UF2 blocks passed magic, sequence, RP2040 family, size and contiguous
flash-address checks. The first Sofle half was subsequently flashed by copying
this UF2 to its RPI-RP2 volume; the copy returned success. At the user's request,
no device readback/startup validation was performed and the other half was
explicitly skipped. Use the updated half as the USB-connected master for the
Shift guard. Deployment record: `build/keyboard-shift-boot-20260919/deployment.json`.

## Paste no-op after the keyboard update

The user reported that L3-V still did not paste to B. Capture:
`build/tests/original-host-capture-20260919T163304Z/result.json`.
Both v0.128 boards retain their prior boots, both cores advance, peer diagnostics
succeed, updaters are idle, and A's UART error register is zero. Local USB
inventory contains DeskHop A and no directly attached Sofle; A's history records
the Sofle disconnect for flashing and its later HID remount.

Six visible A-to-B requests proceed through offer/admission/grant/helper request
and then end with `helper_result reason=unsupported` on A and peer cancellation
on B. The latest rejection precedes the collector's helper close by 609 ms.
One intervening request aimed at A was rejected by B as `helper_missing`, as
expected with no helper on Mac B. These are distinct from the earlier ROM-mode
outage and demonstrate that the shortcut reaches the clipboard protocol after
the keyboard update. No payload contents were collected.

`scripts/clipboard/native.swift:classify` accepts only bytes 9, 10 and 32–126,
with at most 1024 bytes. Unsupported characters cause a whole-request rejection;
the existing helper does not transliterate or partially type them. The user was
asked to copy the ASCII fixture `hello` on A and try L3-V on B. The user confirmed
**"Yes, hello pastes."** This provides real-host acceptance of L3-V after the
one-half keyboard update. The prior no-op attempts were explicit unsupported
content rejections; the exact rejected characters were not inspected.

The user subsequently requested limited typography translation. It is now
implemented in the shared native reader and installed in the running helper:
smart quotes, hyphens/dashes/minus, nonbreaking spaces, ellipses and CR/CRLF
are converted before the output limit. See the
[current translation contract](../../scripts/clipboard/README.md#data-and-timing-contract).
Unmapped characters still reject the whole request. The tests include mixed
punctuation, unchanged ASCII, expansion/contraction at the 1024-byte boundary,
malformed UTF-8 and rejection without partial output. The logs above describe
the previous helper's strict input behavior; the wire/firmware character set
remains unchanged. Installation and validation evidence is recorded in the
maintainer runbook.
