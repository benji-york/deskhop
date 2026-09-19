"""Fixture-only helper for the future capture controller, with no hardware CLI.

Reuse the production DHC2 handshake, framing, nonce checks and heartbeat. The
caller owns an already-open serial transport and must continuously prove its
capture/recovery lease. This module never constructs a native clipboard reader.
"""
from __future__ import annotations

import secrets
import time

from clipboard.helper import Session, check_identity
from clipboard.protocol import Status, classify, hello, require, wipe
from deskhop_update.console import parse_status


def fixture_bytes(name):
    """Named, reproducible inputs; no path, command or clipboard interpretation."""
    if name == 'one':
        return b'x'
    if name == 'hello':
        return b'hello'
    if name == 'long':
        return b'z' * 1024
    if name == 'charset':
        return bytes(range(32, 127)) + b'\t\n'
    if name == 'maximum':
        return (b'aA0! zZ9?\t\n' * 94)[:1024]
    if name == 'oversize':
        return b'x' * 1025
    if name == 'empty':
        return b''
    if name == 'unsupported':
        return b'\x80'
    raise ValueError('Unknown named fixture')


class FixtureReader:
    def __init__(self, name):
        self.name = name
        self.data = fixture_bytes(name)
        self.status = classify(self.data)
        self.calls = 0

    def __call__(self, deadline, tick):
        tick()  # Includes the controller's capture and recovery lease check.
        self.calls += 1
        return self.status, bytearray(self.data if self.status == Status.OK else b'')


class FixtureSession(Session):
    def __init__(self, *args, guard, until, **kwargs):
        super().__init__(*args, **kwargs)
        self.guard, self.until = guard, until

    def heartbeat(self):
        require(self.clock() < self.until, 'Fixture session deadline reached')
        require(self.guard() is True, 'Capture/recovery lease lost')
        super().heartbeat()


def serve(transport, *, role, uids, build, fixture, seconds, guard,
          stop=lambda: False, clock=time.monotonic):
    """Own one bounded binary session; no reconnect or retry after failure.

    `guard` must return True only while both recovery deadlines and a verified
    output capture (exclusive HID or sticky firmware sink) are valid. It is checked before entry, every heartbeat, and
    before each response frame. Closing transport is the caller's responsibility
    (normally an outer context manager); never send plaintext on the binary
    stream. Return value contains metadata only, not fixture bytes.
    """
    require(role in ('A', 'B') and set(uids) == {'A', 'B'} and len(set(uids.values())) == 2,
            'Fixture requires distinct pinned board roles')
    require(type(seconds) is int and 1 <= seconds <= 60, 'Fixture duration must be 1..60 seconds')
    require(callable(guard) and guard() is True, 'Capture/recovery lease missing')
    reader = FixtureReader(fixture)
    until = clock() + seconds
    raw = transport.command('status')
    state = parse_status(raw)
    require(state['local'] == role and state['peer'] == 'ok', 'Both local and peer identity required')
    require(set(state['boards']) == {'A', 'B'} and all(
        state['boards'][r]['board_id'] == uids[r] for r in uids), 'Fixture board identity mismatch')
    boot = check_identity(raw, uids[role], build)
    target = 'B' if role == 'A' else 'A'
    target_boot = int(state['boards'][target]['boot_session'], 16)
    require(target_boot != 0, 'Fixture peer boot missing')
    require(clock() < until and guard() is True, 'Capture/recovery lease lost during preflight')
    helper = 0
    while not helper:
        helper = secrets.randbits(64)
    transport.enter(helper)
    greeting = transport.read_frame(min(2, max(0, until - clock())))
    require(greeting is not None, 'Fixture HELLO missing')
    try:
        hello(greeting, boot, helper)
    finally:
        wipe(greeting)
    session = FixtureSession(transport, boot, helper, reader, clock=clock, guard=guard, until=until)
    session.target_boot = target_boot  # Reject a changed peer on the FIRST request too.
    session.run(lambda: clock() >= until or stop())
    return {'role': role, 'source_boot': f'{boot:016x}', 'target_boot': f'{target_boot:016x}',
            'fixture': fixture, 'status': reader.status.name, 'requests': reader.calls}
