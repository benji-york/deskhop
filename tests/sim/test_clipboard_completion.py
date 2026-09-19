"""USB completion between fragments of a real clipboard heartbeat.

Pause only the target core-0 scheduler after a key-down, then schedule its UART
and keyboard tasks separately. The source receives independently framed packets
through its real parser. No private clipboard state is inspected or changed.
"""
import argparse
import ctypes as C
from simulator import Simulation
from test_clipboard import prepare, request, reply, advance, typed_z, diagnostics, inject_frames
from test_transport import frame


def witness(s, cut, expect_failure=False, cancel=False):
    source = prepare(s); req = request(s, source, release=True)
    assert reply(s, source, req, b'z')
    until = s.now + 100000
    while not typed_z(s) and s.now < until: advance(s, 250)
    assert len(typed_z(s)) == 1
    s.do(1, 'pause', 0, 300000); advance(s, 260000)
    target = s.nodes[1]
    target.clipboard_next_tx.argtypes = [C.c_void_p, C.c_uint64]
    target.clipboard_next_tx.restype = C.c_bool
    target.clipboard_cancel.argtypes, target.clipboard_cancel.restype = [], None

    def packet():
        p = C.create_string_buffer(64)
        if not target.clipboard_next_tx(p, s.now): return None
        payload = p.raw[1:9]
        inject_frames(s, 0, [frame(p.raw[0], payload)])
        return payload[0], payload[1]

    for i in range(cut): assert packet() == (7, i), 'expected partial ALIVE'
    # Accept final key-up while a heartbeat may still be in flight.
    s.do(1, 'task', 'process_kbd_queue_task')
    if cancel: target.clipboard_cancel()
    sent = []
    for _ in range(30):
        p = packet()
        if p is None: break
        sent.append(p)
    else: raise AssertionError('completion did not quiesce')
    phases = diagnostics(s, 0)
    if cancel:
        assert all(kind != 6 for kind, _ in sent), 'cancel left a deferred DONE'
        assert ('done', 'none') not in phases
    elif expect_failure and cut:
        assert ('cancelled', 'control_order') in phases
        assert ('done', 'none') not in phases
    else:
        expected = ([(7, i) for i in range(cut, 9)] if cut else []) + [(6, i) for i in range(9)]
        assert sent == expected, (cut, sent)
        assert ('done', 'none') in phases and not any(p == 'cancelled' for p, _ in phases)
        assert diagnostics(s, 1).count(('done', 'none')) == 1


def main():
    p = argparse.ArgumentParser(); p.add_argument('--library', required=True)
    p.add_argument('--expect-failure', action='store_true'); a = p.parse_args()
    for cut in range(9):
        with Simulation(library=a.library) as s: witness(s, cut, a.expect_failure)
        print(f'heartbeat fragments sent={cut}: ' + ('old-code completion collision reproduced' if a.expect_failure and cut
                                                   else 'complete heartbeat and DONE delivered in order'))
    if not a.expect_failure:
        for cut in range(9):
            with Simulation(library=a.library) as s: witness(s, cut, cancel=True)
        print('Cancellation clears deferred completion at every fragment boundary')


if __name__ == '__main__': main()
