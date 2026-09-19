# Captured paste protocol and the pre-lock clock race

The user requested a different approach to the Input Monitoring gate. v0.123
adds serial-controlled, sticky firmware capture for clipboard reports only.
Both board identities and independent reset deadlines are checked before one
scheduled F23 tap enters the production raw-key handler on core 1. A named
fixture is served through the real DHC2 helper protocol; no system clipboard
is read. A count/hash/all-up oracle checks the report sequence. Physical input
remains ordinary input. Reboot is the only operation that clears capture.

This covers trigger admission, helper protocol, UART framing/DMA/cleanup,
clipboard control/data/heartbeat handling and paced report generation. It
bypasses physical keyboard USB decoding and substitutes immediate acceptance
for clipboard USB submission. It is not final host HID acceptance.

The fast suite and ARM build passed. Paired production-code tests cover both
directions, both trigger origins, no desktop test output, unchanged physical
input, cancelled triggers and sticky capture after disconnect/disarm. Real
TinyUSB tests cover command grammar and boot/token checks. The bench-only code
uses 1364 bytes of scratch X below the unchanged 2 KiB core-1 stack. Main RAM
usage is 245536 bytes, retaining the 16 KiB queue/runtime reserve and the
previous UART ring address `0x20027000`.

Frozen v0.123 manifest: `build/releases/deskhop-v0.123-q9on_cy9/manifest.json`.
Slot CRC `a00dbb24`, metadata CRC `695b2f03`, BIN SHA256
`336129b6efa20f1722965565eebc3a363cde06ac86b9adf49ccd4cf5849ff35f`.
Both images and preserved B settings were verified:
`build/updater/runs/20260919T032054Z-bkhth12k/result.json`.

## Physical observations

One A-to-B single-character trial passed, followed by five A-to-B `hello`
trials. Each produced exactly the expected target report count/hash, no source
clipboard reports, unchanged boots and advancing cores, and then two automatic
deadline resets with valid previous-boot records and cleared capture. Source
and target histories both contain successful completion before helper close.

Evidence: `build/clipboard-rig/runs/paste-20260919T032134Z/result.json`,
`paste-20260919T032222Z/result.json`, and their per-port logs. A separate strict
history audit is `build/tests/paste-v123-history-audit.json`.

The first maximum-length fixture (`long`, 1024 lowercase z bytes) failed.
Target B captured 1970 reports, or 985 press/release pairs, then stopped.
A recorded `cancelled peer_expired`; B recorded `cancelled peer_cancelled`.
Both original boots still answered direct diagnostics. Both independently
rebooted at their 30-second deadlines and returned valid deadline records,
fresh cores, disarmed failsafes and cleared capture. No power cycle was needed.

Evidence: `build/clipboard-rig/runs/paste-20260919T032442Z/result.json` and
`build/tests/paste-v123-A-long.log`. Preserve the failed verdict. This is a
physical paste failure, but not the originally reported total input freeze.
The installed helper was restored with expected build 0.123 afterwards.

## Deterministic race witness and v0.124 candidate

Several public clipboard APIs accepted a clock sample taken before acquiring
the shared firmware lock. Core 1 could accept a heartbeat at T+1 while core 0
waited on the lock with time T. `now - peer_seen` then underflowed, falsely
exceeding the 750 ms peer lease despite a newly received heartbeat.

`tests/sim/test_clipboard_lock_clock.py` holds back a real nine-frame heartbeat,
accepts its last fragment through the production UART parser at T+1, then
resumes a caller with time T. The old code falsely expires the peer in six
entry points: TX, helper-active check, reply begin/chunk/commit, and receive.
All six preserve the fresh heartbeat after resampling time inside the lock.
Helper open/keepalive now use the same ordering so newly published lease
timestamps cannot precede their lock acquisition.

Old-code evidence: `build/tests/clipboard-clock-old.log` and the preserved
`build/tests/sim/node-v123-clock.so`. Fixed-code evidence:
`build/tests/clipboard-clock-fixed.log`. All 116 paired clipboard cases and the
full fast suite plus ARM build passed. Frozen v0.124 manifest:
`build/releases/deskhop-v0.124-63gk7nu5/manifest.json` (slot CRC `45cba97e`,
metadata CRC `2b5e7004`). Both boards and unchanged B settings were verified in
`build/updater/runs/20260919T033638Z-lawa4rl7/result.json`.

Five completed maximum-length A-to-B transfers passed: four in
`paste-20260919T033715Z`, then one in `paste-20260919T034314Z`. The first
campaign's fifth trial never pasted: A explicitly rejected the arm as busy,
with both boards disarmed and original boots healthy. Preserve that campaign's
failed verdict. Host reporting now distinguishes explicit denial from uncertain
or partial arm; it never retries an arm. Regression cases cover all three.

The first reverse maximum-length trial failed before typing: A cancelled for
`protocol`, B for `peer_cancelled`, with zero captured reports. Both original
boots stayed responsive and both deadlines recovered them. Evidence:
`build/clipboard-rig/runs/paste-20260919T034429Z/result.json`. A subsequent
short reverse `hello` trial passed in `paste-20260919T034902Z`. This establishes
that direction alone is insufficient to explain this failure. The original
total input freeze remains unreproduced.

## v0.125 diagnostic candidate

Capture now submits neutral keyboard reports through the real TinyUSB endpoint,
recording the intended fixture report only on successful submission. Native
checks prove that endpoint rejection/stall does not advance capture or typing,
and that exactly the expected neutral reports reach the USB model. Cancellation
preserves any newly pressed physical keys. The physical keyboard descriptor
path and host acceptance of nonzero intended key values remain outside coverage.

Fixed diagnostic labels distinguish invalid data state, data sequence, data CRC
and control sequence without recording clipboard-derived values. Dropped,
reordered and damaged-frame injections prove the corresponding labels. This
candidate does not yet fix the reverse long-transfer failure.


The v0.125 full fast suite passed in 175.8 seconds, followed by ARM validation.
The neutral-report helper adds 100 bytes in scratch X (now 1464 bytes below the
unchanged 2 KiB stack); main RAM remains 245536 bytes and UART ring location is
unchanged. Frozen candidate: `build/releases/deskhop-v0.125-qvd1120i/manifest.json`,
slot CRC `0e3d2dc6`, BIN SHA256
`1fe0ba4e367e65ddb3d64d4932afd56002f21d1cd2ad9806bed81f1f0249deaf`.
Both boards and unchanged B settings were verified in
`build/updater/runs/20260919T035552Z-m4mqh31x/result.json`.
The first reverse long fixture passed with all 2048 reports and hash `285b1dc5`,
successful completion histories, and both deadline recoveries:
`build/clipboard-rig/runs/paste-20260919T035634Z/result.json`.
This one pass does not establish the earlier intermittent protocol fault fixed.

Five further v0.125 reverse long trials passed in
`build/clipboard-rig/runs/paste-20260919T035737Z/result.json`, including all ten
independent recoveries. Thus six completed reverse long transfers passed on
v0.125. This still does not identify the v0.124 physical protocol cancellation.

## v0.126 bulk pacing candidate

`tests/sim/test_clipboard_pacing.py` independently schedules the sending core
at 25 us and the receiving core at 200 us; DMA continues at the real wire rate.
The v0.125 native image overruns the receive ring and cancels with `data_order`
in both directions. Evidence: `build/tests/clipboard-pacing-old.log` and the
preserved `build/tests/sim/node-v125-transport.so`. This is a modeled load
witness, not a measurement of the physical core's service time.

Bulk data now has a minimum 250 us spacing, the rate already exercised by the
physical UART bench. Control packets and ordinary input retain their behavior
and priority, and delayed polls cannot catch up with a burst. Both maximum
transfers finish under the same slower-receiver model, with every data offset
and spacing checked and complete source/target histories:
`build/tests/clipboard-pacing-fixed.log`. This limits sustained load; it is not
flow control or protection from arbitrary receiver stalls. Hardware validation
of v0.126 remains pending; the original total input freeze is still unproven.

Three v0.125 A-to-B long trials also passed with real neutral USB submissions,
strict completion histories and both automatic resets:
`build/clipboard-rig/runs/paste-20260919T040153Z/result.json`.

The first v0.126 prepare passed the full fast suite (179.7 seconds), then its
ARM link correctly rejected a main-RAM layout crossing the 16 KiB reserve.
The candidate was not flashed. Moving only the immutable clipboard diagnostic
label pointer tables into unused scratch Y restored the existing UART ring
location; no stack or reserve was reduced. Exact-source validation is repeated
for that placement change before any deployment.


The adjusted v0.126 full fast suite passed in 189.3 seconds, followed by ARM
validation. Main RAM is 245544 bytes, scratch X code 1464 bytes, scratch Y data
920 bytes; both 2 KiB stacks, the 16 KiB reserve and UART ring address remain.
Frozen manifest: `build/releases/deskhop-v0.126-_pd1z0yo/manifest.json`, slot CRC
`f7623f67`, metadata CRC `3dc6bbf5`, BIN SHA256
`66c9d11d86c53bf38cb44dabfabd5d1ad843286c209e34c827b01e3adc8d27df`.
Both boards and unchanged B settings were verified in
`build/updater/runs/20260919T040917Z-w798swao/result.json`.
Three long transfers in each direction passed, including both recoveries each:
`paste-20260919T040951Z/result.json` and `paste-20260919T041149Z/result.json`
under `build/clipboard-rig/runs`.

The host runner additionally supports `--fixture no-helper`: it never opens a
binary helper session and requires a missing-helper rejection, zero reports,
and no helper access or typing events. The deadline is 15 seconds for this
case, allowing a destination-originated pull to expire. Focused runner checks
pass. Eight physical no-op trials on v0.126 passed: no-helper, empty, oversized
and unsupported fixtures in both directions, each triggered on its destination.
All sixteen recovery checks passed. Matrix evidence and per-trial paths:
`build/tests/paste-v126-negative-matrix.json`.

## v0.127 completion-order candidate

A separate deterministic interleaving exposed a completion race: accepting the
final USB release unconditionally replaced the target's outgoing control buffer
with DONE, even between two fragments of a heartbeat. The source then cancelled
with `control_order` despite the target already recording successful typing.

`tests/sim/test_clipboard_completion.py` pauses only the target's core-0
scheduler after a key-down, then schedules UART and USB service separately.
The source receives independently encoded frames through its production parser.
Every partial heartbeat boundary (1..8 fragments) reproduces the old-code
failure; no private clipboard state is inspected or mutated. Old evidence:
`build/tests/clipboard-completion-old.log` and preserved native image
`build/tests/sim/node-v126-completion.so`.

The target now defers DONE until the in-flight heartbeat has finished. Its
transaction remains active to prevent a new trigger from reusing the binding.
Cancellation clears pending completion. All nine completion boundaries and all
nine cancellation boundaries pass on the fixed native image:
`build/tests/clipboard-completion-fixed.log`. The ARM build fits the same memory
layout. Full validation and physical acceptance of v0.127 remain pending.
This is another proven protocol race, not a reproduction of total input loss.


The v0.127 full fast suite passed in 180.7 seconds, followed by ARM validation.
The memory layout remains as recorded for v0.126. Frozen candidate:
`build/releases/deskhop-v0.127-a905mh_4/manifest.json`, slot CRC `b96c0e43`,
metadata CRC `5374884e`, BIN SHA256
`21bf54a335e674a2c6e09c78ef6d78e0708b3afa33c17d987f35115b11a21220`.
Both boards and unchanged B settings were verified in
`build/updater/runs/20260919T042154Z-l7k43yfr/result.json`.


Final v0.127 physical acceptance passed: three maximum-length transfers in each
direction and one destination-originated no-helper trial in each direction.
Each long fixture produced exactly 2048 captured intended reports (hash
`285b1dc5`), real neutral USB submissions, successful source/target completion
histories, and all-up state. The absent-helper cases produced zero reports and
no helper accesses. All sixteen independent deadline recoveries passed with
valid previous-boot records, fresh cores, disarmed timers and cleared capture.
The verified aggregate and per-run references are
`build/tests/clipboard-v127-acceptance.json`.

The permanent helper was restored. Only its expected build changed from the
saved `0.123` preference to `0.127`; port, UID, resume preference and login
registration were preserved. PID 48555 owns A; B's direct console confirms both
exact images, fresh cores, no capture/deadline, and A's successful helper-open
history. Evidence: `build/tests/helper-v127-restored.json` and `.log`.

No Input Monitoring permission was used. The original total input freeze has
still not been reproduced. The user has been asked to reconnect B to its normal
Mac for a guarded original-host check; do not mark the investigation complete
or claim that freeze fixed from neutral-report bench acceptance alone. The
v0.124 physical reverse protocol cancellation also lacks a definitive mapping
to a particular native witness. Keep all earlier failed verdicts intact.

The boards subsequently received v0.128, which adds a short read-only retained
crash report for the original-host check. It makes no further clipboard
algorithm change. Image verification, paired watchdog recovery, exact short/full
report comparisons and helper restoration are recorded in
[v0.128 evidence](crash-brief-v128.md). The original freeze remains unresolved.
