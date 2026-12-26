"""Source-owned mouse buttons: independent USB report and activity oracles."""
from functools import partial

from fixtures import attach, mouse, MOUSE
from test_behaviors import CTRL_SHIFT, F24, G, key, pointer
from test_transport import out_mouse


def scenario_mouse_button_aggregation(s):
    attach(s)
    for output in (0, 1):
        s.do(0, 'select', output); s.advance(10000)
        for relative in (0, 1):
            for node in (0, 1): s.do(node, 'set', 'gaming', 0, relative)
            report_id = 5 if relative else 2
            coord = 0 if relative else 16000
            def expect(buttons):
                s.expect_report(output, report_id, out_mouse(buttons, coord, coord, mode=relative))
            s.do(1, 'report', 1, 0, mouse(buttons=1)); s.advance(5000); expect(1)
            s.do(0, 'report', 1, 1, mouse(buttons=2)); s.advance(5000); expect(3)
            # Cover the full source-report path as well as nonmotion packets.
            s.do(1, 'report', 1, 0, mouse(buttons=1, x=3, y=-2, wheel=1)); s.advance(5000)
            s.expect_report(output, report_id, out_mouse(3,
                3 if relative else 16003, -2 if relative else 15998, wheel=1, mode=relative))
            s.do(0, 'report', 1, 1, mouse(buttons=2, x=-3, y=2, wheel=-1)); s.advance(5000)
            s.expect_report(output, report_id, out_mouse(3,
                -3 if relative else 16000, 2 if relative else 16000, wheel=-1, mode=relative))
            s.do(0, 'report', 1, 1, mouse()); s.advance(5000); expect(1)
            # An idle composite interface must neither release the peer's button
            # nor create activity or another host report.
            before = s.get(0, 'direct', output); count = len(s.reports(output, report_id))
            s.do(0, 'report', 1, 1, mouse()); s.advance(5000)
            s.expect(0, 'direct', before, output); s.check('usb_count', output, report_id, count)
            # Both sources hold the same bit. Releasing either must preserve it.
            s.do(0, 'report', 1, 1, mouse(buttons=1)); s.advance(5000); expect(1)
            s.do(1, 'report', 1, 0, mouse()); s.advance(5000); expect(1)
            s.do(0, 'report', 1, 1, mouse()); s.advance(5000); expect(0)


def scenario_mouse_button_sources_and_detach(s):
    attach(s)
    s.do(0, 'mount', 2, 0, 2, MOUSE.hex()); s.advance(5000)
    s.do(1, 'report', 1, 0, mouse(buttons=1)); s.advance(5000)
    s.do(0, 'report', 1, 1, mouse(buttons=2)); s.advance(5000)
    s.do(0, 'report', 2, 0, mouse(buttons=4, x=5)); s.advance(5000)
    s.expect_report(0, 2, out_mouse(7, 16005, 16000))
    before = [s.get(n, 'direct', 0) for n in (0, 1)]
    s.do(0, 'unmount', 1, 1); s.advance(5000)
    s.expect_report(0, 2, out_mouse(5, 16005, 16000))
    s.do(1, 'unmount', 1, 0); s.advance(5000)
    s.expect_report(0, 2, out_mouse(4, 16005, 16000))
    s.do(0, 'unmount', 2, 0); s.advance(5000)
    s.expect_report(0, 2, out_mouse(0, 16005, 16000))
    for n in (0, 1): s.expect(n, 'direct', before[n], 0)
    s.do(0, 'mount', 2, 0, 2, MOUSE.hex()); s.advance(5000)
    count = len(s.reports(0, 2))
    s.do(0, 'report', 2, 0, mouse()); s.advance(5000)
    s.check('usb_count', 0, 2, count)


def scenario_mouse_button_split_reports(s):
    attach(s)
    # One interface sends buttons on ID 7, motion/wheel on ID 9. Motion-only
    # reports must retain this interface's buttons without copying peer state.
    descriptor = bytes.fromhex(
        '05 01 09 02 a1 01 '
        '85 07 05 09 19 01 29 08 15 00 25 01 75 01 95 08 81 02 '
        '85 09 05 01 09 30 09 31 09 38 15 81 25 7f 75 08 95 03 81 06 '
        '05 0c 0a 38 02 75 08 95 01 81 06 c0')
    s.do(0, 'mount', 2, 0, 0, descriptor.hex()); s.advance(5000)
    s.do(1, 'report', 1, 0, mouse(buttons=1)); s.advance(5000)
    s.do(0, 'report', 2, 0, '0702'); s.advance(5000)
    s.expect_report(0, 2, out_mouse(3, 16000, 16000))
    s.do(0, 'report', 2, 0, '0905000000'); s.advance(5000)
    s.expect_report(0, 2, out_mouse(3, 16005, 16000))
    s.do(0, 'report', 2, 0, '0700'); s.advance(5000)
    s.expect_report(0, 2, out_mouse(1, 16005, 16000))
    s.do(0, 'report', 2, 0, '0905000000'); s.advance(5000)
    s.expect_report(0, 2, out_mouse(1, 16010, 16000))
    s.do(1, 'report', 1, 0, mouse()); s.advance(5000)
    s.expect_report(0, 2, out_mouse(0, 16010, 16000))


def drop_button_report(s, source, buttons):
    # Lose exactly one forwarded non-motion packet, not the next heartbeat.
    s.do(source, 'fault', {'drop_types': [27], 'drop_type_count': 1})
    pointer(s, node=source, buttons=buttons)
    s.advance(10000)
    s.check('event_count', source, 'fault_drop_type', 1)


def lost_release(s, *, output, relative, toggle=False, overlap=False, new_press=0):
    attach(s)
    source = 1 - output
    s.do(0, 'select', output)
    s.advance(10000)
    for node in (0, 1):
        s.do(node, 'set', 'gaming', 0, relative)
    s.do(output, 'set', 'x', 0, 12345)
    s.do(output, 'set', 'y', 0, 23456)
    report_id, other_id = (5, 2) if relative else (2, 5)
    x, y = (0, 0) if relative else (12345, 23456)

    # If both devices hold left, losing the peer's all-up may only release
    # right. Neither the original scroll nor a stale position may be replayed.
    held = int(overlap)
    if overlap:
        pointer(s, node=output, buttons=held)
        s.advance(5000)
    pointer(s, node=source, buttons=2 | held, wheel=1)
    s.advance(5000)
    s.expect_report(output, report_id, out_mouse(2 | held, x, y, wheel=1, mode=relative))
    count = len(s.reports(output, report_id))
    other_count = len(s.reports(output, other_id))
    drop_button_report(s, source, new_press)
    if toggle:
        # The release belongs to the original HID interface, even though
        # the gaming hotkey selects the other one before the next heartbeat.
        key(s, CTRL_SHIFT, G)
        key(s)
        s.advance(10000)
        s.expect(output, 'gaming', 1 - relative)
    activity = s.get(output, 'activity', output)
    s.advance(1_100_000)
    # A lost release may coincide with a new press. Learn the full mirror,
    # but never introduce a button the host did not already see held.
    s.expect(output, 'buttons', held | new_press)
    s.expect_report(output, report_id, out_mouse(held, x, y, mode=relative))
    s.check('usb_count', output, report_id, count + 1)
    s.check('usb_count', output, other_id, other_count)
    s.expect(output, 'activity', activity, output)
    if overlap:
        pointer(s, node=output)
        s.advance(5000)
        s.expect_report(output, report_id, out_mouse(0, x, y, mode=relative))


def scenario_mouse_lost_press(s):
    attach(s)
    counts = {rid: len(s.reports(0, rid)) for rid in (2, 5)}
    drop_button_report(s, 1, 2)
    s.advance(1_100_000)
    s.expect(0, 'buttons', 2)  # A state mirror is not permission to click.
    for rid, count in counts.items():
        s.check('usb_count', 0, rid, count)


def scenario_mouse_release_backlog(s):
    attach(s)
    s.do(0, 'endpoint', 0, 1, 0)
    pointer(s, node=1, buttons=2, wheel=-1)
    s.advance(5000)
    drop_button_report(s, 1, 0)
    # A newer logical position is not an absolute USB movement.
    s.do(0, 'set', 'x', 0, 12345)
    s.advance(1_100_000)
    s.expect(0, 'buttons', 0)
    pointer(s, node=1, buttons=2)
    s.advance(5000)
    s.do(0, 'endpoint', 0, 0, 1)  # Ready, but the stack rejects submission.
    s.advance(5000)
    s.check('usb_count', 0, 2, 0)
    s.do(0, 'endpoint', 0, 0, 0)
    s.advance(10000)
    # The repaired up must not overtake the queued down or trail the next one.
    s.check('usb_count', 0, 2, 3)
    s.check('usb_bytes', 0, 2, 0, 0, out_mouse(2, 16000, 16000, wheel=-1))
    s.check('usb_bytes', 0, 2, 1, 0, out_mouse(0, 16000, 16000))
    s.expect_report(0, 2, out_mouse(2, 12345, 16000))


def scenario_mouse_release_full_queue(s):
    attach(s)
    # Changing mode during a drag can latch both USB interfaces. Only one
    # free slot at a time will be available to repair the two releases.
    pointer(s, node=0, buttons=2)
    s.advance(5000)
    s.expect_report(0, 2, out_mouse(2, 16000, 16000))
    for node in (0, 1):
        s.do(node, 'set', 'gaming', 0, 1)
    pointer(s, node=0, buttons=2, x=1)
    s.advance(5000)
    s.expect_report(0, 5, out_mouse(2, 1, 0, mode=1))
    s.do(0, 'endpoint', 1, 1, 0)
    for _ in range(512):
        pointer(s, node=0, buttons=2, x=1)
    s.expect(0, 'mouse_queue', 512)
    pointer(s, node=0)  # No room to admit the physical release.
    s.expect(0, 'reboot', 0)
    s.do(0, 'endpoint', 1, 0, 0)
    s.advance(600000)
    s.expect(0, 'mouse_queue', 0)
    s.expect_report(0, 2, out_mouse(0, 16000, 16000))
    s.check('usb_count', 0, 2, 2)
    s.expect_report(0, 5, out_mouse(0, 0, 0, mode=1))
    s.check('usb_count', 0, 5, 514)


def mouse_release_reconnect(s, *, bus_reset):
    attach(s)
    pointer(s, node=1, buttons=2)
    s.advance(5000)
    s.expect_report(0, 2, out_mouse(2, 16000, 16000))
    s.do(0, 'endpoint', 0, 1, 0)
    pointer(s, node=1, buttons=2, x=4)
    s.advance(5000)
    drop_button_report(s, 1, 0)
    s.advance(1_100_000)
    if bus_reset:
        s.nodes[0].tud_mount_cb()  # Re-enumeration need not include unmount.
    else:
        s.do(0, 'host', 0, 0)
        s.do(0, 'host', 1, 0)
    s.do(0, 'endpoint', 0, 0, 0)
    s.advance(1_100_000)
    s.check('usb_count', 0, 2, 1)  # No stale press, movement or repair.
    pointer(s, node=0, buttons=1)
    s.advance(5000)
    s.expect_report(0, 2, out_mouse(1, 16004, 16000))


def scenario_mouse_release_suspend(s):
    attach(s)
    pointer(s, node=1, buttons=2)
    s.advance(5000)
    drop_button_report(s, 1, 0)
    s.do(0, 'host', 1, 1)
    s.advance(1_100_000)
    s.expect(0, 'buttons', 0)
    s.check('event_count', 0, 'wake', 0)  # Maintenance alone must not wake Mac A.
    pointer(s, node=0, x=3)
    s.advance(5000)
    assert any(e['kind'] == 'wake' and e['node'] == 0 for e in s.trace)
    s.do(0, 'host', 1, 0)
    s.advance(5000)
    s.check('usb_count', 0, 2, 3)
    s.check('usb_bytes', 0, 2, 1, 0, out_mouse(0, 16000, 16000))
    s.expect_report(0, 2, out_mouse(0, 16003, 16000))


def scenario_mouse_release_focus(s):
    attach(s)
    pointer(s, node=1, buttons=2)
    s.advance(5000)
    drop_button_report(s, 1, 0)
    s.do(0, 'endpoint', 0, 0, 1)
    s.advance(1_100_000)
    s.expect(0, 'buttons', 0)
    s.do(0, 'endpoint', 0, 1, 0)
    key(s, 0, F24)
    key(s)
    s.advance(10000)
    s.expect(0, 'output', 1)
    s.expect(1, 'output', 1)
    s.do(0, 'endpoint', 0, 0, 0)
    s.advance(10000)
    s.expect_report(0, 2, out_mouse(0, 16000, 16000))
    s.check('usb_count', 0, 2, 2)
    s.check('usb_count', 1, 2, 0)


SCENARIOS = {
    'mouse_button_aggregation': scenario_mouse_button_aggregation,
    'mouse_button_sources_and_detach': scenario_mouse_button_sources_and_detach,
    'mouse_button_split_reports': scenario_mouse_button_split_reports,
    **{f'mouse_lost_release_{name}_{mode}': partial(lost_release, output=output, relative=relative)
       for output, name in enumerate(('a', 'b'))
       for relative, mode in enumerate(('absolute', 'relative'))},
    'mouse_lost_release_enter_gaming': partial(lost_release, output=0, relative=0, toggle=True),
    'mouse_lost_release_exit_gaming': partial(lost_release, output=1, relative=1, toggle=True),
    'mouse_lost_release_overlap': partial(lost_release, output=0, relative=0, overlap=True),
    'mouse_lost_release_and_press': partial(lost_release, output=1, relative=1, new_press=1),
    'mouse_lost_press': scenario_mouse_lost_press,
    'mouse_release_backlog': scenario_mouse_release_backlog,
    'mouse_release_full_queue': scenario_mouse_release_full_queue,
    'mouse_release_reconnect': partial(mouse_release_reconnect, bus_reset=False),
    'mouse_release_bus_reset': partial(mouse_release_reconnect, bus_reset=True),
    'mouse_release_suspend': scenario_mouse_release_suspend,
    'mouse_release_focus': scenario_mouse_release_focus,
}
