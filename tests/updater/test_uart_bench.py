from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from clipboard_rig.uart_bench import BenchConsole, parse_bench
from deskhop_update.console import ProtocolError


def reply(command='bench status'):
    return (command + '\r\nBEGIN bench\r\nboard=A board_id=0123456789ABCDEF boot=0000000000000001\r\n'
            'result=ok remaining=1000 sent=5 received=7 gaps=0\r\nEND bench\r\ndeskhop> ').encode()


class UartBench(unittest.TestCase):
    def test_parse_and_malformed_evidence(self):
        self.assertEqual(parse_bench(reply())['remaining'], 1000)
        for raw in (reply().replace(b'remaining=1000', b'remaining=20001'),
                    reply().replace(b'sent=5', b'sent=4294967296'),
                    reply().replace(b'board=A', b'board=C'),
                    reply().replace(b'boot=0000000000000001', b'boot=0000000000000000'),
                    reply().replace(b'result=ok', b'result=unknown'),
                    reply().replace(b'gaps=0', b'gaps=0 extra=0')):
            with self.subTest(raw=raw), self.assertRaises(ProtocolError): parse_bench(raw)

    def test_strict_request_and_no_repetition_after_lost_ack(self):
        c = BenchConsole('/dev/cu.fixture')
        expected = 'bench uart 03e8 000003e8 0000000000000001:00000002'
        with patch.object(c, '_exchange', return_value=reply(expected)) as exchange:
            self.assertEqual(c.bench_uart(1000, 1000, '0000000000000001', '00000002')['result'], 'ok')
            exchange.assert_called_once_with(expected)
            with self.assertRaises(ProtocolError): c.bench_uart(1, 100, '0000000000000001', '00000002')
        c = BenchConsole('/dev/cu.fixture')
        with patch.object(c, '_exchange', side_effect=TimeoutError) as exchange:
            with self.assertRaises(TimeoutError): c.bench_uart(1000, 1000, '0000000000000001', '00000002')
            with self.assertRaises(ProtocolError): c.bench_uart(1000, 1000, '0000000000000001', '00000002')
            self.assertEqual(exchange.call_count, 1)

    def test_host_bounds_before_any_write(self):
        c = BenchConsole('/dev/cu.fixture')
        with patch.object(c, '_exchange') as exchange:
            for count, interval, token in ((0,100,'00000001'), (20001,100,'00000001'),
                                          (1,99,'00000001'), (1,100001,'00000001'),
                                          (1,100,'00000000'), (True,100,'00000001')):
                with self.assertRaises(ProtocolError):
                    c.bench_uart(count, interval, '0000000000000001', token)
            exchange.assert_not_called()


if __name__ == '__main__': unittest.main()
