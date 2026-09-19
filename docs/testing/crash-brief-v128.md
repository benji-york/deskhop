# v0.128: readable retained crash report

The original total-input freeze remains unreproduced. This update makes evidence
from the original Mac B practical to transcribe with built-in `screen`; it adds
no new clipboard algorithm change beyond the v0.127 fixes.

`crash brief` reads only the immutable, startup-validated previous-boot record.
It prints the build, watchdog reason, terminal cause and UART cleanup state on
one line, followed by the image metadata CRC, latest task/detail per core and
compact DMA state. The full sealed `crash` response is unchanged. Read the
record after watchdog recovery and before power removal.

## Validation and deployment

The real TinyUSB suite covers absent evidence, both terminal causes, missing
terminal/breadcrumb records, both cores, bounded output, and the absence of live
register or peer reads. The full fast suite passed in 193.5 seconds, followed by
the ARM build. Main RAM uses 245544 bytes; scratch Y code/data uses 1376 bytes.
Both 2 KiB stacks, the 16 KiB runtime reserve and the aligned UART ring remain.

Frozen candidate: `build/releases/deskhop-v0.128-i6inxh41/manifest.json`.

* Full-slot CRC: `a2bb9aa6`; metadata CRC: `aad534c1`.
* BIN SHA256: `f1b5df8bd75bc7f32b159be762e5c6423cb3298143719e67c030d79fa8590196`.
* Validation: `build/tests/prepare-v128.log` and the frozen validation artifact.

Deployment through A wrote and verified its image, preserved its saved settings,
and propagated the complete image to B. The updater then failed parsing a
transient B status at uptime 58 ms: the peer response reported
`runtime=unavailable protocol=1`. Preserve that failed verdict:
`build/updater/runs/20260919T044811Z-ipohr883/result.json` and `serial-2.jsonl`.
No flash or reset was retried. A separate read-only verification subsequently
passed fresh full-slot CRC scans, exact identities, both-core progress and
history checks on both boards:
`build/updater/runs/20260919T044914Z-0y4ey7uc/result.json`.
The updater's handling of that startup response remains a separate limitation.

## Physical report and recovery checks

The short output was compared byte-for-byte with an independently decoded full
sealed record on both boards, before and after watchdog recovery. Neither read
changed boot identity. Before the trial both reported `prev=none`; afterward:

```
A 0.128 prev=0.128 reset=1 why=deadline P=0/0 U=197/0/3
I=aad534c1 T=200122e1/1,20012369/1 D=03/31/31 R=382/0
B 0.128 prev=0.128 reset=1 why=deadline P=0/0 U=197/0/3
I=aad534c1 T=200122e1/1,20012a0d/2 D=03/31/31 R=735/0
```

Evidence under `build/clipboard-rig/runs/`:

* `brief-20260919T044931Z/result.json`: pre-trial read comparison.
* `recovery-20260919T044943Z/result.json`: cancellation preserved both boots;
  one paired five-second deadline trial recovered both consoles and cores,
  disarmed both timers, and retained the exact preceding boots/images.
* `brief-20260919T045026Z/result.json`: post-recovery read comparison.

The normal helper was restored with only its expected build changed from
0.127 to 0.128. PID 54539 owns A; B independently confirms both exact images,
fresh cores, no capture/deadline, and A's helper-open handshake. Evidence:
`build/tests/helper-before-v128.json`, `helper-v128-restored.json` and `.log`.
No Input Monitoring permission was used. Both USB cables remain on this Mac
at the final check. The user's reconnection confirmation remains pending for
the [guarded original-host check](original-host-check.md).
