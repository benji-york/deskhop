#!/usr/bin/env python3
"""Bounded two-USB recovery acceptance. Never flashes or reads a clipboard.

Quit the ordinary helper before use: each serial port must have one owner.
`check` is read-only. `selftest` deliberately reboots both pinned Picos and
requires an independent keyboard/trackpad. No automatic arm, flash or reboot
retry occurs after a failed trial. Evidence is written incrementally.
"""
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskhop_update.console import Console, parse_status, require, validate_help
from deskhop_update.platform import deployment_lock, write_json
from deskhop_update.workflow import validate_profile
from clipboard_rig.crash import parse_crash

ROOT = Path(__file__).resolve().parents[2]


def possibly_armed_roles(case):
    roles = {role for role, result in case.get('armed', {}).items()
             if result['state'] in ('armed', 'expired')}
    if case.get('arm_pending'): roles.add(case['arm_pending'])
    return roles


def descendants(node):
    yield node
    for child in node.get('IORegistryEntryChildren', []):
        yield from descendants(child)


def discover(uids):
    raw = subprocess.run(['ioreg', '-p', 'IOService', '-r', '-c', 'IOUSBHostDevice', '-a', '-l'],
                         capture_output=True, check=True, timeout=8).stdout
    require(len(raw) <= 16 * 1024 * 1024, 'USB inventory exceeded bound')
    found = {role: set() for role in uids}
    for root in plistlib.loads(raw):
        for device in descendants(root):
            serial = device.get('USB Serial Number')
            for role, uid in uids.items():
                if serial != uid or device.get('idVendor') != 0x1209 or device.get('idProduct') != 0xc000:
                    continue
                for child in descendants(device):
                    port = child.get('IOCalloutDevice')
                    if port:
                        found[role].add(port)
    require(all(len(ports) == 1 for ports in found.values()), f'Need both pinned USB consoles: {found}')
    ports = {role: next(iter(values)) for role, values in found.items()}
    require(len(set(ports.values())) == 2, 'Both roles resolved to the same port')
    # TIOCEXCL prevents later owners, but does not evict an already-open helper.
    owners = subprocess.run(['lsof', '-n', '-Fpcn', *ports.values()], capture_output=True,
                            text=True, timeout=8)
    require(owners.returncode in (0, 1), 'Cannot check serial ownership')
    require(not owners.stdout.strip(), 'Serial port already owned; stop its helper/terminal first')
    return ports


def validate_retention(record, role, before, after):
    """Reject stale evidence even if its checksums and wire grammar are valid."""
    require(record['board'] == role and record['board_id'] == after['board_id']
            and record['boot'] == after['boot_session'], 'Crash identity/current boot mismatch')
    previous = record['previous']
    require(previous is not None, 'Watchdog reset did not retain a valid record')
    require(previous['boot'] == before['boot_session']
            and previous['build'] == before['build']
            and previous['image_crc_at_boot'] == before['image_crc_at_boot'],
            'Crash record belongs to another boot or image')
    require(previous['terminal'] is not None and previous['terminal']['cause'] == 'deadline',
            'Expected an independently expired deadline record')
    require(all(core['latest'] is not None and int(core['latest']['task'], 16) != 0
                for core in previous['cores']), 'Missing per-core task breadcrumbs')


class RecoveryRig:
    def __init__(self, uids, build, directory, *, crash=False, console_type=Console):
        self.uids, self.build, self.directory = uids, build, directory
        self.crash = crash
        self.console_type = console_type
        self.sequence = 0
        self.result = {'build': build, 'uids': uids, 'crash_required': crash,
                       'cases': [], 'complete': False,
                       'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}

    def save(self):
        write_json(self.directory / 'result.json', self.result)

    @contextmanager
    def consoles(self):
        ports = discover(self.uids)
        with ExitStack() as stack:
            consoles = {}
            for role in ('A', 'B'):
                self.sequence += 1
                log = stack.enter_context((self.directory / f'{self.sequence:03d}-{role}.log').open('x'))
                consoles[role] = stack.enter_context(self.console_type(ports[role], timeout=2, total_timeout=30, transcript=log))
            yield consoles

    def health(self, consoles):
        readings = []
        for _ in range(2):
            snapshot = {}
            for role, con in consoles.items():
                status = parse_status(con.command('status'))
                require(status['local'] == role and status['peer'] == 'ok', 'Local role/link unavailable')
                for board, uid in self.uids.items():
                    identity = status['boards'][board]
                    require(identity['board_id'] == uid and identity['build'] == self.build,
                            'Unexpected identity or firmware build')
                    require(identity['update']['phase'] == 'idle', 'Updater is active')
                snapshot[role] = status['boards'][role]
            readings.append(snapshot)
            time.sleep(0.05)
        for role in self.uids:
            before, after = readings[0][role], readings[1][role]
            require(before['boot_session'] == after['boot_session'], 'Board rebooted during health check')
            require(all(b['checkpoints'] > a['checkpoints'] and b['age_ms'] < 500
                        for a, b in zip(before['cores'], after['cores'])), 'Cores are not progressing')
        return readings[-1]

    def pin(self, role, result, baseline):
        require(result['board'] == role and result['board_id'] == self.uids[role]
                and result['boot'] == baseline[role]['boot_session'], 'Failsafe identity/boot mismatch')

    def arm(self, consoles, baseline, case, seconds=5):
        case['armed'] = {}
        self.save()
        for role, con in consoles.items():
            current = con.failsafe('status')
            self.pin(role, current, baseline)
            require(current['state'] == 'disarmed', 'An earlier deadline is still active')
            # Record uncertainty before the first write; never automatically
            # cancel/rearm after a lost acknowledgement or failed assertion.
            case['arm_pending'] = role
            # Include the bounded command timeout and hardware watchdog delay.
            # Partial/uncertain arms must still be observed through expiry.
            case['arm_deadline_host_upper'] = time.monotonic() + seconds + 2.7
            self.save()
            result = con.failsafe('arm', seconds=seconds)
            case['armed'][role] = result
            self.save()
            self.pin(role, result, baseline)
            # A matched explicit response resolves uncertainty even when a
            # transient firmware-lock conflict rejects the arm. Never retry it.
            del case['arm_pending']
            self.save()
            require(result['result'] == 'ok' and result['remaining_ms'] >= 4000,
                    f"{role} failsafe arm returned {result['result']}, state={result['state']}, remaining={result['remaining_ms']} ms")
        for role, con in consoles.items():
            result = con.failsafe('status')
            self.pin(role, result, baseline)
            require(result['state'] == 'armed' and result['remaining_ms'] >= 3000
                    and result['token'] == case['armed'][role]['token'], 'Both deadlines not confirmed')
        self.save()

    def check(self):
        with self.consoles() as consoles:
            for con in consoles.values(): validate_help(con.command('help'))
            self.result['baseline'] = self.health(consoles)
            if self.crash:
                self.result['baseline_crash'] = {
                    role: parse_crash(con.command('crash')) for role, con in consoles.items()}
            self.result['failsafe'] = {role: con.failsafe('status') for role, con in consoles.items()}
            for role, result in self.result['failsafe'].items():
                self.pin(role, result, self.result['baseline'])
                require(result['state'] == 'disarmed', 'Deadline already active')
        self.save()

    def cancellation(self):
        case = {'kind': 'cancel', 'passed': False}
        self.result['cases'].append(case)
        with self.consoles() as consoles:
            before = self.health(consoles)
            case['before'] = before
            self.arm(consoles, before, case)
            for role, con in consoles.items():
                armed = case['armed'][role]
                result = con.failsafe('cancel', boot=armed['boot'], token=armed['token'])
                self.pin(role, result, before)
                require(result['result'] == 'ok' and result['state'] == 'disarmed', 'Cancellation failed')
        # Use the same disconnected interval as the expiry trial, so a DTR
        # close alone cannot masquerade as a successful deadline-driven reset.
        time.sleep(5.7)
        with self.consoles() as consoles:
            after = self.health(consoles)
            require(all(before[r]['boot_session'] == after[r]['boot_session'] for r in before),
                    'A cancelled deadline still rebooted a board')
            case['after'] = after
            case['passed'] = True
        self.save()
        print('Cancellation preserved both boots and core progress.', flush=True)

    def expiry(self, cycle):
        case = {'kind': 'disconnect-expiry', 'cycle': cycle, 'passed': False}
        self.result['cases'].append(case)
        with self.consoles() as consoles:
            before = self.health(consoles)
            case['before'] = before
            self.arm(consoles, before, case)
        # Both serial owners are now gone. Wait without supplying any keepalive
        # or reboot command. Hardware protection must finish independently.
        started = time.monotonic()
        time.sleep(5.7)
        deadline = started + 20
        while True:
            try:
                with self.consoles() as consoles:
                    after = self.health(consoles)
                    require(all(before[r]['boot_session'] != after[r]['boot_session'] for r in before),
                            'Not both boards have rebooted')
                    for role, con in consoles.items():
                        result = con.failsafe('status')
                        self.pin(role, result, after)
                        require(result['state'] == 'disarmed' and result['token'] == '00000000',
                                'Reboot failed to clear the one-shot arm')
                    case['after'] = after
                    case['seconds'] = round(time.monotonic() - started, 3)
                    if self.crash:
                        case['crash'] = {role: parse_crash(con.command('crash'))
                                         for role, con in consoles.items()}
                break
            except (OSError, TimeoutError, ValueError, subprocess.SubprocessError) as exc:
                case.setdefault('recovery_observations', []).append(str(exc))
                self.save()
                if time.monotonic() >= deadline:
                    raise RuntimeError('Recovery deadline exceeded; no automatic reset/arm retry') from exc
                time.sleep(0.25)
        # Check the saved read-only evidence once; a failed retention assertion
        # must not trigger a new arm/reset or be retried as USB discovery noise.
        if self.crash:
            for role, record in case['crash'].items():
                validate_retention(record, role, before[role], case['after'][role])
        case['passed'] = True
        self.save()
        print(f'Cycle {cycle}: both new boots, USB consoles and cores verified.', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('check', 'selftest'))
    p.add_argument('--build', required=True)
    p.add_argument('--profile', type=Path, default=ROOT / 'config/updater.json')
    p.add_argument('--cycles', type=int, default=20)
    p.add_argument('--crash', action='store_true', help='Require v0.120 retained deadline records')
    a = p.parse_args()
    require(sys.platform == 'darwin', 'This two-USB rig currently requires macOS')
    require(1 <= a.cycles <= 20, 'Select 1..20 bounded recovery cycles')
    profile = validate_profile(json.loads(a.profile.read_text()))
    root = ROOT / 'build/clipboard-rig'
    with deployment_lock(root):
        directory = root / 'runs' / datetime.now(timezone.utc).strftime('recovery-%Y%m%dT%H%M%SZ')
        directory.mkdir(parents=True, exist_ok=False)
        rig = RecoveryRig(profile['uids'], a.build, directory, crash=a.crash)
        print(f'Evidence: {directory}', flush=True)
        try:
            rig.check()
            if a.mode == 'selftest':
                rig.cancellation()
                for cycle in range(1, a.cycles + 1): rig.expiry(cycle)
            rig.result['complete'] = True
        except BaseException as exc:
            rig.result['error'] = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            rig.save()


if __name__ == '__main__':
    main()
