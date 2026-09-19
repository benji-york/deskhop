# Serial-only UART bench, first physical trial

The user requested a different approach to the HID permission gate. The
pending macOS authentication dialog was cancelled; DeskHop Rig was verified
off in Input Monitoring. The replacement probe uses only the two pinned CDC
connections, never a clipboard reader or keyboard-input injection.

v0.121 was prepared with explicit `--test-rig` (default builds keep it off).
Frozen manifest: `build/releases/deskhop-v0.121-6mv_yun_/manifest.json`.
Full-slot CRC `f2e6e5f8`; both boards verified, B settings unchanged:
`build/updater/runs/20260919T003732Z-ts15v8be/result.json`.
The fast suite and ARM build passed, including native 1000-frame production
encoder/parser/cleanup tests, no-HID checks, strict real-TinyUSB bench grammar,
deadline/token checks, and disconnect/expiry cancellation of traffic only.

The first physical trial sent 1000 CRC-valid UART frames from A to B, spaced
at least 1000 microseconds apart. Clipboard kind zero is deliberately invalid,
so the frames exercise cleanup without admitting a paste. All 1000 were
received with zero sequence gaps. Both boards retained their boots and showed
core progress after traffic; both then automatically rebooted and returned
cleared arms and valid retained records. No power cycle was needed.

The run nevertheless stopped at its retention-cause assertion. A's terminal
record said `core1_stale` at uptime 38.715641 seconds, while the pre-trial
baseline was already at 43.254 seconds and post-traffic health at 44.712 seconds.
Its frozen task was `usb_host_task`. B correctly recorded `deadline`.
This is an observer defect: a transient stall that recovers before watchdog
expiry remained frozen and masked the cause of the later reset. It is not a
reproduction of the original B clipboard failure.

Evidence: `build/clipboard-rig/runs/uart-20260919T003829Z/result.json`, per-port
transcripts, and `build/tests/uart-v121-A-1000us.log`. Preserve the failed verdict.
The normal helper was restored with expected build 0.121 while implementing
v0.122. That correction discards a stale-core terminal snapshot only when the
existing watchdog path sees fresh core-1 progress and refreshes the watchdog
again. Deadline snapshots cannot be cleared. Native and actual-scheduler
regressions cover a recovered stale episode followed by a later deadline.

The bench image keeps the UART ring at `0x20027000`, both 2 KiB stacks and
16 KiB main-RAM reserve. Its immutable 704-byte configuration field table uses
otherwise unused scratch Y below the core-0 stack, with linker overlap checks.
Configuration/firmware maintenance code was optimized for size; these code and
layout changes must be included when comparing reproduction rates.

## v0.122 hardware follow-up

Frozen manifest `build/releases/deskhop-v0.122-7kfxqsuw/manifest.json`, slot CRC
`2f3f6f9c`, metadata CRC `3bb6ea59`. Fast validation and ARM passed. Both images
and preserved B settings were verified in
`build/updater/runs/20260919T004855Z-fuujm25a/result.json`.

Four trials passed traffic, unchanged boots/core progress during traffic, and
both subsequent independent deadline resets with correct retained evidence:

| Direction | Frames | Minimum spacing | Evidence under `build/clipboard-rig/runs/` |
| --- | ---: | ---: | --- |
| A to B | 1000 | 1000 us | `uart-20260919T004928Z` |
| B to A | 1000 | 1000 us | `uart-20260919T004954Z` |
| A to B | 8000 | 250 us | `uart-20260919T005028Z` |
| B to A | 8000 | 250 us | `uart-20260919T005055Z` |

At 100 us the first run stopped on a sequence gap (`uart-20260919T005124Z`).
One explicit repeat after adding a read-only failure snapshot reproduced the
gap (`uart-20260919T005249Z`). After stopping traffic by closing CDC, A had sent
511 and B received 479: exactly 32 complete frames, or one 1024-byte receive
ring, were missing. Both original boots still responded; both cores were fresh,
UART errors were zero, RX DMA was active, and cleanup was idle. Histories
contained no checksum-error events. Both boards then recovered automatically.
This is consistent with a receive-ring lap under load, not proof of its exact
cause and not the original B crash. Both failed verdicts are retained.

The normal installed helper was restarted with expected build 0.122 while the
captured paste-protocol bench was developed. No Input Monitoring was granted.
