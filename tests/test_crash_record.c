/* Hardware-free retained-memory corruption/reset tests; no simulated CPU
 * execution is claimed to prove physical SRAM retention or watchdog reset. */
#include "crash_record.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void init(volatile crash_record_t *r, crash_runtime_t *s, unsigned reason) {
    crash_record_init(r, s, reason, 220, 0x12345678, UINT64_C(0x123400005678), 1);
}

static crash_record_t completed(void) {
    crash_record_t r;
    crash_runtime_t s;
    memset(&r, 0xa5, sizeof(r));
    init(&r, &s, 0);
    assert(s.flags == CRASH_ACTIVE);
    crash_record_task(&r, &s, 0, 0x20001201, CRASH_TASK_ENTER);
    crash_record_task(&r, &s, 1, 0x20004501, CRASH_TASK_ENTER);
    crash_record_detail(&r, &s, 1, CRASH_RX_PHASE + DIAGNOSTIC_RX_STOP_DATA);
    assert(crash_record_begin(&r, &s, CRASH_DEADLINE));
    diagnostic_transport_snapshot_t t = {.flags = 0x90, .errors = 3, .dma_enabled = 1,
        .phase_before = DIAGNOSTIC_RX_STOP_DATA, .phase_after = DIAGNOSTIC_RX_STOP_DATA,
        .dma = {{.control = 0x1000001, .remaining = 12, .dreq = 2, .reload = 1024, .abort_pending = 1},
                {.control = 0x2000031, .remaining = 0, .dreq = 0, .reload = 1, .abort_pending = 0},
                {.control = 0x3000001, .remaining = 0, .dreq = 0, .reload = 32, .abort_pending = 0}}};
    crash_record_finish(&r, UINT32_MAX - 9, &t);
    return r;
}

static void warm_and_cold(void) {
    crash_record_t r = completed(), expected = r;
    crash_runtime_t s;
    init(&r, &s, 1);
    assert(s.flags == (CRASH_ACTIVE | CRASH_PREVIOUS_HEADER | CRASH_PREVIOUS_TERMINAL));
    assert(s.reset_reason == 1);
    assert(!memcmp(&s.previous, &expected, sizeof(expected)));
    const crash_breadcrumb_t *c0 = crash_record_latest(&s.previous, 0);
    const crash_breadcrumb_t *c1 = crash_record_latest(&s.previous, 1);
    assert(c0 && c0->task == 0x20001201 && c0->detail == CRASH_TASK_ENTER);
    assert(c1 && c1->task == 0x20004501 && c1->detail == CRASH_RX_PHASE + DIAGNOSTIC_RX_STOP_DATA);
    assert(!r.terminal.cause && !crash_record_latest(&r, 0) && !crash_record_latest(&r, 1));
    for (unsigned reason = 0; reason < 3; ++reason) {
        r = expected;
        crash_record_init(&r, &s, reason, 221, 0xaabbccdd, 999, 1);
        assert(!!(s.flags & CRASH_PREVIOUS_HEADER) == (reason != 0));
        if (reason) assert(s.previous.header.build == 220 && s.previous.header.image_crc == 0x12345678);
        else assert(!memcmp(&s.previous, &(crash_record_t){0}, sizeof(r)));
        assert(r.header.build == 221 && r.header.image_crc == 0xaabbccdd && r.header.boot_lo == 999);
    }
    r = expected;
    crash_record_init(&r, &s, 1, 220, 0, 123, 0); /* Wrong physical role. */
    assert(s.flags == CRASH_ACTIVE);
}

static void corruptions(void) {
    crash_record_t good = completed();
    crash_runtime_t s;
    for (unsigned byte = 0; byte < sizeof(good.header); ++byte) {
        for (unsigned bit = 0; bit < 8; ++bit) {
            crash_record_t r = good;
            ((unsigned char *)&r.header)[byte] ^= 1u << bit;
            init(&r, &s, 1);
            assert(s.flags == CRASH_ACTIVE);
        }
    }
    for (unsigned byte = 0; byte < sizeof(good.terminal); ++byte) {
        crash_record_t r = good;
        ((unsigned char *)&r.terminal)[byte] ^= 1;
        init(&r, &s, 1);
        assert(s.flags == (CRASH_ACTIVE | CRASH_PREVIOUS_HEADER));
        assert(!memcmp(&s.previous.terminal, &(crash_terminal_t){0}, sizeof(crash_terminal_t)));
    }
    for (unsigned byte = 0; byte < sizeof(crash_breadcrumb_t); ++byte) {
        crash_record_t r = good;
        ((unsigned char *)&r.cores[1][0])[byte] ^= 1; /* Latest slot, seq 2. */
        init(&r, &s, 1);
        const crash_breadcrumb_t *prior = crash_record_latest(&s.previous, 1);
        assert(prior && prior->sequence == 1 && prior->detail == CRASH_TASK_ENTER);
        assert(!memcmp(&s.previous.cores[1][0], &(crash_breadcrumb_t){0}, sizeof(crash_breadcrumb_t)));
    }
}

static void interrupted_commits_and_wrap(void) {
    crash_record_t r = {0};
    crash_runtime_t s;
    init(&r, &s, 0);
    crash_record_task(&r, &s, 0, 123, 1);
    crash_record_task(&r, &s, 0, 456, 2);
    crash_record_t before = r;
    crash_record_task(&r, &s, 0, 789, 3);
    crash_breadcrumb_t next = r.cores[0][1];
    for (unsigned bytes = 0; bytes <= 12; ++bytes) {
        r = before;
        r.cores[0][1].seal = 0; /* Invalidate, then partially replace data. */
        memcpy(&r.cores[0][1], &next, bytes);
        init(&r, &s, 1);
        const crash_breadcrumb_t *prior = crash_record_latest(&s.previous, 0);
        assert(prior && prior->sequence == 2 && prior->task == 456);
    }
    init(&r, &s, 0);
    s.sequence[1] = UINT32_MAX - 1;
    crash_record_task(&r, &s, 1, 100, 1);
    crash_record_task(&r, &s, 1, 200, 2);
    assert(crash_record_latest(&r, 1)->sequence == 0);
    assert(crash_record_latest(&r, 1)->task == 200);
    crash_record_detail(&r, &s, 1, 3);
    assert(crash_record_latest(&r, 1)->sequence == 1);
    assert(crash_record_latest(&r, 1)->task == 200);
    assert(crash_record_latest(&r, 1)->detail == 3);
    assert(!crash_record_latest(&r, 2));
}

static void first_failure_wins(void) {
    crash_record_t r = completed(), frozen = r;
    crash_runtime_t s = {.flags = CRASH_ACTIVE};
    for (unsigned core = 0; core < 3; ++core) {
        crash_record_task(&r, &s, core, 999, 9);
        crash_record_detail(&r, &s, core, 999);
    }
    assert(!crash_record_begin(&r, &s, CRASH_CORE1_STALE));
    crash_record_finish(&r, 123, &(diagnostic_transport_snapshot_t){0});
    assert(!memcmp(&r, &frozen, sizeof(r)));
    crash_record_resumed(&r); /* A deadline can never be undone by progress. */
    assert(!memcmp(&r, &frozen, sizeof(r)));
    init(&r, &s, 0);
    assert(!crash_record_begin(&r, &s, 0));
    assert(!crash_record_begin(&r, &s, 99));
    assert(crash_record_begin(&r, &s, CRASH_CORE1_STALE));
    assert(!crash_record_begin(&r, &s, CRASH_DEADLINE));
    /* A reset during snapshot never makes an incomplete terminal valid. */
    init(&r, &s, 1);
    assert(s.flags == (CRASH_ACTIVE | CRASH_PREVIOUS_HEADER));
    assert(!s.previous.terminal.cause);
}

static void recovered_stall_does_not_mask_later_reset(void) {
    crash_record_t r = {0}; crash_runtime_t s;
    init(&r, &s, 0);
    crash_record_task(&r, &s, 1, 100, CRASH_TASK_ENTER);
    assert(crash_record_begin(&r, &s, CRASH_CORE1_STALE));
    crash_record_finish(&r, 10, &(diagnostic_transport_snapshot_t){.flags=7});
    crash_record_resumed(&r);
    assert(r.terminal.seal == 0 && r.terminal.cause == 0);
    crash_record_task(&r, &s, 1, 200, CRASH_TASK_ENTER);
    assert(crash_record_latest(&r, 1)->task == 200);
    assert(crash_record_begin(&r, &s, CRASH_DEADLINE));
    crash_record_finish(&r, 20, &(diagnostic_transport_snapshot_t){.flags=9});
    init(&r, &s, 1);
    assert(s.flags == 7 && s.previous.terminal.cause == CRASH_DEADLINE);
    assert(s.previous.terminal.uptime_us == 20 && s.previous.terminal.transport.flags == 9);
    assert(crash_record_latest(&s.previous, 1)->task == 200);
}

int main(void) {
    warm_and_cold(); corruptions(); interrupted_commits_and_wrap(); first_failure_wins();
    recovered_stall_does_not_mask_later_reset();
    puts("retained recorder: warm/cold, corruption, torn writes, wrap, first-failure tests passed");
}
