"""Bounded retained-record decoding; malformed evidence cannot become a cause."""
from pathlib import Path
import sys
import unittest
from copy import deepcopy
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from clipboard_rig.crash import parse_crash, seal
from clipboard_rig.recovery import validate_retention
from deskhop_update.console import ProtocolError


def signed(values):
    return values + [seal(values)]


def words():
    header = signed([0x44484301, 220, 0x12345678, 17, 0, 0])
    core0 = signed([1, 0x20001201, 1]) + signed([2, 0x20001201, 0x100])
    core1 = signed([0xffffffff, 0x20004501, 1]) + signed([0, 0x20004501, 0x402])
    # UART fields, cleanup before/after, then RX/reload/TX's five words each.
    terminal = signed([1, 123456, 0x90, 0, 3, 2, 2] + [1, 12, 2, 1024, 1] + [1, 0, 0, 1, 0] + [1, 0, 0, 32, 0])
    return header + core0 + core1 + terminal


def reply(data=None, flags=7, reason=1):
    if data is None: data = words()
    return ('crash\r\nBEGIN crash\r\nboard=A board_id=0123456789ABCDEF boot=0000000000000012\r\n'
            f'reset_reason={reason:08x} flags={flags:08x} words=' + ''.join(f'{w:08x}' for w in data)
            + '\r\nEND crash\r\ndeskhop> ').encode()


class CrashDecoder(unittest.TestCase):
    def test_retention_requires_exact_preceding_boot_image_and_cause(self):
        record = parse_crash(reply())
        before = dict(board_id=record['board_id'], boot_session='0000000000000011',
                      build='0.120', image_crc_at_boot='12345678')
        after = dict(before, boot_session=record['boot'])
        validate_retention(record, 'A', before, after)
        for key, value in (('boot_session', '0000000000000099'), ('build', '0.119'),
                           ('image_crc_at_boot', '00000000')):
            with self.subTest(key=key), self.assertRaises(ProtocolError):
                validate_retention(record, 'A', dict(before, **{key: value}), after)
        for key, value in (('boot', '0000000000000099'), ('board', 'B'),
                           ('board_id', '0000000000000001'), ('previous', None)):
            with self.subTest(key=key), self.assertRaises(ProtocolError):
                validate_retention(dict(record, **{key: value}), 'A', before, after)
        changed = deepcopy(record)
        changed['previous']['terminal']['cause'] = 'core1_stale'
        with self.assertRaises(ProtocolError): validate_retention(changed, 'A', before, after)
        changed['previous']['terminal'] = None
        with self.assertRaises(ProtocolError): validate_retention(changed, 'A', before, after)
        changed = deepcopy(record); changed['previous']['cores'][0]['latest'] = None
        with self.assertRaises(ProtocolError): validate_retention(changed, 'A', before, after)

    def test_valid_record_and_wrapped_core_sequence(self):
        result = parse_crash(reply())
        previous = result['previous']
        self.assertEqual(previous['boot'], '0000000000000011')
        self.assertEqual(previous['build'], '0.120')
        self.assertEqual(previous['cores'][0]['latest']['sequence'], 2)
        self.assertEqual(previous['cores'][1]['latest']['sequence'], 0)
        self.assertEqual(previous['terminal']['cause'], 'deadline')
        self.assertEqual(previous['terminal']['dma'][0]['abort_pending'], 1)
        self.assertEqual(previous['terminal']['dma'][1]['reload'], 1)

    def test_cold_boot_and_unknown_watchdog_cause_are_distinct(self):
        self.assertIsNone(parse_crash(reply([0] * 46, flags=1, reason=0))['previous'])
        self.assertIsNone(parse_crash(reply([0] * 46, flags=1, reason=1))['previous'])
        data = words(); data[23:] = [0] * 23
        self.assertIsNone(parse_crash(reply(data, flags=3))['previous']['terminal'])

    def test_every_single_word_corruption_rejected(self):
        for index in range(46):
            data = words(); data[index] ^= 1
            with self.subTest(index=index), self.assertRaises(ProtocolError):
                parse_crash(reply(data))

    def test_sanitized_missing_breadcrumb_keeps_surviving_commit(self):
        data = words(); data[11:15] = [0] * 4
        result = parse_crash(reply(data))
        self.assertEqual(result['previous']['cores'][0]['latest']['sequence'], 1)

    def test_flags_size_and_identity_contradictions(self):
        for raw in (reply(flags=0), reply(flags=5), reply(reason=4), reply(reason=0),
                    reply(flags=1), reply(flags=3), reply(words()[:-1]), reply(words() + [0]),
                    reply().replace(b'0000000000000012', b'0000000000000011'),
                    reply().replace(b'board=A', b'board=B'),
                    reply().replace(b'END crash', b'payload=x\r\nEND crash')):
            with self.subTest(raw=raw), self.assertRaises(ProtocolError): parse_crash(raw)

    def test_valid_seals_do_not_hide_impossible_slot_order_or_registers(self):
        data = words(); data[11:15] = signed([7, 0x20001201, 1])
        with self.assertRaises(ProtocolError): parse_crash(reply(data))
        data = words(); data[28] = 5; data[-1] = seal(data[23:-1])
        with self.assertRaises(ProtocolError): parse_crash(reply(data))
        data = words(); data[34] = 2; data[-1] = seal(data[23:-1])
        with self.assertRaises(ProtocolError): parse_crash(reply(data))
        data = words(); data[8] = 0x100; data[10] = seal(data[7:10])
        with self.assertRaises(ProtocolError): parse_crash(reply(data))


if __name__ == '__main__': unittest.main()
