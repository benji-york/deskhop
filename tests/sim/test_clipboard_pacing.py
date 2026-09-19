"""Bounded bulk traffic with independently scheduled sender/receiver cores.

The sender polls every 25 us; the receiver core can service one packet every
200 us while DMA keeps receiving at wire speed. This is a load witness, not a
cycle-accurate model of the physical USB host workload or its original freeze.
"""
import argparse
import ctypes as C
from simulator import Simulation
from test_clipboard import prepare, Request, SESSION, F23, reply, diagnostics, downs
from test_keyboard_reliability import focus, key


class SlowReceiver(Simulation):
    def __init__(self, target, **kwargs):
        self.target = target
        super().__init__(quantum=25, **kwargs)

    def _schedule(self, at, node, core, op, args):
        if at and op == 'core' and node == self.target and core == 1:
            at += max(0, 200 - self.quantum)
        return super()._schedule(at, node, core, op, args)


def advance(s, us):
    while us:
        n = min(us, 100000)
        for node in s.nodes: node.clipboard_helper_keepalive(s.now)
        s.advance(n); us -= n


def witness(s, source, expect_failure):
    prepare(s)
    target = 1 - source
    if source:
        s.nodes[0].clipboard_helper_close(s.now)
        assert s.nodes[1].clipboard_helper_open(SESSION + 1, s.now)
        focus(s, target); s.do(target, 'led', 0)
    key(s, source, 0, F23); key(s, source)
    advance(s, 30000)
    req = Request(); assert s.nodes[source].clipboard_helper_poll(C.byref(req))
    start = s.now
    assert reply(s, s.nodes[source], req, b'z' * 1024)
    advance(s, 700000)
    failed = ('cancelled', 'data_order') in diagnostics(s, target)
    assert failed == expect_failure, (source, diagnostics(s, target))
    if expect_failure:
        assert not downs(s, target), 'incomplete transfer typed text'
        return
    assert not any(p == 'cancelled' for p, _ in diagnostics(s, target))
    packets = [(e['at'], payload) for e in s.trace
               if e['kind'] == 'uart_tx' and e['node'] == source and e['at'] >= start
               for _, payload in clipboard_frames_from_event(e) if payload[0] == 9]
    assert len(packets) == 1024
    assert all(b[0] - a[0] >= 250 for a, b in zip(packets, packets[1:]))
    assert [p[1][1] | p[1][2] << 8 for p in packets] == list(range(1024))
    s.quantum = 250
    advance(s, 11000000)
    assert len(downs(s, target)) == 1024
    assert ('done', 'none') in diagnostics(s, target)
    assert ('done', 'none') in diagnostics(s, source)


def clipboard_frames_from_event(event):
    from test_transport import decode_frame
    kind, payload = decode_frame(bytes.fromhex(event['data']))
    return [(event['data'], payload)] if kind == 62 else []


def main():
    p = argparse.ArgumentParser(); p.add_argument('--library', required=True)
    p.add_argument('--expect-failure', action='store_true'); a = p.parse_args()
    for source in (0, 1):
        with SlowReceiver(1 - source, library=a.library) as s:
            witness(s, source, a.expect_failure)
        print(f'{source} -> {1-source}: ' + ('old-code receive-ring overrun reproduced' if a.expect_failure
                                           else 'paced maximum transfer completed with a slower receiver'))


if __name__ == '__main__': main()
