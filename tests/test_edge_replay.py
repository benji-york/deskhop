"""Synthetic raw motion only: no serial, clipboard or system events."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import edge_replay as edge


def sample(t, dx, *, dy=0, x=32767, flags=edge.ON_EDGE | edge.WOULD_CROSS):
    return dict(t_us=t, dx=dx, dy=dy, x=x, y=14000, flags=flags)


def trial(*samples, gesture='normal', direction='right'):
    return dict(schema='deskhop-edge-v1', gesture=gesture, direction=direction,
                expected=edge.GESTURES[gesture], samples=list(samples), drops=0)


class ReplayTests(unittest.TestCase):
    def test_baseline_opportunities_and_left_right_symmetry(self):
        for side, sign, x in [('left', -1, 0), ('right', 1, 32767)]:
            # Strong roll, but the firmware only permits the second report.
            a = sample(0, 27 * sign, x=x, flags=0)
            b = sample(900, sign, x=x)
            self.assertFalse(any(t is not None for t in edge.replay(trial(a, direction=side)).values()))
            hits = edge.replay(trial(a, b, direction=side))
            self.assertEqual(hits, dict(baseline=900, velocity=900, deceleration=900,
                                        momentum=900, double_push=None, hybrid=900))
            self.assertEqual(hits, edge.replay(trial(a, b, gesture='coast', direction=side)))

    def test_safety_guards_and_fresh_approach(self):
        for block in (edge.BUTTON, edge.SCROLL, edge.BLOCKED):
            guarded = sample(0, 70, flags=block | 1)
            hits = edge.replay(trial(guarded))
            self.assertEqual(hits['baseline'], 0)
            self.assertTrue(all(hits[k] is None for k in edge.POLICIES if k != 'baseline'))
            hits = edge.replay(trial(guarded, sample(5000, 2)))
            self.assertEqual(hits['deceleration'], 5000)
            self.assertIsNone(hits['hybrid'])
        hits = edge.replay(trial(sample(0, -45), sample(10, 0, dy=200), sample(100, 3, x=32720)))
        self.assertTrue(all(t is None for t in hits.values()))

    def test_braking_glancing_and_fast_flick(self):
        approach = sample(0, 40, x=32700, flags=0)
        hits = edge.replay(trial(approach, sample(21000, 2, flags=1)))
        self.assertEqual(hits['momentum'], 21000)
        self.assertIsNone(hits['deceleration'])
        self.assertIsNone(hits['hybrid'])
        # Fast despite braking. A predominantly vertical sweep still stays.
        hits = edge.replay(trial(approach, sample(21000, 20, flags=1)))
        self.assertEqual(hits['hybrid'], 21000)
        self.assertIsNone(hits['deceleration'])
        self.assertIsNone(edge.replay(trial(sample(0, 30, dy=60)))['hybrid'])

    def test_time_window_and_thresholds(self):
        # Two reports at a time vs. one large report. Velocity is calculated
        # per time bin, not from the size of an individual packet.
        for parts in ([12], [5, 7], [1] * 12):
            reports = [sample(0, n, x=32700, flags=0) for n in parts]
            hits = edge.replay(trial(*reports, sample(39999, 12, flags=1)))
            self.assertEqual(hits['hybrid'], 39999)
            self.assertIsNone(hits['velocity'])
            self.assertIsNone(edge.replay(trial(*reports, sample(40000, 12)))['momentum'])
        self.assertEqual(edge.replay(trial(sample(0, 5)), edge.Tuning(speed=250))['velocity'], 0)
        self.assertIsNone(edge.replay(trial(sample(0, 5)), edge.Tuning(speed=251))['velocity'])

    def test_second_push_requires_pause_and_new_outward_motion(self):
        for gap in (79999, 80000, 500000, 500001):
            hits = edge.replay(trial(sample(0, 2, flags=0), sample(gap, 1)))
            expected = gap if 80000 <= gap <= 500000 else None
            self.assertEqual(hits['double_push'], expected)
            self.assertEqual(hits['hybrid'], expected)
        for middle in [sample(10000, -1, x=32737), sample(10000, 0, dy=1),
                       sample(10000, 0, flags=edge.BUTTON), sample(10000, 0, flags=edge.SCROLL)]:
            self.assertIsNone(edge.replay(trial(sample(0, 3), middle, sample(90000, 2)))['double_push'])
        self.assertIsNone(edge.replay(trial(sample(0, 1), sample(90000, 0)))['double_push'])

    def test_latency_and_errors(self):
        rows = [('cross', edge.replay(trial(sample(0, 2), sample(80000, 2)))),
                ('cross', edge.replay(trial(sample(0, 2)))),
                ('stay', edge.replay(trial(sample(0, 25), gesture='brake')))]
        self.assertEqual(edge.summarize(rows, 'hybrid'), (1, 1, 1, 2, [80]))
        self.assertEqual(edge.summarize(rows, 'baseline'), (1, 1, 0, 2, [0, 0]))

    def test_incomplete_invalid_and_out_of_order(self):
        valid = trial(sample(0, 1))
        for item in [None, trial(), trial(sample(1, 1, x=32766)), trial(sample(1, 2), sample(0, 2)),
                     dict(valid, drops=1), dict(valid, drops=False), dict(valid, expected='stay'),
                     dict(valid, schema='v999'), dict(valid, direction='up'), trial({})]:
            with self.assertRaises(ValueError):
                edge.replay(item)
        edge.validate(trial(sample(4_999_999, 1)))
        for key, value in [('t_us', 5_000_000), ('dx', 32768), ('dy', -32769),
                           ('x', True), ('y', 32768), ('flags', 32), ('dx', 1.2)]:
            with self.assertRaises(ValueError):
                edge.validate(trial(dict(sample(0, 1), **{key: value})))

    def test_cli_groups_and_rejects_partial_data(self):
        row = json.dumps(trial(sample(0, 1))) + '\n'
        out = io.StringIO()
        with patch('builtins.open', mock_open(read_data=row)), redirect_stdout(out):
            edge.main(['trials.jsonl', '--details'])
        self.assertIn('right / normal', out.getvalue())
        for name in edge.POLICIES:
            self.assertIn(name, out.getvalue())
        err = io.StringIO()
        with patch('builtins.open', mock_open(read_data=row + '{')), redirect_stderr(err):
            with self.assertRaises(SystemExit):
                edge.main(['bad.jsonl'])
        self.assertIn('bad.jsonl:2', err.getvalue())


if __name__ == '__main__':
    unittest.main()
