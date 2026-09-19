"""Production clipboard handshake with a sticky firmware-only report sink."""
import argparse
import ctypes as C
from simulator import Simulation
from test_clipboard import Request, prepare, advance, reply, downs
from test_keyboard_reliability import key


class Status(C.Structure):
    _fields_ = [(x, C.c_uint32) for x in
                ('sink', 'pending', 'taps', 'reports', 'hash', 'down', 'active', 'output')]


def install(s):
    for node in s.nodes:
        for name, args, result in (
            ('failsafe_arm', [C.c_uint32, C.c_uint64], C.c_int),
            ('failsafe_cancel', [C.c_uint32, C.c_uint64], C.c_int),
            ('test_clip_capture', [C.c_uint32, C.c_uint64], C.c_bool),
            ('test_clip_schedule', [C.c_uint32, C.c_uint32, C.c_uint64], C.c_bool),
            ('test_clip_status', [], Status), ('test_clip_stop', [], None)):
            fn = getattr(node, name); fn.argtypes, fn.restype = args, result


def expected(count):
    h = 2166136261
    for _ in range(count):
        for b in bytes((0, 0, 0x1d, 0, 0, 0, 0, 0)) + bytes(8):
            h = ((h ^ b) * 16777619) & 0xffffffff
    return h


def completion(s, trigger, source, target, backpressure=False):
    prepare(s); install(s)
    if source == 1:
        s.nodes[0].clipboard_helper_close(s.now)
        assert s.nodes[1].clipboard_helper_open(3, s.now)
    for node in s.nodes:
        assert not node.test_clip_capture(1, s.now)
        assert node.failsafe_arm(5, s.now) == 0
        assert not node.test_clip_capture(2, s.now)
        assert node.test_clip_capture(1, s.now)
        assert not node.test_clip_capture(1, s.now)
    n = s.nodes[trigger]
    assert not n.test_clip_schedule(2, 1, s.now)
    assert not n.test_clip_schedule(target, 2, s.now)
    assert n.test_clip_schedule(target, 1, s.now)
    assert not n.test_clip_schedule(target, 1, s.now)
    advance(s, 1550000)
    req = Request()
    assert s.nodes[source].clipboard_helper_poll(C.byref(req))
    reports_before = len(s.reports(target, 1))
    if backpressure: s.do(target, 'endpoint', 0, 0, 1)
    assert reply(s, s.nodes[source], req, b'zzz')
    if backpressure:
        advance(s, 30000)
        status = s.nodes[target].test_clip_status()
        assert status.reports == 0 and status.hash == expected(0) and status.active
        assert len(s.reports(target, 1)) == reports_before, 'rejected USB report escaped'
        s.do(target, 'endpoint', 0, 1, 0)
        advance(s, 30000)
        assert s.nodes[target].test_clip_status().reports == 0, 'stalled USB advanced capture'
        s.do(target, 'endpoint', 0, 0, 0)
    advance(s, 100000)
    status = s.nodes[target].test_clip_status()
    assert status.reports == 6 and status.hash == expected(3) and not status.down
    assert all(not node.test_clip_status().active for node in s.nodes)
    assert not downs(s, 0) and not downs(s, 1), 'test key escaped to desktop'
    reports = s.reports(target, 1)[reports_before:]
    assert len(reports) == 6 and all(not any(bytes.fromhex(r['data'])) for r in reports), \
        'capture did not submit exactly the neutral USB reports'
    assert n.test_clip_status().taps == 1 and not n.test_clip_status().pending
    for node in s.nodes:
        node.test_clip_stop()
        assert node.test_clip_status().sink, 'disconnect released capture'
        assert node.failsafe_cancel(1, s.now) == 0
        assert node.test_clip_status().sink, 'disarm released capture'
    since = s.now
    key(s, target, 0, 0x04); advance(s, 5000)
    assert downs(s, target, since), 'capture intercepted ordinary physical input'
    assert s.nodes[target].test_clip_status().reports == 6


def cancelled(s, disconnect):
    prepare(s); install(s)
    node = s.nodes[0]
    assert node.failsafe_arm(5, s.now) == 0
    assert not node.test_clip_schedule(1, 1, s.now), 'tap without capture'
    assert node.test_clip_capture(1, s.now)
    assert node.test_clip_schedule(1, 1, s.now)
    if disconnect: node.test_clip_stop()
    else: assert node.failsafe_cancel(1, s.now) == 0
    advance(s, 1600000)
    assert node.test_clip_status().sink and node.test_clip_status().taps == 0
    assert not node.clipboard_helper_poll(C.byref(Request()))
    assert not downs(s, 0) and not downs(s, 1)


def physical_cancels(s):
    prepare(s); install(s)
    for node in s.nodes:
        assert node.failsafe_arm(5, s.now) == 0
        assert node.test_clip_capture(1, s.now)
    assert s.nodes[0].test_clip_schedule(1, 1, s.now)
    advance(s, 1550000)
    req = Request(); assert s.nodes[0].clipboard_helper_poll(C.byref(req))
    assert reply(s, s.nodes[0], req, b'zzz')
    until = s.now + 50000
    while not s.nodes[1].test_clip_status().reports and s.now < until: advance(s, 250)
    assert s.nodes[1].test_clip_status().reports == 1
    key(s, 1, 1, 0x04); advance(s, 10000)
    assert not s.nodes[1].test_clip_status().active
    assert bytes.fromhex(s.reports(1, 1)[-1]['data']) == bytes((1, 0, 4, 0, 0, 0, 0, 0))
    assert all(0x1d not in bytes.fromhex(r['data'])[2:] for r in downs(s, 1))
    key(s, 1); advance(s, 10000)
    assert not any(bytes.fromhex(s.reports(1, 1)[-1]['data']))


def main():
    p = argparse.ArgumentParser(); p.add_argument('--library', required=True); a = p.parse_args()
    for source in (0, 1):
        for trigger in (0, 1):
            s = Simulation(library=a.library)
            try: completion(s, trigger, source, 1 - source)
            finally: s.close()
    for disconnect in (False, True):
        s = Simulation(library=a.library)
        try: cancelled(s, disconnect)
        finally: s.close()
    s = Simulation(library=a.library)
    try: completion(s, 0, 0, 1, backpressure=True)
    finally: s.close()
    s = Simulation(library=a.library)
    try: physical_cancels(s)
    finally: s.close()
    print('Paste rig: both directions/trigger origins, exact neutral USB reports, endpoint rejection/stall, unchanged physical input, sticky capture and loss/cancel stop passed')


if __name__ == '__main__': main()
