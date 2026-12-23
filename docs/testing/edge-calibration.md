# Trackball edge trials · v0.143

The v0.139 pilot tested ways to work near an edge without slowing down
intentional crossings. **v0.141 restores the v0.139 baseline.** The
velocity check tried in v0.140 is now only an offline replay option.
v0.142 adds [wired-edge rejection history](../diagnostics.md#wired-edge-rejections-v0142)
without adding any speed requirement. The live capture script pins v0.143.

Recording holds automatic crossings and preserves the unfiltered baseline
so all six policies can still be compared offline. Replay arguments do
not change the firmware.

## Without any hardware

Run from the repo root. The first command just prints the plan. The other
three build two simulated Picos, feed them 20 synthetic gestures and score
the resulting traces. Use a new export filename on each run.

```sh
python3 -B scripts/edge_capture.py --plan
python3 -B tests/sim/build.py --output build/edge-lab/node.so
python3 -B tests/sim/test_edge_trace.py --library build/edge-lab/node.so --export build/edge-lab/example.jsonl
python3 -B scripts/edge_replay.py build/edge-lab/example.jsonl
```

Simulation is for testing the recorder and algorithms, **not** choosing the
best thresholds. Replay rejects a mixture of synthetic and physical trials.

## Physical trials with both Picos on v0.143

Keep the Sofle on A and the trackball on B. No software is needed on B or
on the far-left Mac. These trials measure **departures from the center Mac
A**, left toward Universal Control and right toward B. They don't measure
return trips from either neighbor.

1. Select A (macOS, left, one screen in DeskHop). Exit zoom, gaming mode,
   switch lock and any outstanding Universal Control handoff. Bring the
   pointer into A's interior using the trackball.
2. Pause DeskHop Clipboard and wait for the port to be released. The app and
   recorder share a serial port. Close other serial terminals. Keep the
   capture terminal on A and choose an empty, safe click target.
3. Substitute A's callout port and its 16-digit board ID for the placeholders.
   Start with four trials. Use a new file in an existing directory.

```sh
python3 -B scripts/edge_capture.py --live --port /dev/cu.usbmodemNNN \
  --board-id BOARD_ID_HEX_16 --output build/edge-lab/pilot.jsonl \
  --gesture flick --gesture precise --repeats 1
```

4. Start from **inside A** each time. Press Enter to arm, wait for
   **Roll now**, perform one gesture, then stop. Only move back to the
   starting point after the trial closes. Use **s** to skip or **q** to
   quit between trials. Ctrl-C closes the port. Valid trials are flushed
   individually; existing files are never overwritten.
5. Resume the helper with the correct firmware version and Universal Control
   checked. Verify normal switching. Run replay whenever convenient.

During a trial DeskHop holds its own automatic crossings on A for five
seconds so we can see the rest of a flick, stop or second push. The pointer
still moves; **buttons and scrolling still reach macOS**. This isn't an OS
pointer lock. Don't use trackpads or switch by hotkey during a trial. If a
mode or focus change invalidates it, repeat that trial.

Remove the gesture filters for one round of 20. The default five rounds
produce 100 trials (8 min 20 s of capture time, plus repositioning and
prompts). Use `--direction left` or `--direction right` to isolate an edge.
Try to use your normal speed, hand position and trackball settings.

| Intended result | Trial names | What to do |
| --- | --- | --- |
| Cross | flick, normal | Brisk flick; ordinary crossing |
| Cross | double, sustained | Stop and push again; slow continuous push |
| Stay | precise, brake | Aim at the last pixel; approach quickly and slow down |
| Stay | parallel, diagonal | Slide along the edge; aim for a corner |
| Stay | coast, click | Let the ball coast to a stop; target and click an empty area |

## Compare policies

```sh
python3 -B scripts/edge_replay.py build/edge-lab/pilot.jsonl --details
python3 -B scripts/edge_replay.py build/edge-lab/pilot.jsonl --speed 1100 --momentum 30
```

You can pass multiple JSONL paths. Use the same set for each comparison.
Keep another round aside to verify promising settings on gestures you
didn't use for tuning. The summary shows accidental crossings out of
intended stays, missed crossings out of intended switches, and median and
maximum added time. Delay is measured from the first baseline opportunity
to the first allowed crossing, **only for successful intentional crossings**.
A miss is not a zero-delay success. `--details` splits the table by gesture
and edge. No input is played back to the OS.

Policies use only reports seen so far. The trial labels are for scoring:

- **Baseline:** DeskHop's current opportunity to switch. On the right this
  includes the existing jump threshold and acceleration. On the left it's
  the modeled helper-enabled rule: land at X=0, then push left again.
- **Velocity:** at least `--speed 900` outward raw counts/second in the
  most recent half of `--window-ms 40`. Vertical speed never qualifies.
- **Deceleration:** block when recent outward travel is at most
  `--brake-ratio 0.5` times the preceding half-window's travel.
- **Momentum:** require `--momentum 24` outward counts over the full window.
- **Double push:** another outward push after a quiet gap of
  `--pause-ms 80` through `--retry-ms 500`. Time alone never switches.
- **Hybrid:** accept a second push, or predominantly horizontal travel
  that is fast or has sufficient momentum without hard braking.

The five alternatives can only allow or delay a baseline opportunity.
Button holds/releases, scrolling and reversals clear the pending gesture.
The velocity defaults match the retired v0.140 experiment.

## What gets recorded

The CLI checks the local board identity, both builds and boot checksums,
recent core status and idle update state before requesting `edge left` or
`edge right`. Only one trial can be active. B forwards its raw deltas over
the existing helper route. A timestamps them at integration, **not** at
the trackball sensor or when Python reads the serial port. HID acceleration
and clipping affect the resulting coordinates, not the raw deltas.

Each line in the new private JSONL file is a `deskhop-edge-v1` trial with
gesture, expected outcome, direction, build, drop count and samples. A
sample has elapsed microseconds, signed raw dx/dy, resulting logical x/y
(0–32767) and flags. Flags: 1 baseline opportunity, 2 button down or
release, 4 wheel/pan, 8 reserved for blocked mode, 16 already at the chosen
edge before this report. The console encodes those six fields as 6/4/4/4/4/2
hex digits between a BEGIN line and a counted END line. No keycodes,
clipboard data, specific button identities or board IDs are written to
the trace file. Treat motion paths as private.

A's 32-row buffer counts overruns instead of waiting on the USB reader.
An already-integrated physical report from B also counts as a drop: the
raw-motion routing request may have been lost or still in flight.
The client rejects gaps reported by the recorder, incomplete framing,
invalidated trials, and missing edge contact. That cannot detect a report
lost **before** A received it. The input and console paths both enforce
the deadline; closing the serial session clears the buffer. No setting is
saved. These measurements predict firmware decisions, not macOS handoff
latency or how a person adapts after feeling resistance.

## Pilot and offline checks (2026-12-20)

The v0.139 pilot captured one fast flick and one precision stop at each
edge, 251 reports total with none dropped. Replaying those four gestures
through the paired firmware simulator with the trackball on B, v0.139
would have switched on all four. The v0.140 velocity rule blocked both
precision stops and let both flicks through on the original report. This
small sample doesn't establish how well ordinary or diagonal rolls work.

The paired simulator delivered all 1,000 raw reports and all 1,000 host
reports in a one-second 1 kHz test. A separate transport fixture parsed a
5,000-row stream in 61-byte chunks. Dropping the first routing request
preserved pointer movement but counted the missing raw sample, so the
capture client rejects the trial. The USB stack tests exercised timeout,
backpressure, queued commands, DTR close and bus reset.

As a v0.139 baseline cross-check, six synthetic rolls were each tried on both
edges with speed 30, acceleration enabled, and jump thresholds 0, 100 and
500. All 36 first-opportunity decisions (including no crossing) matched
the corresponding ordinary firmware simulation: first relative report
on the left, selection of B on the right. These are not physical results.
