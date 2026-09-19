#include "diagnostic_crash.h"
#include <assert.h>
#include <stdio.h>

static unsigned core, snapshots;
unsigned get_core_num(void) { return core; }
uint32_t time_us_32(void) { return 123456; }
diagnostic_transport_snapshot_t diagnostic_transport_snapshot(void) {
    ++snapshots;
    return (diagnostic_transport_snapshot_t){.flags = 0x90, .errors = 3, .dma_enabled = 1,
        .phase_before = DIAGNOSTIC_RX_STOP_DATA, .phase_after = DIAGNOSTIC_RX_STOP_DATA};
}

int main(void) {
    /* Cold start is not an accepted prior failure. Both cores use the same
     * bridge but own separate committed breadcrumbs. */
    diagnostic_crash_init(1, 11, 123, 220, 0);
    assert(diagnostic_crash_previous()->flags == CRASH_ACTIVE);
    diagnostic_crash_task(0x20000101, CRASH_TASK_ENTER);
    core = 1;
    diagnostic_crash_task(0x20000201, CRASH_TASK_ENTER);
    diagnostic_crash_phase(CRASH_RX_PHASE + DIAGNOSTIC_RX_STOP_DATA);
    diagnostic_crash_latch(CRASH_DEADLINE);
    assert(snapshots == 0); /* Terminal has only one writer, core 0. */
    core = 0;
    diagnostic_crash_latch(CRASH_CORE1_STALE);
    diagnostic_crash_latch(CRASH_DEADLINE);
    assert(snapshots == 1);
    diagnostic_crash_task(0x20000301, CRASH_TASK_EXIT);
    core = 1;
    diagnostic_crash_resumed(); /* Core 1 cannot discard core 0's snapshot. */
    diagnostic_crash_phase(CRASH_RX_PHASE + DIAGNOSTIC_RX_IDLE);
    diagnostic_crash_init(1, 22, 123, 220, 1);
    const crash_runtime_t *r = diagnostic_crash_previous();
    assert(r->flags == (CRASH_ACTIVE | CRASH_PREVIOUS_HEADER | CRASH_PREVIOUS_TERMINAL));
    assert(r->previous.header.boot_lo == 11);
    assert(crash_record_latest(&r->previous, 0)->task == 0x20000101);
    assert(crash_record_latest(&r->previous, 1)->task == 0x20000201);
    assert(crash_record_latest(&r->previous, 1)->detail == CRASH_RX_PHASE + DIAGNOSTIC_RX_STOP_DATA);
    assert(r->previous.terminal.cause == CRASH_CORE1_STALE);
    assert(r->previous.terminal.uptime_us == 123456);
    assert(r->previous.terminal.transport.errors == 3);
    puts("recorder bridge: core ownership, first snapshot and warm-reset readout passed");
}
