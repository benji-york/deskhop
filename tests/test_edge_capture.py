"""No serial device: feed a simulated CDC transcript into the capture runner."""
import contextlib
import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import edge_capture as capture
from updater.test_console import IDS, status


LEFT = (b'edge left\r\nBEGIN edge left\r\n'
        b'020000fffeFFFF0000000100\r\n'
        b'02010080007fff00007FFF11\r\n'
        b'END edge count=2 drops=0 status=ok\r\ndeskhop> ')


class Wire(capture.EdgeConsole):
    def __init__(self, data=LEFT, identity=None):
        super().__init__('/dev/cu.usbmodemTEST')
        self.raw = data
        self.identity = identity or status(build=capture.BUILD)
        self.commands = []

    def open(self):
        return self

    def command(self, text):
        assert text == 'status'
        return self.identity

    def _send(self, payload, deadline):
        self.commands.append(payload)
        self.pending, self.raw = self.raw, b''

    def _read_until(self, marker, deadline):
        if marker not in self.pending:
            raise TimeoutError
        return super()._read_until(marker, deadline)


class CaptureTests(unittest.TestCase):
    def test_fragmented_full_trial_exceeds_single_response_cap(self):
        # Five seconds at 1 kHz exceeds the updater's normal 32 KiB response
        # cap. Exercise the real bounded line reader over an anonymous socket.
        client, peer = socket.socketpair()
        with client, peer:
            wire = capture.EdgeConsole('/dev/cu.FIXTURE')
            wire.fd = client.fileno()
            rows = [struct.pack('>IhhHHB', i * 1000, 1, -1, 32767, 16000 - i,
                                17 if i else 0).hex()[2:] for i in range(5000)]
            payload = (b'edge right\r\nBEGIN edge right\r\n'
                       + '\r\n'.join(rows).encode('ascii')
                       + b'\r\nEND edge count=5000 drops=0 status=ok\r\ndeskhop> ')

            def send():
                peer.settimeout(5)
                for i in range(0, len(payload), 61):
                    peer.sendall(payload[i:i + 61])

            sender = Thread(target=send)
            sender.start()
            trial = capture.read_trial(wire, 'right', 'sustained')
            sender.join(5)
            self.assertFalse(sender.is_alive())
            self.assertEqual(peer.recv(64), b'edge right\n')
            self.assertEqual(len(trial['samples']), 5000)
            self.assertEqual(trial['samples'][-1]['t_us'], 4999000)

    def test_preflight_and_decode(self):
        wire = Wire()
        with patch.object(capture, 'roll_now') as ready:
            trial = wire.capture(IDS['A'].lower(), 'left', 'flick')
        ready.assert_called_once()
        self.assertEqual(wire.commands, [b'edge left\n'])
        self.assertEqual(trial['expected'], 'cross')
        self.assertEqual(trial['samples'], [
            dict(t_us=131072, dx=-2, dy=-1, x=0, y=1, flags=0),
            dict(t_us=131328, dx=-32768, dy=32767, x=0, y=32767, flags=17)])
        self.assertNotIn(IDS['A'], json.dumps(trial))
        right = LEFT.replace(b'left', b'right').replace(b'80007fff0000', b'7fff7fff7fff')
        self.assertEqual(capture.read_trial(Wire(right), 'right', 'precise')['expected'], 'stay')

    def test_only_idle_matching_pair(self):
        ok = status(build=capture.BUILD)
        for bad in (status(build=capture.BUILD, peer='busy'),
                    status(build=capture.BUILD, local='B'),
                    status(build='0.138'),
                    ok.replace(IDS['A'].encode(), b'1111111111111111'),
                    ok.replace(b'deadbeef', b'deadbe00', 1),
                    ok.replace(b'age_ms=1', b'age_ms=999', 1),
                    ok.replace(b'seen=0 source=none phase=idle',
                               b'seen=1 source=peer phase=receiving')):
            wire = Wire(identity=bad)
            with self.assertRaises(ValueError):
                wire.capture(IDS['A'], 'left', 'normal')
            self.assertFalse(wire.commands)

    def test_invalid_streams_and_truncation(self):
        for before, after in ((b'left', b'right'), (b'BEGIN', b'ERRORED'), (b'020000', b'zzzzzz'),
                              (b'020000', b'02000'), (b'020100', b'010000'), (b'020100', b'ffffff'),
                              (b'count=2', b'count=3'), (b'drops=0', b'drops=1'),
                              (b'status=ok', b'status=aborted'), (b'deskhop> ', b''), (b'> ', b'> X')):
            with self.subTest(after=after), self.assertRaises((ValueError, TimeoutError)):
                capture.read_trial(Wire(LEFT.replace(before, after)), 'left', 'normal')
        with self.assertRaises(ValueError):
            capture.read_trial(Wire(), 'left\nstatus', 'normal')
        with self.assertRaisesRegex(ValueError, 'no click'):
            capture.read_trial(Wire(), 'left', 'click')
        with self.assertRaisesRegex(ValueError, 'start inside'):
            capture.read_trial(Wire(LEFT.replace(b'000100\r', b'000110\r')), 'left', 'normal')

    def test_plan_retry_skip_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as directory, \
                contextlib.redirect_stdout(io.StringIO()) as log, contextlib.redirect_stderr(io.StringIO()), \
                patch.object(capture, 'EdgeConsole') as connect, patch.object(capture, 'roll_now'):
            output = Path(directory) / 'samples.jsonl'
            args = ['--port', '/dev/cu.usbmodemTEST', '--board-id', IDS['A'], '--output', str(output)]
            self.assertEqual(capture.main(args), 0)
            self.assertIn('Trials: 100', log.getvalue())
            self.assertFalse(output.exists())
            connect.assert_not_called()
            args.extend(['--live', '--gesture', 'normal', '--direction', 'left', '--repeats', '3'])
            connect.side_effect = [Wire(LEFT.replace(b'drops=0', b'drops=1')), Wire()]
            with patch('builtins.input', side_effect=['', '', 's', 'q']):
                self.assertEqual(capture.main(args), 0)
            self.assertEqual(connect.call_count, 2)
            original = output.read_bytes()
            self.assertEqual(json.loads(original)['gesture'], 'normal')
            self.assertEqual(output.stat().st_mode & 0o077, 0)
            self.assertEqual(capture.main(args), 1)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(connect.call_count, 2)


if __name__ == '__main__':
    unittest.main()
