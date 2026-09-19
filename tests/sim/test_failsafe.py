#!/usr/bin/env python3
"""Production watchdog/deadline logic under independent core and transport loss.

This model observes hardware-watchdog expiry as a stopped node. Real reset and
USB re-enumeration require the separate hardware recovery acceptance run.
"""
import ctypes as C
from simulator import Simulation


def arm(sim, role):
    lib = sim.nodes[role]
    lib.failsafe_arm.argtypes = [C.c_uint32, C.c_uint64]
    lib.failsafe_arm.restype = C.c_int
    lib.failsafe_cancel.argtypes = [C.c_uint32, C.c_uint64]
    lib.failsafe_cancel.restype = C.c_int
    assert lib.failsafe_arm(5, sim.now) == 0


def main():
    count = 0
    for role in (0, 1):
        for core in (0, 1):
            with Simulation() as sim:
                sim.advance(100000)
                arm(sim, role)
                sim.do(role, 'pause', core, 2000000)
                sim.advance(1100000)
                sim.expect(role, 'stopped', 1)
                sim.expect(1 - role, 'stopped', 0)
                count += 1
    with Simulation() as sim:
        sim.advance(100000)
        for role in (0, 1):
            arm(sim, role)
            sim.nodes[role].sim_uart_stall(1)
            sim.do(role, 'host', 0, 0)
        # No further controller/console service. Live cores continue feeding
        # the ordinary watchdog until the local absolute deadlines veto it.
        sim.advance(4900000)
        for role in (0, 1):
            sim.expect(role, 'stopped', 0)
            assert sim.get(role, 'last_kick') > 4500000
        sim.advance(650000)
        for role in (0, 1):
            sim.expect(role, 'stopped', 1)
        count += 1
    with Simulation() as sim:
        sim.advance(100000)
        for role in (0, 1): arm(sim, role)
        sim.advance(4900000)
        for role in (0, 1):
            assert sim.nodes[role].failsafe_cancel(1, sim.now) == 0
        sim.advance(650000)
        for role in (0, 1): sim.expect(role, 'stopped', 0)
        sim.do(0, 'pause', 1, 2000000)
        sim.advance(1100000)
        sim.expect(0, 'stopped', 1)  # Cancelling did not disable the watchdog.
        sim.expect(1, 'stopped', 0)
        count += 1
    print(f'{count} paired failsafe scenarios passed')


if __name__ == '__main__':
    main()
