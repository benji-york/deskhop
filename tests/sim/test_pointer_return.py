#!/usr/bin/env python3
"""Pair the production firmware with a fixture Mac A on its binary CDC channel.

The two simulated Picos handle real USB reports, UART and scheduled tasks.
Only the host's local-cursor observation is supplied by the fixture. No system
pointer, clipboard or serial device is accessed.
"""
import argparse
import ctypes as C
import struct

from fixtures import attach
from simulator import Simulation
from test_behaviors import (ABS_MOUSE_ID, REL_MOUSE_ID, COMMAND, CTRL_SHIFT,
                            F24, G, Z, host_mouse, key, pointer, pump, saver_pulse)
from test_transport import config_frame

A, B = 0, 1
LEFT, RIGHT = 1, 2
LINUX, MACOS = 1, 2
BOOT, SESSION = 1, 0x1122334455667788
KEEP_AWAKE, STATUS_ONLY = 1, 2


def frame(opcode, layout, *values):
    return struct.pack('<4sB3x' + layout, b'DHC2', opcode, *values).ljust(64, b'\0')


class Helper:
    def __init__(self, s, enable=True, session=SESSION):
        self.s, self.board, self.session = s, s.nodes[A], session
        self.last_query = 0
        signatures = {
            'open': ([C.c_uint64] * 3, C.c_bool),
            'close': ([C.c_uint64], None),
            'alive': ([C.c_uint64], C.c_bool),
            'receive': ([C.c_uint8, C.c_uint64], None),
            'output': ([C.POINTER(C.c_size_t), C.c_uint64], C.c_void_p),
            'consumed': ([C.c_size_t], None),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.board, 'clipboard_cdc_' + name)
            function.argtypes, function.restype = args, result
        assert self.board.clipboard_cdc_open(session, BOOT, s.now)
        assert self.read() == frame(0, 'QQ', BOOT, session)
        if enable:
            self.send(frame(6, 'Q', session))
        s.advance(30000)

    def read(self):
        size = C.c_size_t()
        addr = self.board.clipboard_cdc_output(C.byref(size), self.s.now)
        assert self.board.clipboard_cdc_alive(self.s.now), 'helper unexpectedly disconnected'
        if not addr:
            assert not size.value
            return None
        assert size.value == 64
        data = C.string_at(addr, size.value)
        self.board.clipboard_cdc_consumed(size.value)
        return data

    def send(self, data, *, valid=True):
        for byte in data:
            self.board.clipboard_cdc_receive(byte, self.s.now)
        assert self.board.clipboard_cdc_alive(self.s.now) == valid, 'wrong DHC2 frame disposition'

    def ownership(self, hidden):
        self.send(frame(9, 'QB', self.session, hidden))

    def query(self, flags=KEEP_AWAKE, *, wait=100000):
        self.s.advance(wait)
        data = self.read()
        assert data, 'expected a pointer status or query'
        excursion, query = struct.unpack_from('<II', data, 24)
        assert excursion and query > self.last_query
        assert data == frame(7, 'QQIIB', BOOT, self.session, excursion, query, flags), \
            (self.s.now, data.hex(), flags)
        self.last_query = query
        assert self.read() is None, 'duplicate query without waiting'
        return excursion, query

    def reply(self, token, x=32750, y=12345):
        first = len(self.s.trace)
        self.send(frame(8, 'QIIHH', self.session, *token, x, y))
        self.s.advance(20000)
        assert not any(e['kind'] == 'usb' and e['b'] in (ABS_MOUSE_ID, REL_MOUSE_ID)
                       for e in self.s.trace[first:]), 'a host observation generated mouse input'


def setup(s, *, position=LEFT, screens=1, os=MACOS, enable=True, connected=True):
    attach(s)
    for node in (A, B):
        # Mirror the actual arrangement through the production WebHID fields.
        s.do(node, 'set', 'config_mode', 0, 1)
        other = RIGHT if position == LEFT else LEFT
        for field, value in ((17, position), (47, other), (11, screens), (16, os)):
            s.do(node, 'vendor', config_frame(21, bytes([field, value])))
        s.do(node, 'set', 'config_mode', 0, 0)
        s.do(node, 'set', 'x', 0, 4)
        s.do(node, 'set', 'ss_mode', node, 2)  # Jitter on both wired Macs.
    return Helper(s, enable) if connected else None


def event(s, source, *, absolute=None, output=A, **report):
    """Verify every new mouse report, catching even a single absolute snap-back."""
    first = len(s.trace)
    pointer(s, source, **report)
    s.advance(5000)
    relative = absolute is None
    if not relative:
        report['x'], report['y'] = absolute
    expected = (output, REL_MOUSE_ID if relative else ABS_MOUSE_ID,
                host_mouse(relative=relative, **report))
    actual = [(e['node'], e['b'], e['data']) for e in s.trace[first:]
              if e['kind'] == 'usb' and e['b'] in (ABS_MOUSE_ID, REL_MOUSE_ID)]
    assert actual == [expected], (actual, expected)


def focus(s, output):
    for node in (A, B):
        s.expect(node, 'output', output)


def tap(s, modifiers, usage):
    key(s, modifiers, usage)
    key(s)
    s.advance(10000)


def enter(s, source):
    helper = setup(s)
    event(s, source, x=-8, absolute=(0, 16000))
    assert helper.read() is None
    event(s, source, x=-1, y=2)
    focus(s, A)
    return helper


def uc_takeover(s, source):
    # Universal Control can hide A's pointer before DeskHop ever sees X=0.
    # The next physical report can also beat the 5 ms position task.
    helper = setup(s)
    event(s, source, x=96, absolute=(100, 16000))
    helper.ownership(True)
    event(s, source, x=3)
    # Even a fresh, exact-right reply must not permit A -> B while hidden.
    helper.send(frame(8, 'QIIHH', SESSION, *helper.query(), 32767, 16000))
    event(s, B, x=2)
    s.do(A, 'set', 'speed', A, 128)
    for _ in range(3):
        event(s, B, x=127)
    s.do(A, 'set', 'speed', A, 1)
    focus(s, A)
    # A reply to a query issued while hidden can cross the release in transit.
    pending = helper.query()
    helper.ownership(False)
    helper.reply(pending, x=10000)
    event(s, B, x=-5)
    helper.reply(helper.query(), x=20000)
    event(s, B, x=3, absolute=(20003, 12345))
    assert helper.read() is None
    wired_round_trip(s)


def uc_stale_return(s):
    helper = enter(s, B)
    # Race hide against all three stages of a legacy handoff: query in
    # flight, answer awaiting the return task, and seeded physical takeover.
    for stage in ('query', 'answer', 'seed'):
        reply = frame(8, 'QIIHH', SESSION, *helper.query(), 32767, 10000)
        if stage != 'query':
            helper.send(reply)
        if stage == 'seed':
            s.advance(10000)
        helper.ownership(True)
        helper.ownership(False)  # Both transitions between two task ticks.
        if stage == 'query':
            helper.send(reply)
        event(s, A, x=1)
        focus(s, A)
    # A stationary interior coordinate while hidden was the original failure.
    helper.ownership(True)
    helper.reply(helper.query(), x=16384)
    event(s, B, x=-3)
    helper.ownership(False)
    event(s, B, x=-2)
    helper.reply(helper.query(), x=4500)
    event(s, A, x=1, absolute=(4501, 12345))


def uc_switch(s):
    helper = setup(s)
    first = len(s.reports(A))
    helper.ownership(True)
    pending = helper.query()  # No trackball motion required.
    assert len(s.reports(A)) == first, 'takeover manufactured host input'
    tap(s, 0, F24)
    focus(s, B)
    helper.reply(pending)
    helper.ownership(True)  # A's notification while B is selected is stale.
    event(s, B, output=B, x=1, absolute=(5, 16000))
    tap(s, 0, F24)
    focus(s, A)
    event(s, B, x=2, absolute=(7, 16000))
    helper.ownership(False)
    s.advance(100000)
    assert helper.read() is None, 'ownership leaked through a manual switch'


def uc_reconnect(s):
    helper = setup(s)
    helper.ownership(True)
    pending = helper.query()
    helper.board.clipboard_cdc_close(s.now)
    helper = Helper(s, session=SESSION + 1)
    # The previous session never sent "show". Its hold cannot survive a new
    # opt-in, nor can its last poll authorize a return in this new session.
    helper.reply(pending)
    event(s, B, x=3)
    helper.reply(helper.query(), x=9500)
    event(s, B, x=1, absolute=(9501, 12345))
    focus(s, A)


def uc_buttons(s):
    helper = setup(s)
    event(s, B, buttons=1, absolute=(4, 16000))
    helper.ownership(True)
    s.advance(10000)
    # Never move a held button's release to a different HID interface.
    event(s, B, absolute=(4, 16000))
    event(s, B, buttons=2)
    helper.ownership(False)
    event(s, B)
    helper.reply(helper.query(), x=11000)
    event(s, B, x=1, absolute=(11001, 12345))


def uc_lost_release(s):
    helper = setup(s)
    helper.ownership(True)
    helper.query()
    event(s, B, buttons=2)
    helper.query(KEEP_AWAKE | STATUS_ONLY)
    s.do(B, 'fault', {'drop_types': [27], 'drop_type_count': 1})
    pointer(s, B)
    s.advance(1_100_000)  # Allow B's periodic button mirror to reach A.
    s.check('event_count', B, 'fault_drop_type', 1)
    s.expect_report(A, REL_MOUSE_ID, host_mouse(relative=True))
    helper.send(frame(5, 'Q', SESSION))
    helper.read()  # Drain any status queued during the drag.
    helper.ownership(False)
    # A recovered release must end status-only polling before any new input.
    helper.reply(helper.query(), x=11000)
    event(s, B, x=1, absolute=(11001, 12345))


def uc_malformed(s, invalid):
    helper = setup(s, enable=invalid != 'no opt-in')
    data = bytearray(frame(9, 'QB', SESSION, 1))
    if invalid == 'session':
        data[8] ^= 1
    elif invalid == 'state':
        data[16] = 2
    elif invalid == 'reserved':
        data[17] = 1
    helper.send(data, valid=False)
    s.advance(30000)
    event(s, B, x=3, absolute=(7, 16000))
    focus(s, A)


def round_trip(s, source):
    helper = enter(s, source)
    # Exceed even DeskHop's internal right edge while the host owns motion.
    s.do(A, 'set', 'speed', A, 128)
    event(s, source, x=-29, y=-7)
    for _ in range(3):
        event(s, source, x=127)
    s.do(A, 'set', 'speed', A, 1)
    event(s, B, wheel=2, pan=-1)
    event(s, A, buttons=2)
    event(s, A)
    event(s, B, buttons=1)
    event(s, B, buttons=1, x=5, y=7)
    status = helper.query(KEEP_AWAKE | STATUS_ONLY)
    # A status heartbeat during a drag cannot authorize a cursor correction.
    helper.reply(status)
    event(s, B)
    event(s, B, x=1)
    focus(s, A)
    helper.reply(helper.query())
    for node in (A, B):
        s.expect(node, 'x', 32750)
        s.expect(node, 'y', 12345)
    event(s, 1 - source, x=5, y=-3, absolute=(32755, 12342))
    event(s, source, buttons=2, absolute=(32755, 12342))
    event(s, source, absolute=(32755, 12342))
    assert helper.read() is None
    pointer(s, source, x=15)
    s.advance(10000)
    focus(s, B)


def split_edge_reply(s, helper, source=B, x=32767, extra_delay=0):
    # The console reads 32 bytes per tick. The trackball can keep reporting
    # rightward motion even when macOS has clamped the visible cursor.
    reply = frame(8, 'QIIHH', SESSION, *helper.query(), x, 12345)
    helper.send(reply[:32])
    event(s, source, x=2)
    event(s, source, x=3)
    s.advance(extra_delay)
    helper.send(reply[32:])
    return reply


def right_edge_push(s, source, split):
    helper = enter(s, source)
    if split:
        # Reply at 26 ms. The next push crosses the original query deadline
        # and a return-task tick, but is only 6 ms after the valid reply.
        split_edge_reply(s, helper, source, extra_delay=16000)
        s.advance(6000)
    else:
        # The report reaches core 1 before its next 5 ms return task.
        helper.send(frame(8, 'QIIHH', SESSION, *helper.query(), 32767, 12345))
    focus(s, A)
    pointer(s, source, x=1)
    s.advance(10000)
    focus(s, B)
    event(s, B, output=B, x=2, absolute=(2, 12345))


def right_edge_guards(s):
    helper = enter(s, B)
    split_edge_reply(s, helper, x=32766)
    event(s, B, x=2)  # Only the exact right edge survives intervening motion.
    split_edge_reply(s, helper, extra_delay=21000)
    event(s, B, x=2)  # Even an exact edge cannot answer a 31 ms old query.
    split_edge_reply(s, helper)
    s.advance(31000)
    event(s, B, x=2)  # Expired.
    for report in (dict(x=-1), dict(buttons=2), dict(buttons=1, x=2),
                   dict(wheel=1, x=2), dict(pan=-1, x=2)):
        replay = split_edge_reply(s, helper)
        first = len(s.reports(A))
        s.advance(6000)
        focus(s, A)
        assert len(s.reports(A)) == first, 'edge observation generated host input'
        event(s, B, **report)
        if report.get('buttons'):
            event(s, B)
        helper.send(replay)
        event(s, B, x=3)
    focus(s, A)


def right_edge_modes(s):
    helper = enter(s, B)
    for modifiers, usage in ((CTRL_SHIFT, G), (0x10, 0x0e)):  # Gaming and Right Ctrl + K.
        split_edge_reply(s, helper)
        tap(s, modifiers, usage)
        event(s, B, x=2)
        tap(s, modifiers, usage)
        event(s, B, x=2)
    split_edge_reply(s, helper)
    key(s, COMMAND)
    s.advance(5000)
    event(s, B, wheel=1, x=2)
    key(s)
    tap(s, CTRL_SHIFT, Z)
    event(s, B, x=2)
    focus(s, A)


def trackpad_return(s, move):
    # The built-in trackpad is invisible to both Picos. After the trackball
    # leaves A, only the Mac's observations can reveal where the user returned.
    helper = enter(s, B)
    event(s, B, x=-40)
    for x, y in ((4000, 9500), (23047, 17239)):
        helper.reply(helper.query(), x=x, y=y)
        for node in (A, B):
            s.expect(node, 'x', x)
            s.expect(node, 'y', y)
    if move:
        event(s, B, x=-3, y=6, absolute=(23044, 17245))
    else:
        event(s, B, buttons=1, absolute=(23047, 17239))
        event(s, B, absolute=(23047, 17239))
    s.advance(100000)
    assert helper.read() is None, 'still sampling after physical input'
    focus(s, A)


def detach_during_handoff(s, source):
    helper = enter(s, source)
    event(s, source, buttons=1)
    s.do(source, 'unmount', 1, 0 if source else 1)
    s.advance(10000)
    s.expect_report(A, REL_MOUSE_ID, host_mouse(relative=True))
    helper.reply(helper.query(), x=2000, y=3000)
    event(s, 1 - source, x=1, absolute=(2001, 3000))


def stale(s, source):
    helper = enter(s, source)
    old = helper.query()
    current = helper.query()
    assert old[0] == current[0]
    helper.reply(old)
    event(s, source, x=2)
    excursion, query = helper.query()
    helper.reply((excursion + 1, query))
    event(s, source, y=1)
    pending = helper.query()
    s.advance(31000)
    helper.reply(pending)
    event(s, source, x=1)

    # New physical input invalidates even the latest correctly matched sample.
    pending = helper.query()
    event(s, source, x=3)
    helper.reply(pending)
    event(s, source, x=4)
    pending = helper.query()
    event(s, 1 - source, buttons=1)
    event(s, 1 - source)
    helper.reply(pending)
    event(s, source, x=5)
    # The reply has reached core 0 but the core 1 task has not run yet.
    helper.send(frame(8, 'QIIHH', SESSION, *helper.query(), 9100, 800))
    event(s, A, x=1)
    event(s, source, x=1)
    helper.reply(helper.query(), x=10100, y=0)
    event(s, source, x=1, absolute=(10101, 0))


def stale_position_and_reconnect(s):
    helper = enter(s, B)
    helper.reply(helper.query())
    s.advance(60000)  # The trackpad moved again. No fresh local observation.
    event(s, B, x=42)
    focus(s, A)
    helper.reply(helper.query(), x=21200)
    helper.board.clipboard_cdc_close(s.now)
    # Losing a session must invalidate its still-fresh position immediately.
    event(s, B, x=-2)
    s.advance(100000)
    event(s, A, buttons=2)
    event(s, A)
    helper = Helper(s, session=SESSION + 1)
    s.advance(2000000)  # A fresh opt-in supersedes the old disconnect deadline.
    event(s, B, x=2)
    helper.reply(helper.query(), x=7890, y=32767)
    event(s, B, x=1, absolute=(7891, 32767))
    focus(s, A)


def keepawake_controls(s):
    helper = enter(s, B)
    helper.query()  # Active immediately, even before the normal Jitter delay.
    tap(s, CTRL_SHIFT, 0x1b)  # X
    helper.query(0)
    event(s, B, buttons=1)
    helper.query(STATUS_ONLY)
    event(s, B)
    tap(s, CTRL_SHIFT, 0x0d)  # J
    helper.query()
    s.do(A, 'set', 'ss_inactive', A, 1)
    helper.query(0)
    s.do(A, 'set', 'ss_inactive', A, 0)
    s.do(A, 'host', 1, 1)
    helper.query(0)
    s.do(A, 'host', 1, 0)
    tap(s, CTRL_SHIFT, 0x16)  # S selects Pong.
    s.do(A, 'set', 'ss_idle', A, 0)
    count = len(s.reports(A, ABS_MOUSE_ID))
    helper.query()
    assert len(s.reports(A, ABS_MOUSE_ID)) == count, 'Pong warped the cursor'


def keepawake_timeout(s):
    # Manual scheduler for the full 30-minute timeout with the helper online.
    helper = setup(s)
    for node in (A, B):
        s.do(node, 'set', 'ss_timeout', 0, 1800)
        s.do(node, 'set', 'ss_idle', node, 10000000)
    s.do(A, 'set', 'ss_max', A, 5000000)
    s.do(A, 'task', 'pointer_return_task')
    pump(s)
    for dx in (-4, -1):
        pointer(s, A, x=dx)
        pump(s)
    last = s.get(A, 'direct', A)

    def check(elapsed, flags):
        until = last + elapsed
        helper.send(frame(5, 'Q', SESSION))
        while s.now + 2000000 < until:
            s.advance(2000000)
            helper.send(frame(5, 'Q', SESSION))
        s.advance(until - s.now)
        saver_pulse(s, A)  # A never queues synthetic HID while on a trip.
        helper.query(flags, wait=0)

    check(15000000, KEEP_AWAKE)  # Idle delay plus maximum runtime.
    saver_pulse(s, B, y=-2)  # The other wired Mac still gets ordinary Jitter.
    check(15100000, 0)
    s.do(A, 'set', 'ss_max', A, 0)
    check(1799900000, KEEP_AWAKE)
    check(1800000000, 0)
    saver_pulse(s, B)
    s.do(A, 'set', 'ss_timeout', 0, 0)
    check(1800100000, KEEP_AWAKE)
    s.do(A, 'set', 'ss_timeout', 0, 1800)
    check(1800200000, 0)
    pointer(s, B, x=-1)
    pump(s)
    check(1800300000, KEEP_AWAKE)
    saver_pulse(s, B, y=2)


def malformed(s, offset, value):
    helper = enter(s, B)
    data = bytearray(frame(8, 'QIIHH', SESSION, *helper.query(), 10000, 20000))
    data[offset:offset + len(value)] = value
    helper.send(data, valid=False)
    s.advance(20000)
    for node in (A, B):
        s.expect(node, 'x', 0)
        s.expect(node, 'y', 16002)
    event(s, B, x=4)


def explicit_switch(s):
    helper = enter(s, B)
    pending = helper.query()
    tap(s, 0, F24)
    focus(s, B)
    helper.reply(pending)
    assert helper.read() is None
    event(s, B, x=3, output=B, absolute=(3, 16002))
    tap(s, 0, F24)
    focus(s, A)
    event(s, B, x=-3, absolute=(0, 16002))
    event(s, B, x=-1)
    token = helper.query()
    assert token[0] != pending[0], 'reused excursion after focus change'
    helper.reply(token)
    event(s, A, x=1, absolute=(32751, 12345))


def entry_guards(s):
    helper = setup(s)
    edge = (0, 16000)
    event(s, B, x=-4, absolute=edge)
    event(s, A, buttons=1, absolute=edge)
    event(s, A, buttons=1, x=-2, absolute=edge)
    # A combined release + movement must release the original HID interface.
    event(s, A, x=-2, absolute=edge)
    event(s, B, buttons=2, x=-1, absolute=edge)
    event(s, B, x=-1, absolute=edge)
    tap(s, CTRL_SHIFT, G)
    event(s, B, x=-1)
    s.advance(100000)
    assert helper.read() is None
    tap(s, CTRL_SHIFT, G)
    key(s, COMMAND)
    s.advance(5000)
    event(s, B, wheel=2)
    key(s)
    s.advance(5000)
    event(s, B, x=-1)
    s.advance(100000)
    assert helper.read() is None
    tap(s, CTRL_SHIFT, Z)
    event(s, B, x=2, absolute=(2, 16000))


def unarmed(s):
    helper = setup(s, enable=False)
    event(s, B, x=-5, absolute=(0, 16000))
    event(s, B, x=-2, absolute=(0, 16000))
    assert helper.read() is None
    helper.send(frame(6, 'Q', SESSION))
    s.advance(30000)
    helper.board.clipboard_cdc_close(s.now)
    s.advance(100000)
    event(s, B, x=-1, absolute=(0, 16000))
    focus(s, A)


def wired_round_trip(s):
    for node in (A, B):
        s.do(node, 'set', 'x', 0, 32767)
    pointer(s, B, x=2)
    s.advance(10000)
    focus(s, B)
    pointer(s, B, x=-2)
    s.advance(10000)
    focus(s, A)


def no_helper(s):
    setup(s, connected=False)
    event(s, B, x=-5, absolute=(0, 16000))
    event(s, B, x=-2, absolute=(0, 16000))
    tap(s, CTRL_SHIFT, G)
    event(s, B, x=-3)
    event(s, B, x=2)
    tap(s, CTRL_SHIFT, G)
    event(s, B, x=1, absolute=(3, 16000))
    wired_round_trip(s)


def lost_helper(s, expired, hidden):
    if hidden:
        helper = setup(s)
        helper.ownership(True)
        event(s, B, y=2)
        helper.query()
    else:
        helper = enter(s, B)
    if expired:
        s.advance(3100000)  # Silent peer: wait for the normal heartbeat lease.
        assert not helper.board.clipboard_cdc_alive(s.now)
    else:
        helper.board.clipboard_cdc_close(s.now)
    s.advance(1500000)
    event(s, B, x=1)  # Leave time for the app's fresh handshake.
    first = len(s.reports(A))
    s.advance(600000)
    assert len(s.reports(A)) == first, 'disconnect timeout generated input'
    event(s, B, x=-2)
    event(s, B, x=2, wheel=1)
    event(s, B, x=2, buttons=1)
    event(s, B, x=2)  # Release on the original HID interface.
    for modifiers, usage in ((CTRL_SHIFT, G), (0x10, 0x0e)):
        tap(s, modifiers, usage)
        event(s, B, x=2)
        tap(s, modifiers, usage)
    key(s, COMMAND)
    s.advance(5000)
    event(s, B, wheel=1)
    key(s)
    event(s, B, x=2)
    tap(s, CTRL_SHIFT, Z)
    # Out-of-date integrated motion must not hop to B on recovery.
    for node in (A, B):
        s.do(node, 'set', 'x', 0, 32767)
    event(s, B, x=3, absolute=(3, 16002))
    focus(s, A)
    event(s, B, x=1, absolute=(4, 16002))
    wired_round_trip(s)


def other_layout(s, **layout):
    helper = setup(s, **layout)
    helper.ownership(True)
    event(s, B, x=-4, absolute=(0, 16000))
    pointer(s, B, x=-2)
    s.advance(100000)
    assert helper.read() is None
    if 'position' in layout:
        focus(s, B)  # The shared left edge must still be a hardware switch.
    elif 'screens' in layout:
        focus(s, A)
        s.expect_report(A, REL_MOUSE_ID, host_mouse(x=-10, relative=True))
        event(s, B, x=-1, absolute=(32766, 16000))
    else:
        focus(s, A)
        event(s, B, x=-1, absolute=(0, 16000))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', required=True)
    parser.add_argument('--seed', type=int, default=1)
    args = parser.parse_args()
    cases = [(case, {'source': source}) for case in (uc_takeover, round_trip, stale, detach_during_handoff)
             for source in (A, B)]
    cases += [(right_edge_push, {'source': source, 'split': split})
              for source in (A, B) for split in (True, False)]
    cases += [(trackpad_return, {'move': move}) for move in (False, True)]
    cases += [(case, {}) for case in
              (uc_stale_return, uc_switch, uc_reconnect, uc_buttons, uc_lost_release,
               right_edge_guards, right_edge_modes, stale_position_and_reconnect,
               keepawake_controls, keepawake_timeout,
               explicit_switch, entry_guards, unarmed, no_helper)]
    cases += [(lost_helper, {'expired': expired, 'hidden': hidden})
              for expired in (False, True) for hidden in (False, True)]
    cases += [(uc_malformed, {'invalid': invalid})
              for invalid in ('no opt-in', 'session', 'state', 'reserved')]
    # Wrong session, X at the edge, either axis beyond range, nonzero padding.
    cases += [(malformed, {'offset': offset, 'value': value}) for offset, value in
              ((8, b'\0'), (24, b'\0\0'), (25, b'\x80'), (27, b'\x80'), (28, b'\x01'))]
    cases += [(other_layout, layout) for layout in
              ({'position': RIGHT}, {'screens': 2}, {'os': LINUX})]
    for case, kwargs in cases:
        with Simulation(args.seed, args.library, background=case is not keepawake_timeout) as s:
            case(s, **kwargs)
        print('PASS', case.__name__, kwargs)


if __name__ == '__main__':
    main()
