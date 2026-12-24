"""Application behavior scenarios driven through independent USB fixtures.

All clocks and devices are simulated. The manual-clock cases still run the
production task scheduler; they omit background polling to check exact timer
boundaries and minutes of inactivity without a wall-clock wait.
"""
import struct

from fixtures import KEYBOARD, attach, keyboard, mouse
from test_transport import decode_frame, frame


# USB HID usages/modifier bits are fixture values, independent of C headers.
CTRL_SHIFT = 0x21
COMMAND = 0x08
Q, G, Z, F24 = 0x14, 0x0A, 0x1D, 0x73
KEYBOARD_ID, ABS_MOUSE_ID, REL_MOUSE_ID = 1, 2, 5
KBD_TASK, MOUSE_TASK = 'process_kbd_queue_task', 'process_mouse_queue_task'
TX_TASK, RX_TASK = 'process_uart_tx_task', 'packet_receiver_task'
BLINK_TASK, LED_TASK = 'led_blinking_task', 'led_sync_task'
SAVER_TASK, HEARTBEAT_TASK, ZOOM_TASK = 'screensaver_task', 'heartbeat_output_task', 'zoom_assist_task'


def host_mouse(*, buttons=0, x=0, y=0, wheel=0, pan=0, relative=False):
    """Device-report fixture: buttons, little-endian 16-bit X/Y, wheel/pan/pad."""
    return struct.pack('<BhhbbB', buttons, x, y, wheel, pan, int(relative)).hex()


def key(s, modifiers=0, *keys):
    s.do(0, 'report', 1, 0, keyboard(modifiers, *keys))


def pointer(s, node=1, **values):
    s.do(node, 'report', 1, 0 if node else 1, mouse(**values))


def pump(s, us=5000):
    """Drain real TX/RX and USB queues without running timed policy tasks."""
    end = s.now + us
    while s.now < end:
        for node in (0, 1):
            for task in (TX_TASK, RX_TASK, KBD_TASK, MOUSE_TASK):
                s.do(node, 'task', task)
        s.advance(min(250, end - s.now))


def at(s, timestamp):
    assert timestamp >= s.now, (timestamp, s.now)
    s.advance(timestamp - s.now)


def maintenance_boot(s, target):
    attach(s)
    # The maintenance target is independent of which Mac currently has focus.
    survivor = 1 - target
    s.do(0, 'select', survivor)
    s.advance(5000)
    last_kick = s.get(survivor, 'last_kick')
    # Actual Layer 3 A/B report: both shifts, F12, and the selected letter.
    key(s, 0x22, 0x45, 0x04 + target)
    key(s)
    s.advance(10000)
    s.expect(target, 'stopped', 1)
    s.expect(survivor, 'stopped', 0)
    s.check('reset_count', target, 1, 1, 1)
    if target == 1:
        # The command retains its meaning inside the protected UART envelope.
        requests = [decode_frame(bytes.fromhex(x['data'])) for x in s.trace
                    if x['kind'] == 'uart_tx' and x['node'] == 0
                    and decode_frame(bytes.fromhex(x['data']))[0] == 4]
        assert requests == [(4, bytes([1] + [0] * 7))]
    # Pass one full watchdog deadline; the board left running still services
    # its cores after the target has left the firmware and UART link.
    s.advance(510000)
    s.expect(survivor, 'stopped', 0)
    s.check('range', survivor, 'last_kick', 0, last_kick + 1, s.now)


def scenario_maintenance_a_picoboot_only(s):
    maintenance_boot(s, 0)


def scenario_maintenance_b_picoboot_only(s):
    maintenance_boot(s, 1)


def scenario_maintenance_near_misses(s):
    attach(s)
    for letter in (0x04, 0x05):
        # Both Shifts can overlap while typing. Neither that report nor
        # releasing an extra key from an ambiguous chord is a boot request.
        for mods, keys in ((0x22, (letter,)), (0x20, (0x45, letter)),
                           (0x02, (0x45, letter)), (0x23, (0x45, letter)),
                           (0x22, (0x45, letter, 0x06)),
                           (0x22, (0x45, letter, 0x07)),  # D must not wipe
                           (0x22, (0x45, letter, 0x1c)),  # Y must not save
                           (0x22, (0x45, letter, letter)),
                           (0x22, (0x45, 0x04, 0x05))):
            key(s, mods, *keys)
            pump(s)
            for node in (0, 1):
                s.expect(node, 'stopped', 0)
                s.check('event_count', node, 'erase', 0)
                s.check('event_count', node, 'program', 0)
            if keys == (letter,):
                s.expect_report(0, KEYBOARD_ID, keyboard(mods, letter))
            if keys == (0x45, 0x04, 0x05):
                key(s, 0x22, 0x45, letter)
            key(s)
            pump(s)
            for node in (0, 1):
                s.expect(node, 'stopped', 0)
    assert not any(e['kind'] == 'uart_tx' and decode_frame(bytes.fromhex(e['data']))[0] == 4
                   for e in s.trace)
    # A fresh deliberate press works in either key order, with unused slots.
    key(s, 0x22, 0, 0x05, 0, 0x45)
    pump(s)
    s.check('reset_count', 1, 1, 1, 1)


def scenario_maintenance_extra_array_slot(s):
    attach(s)
    # A seven-slot array (ID 1) can hide a pressed key beyond the six
    # forwarded slots. Releasing that key isn't a fresh boot request.
    descriptor = KEYBOARD[:6] + bytes([0x85, 1]) + KEYBOARD[6:].replace(
        bytes.fromhex('95 06 81 00'), bytes.fromhex('95 07 81 00'))
    s.do(0, 'mount', 2, 0, 1, descriptor.hex())
    for tail in ('07', '00'):
        s.do(0, 'report', 2, 0, '012200450400000000' + tail)
        pump(s)
        s.expect(0, 'stopped', 0)
        s.check('event_count', 0, 'erase', 0)
    s.do(0, 'report', 2, 0, '01' + '00' * 9)
    s.do(0, 'report', 2, 0, '01220045040000000000')
    s.check('reset_count', 0, 1, 1, 1)


def scenario_maintenance_update_guards(s):
    attach(s)
    for guard in (1, 2, 3):  # Receiving firmware, dirty image, reboot pending.
        for blocked in (0, 1):
            s.do(blocked, 'verify_update_state', guard)
            if blocked == 0:
                key(s, 0x22, 0x45, 0x04)
                key(s)
            key(s, 0x22, 0x45, 0x05)
            key(s)
            pump(s)
            for node in (0, 1):
                s.expect(node, 'stopped', 0)
            s.do(blocked, 'verify_update_state', 0)
    # A sender that starts updating between enqueue and dispatch must drop
    # the request even if the receiver is otherwise idle.
    key(s, 0x22, 0x45, 0x05)
    key(s)
    s.do(0, 'verify_update_state', 1)
    pump(s)
    s.do(0, 'verify_update_state', 0)
    pump(s)
    s.expect(1, 'stopped', 0)
    requests = [e for e in s.trace if e['kind'] == 'uart_tx'
                and decode_frame(bytes.fromhex(e['data']))[0] == 4]
    assert len(requests) == 3  # Only the three receiver-side refusals.


def scenario_maintenance_source_lease(s):
    attach(s)
    s.do(0, 'raw', frame(24, bytes(8)))  # Peer requests a firmware word.
    s.do(0, 'task', RX_TASK)
    s.expect(0, 'maintenance_source_seen', 1)
    for letter in (0x04, 0x05):
        key(s, 0x22, 0x45, letter)
        key(s)
        pump(s)
    for node in (0, 1):
        s.expect(node, 'stopped', 0)
    s.advance(3000000)
    key(s, 0x22, 0x45, 0x04)
    s.check('reset_count', 0, 1, 1, 1)


def scenario_maintenance_config_chords(s):
    attach(s)
    # Exact calibration and wipe still work, once per press. All flash
    # operations here are confined to the simulator's two in-memory images.
    s.do(0, 'set', 'y', 0, 1000)
    for letter, top, erases in ((0x1c, 1000, 1), (0x07, 0, 2)):
        key(s, 0x20, 0x45, letter)
        key(s, 0x20, letter, 0x45)
        key(s)
        pump(s)
        for node in (0, 1):
            s.expect(node, 'border_top', top, index=0)
            s.check('event_count', node, 'erase', erases)
            s.expect(node, 'stopped', 0)


def scenario_reboot_three_completed_taps(s):
    attach(s)
    # Put a genuine held modifier on each host, then focus the second host.
    key(s, 0x02)
    s.advance(3000)
    s.expect_report(0, KEYBOARD_ID, keyboard(0x02))
    key(s, 0x02, F24)
    s.advance(5000)
    s.expect_report(0, KEYBOARD_ID, keyboard())
    key(s, 0x02)
    s.advance(3000)
    s.expect_report(1, KEYBOARD_ID, keyboard(0x02))

    for tap in range(3):
        key(s, CTRL_SHIFT, Q)
        # Auto-repeat/duplicate reports while Q remains down are not taps.
        for _ in range(3):
            s.advance(1000)
            key(s, CTRL_SHIFT, Q)
            s.expect(0, 'reboot', 0)
            s.expect(1, 'reboot', 0)
        key(s, CTRL_SHIFT)
        s.expect(0, 'reboot', int(tap == 2))
        s.expect(0, 'blinks', 5)
        s.advance(5000)
        s.expect(1, 'reboot', int(tap == 2))
        if tap < 2:
            s.expect_report(1, KEYBOARD_ID, keyboard(CTRL_SHIFT))

    for node in (0, 1):
        s.expect_report(node, KEYBOARD_ID, keyboard())
        s.expect(node, 'modifiers', 0)
        s.expect(node, 'stopped', 0)
    s.check('key_absent', Q)
    # Both modeled watchdogs expire after giving queued all-up reports time.
    s.advance(600000)
    for node in (0, 1):
        s.expect(node, 'stopped', 1)


def scenario_reboot_rejects_extra_modifiers(s):
    attach(s)
    for extra in (0x02, 0x04, 0x08, 0x10, 0x40, 0x80):
        for _ in range(3):
            key(s, CTRL_SHIFT | extra, Q)
            s.advance(2000)
            s.expect_report(0, KEYBOARD_ID, keyboard(CTRL_SHIFT | extra, Q))
            key(s)
            s.advance(2000)
            for node in (0, 1):
                s.expect(node, 'reboot', 0)
    # Two valid taps followed by an inexact chord cancel accumulated progress.
    for _ in range(2):
        key(s, CTRL_SHIFT, Q)
        key(s)
        s.advance(2000)
    key(s, CTRL_SHIFT | COMMAND, Q)
    key(s)
    s.advance(2000)
    for _ in range(2):
        key(s, CTRL_SHIFT, Q)
        key(s)
        s.advance(2000)
        s.expect(0, 'reboot', 0)
        s.expect(1, 'reboot', 0)
    s.expect_report(0, KEYBOARD_ID, keyboard())


def scenario_f24_releases_held_modifiers(s):
    attach(s)
    output = 0
    for modifiers in (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0xFF):
        key(s, modifiers)
        s.advance(3000)
        s.expect_report(output, KEYBOARD_ID, keyboard(modifiers))
        key(s, modifiers, F24)
        output ^= 1
        s.advance(5000)
        for node in (0, 1):
            s.expect(node, 'output', output)
            s.expect(node, 'modifiers', 0)
            s.expect_report(node, KEYBOARD_ID, keyboard())
        key(s)
        s.advance(2000)
    s.check('key_absent', F24)


def scenario_led_focus_and_acknowledgement(s):
    attach(s)
    s.do(1, 'mount', 2, 0, 1, KEYBOARD.hex())
    finish_mount_blinks(s)
    for node in (0, 1):
        s.do(node, 'set', 'led_indicator', 0, 0)
    s.do(0, 'led', 3)  # Host A asks for Num Lock + Caps Lock.
    s.do(1, 'led', 4)  # Host B asks for Scroll Lock.
    pump(s)
    for node in (0, 1):
        s.do(node, 'task', LED_TASK)
        s.expect(node, 'led', 3, node)
    key(s, 0, F24)
    pump(s)
    for node in (0, 1):
        s.expect(node, 'output', 1)
        s.expect(node, 'led', 4, node)
        s.do(node, 'set', 'led_indicator', 0, 1)
    s.advance(34000)
    for node in (0, 1):
        s.do(node, 'task', LED_TASK)
        s.expect(node, 'led', 6, node)  # Scroll Lock + output-B Caps indicator.

    key(s, CTRL_SHIFT, G)
    start = s.now
    s.expect(0, 'blinks', 5)
    s.advance(79999)
    s.expect(0, 'blinks', 5)
    s.expect(0, 'led', 6)
    # Acknowledgement uses five 80 ms transitions; periodic sync must not
    # replace those intentional states with the host/focus LEDs midway.
    for transition, expected in enumerate((7, 0, 7, 0, 6), 1):
        at(s, start + transition * 80000)
        s.do(0, 'task', BLINK_TASK)
        s.expect(0, 'blinks', 5 - transition)
        s.expect(0, 'led', expected)
        s.do(0, 'task', LED_TASK)
        s.expect(0, 'led', expected)
    key(s)
    key(s, 0, F24)
    pump(s)
    for node in (0, 1):
        s.expect(node, 'output', 0)
        s.expect(node, 'led', 1, node)  # Preserve Num Lock; clear focus indicator.


def expect_zoom(s, *, active, debt, overscroll=0, pending=0, direction=1):
    for node in (0, 1):
        for field, value in (('zoom', active), ('zoom_debt', debt),
                             ('zoom_overscroll', overscroll), ('zoom_pending', pending),
                             ('zoom_direction', direction)):
            s.expect(node, field, value)


def scenario_zoom_scroll_debt_and_quiet_exit(s):
    attach(s)
    pointer(s, wheel=2)
    pump(s)
    expect_zoom(s, active=0, debt=0, direction=0)
    s.expect_report(0, ABS_MOUSE_ID, host_mouse(x=16000, y=16000, wheel=2))
    key(s, COMMAND)
    pump(s)
    s.expect(1, 'peer_modifiers', COMMAND)
    pointer(s, wheel=4)
    pump(s)
    expect_zoom(s, active=1, debt=4)
    s.expect_report(0, REL_MOUSE_ID, host_mouse(wheel=4, relative=True))

    pointer(s, wheel=-3)
    pump(s)
    expect_zoom(s, active=1, debt=1)
    pointer(s, wheel=-1)
    pump(s)
    expect_zoom(s, active=1, debt=0)
    s.advance(300000)
    s.do(0, 'task', ZOOM_TASK)
    expect_zoom(s, active=1, debt=0)  # Repaying debt alone is not an exit.
    # This trace also runs on the historical firmware. One extra unit
    # is insufficient on either version; six is sufficient on both.
    pointer(s, wheel=-1)
    pump(s)
    expect_zoom(s, active=1, debt=0, overscroll=1)
    pointer(s, wheel=-5)
    pump(s)
    expect_zoom(s, active=1, debt=0, overscroll=6, pending=1)
    first_deadline = s.get(0, 'zoom_deadline')
    s.check('range', 0, 'zoom_deadline', 0, s.now + 100000, s.now + 250000)

    # A further qualifying wheel event restarts the quiet timer.
    s.advance(75000)
    last_scroll = s.now
    pointer(s, wheel=-1)
    pump(s)
    expect_zoom(s, active=1, debt=0, overscroll=7, pending=1)
    deadline = s.get(0, 'zoom_deadline')
    s.check('range', 0, 'zoom_deadline', 0, first_deadline+1, 2**63-1)
    at(s, first_deadline)
    s.do(0, 'task', ZOOM_TASK)
    expect_zoom(s, active=1, debt=0, overscroll=7, pending=1)
    at(s, deadline - 1)
    s.expect(0, 'zoom', 1)
    at(s, deadline)
    s.do(0, 'task', ZOOM_TASK)
    s.expect(0, 'zoom', 0)
    pump(s)
    expect_zoom(s, active=0, debt=0)
    for node in (0, 1):
        s.expect(node, 'gaming', 0)
    # Keep host inputs at identical timestamps across both quiet periods.
    at(s, last_scroll + 270000)
    key(s)
    pump(s)
    pointer(s, node=0, x=1)
    pump(s)
    s.expect_report(0, ABS_MOUSE_ID, host_mouse(x=16001, y=16000))


def scenario_zoom_maximum(s):
    # Replay measured Command-scroll totals. Even the extra zoom-in reports
    # after saturation must reach the host with their original magnitudes.
    attach(s)
    for output, direction in ((0, 1), (1, -1)):
        s.do(0, 'select', output)
        s.advance(10000)
        for inward, outward in ((168, 120), (132, 123), (127, 117)):
            key(s, COMMAND)
            s.advance(5000)
            for units in (115, inward - 115, -outward):
                wheel = units * direction
                pointer(s, wheel=wheel)
                s.advance(5000)
                s.expect_report(output, REL_MOUSE_ID, host_mouse(wheel=wheel, relative=True))
                for node in (0, 1):
                    s.expect(node, 'zoom_debt', 115 if units > 0 else 0, output)
            key(s)
            s.advance(170000)
            for node in (0, 1):
                s.expect(node, 'zoom', 0, output)
                s.expect(node, 'output', output)


def scenario_zoom_legacy_peer(s):
    # An older owner may still advertise more than the local inference cap.
    attach(s)
    sync = struct.pack('<BbBBHH', 0, 1, 1, 0, 168, 0)
    s.do(0, 'packet', 29, sync.hex(), True)
    pump(s)
    s.expect(1, 'zoom', 1)
    s.expect(1, 'zoom_debt', 168)


def scenario_zoom_exit_edge_both_ways(s):
    # Sofle on A, trackball on B. Exercise the real 100 Hz zoom task,
    # both wheel polarities, and both local and forwarded scrolling.
    attach(s)
    for output, edge, push, inward in ((0, 0, -10, 1), (1, 32767, 10, -1)):
        for node in (0, 1):
            s.expect(node, 'output', output)
            s.do(node, 'set', 'x', 0, edge)
        key(s, COMMAND)
        s.advance(5000)
        pointer(s, wheel=4 * inward)
        s.advance(5000)
        pointer(s, wheel=-3 * inward)
        s.advance(300000)
        pointer(s, x=push)
        s.advance(5000)
        for node in (0, 1):
            s.expect(node, 'output', output)
            s.expect(node, 'zoom_debt', 1, output)

        pointer(s, wheel=-3 * inward)  # Repay one, overscroll two.
        s.advance(5000)
        key(s)
        s.advance(95000)
        pointer(s, x=push)
        s.advance(5000)
        for node in (0, 1):
            s.expect(node, 'output', output)
            s.expect(node, 'zoom_pending', 1, output)
        s.advance(65000)  # 150 ms plus one task tick and UART delivery.
        for node in (0, 1):
            s.expect(node, 'zoom', 0, output)
            s.expect(node, 'output', output)  # No automatic hop on timeout.
        pointer(s, x=push)
        s.advance(10000)
        for node in (0, 1):
            s.expect(node, 'output', 1 - output)


def scenario_edge_rejection_history(s):
    """A reads B's decision history, including when B routed motion to A."""
    from test_peer_history import request, result, release
    from test_transport import config_frame

    attach(s)  # Keyboard on A, trackball on B, no helper.
    for node in (0, 1):
        s.do(node, 'set', 'config_mode', 0, 1)
        for field, value in ((17, 1), (47, 2), (77, 2)):  # A left, B right, threshold 2.
            s.do(node, 'vendor', config_frame(21, bytes([field, value])))
        s.do(node, 'set', 'config_mode', 0, 0)
        s.do(node, 'set', 'x', 0, 0)
    s.advance(10000)
    s.do(1, 'history_clear')

    def push(dx, output, buttons=0):
        pointer(s, x=dx, buttons=buttons)
        s.advance(5000)
        for node in (0, 1):
            s.expect(node, 'output', output)

    push(-10, 0)  # Unconnected outer edge, not a rejected switch.
    for node in (0, 1):
        s.do(node, 'set', 'x', 0, 32767)
    push(2, 0)
    push(10, 0, buttons=1)
    push(0, 0)
    push(10, 1)
    key(s, COMMAND)
    s.advance(5000)
    pointer(s, wheel=-4)
    s.advance(5000)
    # A burst longer than the entire 64-entry history must cost one slot.
    for _ in range(100):
        pointer(s, x=-10)
        s.advance(1000)
    s.expect(1, 'output', 1)
    s.expect_report(1, REL_MOUSE_ID, host_mouse(x=-10, relative=True))
    s.advance(450000)
    push(-10, 1)  # >500 ms since first push, but not the last: same burst.
    s.advance(500000)
    push(-10, 1)  # A new attempt must be visible even for the same reason.
    pointer(s, wheel=6)
    s.advance(5000)
    key(s)
    push(-10, 1)  # Debt paid, still waiting for the quiet timer.
    s.advance(200000)
    push(-10, 0)

    request(s, 0, 7004, 16)
    s.advance(800000)
    result(s, 0, 7004)
    s.expect(0, 'history_overwritten', 0)
    s.expect(0, 'history_gap_mask', 0)
    # Wire contract: type 2 = local switch, 21 = rejected, bit 5 = right,
    # bit 7 = negative zoom-in, low/high 16 bits = debt/overscroll.
    decisions = [(s.get(0, 'history_event_type', i), s.get(0, 'history_event_a', i),
                  s.get(0, 'history_event_b', i), s.get(0, 'history_event_value', i))
                 for i in range(s.get(0, 'history_count'))
                 if s.get(0, 'history_event_type', i) in (2, 21)]
    assert decisions == [
        (21, 0, 0x20 | 1, 0),  # threshold
        (21, 0, 0x20 | 8, 0),  # held button
        (2, 0, 1, 0),
        (21, 1, 0x80 | 5, 4),  # active zoom
        (21, 1, 0x80 | 5, 4),  # second attempt
        (21, 1, 0x80 | 7, 2 << 16),  # quiet timer
        (2, 1, 0, 0),
    ], decisions
    release(s, 0)


def scenario_zoom_and_gaming_are_independent(s):
    attach(s)
    key(s, CTRL_SHIFT, G)
    key(s)
    pump(s)
    for node in (0, 1):
        s.expect(node, 'gaming', 1)
    key(s, COMMAND)
    pump(s)
    # Learn the other natural-scrolling direction on this fresh paired image.
    pointer(s, wheel=-2)
    pump(s)
    expect_zoom(s, active=1, debt=2, direction=-1)
    key(s, CTRL_SHIFT, Z)
    key(s)
    pump(s)
    expect_zoom(s, active=0, debt=0, direction=0)
    for node in (0, 1):
        s.expect(node, 'gaming', 1)
    pointer(s, node=0, x=3)
    pump(s)
    s.expect_report(0, REL_MOUSE_ID, host_mouse(x=3, relative=True))

    key(s, COMMAND)
    pump(s)
    pointer(s, wheel=2)
    pump(s)
    expect_zoom(s, active=1, debt=2)
    key(s, CTRL_SHIFT, G)
    key(s)
    pump(s)
    for node in (0, 1):
        s.expect(node, 'gaming', 0)
    expect_zoom(s, active=1, debt=2)
    pointer(s, node=0, x=2)
    pump(s)
    s.expect_report(0, REL_MOUSE_ID, host_mouse(x=2, relative=True))


def configure_keepawake(s, *, inactive_only=False, timeout=30, idle_us=2000000):
    for node in (0, 1):
        s.do(node, 'set', 'ss_mode', node, 2)
        s.do(node, 'set', 'ss_idle', node, idle_us)
        s.do(node, 'set', 'ss_max', node, 0)
        s.do(node, 'set', 'ss_inactive', node, int(inactive_only))
        s.do(node, 'set', 'ss_timeout', 0, timeout)


def saver_pulse(s, node, *, y=None):
    s.do(node, 'task', SAVER_TASK)
    s.expect(node, 'mouse_queue', int(y is not None))
    if y is not None:
        s.do(node, 'task', MOUSE_TASK)
        s.expect(node, 'mouse_queue', 0)
        s.expect_report(node, REL_MOUSE_ID, host_mouse(y=y, relative=True))


def jitter_calibration(s, focused, *, startup):
    """L3-X/J affects one running output; L3-Y must not persist that override."""
    attach(s)
    for node in (0, 1):
        for output in (0, 1):
            s.do(node, 'set', 'ss_mode', output, startup)
            s.do(node, 'set', 'ss_idle', output, 2000000)
            s.do(node, 'set', 'ss_inactive', output, 0)
    if focused:
        key(s, 0, F24)  # Sofle L3-S
        key(s)
    pump(s)
    for node in (0, 1):
        s.expect(node, 'output', focused)

    starts_enabled = startup == 2  # Jitter
    key(s, CTRL_SHIFT, 0x1b if starts_enabled else 0x0d)  # X disables; J enables
    key(s)
    pump(s)
    for node in (0, 1):
        s.check('event_count', node, 'erase', 0)
    s.do(focused, 'set', 'y', 0, 1000)
    key(s, 0x20, 0x45, 0x1c)  # L3-Y: Right Shift + F12 + Y
    key(s)
    pump(s)

    # Calibration must neither undo the temporary override nor apply it
    # to the other host. Observe actual HID output, not a mode flag.
    at(s, 10000000)
    saver_pulse(s, focused, y=None if starts_enabled else -2)
    saver_pulse(s, 1 - focused, y=-2 if starts_enabled else None)

    # Exercise the boot-time configuration loader on both simulated flash
    # sectors. Poison the live border so a no-op reload can't pass.
    for node in (0, 1):
        s.check('event_count', node, 'program', 1)
        s.do(node, 'set', 'border_top', focused, 0)
        s.do(node, 'load_config')
        s.expect(node, 'border_top', 1000, index=focused)
        for output in (0, 1):
            s.expect(node, 'ss_mode', startup, index=output)
    settings = 2 * 1024 * 1024 - 4096
    assert s.flash(0, settings, 4096) == s.flash(1, settings, 4096)
    at(s, 20000000)
    saver_pulse(s, focused, y=-2 if starts_enabled else None)


def scenario_jitter_disable_calibration_a(s):
    jitter_calibration(s, 0, startup=2)


def scenario_jitter_disable_calibration_b(s):
    jitter_calibration(s, 1, startup=2)


def scenario_jitter_enable_calibration_a(s):
    jitter_calibration(s, 0, startup=0)


def scenario_jitter_enable_calibration_b(s):
    jitter_calibration(s, 1, startup=0)


def heartbeat(s):
    for node in (0, 1):
        s.do(node, 'task', HEARTBEAT_TASK)
    pump(s)


def scenario_timed_system_wide_keepawake(s):
    attach(s)
    pump(s)
    configure_keepawake(s)
    at(s, 10000000)
    for node in (0, 1):
        saver_pulse(s, node, y=-2)
        s.expect(node, 'direct_valid', 0)
        s.expect(node, 'peer_valid', 0)

    # Real physical input on both Picos targets the same active computer.
    at(s, 12000000)
    key(s, 0, 4)
    key(s)
    pump(s)
    at(s, 14000000)
    pointer(s, node=1, x=1)
    pump(s)
    s.expect(0, 'direct', 12000000)
    s.expect(1, 'direct', 14000000)
    s.expect(0, 'direct_valid', 1)
    s.expect(1, 'direct_valid', 1)
    heartbeat(s)
    for node in (0, 1):
        s.expect(node, 'peer_valid', 1)
    # Source timestamps remain unchanged through repeated synchronization and
    # synthetic output. Age packets may round by <1 second, never echo forward.
    for second, y in ((20, 2), (30, -2), (40, 2)):
        at(s, second * 1000000)
        heartbeat(s)
        for node in (0, 1):
            saver_pulse(s, node, y=y)
            s.expect(node, 'direct', (12 if node == 0 else 14) * 1000000)
            s.expect(node, 'direct', 0, 1)
            s.expect(node, 'activity', 0, 1)
            s.expect(node, 'peer', 0, 1)
        s.check('range', 0, 'peer', 0, 14000000, 14999999)
        s.check('range', 1, 'peer', 0, 12000000, 12999999)
        s.expect(0, 'peer', s.get(0, 'peer'))
        s.expect(1, 'peer', s.get(1, 'peer'))

    at(s, 50000000)
    heartbeat(s)
    for node in (0, 1):
        saver_pulse(s, node)  # Entire system idle for more than 30 seconds.
        s.expect(node, 'direct', (12 if node == 0 else 14) * 1000000)

    # Focus the other computer, then real input at its own Pico restarts both
    # computers. Selection/all-up itself must not invent physical activity.
    at(s, 51000000)
    s.do(0, 'select', 1)
    pump(s)
    s.expect(0, 'direct', 12000000)
    s.expect(1, 'direct', 14000000)
    at(s, 52000000)
    pointer(s, node=1, x=1)
    pump(s)
    s.expect(1, 'direct', 52000000, 1)
    s.expect(1, 'direct', 14000000)
    heartbeat(s)
    at(s, 55000000)
    for node in (0, 1):
        saver_pulse(s, node, y=-2)


def scenario_keepawake_inactive_only(s):
    attach(s)
    pump(s)
    configure_keepawake(s, inactive_only=True, timeout=60)
    at(s, 10000000)
    saver_pulse(s, 0)
    saver_pulse(s, 1, y=-2)
    key(s, 0, F24)
    key(s)
    pump(s)
    for node in (0, 1):
        s.expect(node, 'output', 1)
    at(s, 20000000)
    saver_pulse(s, 0, y=-2)
    saver_pulse(s, 1)
    # Disable the system-wide cutoff explicitly; the inactive-only gate stays.
    for node in (0, 1):
        s.do(node, 'set', 'ss_timeout', 0, 0)
    at(s, 90000000)
    saver_pulse(s, 0, y=2)
    saver_pulse(s, 1)


def stationary_drag(s, focused, *, zoom):
    """Neither a local nor a forwarded hold may be released by idle motion."""
    attach(s)
    configure_keepawake(s, timeout=1800, idle_us=10000000)
    if focused:
        key(s, 0, F24)
        key(s)
    pump(s)
    if zoom:
        key(s, COMMAND)
        pump(s)
        pointer(s, wheel=2)
        pump(s)
    else:
        key(s, CTRL_SHIFT, G)
    key(s)
    pump(s)
    s.expect(focused, 'output', focused)
    s.expect(focused, 'zoom', int(zoom), focused)
    s.expect(focused, 'gaming', int(not zoom))

    # Trackball left button on B, then Sofle right button on A.
    for source, button, resumed_y in ((1, 1, -2), (0, 2, 2)):
        pointer(s, node=source, buttons=button)
        pump(s)
        s.expect_report(focused, REL_MOUSE_ID, host_mouse(buttons=button, relative=True))
        counts = {rid: len(s.reports(focused, rid)) for rid in (REL_MOUSE_ID, ABS_MOUSE_ID)}
        for y in (-2, 2):
            s.advance(11000000)
            heartbeat(s)
            s.do(focused, 'task', SAVER_TASK)
            pump(s)
            for rid, count in counts.items():
                s.check('usb_count', focused, rid, count)
            saver_pulse(s, 1 - focused, y=y)

        pointer(s, node=source, buttons=button, x=3)
        pump(s)
        s.expect_report(focused, REL_MOUSE_ID, host_mouse(buttons=button, x=3, relative=True))
        s.advance(2000000)  # Distinguish the release timer from the last movement.
        pointer(s, node=source)
        pump(s)
        s.expect_report(focused, REL_MOUSE_ID, host_mouse(relative=True))
        s.advance(9000000)
        saver_pulse(s, focused)  # The real release restarted the idle delay.
        s.advance(1000000)
        saver_pulse(s, focused, y=resumed_y)


def scenario_stationary_drag_gaming_a(s):
    stationary_drag(s, 0, zoom=False)


def scenario_stationary_drag_gaming_b(s):
    stationary_drag(s, 1, zoom=False)


def scenario_stationary_drag_zoom_a(s):
    stationary_drag(s, 0, zoom=True)


def scenario_stationary_drag_zoom_b(s):
    stationary_drag(s, 1, zoom=True)


def scenario_stationary_drag_pong(s):
    attach(s)
    configure_keepawake(s)
    key(s, CTRL_SHIFT, 0x16)  # S selects Pong on A.
    key(s)
    pump(s)
    pointer(s, node=0, buttons=2)
    pointer(s, node=1, buttons=1)
    pump(s)
    for buttons, release_source in ((3, 0), (1, 1)):
        s.expect_report(0, ABS_MOUSE_ID, host_mouse(buttons=buttons, x=16000, y=16000))
        s.advance(3000000)
        saver_pulse(s, 0)
        pointer(s, node=release_source)
        pump(s)
    s.expect_report(0, ABS_MOUSE_ID, host_mouse(x=16000, y=16000))
    s.advance(3000000)
    s.do(0, 'task', SAVER_TASK)
    pump(s)
    s.expect_report(0, ABS_MOUSE_ID, host_mouse(x=20, y=25))


HOUR_US = 3600 * 1000000


def check_pico_leds(s, selected):
    """Observe the modeled GPIO, including writes outside ordinary focus sync."""
    for node in (0, 1):
        s.do(node, 'task', LED_TASK)
        s.expect(node, 'pico_led', int(node == selected))


def finish_mount_blinks(s):
    pump(s)  # Deliver both boards' USB-mount identify requests first.
    for _ in range(5):
        s.advance(80000)
        for node in (0, 1):
            s.do(node, 'task', BLINK_TASK)


def scenario_idle_led_boot_boundary(s):
    attach(s)
    finish_mount_blinks(s)
    configure_keepawake(s, timeout=1800)
    s.do(0, 'set', 'led_indicator', 0, 1)
    s.do(0, 'led', 1)
    check_pico_leds(s, 0)

    # Independent timers: Jitter emits USB motion before 30 minutes, then
    # no further motion and another 30 minutes of normal focus indication.
    at(s, 1799 * 1000000)
    for node in (0, 1):
        saver_pulse(s, node, y=-2)
    heartbeat(s)
    at(s, 1800 * 1000000)
    for node in (0, 1):
        saver_pulse(s, node)
    check_pico_leds(s, 0)

    at(s, HOUR_US - 1)
    check_pico_leds(s, 0)
    s.advance(33333)  # Next 30 Hz sync. The identify test polls at exact expiry.
    check_pico_leds(s, None)
    s.expect(0, 'led', 1)

    # Force actual Jitter output even while dark. Idle HID reports, USB host
    # re-enumeration, synthetic UART mouse output and heartbeats stay quiet.
    for node in (0, 1):
        s.do(node, 'set', 'ss_timeout', 0, 0)
        saver_pulse(s, node, y=2)
    pointer(s)
    key(s)
    key(s)
    routed_mouse = host_mouse(y=7, relative=True)
    s.do(1, 'packet', 35, routed_mouse, True)
    s.do(0, 'raw', frame(63, HOUR_US.to_bytes(8, 'little')))
    s.do(0, 'host', 0, 0)
    s.do(0, 'host', 1, 0)
    s.do(0, 'led', 4)
    s.expect(0, 'pico_led', 0)
    heartbeat(s)
    s.advance(34000)
    check_pico_leds(s, None)
    s.expect_report(0, REL_MOUSE_ID, routed_mouse)
    s.expect(0, 'led', 4)
    for suspended in (1, 0):
        s.do(0, 'host', 1, suspended)
        s.advance(34000)
        check_pico_leds(s, None)


def scenario_idle_led_paired_wake(s):
    attach(s)
    finish_mount_blinks(s)
    s.do(0, 'set', 'led_indicator', 0, 1)
    # Exercise input and expiry after the 32-bit microsecond counter wraps.
    at(s, 2**32 + HOUR_US)
    check_pico_leds(s, None)
    s.do(0, 'select', 1)
    s.do(1, 'led', 4)
    pump(s)
    check_pico_leds(s, None)
    s.expect(0, 'led', 6)  # Host B's Scroll Lock plus the Sofle focus bit.

    key(s, 0, 4, 5)  # A keyboard, B focused. Wake before the next heartbeat.
    pump(s)
    s.advance(34000)
    check_pico_leds(s, 1)
    s.advance(HOUR_US - 1000000)
    heartbeat(s)  # A late age announcement must preserve the original deadline.
    s.advance(1000000)
    check_pico_leds(s, None)
    key(s, 0, 5, 4)  # Reordered slots still describe the same held keys.
    heartbeat(s)
    s.advance(34000)
    check_pico_leds(s, None)
    # A genuine release wakes the focused peer even if the first notice is lost.
    s.do(0, 'fault', {'drop_types': [63], 'drop_type_count': 1})
    key(s)
    pump(s)
    s.advance(1000000)
    heartbeat(s)
    s.advance(34000)
    check_pico_leds(s, 1)

    s.advance(HOUR_US + 1000000)
    check_pico_leds(s, None)
    pointer(s, x=1)  # A single trackball count matters, even on its own host.
    heartbeat(s)
    s.advance(34000)
    check_pico_leds(s, 1)
    s.do(1, 'select', 0)
    pump(s)
    s.advance(34000)
    check_pico_leds(s, 0)  # A learned about B's locally delivered input.

    for report in ({'buttons': 1}, {'buttons': 0}, {'wheel': -1}, {'pan': 1}):
        s.advance(HOUR_US + 1000000)
        check_pico_leds(s, None)
        pointer(s, **report)
        heartbeat(s)
        s.advance(34000)
        check_pico_leds(s, 0)
        for node in (0, 1):
            s.expect(node, 'output', 0)

    # A stopped TX queue must not wake A an hour later when the link resumes.
    s.advance(HOUR_US + 1000000)
    check_pico_leds(s, None)
    pointer(s, x=1)
    s.advance(HOUR_US)
    pump(s)
    check_pico_leds(s, None)


def scenario_idle_led_identify(s):
    attach(s)
    finish_mount_blinks(s)
    at(s, HOUR_US)
    check_pico_leds(s, None)
    # An explicit peer identify request blinks an otherwise dark active Pico.
    s.do(1, 'packet', 9, '00', True)
    pump(s)
    s.expect(0, 'blinks', 5)
    for remaining, expected in ((4, 1), (3, 0), (2, 1), (1, 0), (0, 0)):
        s.advance(80000)
        s.do(0, 'task', BLINK_TASK)
        s.expect(0, 'blinks', remaining)
        s.do(0, 'led', 1)
        check_pico_leds(s, 0 if expected else None)
    s.expect(0, 'led', 1)


def scenario_idle_led_update_progress(s):
    from test_fw_batch import begin_manual, until, PAGE

    at(s, HOUR_US)
    check_pico_leds(s, None)
    begin_manual(s)  # A offers a newer fixture image; B pulls the first page.
    until(s, lambda: s.get(1, 'fw_address') >= PAGE)
    s.expect(1, 'pico_led', 1)
    s.do(0, 'packet', 9, '00', True)  # Progress takes priority over identify.
    pump(s)
    s.expect(0, 'uart_queue', 0)
    s.advance(80000)
    s.do(1, 'task', BLINK_TASK)
    s.do(1, 'task', LED_TASK)
    s.expect(1, 'pico_led', 1)


SCENARIOS = {
    name.removeprefix('scenario_'): function
    for name, function in list(globals().items())
    if name.startswith('scenario_')
}
BACKGROUND_FALSE = set(SCENARIOS) - {
    'reboot_three_completed_taps', 'reboot_rejects_extra_modifiers',
    'f24_releases_held_modifiers', 'maintenance_a_picoboot_only',
    'maintenance_b_picoboot_only', 'zoom_exit_edge_both_ways', 'zoom_maximum',
    'edge_rejection_history',
}
