#!/usr/bin/env python3
"""Compare six edge guards on labeled DeskHop traces. No devices or input injection.

python3 scripts/edge_replay.py trials.jsonl --details

The firmware marks the *opportunity* to cross on each report, without actually
leaving the source. Alternatives can only postpone or reject that opportunity.
This preserves the wired jump threshold and Universal Control's second report.
Baseline includes crossings coincident with wheel or release reports; new
guards never cross while clicking, releasing, scrolling, or in a blocked mode.
Neither gesture labels nor future reports participate in a decision.
"""
import argparse
from collections import defaultdict, deque
from dataclasses import dataclass
import json
import statistics


GESTURES = {
    'flick': 'cross', 'normal': 'cross', 'precise': 'stay', 'brake': 'stay',
    'parallel': 'stay', 'diagonal': 'stay', 'double': 'cross', 'sustained': 'cross',
    'coast': 'stay', 'click': 'stay',
}
POLICIES = ('baseline', 'velocity', 'deceleration', 'momentum', 'double_push', 'hybrid')
EDGES = {'left': 0, 'right': 32767}
WOULD_CROSS, BUTTON, SCROLL, BLOCKED, ON_EDGE = 1, 2, 4, 8, 16


def validate(trial):
    """Fail closed: a dropped report can turn a flick into an apparent pause."""
    if not isinstance(trial, dict) or trial.get('schema') != 'deskhop-edge-v1':
        raise ValueError('expected deskhop-edge-v1 object')
    gesture = trial.get('gesture')
    if not isinstance(gesture, str) or gesture not in GESTURES or trial.get('expected') != GESTURES[gesture]:
        raise ValueError('unknown gesture or inconsistent expected outcome')
    if trial.get('direction') not in ('left', 'right'):
        raise ValueError('expected direction left or right')
    if type(trial.get('drops')) is not int or trial['drops'] != 0:
        raise ValueError('missing drop count or dropped reports; repeat trial')
    if not isinstance(trial.get('samples'), list):
        raise ValueError('missing samples list')
    edge = EDGES[trial['direction']]
    contact = False
    last = 0
    for i, sample in enumerate(trial['samples']):
        for name, low, high in (('t_us', last, 4_999_999), ('dx', -32768, 32767),
                                ('dy', -32768, 32767), ('x', 0, 32767), ('y', 0, 32767),
                                ('flags', 0, 31)):
            value = sample.get(name) if isinstance(sample, dict) else None
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'invalid sample {i} {name}: expected integer in {low}..{high}')
        last = sample['t_us']
        contact |= sample['x'] == edge
    if not contact:
        raise ValueError('never reached the requested edge; repeat trial')


@dataclass(frozen=True)
class Tuning:
    """Exploratory defaults in raw trackball counts, not accelerated screen units."""
    window_ms: int = 40
    speed: int = 900
    momentum: int = 24
    brake_ratio: float = 0.5
    pause_ms: int = 80
    retry_ms: int = 500

    def __post_init__(self):
        if not 2 <= self.window_ms <= 500 or self.speed <= 0 or self.momentum <= 0:
            raise ValueError('use window-ms 2..500 and positive speed and momentum')
        if not 0 < self.brake_ratio < 1 or not 0 < self.pause_ms < self.retry_ms:
            raise ValueError('require 0 < brake-ratio < 1 and 0 < pause-ms < retry-ms')


def replay(trial, tuning=Tuning()):
    """Return the first crossing time (microseconds since arming) or None per policy."""
    validate(trial)
    edge = EDGES[trial['direction']]
    sign = -1 if edge == 0 else 1
    half = tuning.window_ms * 500
    first = dict.fromkeys(POLICIES)
    history = deque()
    last_push = None
    for sample in trial['samples']:
        t, flags = sample['t_us'], sample['flags']
        dx, dy = sample['dx'] * sign, abs(sample['dy'])
        # Trust the recorded decision even on a release or scroll report.
        opportunity = dx > 0 and sample['x'] == edge and flags & WOULD_CROSS
        if opportunity and first['baseline'] is None:
            first['baseline'] = t
        if flags & (BUTTON | SCROLL | BLOCKED) or dx < 0:
            history.clear()
            last_push = None
            continue
        # A quiet gap between distinct outward pushes counts. Drifting along
        # the edge, backing up or leaving it disarms the first push.
        if not flags & ON_EDGE or sample['x'] != edge or (dx == 0 and dy):
            last_push = None
        while history and history[0][0] <= t - 2 * half:
            history.popleft()
        history.append((t, dx, dy))
        if dx == 0 or sample['x'] != edge:
            continue
        second = (last_push is not None and
                  tuning.pause_ms * 1000 <= t - last_push <= tuning.retry_ms * 1000)
        last_push = t
        if not opportunity:
            continue

        # Two equal *time* bins avoid treating one large packet, a polling
        # rate change or a batch of identical timestamps as infinite speed.
        outward = sum(x for _, x, _ in history)
        vertical = sum(y for _, _, y in history)
        recent = sum(x for ts, x, _ in history if ts > t - half)
        previous = outward - recent
        fast = recent * 1_000_000 >= tuning.speed * half
        braking = recent <= previous * tuning.brake_ratio
        sustained = outward >= tuning.momentum
        # Braking is evidence against a marginal approach, not a veto on a
        # fast coasting flick. Avoid treating a vertical sweep as a crossing.
        hybrid = second or (outward > vertical and (fast or (sustained and not braking)))
        decisions = dict(velocity=fast, deceleration=not braking, momentum=sustained,
                         double_push=second, hybrid=hybrid)
        for name, through in decisions.items():
            if through and first[name] is None:
                first[name] = t
    return first


def summarize(rows, policy):
    """Count misses separately: never turn a failed crossing into zero latency."""
    stay = [hits for expected, hits in rows if expected == 'stay']
    cross = [hits for expected, hits in rows if expected == 'cross']
    extra_ms = [(hits[policy] - hits['baseline']) / 1000 for hits in cross
                if hits[policy] is not None and hits['baseline'] is not None]
    return (sum(h[policy] is not None for h in stay), len(stay),
            sum(h[policy] is None for h in cross), len(cross), extra_ms)


def report(title, rows):
    print(f'\n{title} ({len(rows)} trials)')
    print('policy          accidental/stay   missed/cross    timed  median+ms    max+ms')
    for policy in POLICIES:
        fp, stays, fn, crosses, delays = summarize(rows, policy)
        accidental = f'{fp}/{stays}' if stays else '-'
        missed = f'{fn}/{crosses}' if crosses else '-'
        median = f'{statistics.median(delays):.2f}' if delays else '-'
        worst = f'{max(delays):.2f}' if delays else '-'
        print(f'{policy:15} {accidental:>15} {missed:>14} {len(delays):8} {median:>10} {worst:>9}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument('traces', nargs='+', help='one or more labeled JSONL files')
    parser.add_argument('--details', action='store_true', help='break down by edge and gesture')
    parser.add_argument('--window-ms', type=int, default=Tuning.window_ms, help='full history window')
    parser.add_argument('--speed', type=int, default=Tuning.speed, help='fast counts/s in newest half-window')
    parser.add_argument('--momentum', type=int, default=Tuning.momentum, help='outward counts in full window')
    parser.add_argument('--brake-ratio', type=float, default=Tuning.brake_ratio, help='braking recent/prior ratio')
    parser.add_argument('--pause-ms', type=int, default=Tuning.pause_ms, help='minimum quiet gap for second push')
    parser.add_argument('--retry-ms', type=int, default=Tuning.retry_ms, help='maximum quiet gap for second push')
    args = parser.parse_args(argv)
    rows, groups = [], defaultdict(list)
    simulated = None
    try:
        tuning = Tuning(args.window_ms, args.speed, args.momentum, args.brake_ratio,
                        args.pause_ms, args.retry_ms)
        for path in args.traces:
            with open(path, encoding='utf-8') as trace:
                for line_number, line in enumerate(trace, 1):
                    if not line.strip():
                        continue
                    try:
                        trial = json.loads(line)
                        hits = replay(trial, tuning)
                        fixture = trial.get('simulated', False)
                        if type(fixture) is not bool or (simulated is not None and simulated != fixture):
                            raise ValueError('keep simulated and recorded trials separate')
                        simulated = fixture
                    except ValueError as exc:
                        parser.error(f'{path}:{line_number}: {exc}')
                    row = trial['expected'], hits
                    rows.append(row)
                    if args.details:
                        groups[trial['direction'], trial['gesture']].append(row)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if not rows:
        parser.error('no trials')
    if simulated:
        print('SIMULATION ONLY — not measured trackball data.')
    print(tuning)
    print('Added latency: first allowed report minus first baseline opportunity,\n'
          'only for intended crossings where both policies crossed. Misses are counted separately.')
    report('All', rows)
    for (direction, gesture), group in sorted(groups.items()):
        report(f'{direction} / {gesture}', group)


if __name__ == '__main__':
    main()
