#!/usr/bin/env python3
"""Plan edge gestures offline, or explicitly record one five-second trial at a time.

Run without arguments for a preview. --live uses only status and edge left/right,
never installs, flashes, changes saved settings or injects input.
"""
import argparse
import json
import os
from pathlib import Path
import re
import struct
import sys
import time

from deskhop_update.console import Console, PROMPT, parse_status, require
from edge_replay import BUTTON, EDGES, GESTURES, ON_EDGE, validate

BUILD = '0.143'
INSTRUCTIONS = {
    'flick': 'Flick briskly through the edge as if switching computers.',
    'normal': 'Roll across at your usual switching speed.',
    'precise': 'Aim slowly for the very last pixel and stop.',
    'brake': 'Approach quickly, then slow down to stop at the edge.',
    'parallel': 'Reach the edge and move vertically along it.',
    'diagonal': 'Approach a corner diagonally and stop there.',
    'double': 'Stop at the edge, pause briefly, then deliberately push through.',
    'sustained': 'Roll slowly but keep pushing through the edge.',
    'coast': 'Aim to stop at the edge and let the ball coast to a stop.',
    'click': 'Target the edge and click once on a harmless, empty area.',
}


def read_trial(console, direction, gesture, *, ready=None):
    """Read one bounded response incrementally; a long roll can exceed 32 KiB."""
    require(direction in ('left', 'right') and gesture in GESTURES, 'unknown trial')
    require(not console.pending, 'unexpected data before trial')
    command = f'edge {direction}'.encode('ascii')
    deadline = time.monotonic() + 8

    def line():
        return console._read_until(b'\r\n', deadline)

    console._send(command + b'\n', deadline)
    require(line() == command + b'\r\n', 'wrong trial echo')
    require(line() == b'BEGIN ' + command + b'\r\n', 'trial refused; check focus and modes')
    if ready:
        ready()
    samples = []
    while True:
        row = line()
        if row.startswith(b'END '):
            break
        require(re.fullmatch(rb'[0-9a-fA-F]{24}\r\n', row), 'malformed motion sample')
        # Pad the 24-bit elapsed time. Deltas are signed; coordinates are not.
        t, dx, dy, x, y, flags = struct.unpack('>IhhHHB', bytes.fromhex('00' + row.decode('ascii')))
        samples.append(dict(t_us=t, dx=dx, dy=dy, x=x, y=y, flags=flags))

    trailer = re.fullmatch(rb'END edge count=([0-9]{1,10}) drops=([0-9]{1,10}) status=ok\r\n', row)
    require(trailer and int(trailer[1]) == len(samples), 'incomplete or interrupted trial')
    require(console._read_until(PROMPT, deadline) == PROMPT and not console.pending,
            'unexpected data after trial')
    trial = dict(schema='deskhop-edge-v1', build=BUILD, gesture=gesture, direction=direction,
                 expected=GESTURES[gesture], samples=samples, drops=int(trailer[2]))
    validate(trial)
    require(not samples[0]['flags'] & ON_EDGE and
            any(s['dx'] and s['x'] == EDGES[direction] for s in samples),
            'start inside A and move out to the requested edge')
    if gesture == 'click':
        require(any(s['flags'] & BUTTON for s in samples), 'no click recorded')
    return trial


def roll_now():
    time.sleep(0.1)  # Let the peer start routing raw motion before the gesture.
    print('Roll now. Stop after one gesture and wait.', flush=True)


class EdgeConsole(Console):
    def capture(self, board_id, direction, gesture):
        status = parse_status(self.command('status'))
        boards = status['boards']
        require(status['local'] == 'A' and boards['A']['board_id'] == board_id.upper(),
                'expected the specified Pico A on this port')
        require(status['peer'] == 'ok', 'both Picos must be online')
        for role, board in boards.items():
            require(board['build'] == BUILD and board['update']['phase'] == 'idle',
                    f'{role}: expected v{BUILD} with no update in progress')
            require(all(core['age_ms'] is not None and core['age_ms'] <= 500 for core in board['cores']),
                    f'{role}: core progress unavailable or stale')
        require(boards['A']['image_crc_at_boot'] == boards['B']['image_crc_at_boot'],
                'the two firmware checksums differ')
        return read_trial(self, direction, gesture, ready=roll_now)


def record(args, trials, output):
    print('Pause the Clipboard helper first. Focus A, with zoom, gaming mode and switch lock off.')
    print('Start each trial inside A. Wait for “Roll now”. Crossings are held for five seconds;')
    print('clicks still reach macOS. Use a harmless target. Resume the helper after the run.')
    saved = 0
    for index, (direction, gesture) in enumerate(trials, 1):
        print(f'[{index}/{len(trials)}] {direction.upper()} — {INSTRUCTIONS[gesture]}')
        while True:
            choice = input('Enter: start / s: skip / q: quit > ').strip().lower()
            if choice == 'q':
                return saved
            if choice == 's':
                break
            if choice:
                continue
            try:
                with EdgeConsole(args.port, total_timeout=20) as console:
                    trial = console.capture(args.board_id, direction, gesture)
            except (ValueError, OSError) as error:
                print(f'Not saved: {error}. Retry, skip or quit.', file=sys.stderr)
                continue
            output.write(json.dumps(trial, separators=(',', ':')) + '\n')
            output.flush()
            saved += 1
            print(f"Saved {len(trial['samples'])} samples.")
            break
    return saved


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true', help='show trials only (default)')
    mode.add_argument('--live', action='store_true', help='prompt before each recording')
    parser.add_argument('--direction', choices=('left', 'right'), help='default: both')
    parser.add_argument('--gesture', choices=GESTURES, action='append', help='repeat to select several')
    parser.add_argument('--repeats', type=int, default=5, help='rounds per gesture and direction (default: 5)')
    parser.add_argument('--port', help='explicit /dev/cu.usbmodem… callout device on A')
    parser.add_argument('--board-id', help='16 hexadecimal digits identifying Pico A')
    parser.add_argument('--output', type=Path, help='new JSONL path for accepted trials')
    args = parser.parse_args(argv)
    if not 1 <= args.repeats <= 100:
        parser.error('--repeats must be 1..100')
    directions = [args.direction] if args.direction else ['left', 'right']
    pairs = [(d, g) for g in (args.gesture or GESTURES) for d in directions]
    trials = pairs * args.repeats
    print(f'Trials: {len(trials)} × 5 seconds. Rounds: {args.repeats}.')
    if not args.live:
        print('Plan only. No serial access or files created. Each round:')
        for direction, gesture in pairs:
            print(f'{direction:5} {gesture:10} {GESTURES[gesture]:5}  {INSTRUCTIONS[gesture]}')
        return 0
    if not (re.fullmatch(r'/dev/cu\.usbmodem[\w.-]+', args.port or '')
            and re.fullmatch(r'[0-9a-fA-F]{16}', args.board_id or '') and args.output):
        parser.error('--live requires --port /dev/cu.usbmodem… --board-id HEX16 --output NEW_PATH')
    try:
        with open(args.output, 'x', encoding='utf-8',
                  opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
            saved = record(args, trials, output)
        print(f'{saved} trials saved to {args.output}. Resume the Clipboard helper.')
    except (EOFError, KeyboardInterrupt):
        print('\nStopped. Completed trials are retained. Resume the Clipboard helper.', file=sys.stderr)
        return 130
    except OSError as error:
        print(f'Cannot write {args.output}: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
