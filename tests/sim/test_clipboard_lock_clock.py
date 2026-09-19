"""One-microsecond cross-core clock ordering witness using real UART reception.

Core 0 samples time T before waiting for the firmware lock. Core 1 accepts a
fresh peer heartbeat at T+1 and releases that lock. Core 0 must not interpret
unsigned T-(T+1) as an expired peer lease.
"""
import argparse
import ctypes as C
import zlib
from simulator import Simulation
from test_clipboard import (prepare, request, advance, clipboard_frames, inject_frames,
                            diagnostics, Request, CLIPBOARD_MSG)


def witness(s, operation):
    source = prepare(s)
    req = request(s, source, release=True)
    if operation in ('chunk', 'commit'):
        assert source.clipboard_helper_reply_begin(C.byref(req), 0, 4, zlib.crc32(b'zzzz'), s.now)
    if operation == 'commit':
        assert source.clipboard_helper_reply_chunk(0, C.create_string_buffer(b'zzzz'), 4, s.now)
    s.do(1, 'fault', {'drop_types': [CLIPBOARD_MSG], 'drop_type_count': 1000})
    advance(s, 260000)
    frames = [wire for wire, payload in clipboard_frames(s, 1) if payload[0] == 7]
    assert len(frames) == 9, 'Need one held-back production heartbeat'
    inject_frames(s, 0, frames[:-1])
    sampled_before_lock = s.now
    s.advance(1)
    inject_frames(s, 0, frames[-1:])  # peer_seen becomes T+1 under the real lock
    assert not any(phase == 'cancelled' for phase, _ in diagnostics(s, 0))
    if operation == 'tx':
        source.clipboard_next_tx.argtypes = [C.c_void_p, C.c_uint64]
        source.clipboard_next_tx.restype = C.c_bool
        source.clipboard_next_tx(C.create_string_buffer(64), sampled_before_lock)
    elif operation == 'active':
        source.clipboard_helper_active.argtypes = [C.c_uint64]
        source.clipboard_helper_active.restype = C.c_bool
        source.clipboard_helper_active(sampled_before_lock)
    elif operation == 'begin':
        source.clipboard_helper_reply_begin(C.byref(req), 0, 4, zlib.crc32(b'zzzz'), sampled_before_lock)
    elif operation == 'chunk':
        source.clipboard_helper_reply_chunk(0, C.create_string_buffer(b'zzzz'), 4, sampled_before_lock)
    elif operation == 'commit':
        source.clipboard_helper_reply_commit(sampled_before_lock)
    elif operation == 'receive':
        from test_transport import decode_frame
        payload = decode_frame(bytes.fromhex(frames[0]))[1]
        source.clipboard_receive.argtypes = [C.c_uint8, C.c_void_p, C.c_uint64]
        source.clipboard_receive(CLIPBOARD_MSG, C.create_string_buffer(payload), sampled_before_lock)
    return ('cancelled', 'peer_expired') in diagnostics(s, 0)


def main():
    p = argparse.ArgumentParser(); p.add_argument('--library', required=True)
    p.add_argument('--expect-failure', action='store_true'); a = p.parse_args()
    for operation in ('tx', 'active', 'begin', 'chunk', 'commit', 'receive'):
        with Simulation(library=a.library) as s:
            failed = witness(s, operation)
            assert failed == a.expect_failure, f'{operation}: stale pre-lock time expired a fresh heartbeat: {failed}'
        print(f'{operation}: ' + ('old-code false expiry reproduced' if failed else 'fresh heartbeat preserved'))


if __name__ == '__main__': main()
