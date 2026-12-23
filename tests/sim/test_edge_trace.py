#!/usr/bin/env python3
"""Exercise real mouse integration, A/B routing, capture and offline policies.

The optional JSONL export is simulated test data, not calibration evidence.
"""
import argparse
import ctypes as C
import json
from pathlib import Path
import sys

from simulator import Simulation
from test_behaviors import ABS_MOUSE_ID, REL_MOUSE_ID, pointer
from test_pointer_return import A, B, focus, setup, wired_round_trip

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from edge_replay import GESTURES, replay


class Sample(C.Structure):
    _fields_ = [('t_us', C.c_uint32), ('dx', C.c_int16), ('dy', C.c_int16),
                ('x', C.c_uint16), ('y', C.c_uint16), ('flags', C.c_uint8)]


def recorder(s):
    board = s.nodes[A]
    for name, args, result in (
            ('start', [C.c_bool, C.c_uint64], C.c_bool),
            ('tick', [C.c_uint64], None), ('stop', [], None), ('armed', [], C.c_bool),
            ('read', [C.POINTER(Sample)], C.c_bool)):
        fn = getattr(board, 'edge_trace_' + name)
        fn.argtypes, fn.restype = args, result
    return board


# Distance to edge in raw counts, then (delay ms, outward dx, dy) tuples.
# The USB fixture uses speed 1, acceleration off, and jump threshold zero.
GESTURE_INPUTS = {
    'flick': (32, [(0, 63, 0), (6, 37, 0)]),
    'normal': (19, [(0, 11, 0), (8, 10, 0), (8, 9, 0)]),
    'precise': (3, [(0, 2, 0), (35, 1, 0), (27, 1, 0)]),
    'brake': (34, [(0, 30, 0), (22, 4, 0), (6, 1, 0)]),
    'parallel': (2, [(0, 2, -10), (6, 0, -12), (6, 1, -10)]),
    'diagonal': (9, [(0, 9, -19), (7, 10, -20)]),
    'double': (3, [(0, 3, 0), (8, 1, 0), (120, 2, 0)]),
    'sustained': (12, [(0, 6, 0)] + [(9, 6, 0)] * 6),
    'coast': (28, [(0, 18, 0), (12, 8, 0), (12, 3, 0), (12, 1, 0)]),
    'click': (4, [(0, 4, 0)]),
}


def capture(s, direction, gesture, source=B):
    setup(s, connected=False)
    board = recorder(s)
    left = direction == 'left'
    sign = -1 if left else 1
    distance, steps = GESTURE_INPUTS[gesture]
    for node in (A, B):
        s.do(node, 'set', 'x', 0, distance if left else 32767 - distance)
    start = s.now
    assert board.edge_trace_start(left, start)
    assert not board.edge_trace_start(not left, start)
    s.advance(100000)
    for ms, dx, dy in steps:
        s.advance(ms * 1000)
        pointer(s, source, x=sign * dx, y=dy)
    s.advance(5000)
    if gesture == 'click':
        for buttons in (1, 0):
            pointer(s, source, buttons=buttons)
            s.advance(5000)
        pointer(s, source, wheel=1)
        s.advance(5000)
    focus(s, A)
    assert not s.reports(A, REL_MOUSE_ID)
    assert not s.reports(B, ABS_MOUSE_ID)
    sample, samples = Sample(), []
    while board.edge_trace_read(C.byref(sample)):
        samples.append({name: getattr(sample, name) for name, _ in sample._fields_})
    assert [(r['dx'], r['dy']) for r in samples] == (
        [(sign * x, y) for _, x, y in steps] + ([(0, 0)] * 3 if gesture == 'click' else []))
    assert len(s.reports(A, ABS_MOUSE_ID)) == len(samples)
    assert samples[0]['t_us'] >= 100000 and samples[-1]['t_us'] <= s.now - start
    trial = dict(schema='deskhop-edge-v1', simulated=True, expected=GESTURES[gesture],
                 gesture=gesture, direction=direction, samples=samples, drops=0)
    hits = replay(trial)
    if gesture == 'flick':
        # UC waits for a second report. The wired boundary can cross on
        # the first overshoot. Neither is actually allowed to take focus.
        assert hits['baseline'] == hits['hybrid'] == samples[int(left)]['t_us']
    elif gesture == 'double':
        assert hits['double_push'] == hits['hybrid'] == samples[-1]['t_us']
    elif gesture == 'click':
        assert [r['flags'] for r in samples[1:]] == [18, 18, 20]
        assert all(hit is None for hit in hits.values())
    board.edge_trace_stop()
    s.advance(10000)
    wired_round_trip(s)
    return trial


def fast_stream(s):
    setup(s, connected=False)
    board = recorder(s)
    assert board.edge_trace_start(True, s.now)
    s.advance(100000)
    sample, rows = Sample(), []
    # USB and UART scheduling can bunch reports together. Simulate the
    # two-row-per-ms serial drain; no lost HID reports or motion samples.
    for i in range(1032):
        if i < 1000:
            pointer(s, B, x=-1, y=1 if i % 2 else -1)
        s.advance(1000)
        for _ in range(2):
            if board.edge_trace_read(C.byref(sample)):
                rows.append((sample.dx, sample.dy))
    assert rows == [(-1, -1), (-1, 1)] * 500
    assert len(s.reports(A, ABS_MOUSE_ID)) == 1000
    focus(s, A)


def missed_route(s):
    # Lose A's first request for raw movement. Until the periodic retry B
    # integrates locally. The remaining gesture alone looks plausible but
    # must not be accepted as a complete trial.
    setup(s, connected=False)
    s.do(A, 'fault', {'drop_types': [33], 'drop_type_count': 1})
    board = recorder(s)
    assert board.edge_trace_start(True, s.now)
    s.advance(100000)
    pointer(s, B, x=-3)
    s.advance(10000)
    s.expect(A, 'x', 1)
    sample = Sample()
    assert not board.edge_trace_read(C.byref(sample))
    s.advance(1100000)
    pointer(s, B, x=-3)
    s.advance(10000)
    assert board.edge_trace_read(C.byref(sample))
    assert sample.dx == -3 and sample.x == 0
    count, drops, invalid = C.c_uint32(), C.c_uint32(), C.c_bool()
    board.edge_trace_result(C.byref(count), C.byref(drops), C.byref(invalid))
    assert count.value == 1 and drops.value == 1


def timeout(s):
    setup(s, connected=False)
    board = recorder(s)
    start = s.now
    assert board.edge_trace_start(False, start)
    s.advance(100000)
    for node in (A, B):
        s.do(node, 'set', 'x', 0, 32767)
    pointer(s, B, x=12)
    s.advance(5000)
    focus(s, A)
    # No serial drain, no console task. The input path must release the
    # hold on its own once five seconds pass.
    s.advance(start + 5000000 - s.now)
    pointer(s, B, x=12)
    s.advance(10000)
    focus(s, B)
    assert not board.edge_trace_armed()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', required=True)
    parser.add_argument('--export', type=Path, help='new JSONL file for simulated trials')
    args = parser.parse_args()
    assert GESTURE_INPUTS.keys() == GESTURES.keys()
    trials = []
    for direction in ('left', 'right'):
        for name in GESTURES:
            with Simulation(1, args.library) as s:
                trials.append(capture(s, direction, name))
        with Simulation(2, args.library) as s:
            capture(s, direction, 'click', A)
    with Simulation(3, args.library) as s:
        timeout(s)
    with Simulation(1, args.library) as s:
        fast_stream(s)
    with Simulation(1, args.library) as s:
        missed_route(s)
    if args.export:
        with args.export.open('x', encoding='utf-8') as out:
            for trial in trials:
                print(json.dumps(trial), file=out)
    print('PASS simulated edge traces: 10 gestures on both edges, local and remote clicks, timeout, 1 kHz')


if __name__ == '__main__':
    main()
