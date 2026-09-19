#!/usr/bin/env python3
"""Bounded invalid-clipboard UART traffic; never reads a clipboard or types keys.

Requires an explicit DH_TEST_RIG firmware build, both pinned USB consoles,
and the ordinary helper stopped. Every trial arms both independent deadlines
and lets both expire, including on success. Stop at the first failed trial.
"""
import argparse
from datetime import datetime, timezone
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskhop_update.console import Console, decimal, frame_body, hex_value, ordered_fields, parse_link, require
from deskhop_update.platform import deployment_lock
from deskhop_update.workflow import validate_profile
from clipboard_rig.crash import parse_crash
from clipboard_rig.recovery import RecoveryRig, ROOT, validate_retention, possibly_armed_roles


def parse_bench(raw, command='bench status'):
    lines = frame_body(raw, command, 'bench')
    require(len(lines) == 2, 'Expected two bench rows')
    result = ordered_fields(lines[0], ('board', 'board_id', 'boot'))
    require(result['board'] in ('A', 'B'), 'Invalid bench role')
    result['board_id'] = hex_value(result['board_id'], 16, 'bench UID').upper()
    result['boot'] = hex_value(result['boot'], 16, 'bench boot')
    require(int(result['boot'], 16) != 0, 'Missing bench boot')
    fields = ordered_fields(lines[1], ('result', 'remaining', 'sent', 'received', 'gaps'))
    require(fields['result'] in ('ok', 'rejected'), 'Invalid bench outcome')
    result['result'] = fields['result']
    for key in ('remaining', 'sent', 'received', 'gaps'):
        result[key] = decimal(fields[key], 20000 if key == 'remaining' else 0xffffffff, key)
    return result


class BenchConsole(Console):
    def bench_uart(self, count, interval, boot, token):
        require(type(count) is int and 1 <= count <= 20000
                and type(interval) is int and 100 <= interval <= 100000,
                'Bench count/interval out of bounds')
        boot = hex_value(boot, 16, 'bench boot')
        token = hex_value(token, 8, 'bench token')
        require(int(boot, 16) and int(token, 16), 'Bench requires nonzero boot/token')
        require(not getattr(self, 'bench_sent', False), 'Never retry an uncertain bench request')
        command = f'bench uart {count:04x} {interval:08x} {boot}:{token}'
        self.bench_sent = True
        return parse_bench(self._exchange(command), command)


class UartRig(RecoveryRig):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.result['recovery_runner_sha256'] = self.result['runner_sha256']
        self.result['runner_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

    def sample(self, consoles, baseline):
        result = {}
        for role, con in consoles.items():
            result[role] = parse_bench(con.command('bench status'))
            self.pin(role, result[role], baseline)
            require(result[role]['result'] == 'ok', 'Bench status rejected')
        return result

    def failure_snapshot(self, case, baseline):
        # The earlier context has closed both CDC sessions and stopped the
        # sender. Reopen once for bounded reads before the independent reset.
        # Never rearm or restart traffic, even when capture fails.
        case['failure_snapshot'] = snapshot = {}
        try:
            with self.consoles() as consoles:
                for role, con in consoles.items():
                    snapshot[role] = data = {}
                    try:
                        data['bench'] = parse_bench(con.command('bench status', timeout=0.4))
                        self.pin(role, data['bench'], baseline)
                        data['link'] = parse_link(con.command('link', timeout=0.4))
                        require(data['link']['board'] == role and data['link']['build'] == self.build,
                                'Failure link identity changed')
                        # Metadata-only history remains in the per-port transcript.
                        con.command('history 16', timeout=0.8)
                        data['history_captured'] = True
                    except Exception as exc:
                        data['error'] = f'{type(exc).__name__}: {exc}'
                    self.save()
        except Exception as exc:
            case['failure_snapshot_error'] = f'{type(exc).__name__}: {exc}'
        self.save()

    def trial(self, source, count, interval):
        destination = 'B' if source == 'A' else 'A'
        case = {'kind': 'uart-cleanup', 'source': source, 'count': count,
                'interval_us': interval, 'passed': False}
        self.result['cases'].append(case)
        traffic_ok = False
        try:
            with self.consoles() as consoles:
                before = self.health(consoles)
                case['before'] = before
                initial = case['initial'] = self.sample(consoles, before)
                require(all(x['remaining'] == 0 for x in initial.values()), 'Earlier traffic still active')
                self.arm(consoles, before, case)
                case['start_pending'] = source
                self.save()
                arm = case['armed'][source]
                start = consoles[source].bench_uart(count, interval, arm['boot'], arm['token'])
                case['start'] = start
                self.pin(source, start, before)
                require(start['result'] == 'ok', 'Bench start rejected')
                del case['start_pending']
                self.save()
                until = time.monotonic() + count * interval / 1000000 + 0.6
                while True:
                    sample = self.sample(consoles, before)
                    case['last'] = sample
                    self.save()
                    sent = (sample[source]['sent'] - initial[source]['sent']) & 0xffffffff
                    received = (sample[destination]['received'] - initial[destination]['received']) & 0xffffffff
                    require(all(sample[r]['gaps'] == initial[r]['gaps'] for r in sample), 'UART sequence gap')
                    require(sent <= count and received <= count, 'Extra bench frames observed')
                    if sent == received == count and sample[source]['remaining'] == 0:
                        break
                    require(time.monotonic() < until, f'UART traffic stalled: sent={sent} received={received}')
                    time.sleep(0.04)
                case['traffic_health'] = self.health(consoles)
                require(all(case['traffic_health'][r]['boot_session'] == before[r]['boot_session']
                            for r in before), 'Reboot during traffic')
                traffic_ok = True
                case['traffic_passed'] = True
                self.save()
        except Exception as exc:
            case['traffic_error'] = f'{type(exc).__name__}: {exc}'
            self.save()
            # No arm may have reached hardware if preflight failed.
            if not possibly_armed_roles(case):
                case['preflight_rejected'] = True
                self.save()
                raise
            self.failure_snapshot(case, before)
        # Closing CDC stops any remaining sender but cannot cancel its deadline.
        # Every trial, including successful ones, proves independent recovery.
        time.sleep(5.7)
        until = time.monotonic() + 20
        while True:
            try:
                with self.consoles() as consoles:
                    after = case['after'] = self.health(consoles)
                    case['crash'] = {role: parse_crash(con.command('crash'))
                                     for role, con in consoles.items()}
                    case['recovered_failsafe'] = {role: con.failsafe('status')
                                                 for role, con in consoles.items()}
                break
            except (OSError, TimeoutError, ValueError, subprocess.SubprocessError) as exc:
                case.setdefault('recovery_observations', []).append(str(exc))
                self.save()
                if time.monotonic() >= until:
                    raise RuntimeError('UART trial recovery failed; no automatic reset/retry') from exc
                time.sleep(0.25)
        self.save()
        for role, f in case['recovered_failsafe'].items():
            self.pin(role, f, after)
            require(f['state'] == 'disarmed' and f['token'] == '00000000', 'Deadline not cleared')
            changed = after[role]['boot_session'] != before[role]['boot_session']
            require(changed == (role in possibly_armed_roles(case)), 'Unexpected reset outcome for arm state')
            if traffic_ok:
                validate_retention(case['crash'][role], role, before[role], after[role])
        require(traffic_ok, case.get('traffic_error', 'Traffic failed'))
        case['passed'] = True
        self.save()
        print(f'{source} -> {destination}: {count} frames, no gaps, both recoveries/records verified.', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build', required=True)
    p.add_argument('--profile', type=Path, default=ROOT / 'config/updater.json')
    p.add_argument('--source', choices=('A', 'B'), required=True)
    p.add_argument('--count', type=int, default=1000)
    p.add_argument('--interval-us', type=int, default=1000)
    p.add_argument('--cycles', type=int, default=1)
    args = p.parse_args()
    require(sys.platform == 'darwin', 'This rig requires macOS USB identity discovery')
    require(1 <= args.cycles <= 10 and 1 <= args.count <= 20000
            and 100 <= args.interval_us <= 100000 and args.count * args.interval_us <= 2000000,
            'Select 1..10 trials, each at most two seconds of scheduled traffic')
    profile = validate_profile(json.loads(args.profile.read_text()))
    root = ROOT / 'build/clipboard-rig'
    with deployment_lock(root):
        directory = root / 'runs' / datetime.now(timezone.utc).strftime('uart-%Y%m%dT%H%M%SZ')
        directory.mkdir(parents=True, exist_ok=False)
        rig = UartRig(profile['uids'], args.build, directory, crash=True, console_type=BenchConsole)
        rig.result['mode'] = 'invalid-clipboard-uart-no-hid'
        print(f'Evidence: {directory}', flush=True)
        try:
            rig.check()
            for _ in range(args.cycles): rig.trial(args.source, args.count, args.interval_us)
            rig.result['complete'] = True
        except BaseException as exc:
            rig.result['error'] = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            rig.save()


if __name__ == '__main__': main()
