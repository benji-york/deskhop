from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from clipboard_rig.recovery import RecoveryRig, possibly_armed_roles
from deskhop_update.console import ProtocolError


def status(role, result='ok', state='disarmed'):
    return dict(board=role, board_id=role * 16, boot='1' * 16,
                result=result, state=state, token='00000001' if state == 'armed' else '00000000',
                remaining_ms=30000 if state == 'armed' else 0)


class RecoveryGate(unittest.TestCase):
    def test_explicit_denial_and_uncertain_ack_have_different_reset_expectations(self):
        baseline = {r: {'boot_session': '1' * 16} for r in ('A', 'B')}
        for mode, expected in (('busy', set()), ('lost', {'A'}), ('partial', {'A'}), ('wrong_boot', {'A'})):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                rig = RecoveryRig({'A': 'A' * 16, 'B': 'B' * 16}, '0.124', Path(directory))
                a, b, case = Mock(), Mock(), {}
                response = status('A', 'ok', 'armed')
                if mode == 'busy': response = status('A', 'busy')
                if mode == 'lost': response = TimeoutError('lost acknowledgement')
                if mode == 'wrong_boot': response['boot'] = '2' * 16
                a.failsafe.side_effect = [status('A'), response]
                b.failsafe.side_effect = [status('B'), status('B', 'busy')]
                with self.assertRaises((ProtocolError, TimeoutError)):
                    rig.arm({'A': a, 'B': b}, baseline, case, seconds=30)
                self.assertEqual(possibly_armed_roles(case), expected)
                self.assertEqual(a.failsafe.call_count, 2)
                self.assertEqual(b.failsafe.call_count, 2 if mode == 'partial' else 0)
                self.assertEqual('arm_pending' in case, mode in ('lost', 'wrong_boot'))


if __name__ == '__main__': unittest.main()
