# v0.120 retained recorder: physical acceptance

On 2026-09-18 both computer-facing USB connections remained on Mac A. The
frozen candidate `build/releases/deskhop-v0.120-ovat0873/manifest.json` passed
all 83 deep checks and the ARM build. Full-slot CRC: `ac8213e5`; BIN SHA-256:
`f534ed1f815bd2f4c662bffcc34e2e63598221909e311d480890ce04cd433a66`.

The updater deployed through B, preserved B's settings and verified both
physical images and core progress. Deployment took 24.574 seconds:
`build/updater/runs/20260918T223617Z-k38q6u3a/result.json`.

`recovery.py selftest --build 0.120 --cycles 3 --crash` passed cancellation
and all three paired deadline recoveries. Each expiry ran with both serial
sessions closed. Both boards returned new boot IDs, progressing cores, peer
communication, cleared deadline tokens, and sealed retained records belonging
to the exact preceding boot and image. All six records reported watchdog
reason 1 and terminal cause `deadline`; both core breadcrumbs were present.
The task addresses resolved against the frozen ELF, including the expected
core-0 `kick_watchdog_task`. RX cleanup was idle at these healthy expiries.

Evidence: `build/clipboard-rig/runs/recovery-20260918T223700Z/result.json`
and its individual serial transcripts. Observed closed-session wait plus
reconnection/health checks took 9.787–9.969 seconds; these are not precise
reset latencies. No manual reset or power cycle was required.

The installed helper was restored, with only its expected build updated from
0.119 to 0.120. Its original UID, port, resume preference and login registration
remain intact. PID 75145 owned A's port; B's direct status and peer history
confirmed both images and a fresh helper handshake:
`build/tests/helper-v120-restored.log`.

This verifies physical retention for healthy deadline expiry. It does not
reproduce the L3-V failure, prove core-hang recovery on hardware, establish
end-to-end input acceptance, or capture HardFault registers. Temporary DeskHop
Rig Input Monitoring was approved by the user, but its normal macOS
authentication dialog remains pending; no exclusive HID capture is claimed.
