from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from clipboard_rig.paste_bench import PasteConsole, parse_paste, expected_reports, validate_paste_history
from deskhop_update.console import ProtocolError


def reply(command='bench paste status'):
    return (command + '\r\nBEGIN paste\r\nboard=A board_id=0123456789ABCDEF boot=0000000000000001\r\n'
            'result=ok sink=1 pending=0 taps=0 reports=0 hash=811c9dc5 down=0 active=0 output=B\r\n'
            'END paste\r\ndeskhop> ').encode()


class PasteBench(unittest.TestCase):
    def test_completion_requires_current_both_board_history(self):
        before = {r: {'uptime_ms': 100} for r in ('A', 'B')}
        rows = [dict(gap=False, board=r, uptime_ms=101, event='clipboard', phase=p, reason='none')
                for r, phases in (('A', ('helper_request', 'helper_result', 'payload_ready', 'done')),
                                  ('B', ('payload_ready', 'typing', 'done'))) for p in phases]
        h = {'peer': 'ok', 'rows': rows}
        validate_paste_history(h, before, 'A', 'B', 'hello')
        for damaged in (rows[:-1], [{**r, 'uptime_ms': 99} for r in rows],
                        rows + [{**rows[-1], 'phase': 'cancelled', 'reason': 'peer_expired'}]):
            with self.assertRaises(ProtocolError):
                validate_paste_history({'peer': 'ok', 'rows': damaged}, before, 'A', 'B', 'hello')
        with self.assertRaises(ProtocolError): validate_paste_history(h, before, 'A', 'B', 'empty')

    def test_missing_helper_requires_rejection_and_no_helper_or_typing_events(self):
        before = {r: {'uptime_ms': 100} for r in ('A', 'B')}
        row = dict(gap=False, board='A', uptime_ms=101, event='clipboard', phase='rejected', reason='helper_missing')
        validate_paste_history({'peer': 'ok', 'rows': [row]}, before, 'A', 'B', 'no-helper')
        for extra in ('helper_open', 'helper_request', 'helper_result', 'payload_ready', 'typing', 'done'):
            with self.assertRaises(ProtocolError):
                validate_paste_history({'peer': 'ok', 'rows': [row, {**row, 'phase': extra}]},
                                       before, 'A', 'B', 'no-helper')
        with self.assertRaises(ProtocolError):
            validate_paste_history({'peer': 'ok', 'rows': []}, before, 'A', 'B', 'no-helper')
        self.assertEqual(expected_reports('no-helper'), (0, 2166136261))

    def test_wire_and_oracle(self):
        self.assertEqual(parse_paste(reply())['hash'], 2166136261)
        self.assertEqual(expected_reports('empty'), (0, 2166136261))
        self.assertEqual(expected_reports('hello')[0], 10)
        # Explicit x-down/all-up report vector, independent of character mapping.
        self.assertEqual(expected_reports('one'), (2, 0x057767e6))
        for raw in (reply().replace(b'sink=1', b'sink=2'), reply().replace(b'output=B', b'output=C'),
                    reply().replace(b'boot=0000000000000001', b'boot=0000000000000000'),
                    reply().replace(b'hash=811c9dc5', b'hash=0'), reply().replace(b'down=0', b'down=256')):
            with self.assertRaises(ProtocolError): parse_paste(raw)

    def test_requests_never_repeat_after_uncertain_ack(self):
        c = PasteConsole('/dev/cu.fixture')
        command = 'bench paste capture 0000000000000001:00000002'
        with patch.object(c, '_exchange', return_value=reply(command)) as exchange:
            c.paste('capture', '0000000000000001', '00000002')
            exchange.assert_called_once_with(command)
            with self.assertRaises(ProtocolError): c.paste('capture', '0000000000000001', '00000002')
        with patch.object(c, '_exchange', side_effect=TimeoutError) as exchange:
            with self.assertRaises(TimeoutError): c.paste('tap', '0000000000000001', '00000002', 'B')
            with self.assertRaises(ProtocolError): c.paste('tap', '0000000000000001', '00000002', 'B')
            self.assertEqual(exchange.call_count, 1)

    def test_binary_frames_cannot_enter_diagnostic_transcript(self):
        c = PasteConsole('/dev/cu.fixture')
        with patch('deskhop_update.console.Console._log') as log:
            c._log('RX', b'metadata'); self.assertEqual(log.call_count, 1)
            c.binary = True
            c._log('RX', b'fixture'); self.assertEqual(log.call_count, 1)
            with self.assertRaises(ProtocolError): c.paste('capture', '0000000000000001', '00000002')


if __name__ == '__main__': unittest.main()
