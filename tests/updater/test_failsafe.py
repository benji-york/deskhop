"""Deadline commands use explicit, bounded operations distinct from diagnostics."""
import unittest
from test_console import FakeSerial, serial_double
from deskhop_update import console as c

BOOT = '1122334455667788'
UID = 'E6654854577F2330'


def reply(command='failsafe arm 30', result='ok', state='armed', remaining=30000, token='00000001'):
    return (f'{command}\r\nBEGIN failsafe\r\nboard=B board_id={UID} boot={BOOT}\r\n'
            f'result={result} state={state} token={token} remaining_ms={remaining}\r\n'
            'END failsafe\r\ndeskhop> ').encode()


class FailsafeTests(unittest.TestCase):
    def test_arm_status_cancel_round_trip(self):
        cancel = f'failsafe cancel {BOOT}:00000001'
        fake = FakeSerial([reply(), reply('failsafe status'), reply(cancel, state='disarmed', remaining=0)])
        fake.read_limit, fake.write_limit = 3, 2
        with serial_double(fake), c.Console('/dev/cu.fixture') as con:
            armed = con.failsafe('arm', seconds=30)
            self.assertEqual(armed['board_id'], UID)
            self.assertEqual(armed['board'], 'B')
            self.assertEqual(armed['remaining_ms'], 30000)
            self.assertEqual(con.failsafe('status'), armed)
            self.assertEqual(con.failsafe('cancel', boot=armed['boot'], token=armed['token'])['state'], 'disarmed')
        self.assertEqual(bytes(fake.sent), f'failsafe arm 30\nfailsafe status\n{cancel}\n'.encode())

    def test_reject_bad_arguments_before_writing(self):
        fake = FakeSerial()
        with serial_double(fake), c.Console('/dev/cu.fixture') as con:
            for operation, kwargs in [('arm', {'seconds': value}) for value in (True, 4, 301, 5.5, '30\nconfig')]:
                with self.assertRaises(c.ProtocolError):
                    con.failsafe(operation, **kwargs)
            for kwargs in ({'boot': BOOT, 'token': '00000000'}, {'boot': 'bad', 'token': '00000001'},
                           {'boot': BOOT, 'token': '00000001\nconfig'}):
                with self.assertRaises(c.ProtocolError):
                    con.failsafe('cancel', **kwargs)
            with self.assertRaises(c.ProtocolError):
                con.command('failsafe arm 30')
        self.assertEqual(fake.sent, b'')

    def test_lost_ack_is_bounded_and_never_retried(self):
        fake = FakeSerial()
        with serial_double(fake), c.Console('/dev/cu.fixture', timeout=0.1) as con:
            with self.assertRaises(TimeoutError):
                con.failsafe('arm', seconds=30)
        self.assertEqual(fake.sent, b'failsafe arm 30\n')
        self.assertEqual(fake.closed, [7])

    def test_contradictory_or_untrusted_results_rejected(self):
        for raw in (reply(state='disarmed', remaining=0), reply(remaining=0), reply(remaining=300001),
                    reply(token='00000000'), reply(result='expired'), reply(state='unknown'),
                    reply().replace(b'board=B', b'board=both'), reply().replace(b'END failsafe', b'payload=secret\r\nEND failsafe'),
                    reply().replace(b'boot=' + BOOT.encode(), b'boot=oops')):
            with self.subTest(raw=raw), self.assertRaises(c.ProtocolError):
                c.parse_failsafe(raw, 'failsafe arm 30')

    def test_help_requires_known_local_grammar(self):
        from test_console import CONFIG_HELP
        text = CONFIG_HELP.replace(b'Diagnostics are read-only',
            b'  clipboard <session>   Local binary clipboard helper; close to release port.\r\n'
            b'  failsafe status|arm <5..300>|cancel <boot:token>  Local reboot timer.\r\nDiagnostics are read-only')
        text = text.replace(b'  history [count]', b'  link  Local snapshot.\r\n  history [count]')
        text = text.replace(b'Diagnostics are read-only and query both boards with bounded peer timeouts.',
            b'Diagnostics are read-only. Status/history/verify query both boards\r\nwith bounded peer timeouts; link is local only.')
        c.validate_help(text)
        # Calibration can be advertised with or without the crash recorder.
        # It holds the edges, so it must not be a read-only updater command.
        line = b'  edge left|right  Calibration: hold A edges and log motion for 5s.\r\n'
        for crash in (b'', b'  crash [brief]  Previous watchdog record; local, read-only.\r\n'):
            new = text.replace(b'Diagnostics are read-only', crash + line + b'Diagnostics are read-only')
            c.validate_help(new)
            with self.assertRaises(c.ProtocolError):
                c.validate_help(new.replace(line, line + line))
            with self.assertRaises(c.ProtocolError):
                c.validate_help(new.replace(b'5s.', b'60s.'))
        with self.assertRaises(c.ProtocolError):
            c.Console('/dev/cu.FIXTURE').command('edge left')
        with self.assertRaises(c.ProtocolError):
            c.validate_help(text.replace(b'Local reboot timer.', b'Reboot both peers.'))


if __name__ == '__main__':
    unittest.main()
