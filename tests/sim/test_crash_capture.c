#include "main.h"
#include "diagnostic_crash.h"
#include <assert.h>
#include <stdio.h>
void sim_init(uint8_t, void (*)(int,int,int,const void *,int));
void sim_destroy(void);
void sim_set_time(uint64_t);
void sim_task(int);
int sim_task_count(void);
const char *sim_task_name(int);

static int task(const char *name) {
    for (int i = 0; i < sim_task_count(); ++i)
        if (!strcmp(sim_task_name(i), name)) return i;
    assert(!"missing production task"); return -1;
}

int main(void) {
    sim_init(0, NULL);
    sim_set_time(10000);
    sim_task(task("usb_device_task"));
    sim_task(task("usb_host_task"));
    sim_set_time(600000); /* Core 1 is now stale; the real watchdog task observes it. */
    sim_task(task("kick_watchdog_task"));
    /* Model startup capture, not a claim of physical reset/retention. */
    diagnostic_crash_init(0, 99, 0x12345678, 220, 1);
    const crash_runtime_t *r = diagnostic_crash_previous();
    assert(r->flags == (CRASH_ACTIVE | CRASH_PREVIOUS_HEADER | CRASH_PREVIOUS_TERMINAL));
    assert(r->previous.header.boot_lo == 1);
    const crash_breadcrumb_t *a = crash_record_latest(&r->previous, 0);
    const crash_breadcrumb_t *b = crash_record_latest(&r->previous, 1);
    assert(a && a->task == (uint32_t)(uintptr_t)kick_watchdog_task && a->detail == CRASH_TASK_ENTER);
    assert(b && b->task == (uint32_t)(uintptr_t)usb_host_task && b->detail == CRASH_TASK_EXIT);
    assert(r->previous.terminal.cause == CRASH_CORE1_STALE);
    assert(r->previous.terminal.uptime_us == 600000);
    sim_destroy();
    /* A stale episode that recovers before the hardware timer expires must
     * not masquerade as the cause of a later, unrelated deadline reset. */
    sim_init(0, NULL);
    sim_set_time(1000000);
    sim_task(task("usb_host_task"));
    sim_task(task("kick_watchdog_task"));
    sim_set_time(1040000);
    global_state.core1_last_loop_pass = 1040000;
    sim_task(task("kick_watchdog_task"));
    sim_task(task("usb_host_task"));
    assert(failsafe_arm(5, 1040000) == FAILSAFE_OK);
    sim_set_time(6040001);
    global_state.core1_last_loop_pass = 6040001;
    sim_task(task("kick_watchdog_task"));
    diagnostic_crash_init(0, 100, 0x12345678, 220, 1);
    r = diagnostic_crash_previous();
    assert(r->previous.terminal.cause == CRASH_DEADLINE);
    assert(r->previous.terminal.uptime_us == 6040001);
    assert(crash_record_latest(&r->previous, 1)->task == (uint32_t)(uintptr_t)usb_host_task);
    sim_destroy();
    puts("real scheduler/watchdog recorder: correct cores, stopped-core snapshot and retained readout passed");
}
