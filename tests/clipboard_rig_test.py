"""Fixture-helper integration checks. No physical ports or clipboard API."""
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests/updater'))
from clipboard import protocol as p
from clipboard_rig.fixture import serve, fixture_bytes
from test_console import status, IDS, SESSIONS


class Transport:
    def __init__(self, role, now, fixture_target=None):
        self.role, self.now = role, now
        self.helper = None
        self.sent = []
        self.reads = 0
        self.target = fixture_target

    def command(self, command):
        assert command == 'status'
        return status(local=self.role, build='0.119')

    def enter(self, helper):
        self.helper = helper

    def read_frame(self, timeout):
        self.now[0] += min(timeout, 0.05)
        self.reads += 1
        if self.reads == 1:
            value = p.frame(p.HELLO)
            struct.pack_into('<QQ', value, 8, int(SESSIONS[self.role], 16), self.helper)
            return value
        if self.reads == 2:
            value = p.frame(p.REQUEST)
            peer = 'B' if self.role == 'A' else 'A'
            struct.pack_into('<QQQQQ', value, 8, int(SESSIONS[self.role], 16),
                             self.target or int(SESSIONS[peer], 16), self.helper, 1, 77)
            return value
        return None

    def write_frame(self, value, deadline):
        assert deadline > self.now[0]
        self.sent.append(bytes(value))


class FixtureIntegration(unittest.TestCase):
    def run_case(self, role, fixture, guard=lambda: True, target=None):
        now = [10.0]
        transport = Transport(role, now, target)
        with patch('clipboard.helper.NativeReader', side_effect=AssertionError('No native reader')):
            result = serve(transport, role=role, uids=IDS, build='0.119', fixture=fixture,
                           seconds=1, guard=guard, clock=lambda: now[0])
        return transport, result

    def test_both_directions_reach_production_protocol_with_exact_fixture(self):
        for role in ('A', 'B'):
            for fixture in ('one', 'hello', 'charset', 'maximum'):
                with self.subTest(role=role, fixture=fixture):
                    t, result = self.run_case(role, fixture)
                    frames = [v for v in t.sent if v[4] != p.PING]
                    self.assertEqual((frames[0][4], frames[-1][4]), (p.BEGIN, p.END))
                    actual = b''.join(v[19:19+v[18]] for v in frames if v[4] == p.DATA)
                    self.assertEqual(actual, fixture_bytes(fixture))
                    self.assertEqual(result['requests'], 1)
                    self.assertEqual(result['role'], role)
        self.assertEqual(len(fixture_bytes('maximum')), 1024)

    def test_negative_fixtures_never_send_payload_or_end(self):
        for fixture, status_value in [('empty', p.Status.EMPTY), ('oversize', p.Status.OVERSIZE),
                                      ('unsupported', p.Status.UNSUPPORTED)]:
            t, result = self.run_case('A', fixture)
            frames = [v for v in t.sent if v[4] != p.PING]
            self.assertEqual(len(frames), 1)
            self.assertEqual((frames[0][4], frames[0][48]), (p.BEGIN, status_value))
            self.assertFalse(any(frames[0][49:]))
            self.assertEqual(result['status'], status_value.name)

    def test_missing_capture_lease_prevents_any_session_entry(self):
        t = Transport('A', [1.0])
        with self.assertRaisesRegex(p.ProtocolError, 'lease missing'):
            serve(t, role='A', uids=IDS, build='0.119', fixture='hello', seconds=1, guard=lambda: False)
        self.assertIsNone(t.helper)
        self.assertEqual(t.sent, [])

    def test_capture_lost_mid_response_stops_before_payload(self):
        now = [10.0]
        t = Transport('A', now)
        def guard():
            return not any(v[4] == p.BEGIN for v in t.sent)
        with self.assertRaisesRegex(p.ProtocolError, 'lease lost'):
            serve(t, role='A', uids=IDS, build='0.119', fixture='maximum', seconds=1,
                  guard=guard, clock=lambda: now[0])
        self.assertEqual([v[4] for v in t.sent if v[4] != p.PING], [p.BEGIN])

    def test_changed_peer_rejected_on_first_request(self):
        with self.assertRaises(OSError):
            self.run_case('B', 'hello', target=99)

    def test_wrong_uid_fails_before_binary_entry(self):
        t = Transport('A', [1.0])
        with self.assertRaisesRegex(p.ProtocolError, 'identity mismatch'):
            serve(t, role='A', uids={'A': IDS['B'], 'B': IDS['A']}, build='0.119', fixture='hello',
                  seconds=1, guard=lambda: True)
        self.assertIsNone(t.helper)


if __name__ == '__main__':
    unittest.main()
