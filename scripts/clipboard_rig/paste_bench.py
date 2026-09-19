#!/usr/bin/env python3
"""One bounded production paste through a sticky firmware report sink.

Both USB cables connect to this Mac; quit the ordinary helper first. Uses only
named fixture bytes and serial ports. No Input Monitoring, clipboard access,
physical-key injection, or desktop typing. Every trial ends in both independent
deadline resets. Firmware capture submits neutral USB reports with real endpoint
backpressure; it does not prove host acceptance of the intended key values.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clipboard.helper import PrivateConsole
from clipboard_rig.crash import parse_crash
from clipboard_rig.fixture import fixture_bytes, serve
from clipboard_rig.recovery import RecoveryRig, ROOT, validate_retention, possibly_armed_roles
from deskhop_update.console import Console, decimal, frame_body, hex_value, ordered_fields, require, validate_history
from deskhop_update.platform import deployment_lock
from deskhop_update.workflow import validate_profile


def parse_paste(raw, command='bench paste status'):
    lines = frame_body(raw, command, 'paste')
    require(len(lines) == 2, 'Expected two paste rows')
    r = ordered_fields(lines[0], ('board', 'board_id', 'boot'))
    require(r['board'] in ('A', 'B'), 'Invalid paste role')
    r['board_id'] = hex_value(r['board_id'], 16, 'paste UID').upper()
    r['boot'] = hex_value(r['boot'], 16, 'paste boot')
    require(int(r['boot'], 16), 'Missing paste boot')
    f = ordered_fields(lines[1], ('result', 'sink', 'pending', 'taps', 'reports', 'hash', 'down', 'active', 'output'))
    require(f['result'] in ('ok', 'rejected') and f['output'] in ('A', 'B'), 'Invalid paste status')
    for k in ('sink', 'pending', 'active'): f[k] = decimal(f[k], 1, k)
    for k in ('taps', 'reports', 'down'): f[k] = decimal(f[k], 0xffffffff if k != 'down' else 255, k)
    f['hash'] = int(hex_value(f['hash'], 8, 'report hash'), 16)
    return {**r, **f}


def expected_reports(fixture):
    data = fixture_bytes(fixture) if fixture in ('one', 'hello', 'long') else b''
    h = 2166136261
    for b in data:
        require(97 <= b <= 122, 'Oracle supports only lowercase fixture letters')
        for v in bytes((0, 0, b - 97 + 4, 0, 0, 0, 0, 0)) + bytes(8):
            h = ((h ^ v) * 16777619) & 0xffffffff
    return len(data) * 2, h


def validate_paste_history(history, before, source, target, fixture):
    require(history['peer'] == 'ok', 'Missing peer paste history')
    rows = [r for r in history['rows'] if not r['gap'] and r.get('event') == 'clipboard'
            and r['uptime_ms'] >= before[r['board']]['uptime_ms']]
    if fixture in ('one', 'hello', 'long'):
        require(not any(r['phase'] in ('cancelled', 'rejected') for r in rows), 'Paste was cancelled/rejected')
        for role, phases in ((source, ('helper_request', 'helper_result', 'payload_ready', 'done')),
                             (target, ('payload_ready', 'typing', 'done'))):
            for phase in phases:
                require(sum(r['board'] == role and r['phase'] == phase and r['reason'] == 'none' for r in rows) == 1,
                        f'Missing/duplicate successful {role} {phase} event')
    elif fixture == 'no-helper':
        require(any(r['board'] == source and r['phase'] == 'rejected' and r['reason'] == 'helper_missing' for r in rows),
                'Missing-helper rejection absent')
        require(not any(r['phase'] in ('helper_open', 'helper_request', 'helper_result', 'payload_ready', 'typing', 'done') for r in rows),
                'Missing-helper trial accessed a helper or produced text')
    else:
        require(any(r['board'] == source and r['phase'] == 'helper_result' and r['reason'] == fixture for r in rows),
                'Expected negative helper result absent')
        require(not any(r['phase'] in ('payload_ready', 'typing', 'done') for r in rows), 'Negative fixture produced text')


class PasteConsole(Console):
    def __init__(self, *args, **kwargs):
        self.binary = False
        self.partial_at = None
        self.requests_sent = set()
        super().__init__(*args, **kwargs)

    def _log(self, *args):
        if not self.binary: super()._log(*args)

    def enter(self, helper):
        self.binary = True
        PrivateConsole.enter(self, helper)

    write_frame = PrivateConsole.write_frame
    read_frame = PrivateConsole.read_frame

    def paste(self, action, boot, token, target=None):
        require(not self.binary and action in ('capture', 'tap'), 'Invalid paste action')
        require(action not in self.requests_sent, 'Never retry an uncertain paste action')
        boot = hex_value(boot, 16, 'paste boot'); token = hex_value(token, 8, 'paste token')
        require(int(boot, 16) and int(token, 16), 'Nonzero boot/token required')
        require((action == 'capture' and target is None) or (action == 'tap' and target in ('A', 'B')),
                'Invalid tap target')
        command = f'bench paste {action}' + (f' {target}' if target else '') + f' {boot}:{token}'
        self.requests_sent.add(action)
        return parse_paste(self._exchange(command), command)


class PasteRig(RecoveryRig):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.result['recovery_runner_sha256'] = self.result['runner_sha256']
        self.result['runner_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

    def sample(self, consoles, before):
        result = {}
        for role, con in consoles.items():
            result[role] = parse_paste(con.command('bench paste status', timeout=0.5))
            self.pin(role, result[role], before)
            require(result[role]['result'] == 'ok', 'Paste status rejected')
        return result

    def trial(self, source, trigger, fixture):
        target = 'B' if source == 'A' else 'A'
        expected_count, expected_hash = expected_reports(fixture)
        case = {'source': source, 'target': target, 'trigger': trigger, 'fixture': fixture, 'passed': False}
        self.result['cases'].append(case)
        wait_until = time.monotonic()
        traffic_ok = False
        try:
            with self.consoles() as consoles:
                before = case['before'] = self.health(consoles)
                initial = case['initial'] = self.sample(consoles, before)
                require(all(not r['sink'] and not r['active'] for r in initial.values()),
                        'A fresh boot without an active paste is required')
                seconds = 30 if fixture == 'long' else (15 if fixture == 'no-helper' else 10)
                self.arm(consoles, before, case, seconds=seconds)
                wait_until = time.monotonic() + seconds + 0.7
                case['capture'] = {}
                for role, con in consoles.items():
                    case['capture_pending'] = role; self.save()
                    arm = case['armed'][role]
                    r = con.paste('capture', arm['boot'], arm['token'])
                    case['capture'][role] = r
                    self.pin(role, r, before)
                    require(r['result'] == 'ok' and r['sink'] == 1 and not r['reports'], 'Capture failed')
                del case['capture_pending']
                arm = case['armed'][trigger]
                case['tap_pending'] = trigger; self.save()
                r = consoles[trigger].paste('tap', arm['boot'], arm['token'], target)
                case['tap'] = r; self.pin(trigger, r, before)
                require(r['result'] == 'ok' and r['sink'] and r['pending'], 'Tap was not scheduled')
                del case['tap_pending']; self.save()
                # Both capture latches survive controller loss and cannot be
                # cleared until reboot. A binary helper binds both exact boots.
                # Keep validating the destination while servicing helper pings.
                started, next_check = time.monotonic(), 0
                def guard():
                    nonlocal next_check
                    now = time.monotonic()
                    require(now < wait_until - 2, 'Recovery lease is nearly expired')
                    if now >= next_check:
                        r = parse_paste(consoles[target].command('bench paste status', timeout=0.5))
                        self.pin(target, r, before)
                        require(r['sink'] == 1 and r['result'] == 'ok', 'Destination capture lost')
                        case['during'] = r; self.save()
                        next_check = time.monotonic() + 0.1
                    return True
                if fixture == 'no-helper':
                    # Keep both ports in plaintext; never enter DHC2 or read a
                    # fixture. Allow the destination-originated pull to expire.
                    while time.monotonic() < started + 6:
                        guard(); time.sleep(0.02)
                    case['helper'] = {'status': 'MISSING', 'requests': 0}
                else:
                    duration = 18 if fixture == 'long' else 4
                    case['helper'] = serve(consoles[source], role=source, uids=self.uids, build=self.build,
                        fixture=fixture, seconds=duration, guard=guard,
                        stop=lambda: time.monotonic() >= started + duration - 1)
                    require(case['helper']['requests'] == 1, 'Expected one admitted helper request')
            # Close binary helper before any plaintext diagnostics on its port.
            with self.consoles() as consoles:
                final = case['final'] = self.sample(consoles, before)
                for role, r in final.items():
                    require(r['sink'] and not r['pending'] and not r['active'] and not r['down'],
                            'Paste/capture did not finish cleanly')
                    require(r['taps'] == int(role == trigger), 'Unexpected number of trigger taps')
                    require(r['reports'] == (expected_count if role == target else 0)
                            and r['hash'] == (expected_hash if role == target else 2166136261),
                            'Captured reports differ from the independent fixture oracle')
                case['traffic_health'] = self.health(consoles)
                require(all(case['traffic_health'][r]['boot_session'] == before[r]['boot_session'] for r in before),
                        'Reboot during paste')
                case['history'] = {}
                for role, con in consoles.items():
                    h = validate_history(con.command('history 16'), before)
                    case['history'][role] = h
                    validate_paste_history(h, before, source, target, fixture)
                traffic_ok = case['traffic_passed'] = True; self.save()
        except Exception as exc:
            case['traffic_error'] = f'{type(exc).__name__}: {exc}'; self.save()
            if not possibly_armed_roles(case):
                case['preflight_rejected'] = True; self.save(); raise
            wait_until = max(wait_until, case.get('arm_deadline_host_upper', wait_until))
            # Capture once, read-only. No uncertain request or reset is retried.
            try:
                with self.consoles() as consoles:
                    case['failure_snapshot'] = self.sample(consoles, before)
                    for con in consoles.values():
                        con.command('link', timeout=0.5)
                        con.command('history 16', timeout=0.8)
            except Exception as capture_error:
                case['capture_error'] = f'{type(capture_error).__name__}: {capture_error}'
            self.save()
        time.sleep(max(0, wait_until - time.monotonic()))
        until = time.monotonic() + 20
        while True:
            try:
                with self.consoles() as consoles:
                    after = case['after'] = self.health(consoles)
                    case['crash'] = {r: parse_crash(c.command('crash')) for r, c in consoles.items()}
                    case['recovered_failsafe'] = {r: c.failsafe('status') for r, c in consoles.items()}
                    case['reset_capture'] = self.sample(consoles, after)
                break
            except (OSError, TimeoutError, ValueError, subprocess.SubprocessError) as exc:
                case.setdefault('recovery_observations', []).append(str(exc)); self.save()
                if time.monotonic() >= until: raise RuntimeError('Paste recovery failed; no automatic retry') from exc
                time.sleep(0.25)
        self.save()
        for role, f in case['recovered_failsafe'].items():
            self.pin(role, f, after)
            require(f['state'] == 'disarmed' and f['token'] == '00000000', 'Deadline not cleared')
            changed = after[role]['boot_session'] != before[role]['boot_session']
            require(changed == (role in possibly_armed_roles(case)), 'Unexpected reset outcome for arm state')
            require(not case['reset_capture'][role]['sink'], 'Reboot did not restore ordinary clipboard output')
            if traffic_ok: validate_retention(case['crash'][role], role, before[role], after[role])
        require(traffic_ok, case.get('traffic_error', 'Paste failed'))
        case['passed'] = True; self.save()
        print(f'{source} -> {target}, trigger {trigger}, {fixture}: exact captured reports and both recoveries verified.', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build', required=True); p.add_argument('--source', choices=('A', 'B'), required=True)
    p.add_argument('--trigger', choices=('A', 'B'))
    p.add_argument('--fixture', choices=('one', 'hello', 'long', 'empty', 'oversize', 'unsupported', 'no-helper'), default='one')
    p.add_argument('--cycles', type=int, default=1)
    p.add_argument('--profile', type=Path, default=ROOT / 'config/updater.json')
    args = p.parse_args(); require(sys.platform == 'darwin' and 1 <= args.cycles <= 10, 'Use macOS and 1..10 trials')
    profile = validate_profile(json.loads(args.profile.read_text()))
    root = ROOT / 'build/clipboard-rig'
    with deployment_lock(root):
        directory = root / 'runs' / datetime.now(timezone.utc).strftime('paste-%Y%m%dT%H%M%SZ')
        directory.mkdir(parents=True, exist_ok=False)
        rig = PasteRig(profile['uids'], args.build, directory, crash=True, console_type=PasteConsole)
        print(f'Evidence: {directory}', flush=True)
        try:
            rig.check()
            for _ in range(args.cycles): rig.trial(args.source, args.trigger or args.source, args.fixture)
            rig.result['complete'] = True
        except BaseException as exc:
            rig.result['error'] = f'{type(exc).__name__}: {exc}'; raise
        finally: rig.save()


if __name__ == '__main__': main()
