/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "diagnostic_crash.h"
#if DH_CRASH_RECORD
#include "main.h"

/* The linker leaves this outside .data's flash copy and .bss's zero-fill.
 * No flash write, heap allocation, SDK scratch register or lock is involved.
 * Physical watchdog-retention acceptance is required before trusting it. */
#ifndef DH_CRASH_HOST_TEST
static volatile crash_record_t retained __attribute__((section(".uninitialized_data.crash")));
#else
static volatile crash_record_t retained;
#endif
static crash_runtime_t runtime;

void diagnostic_crash_init(uint32_t role, uint64_t boot, uint32_t image_crc,
                           uint32_t build, uint32_t reset_reason) {
    crash_record_init(&retained, &runtime, reset_reason, build, image_crc, boot, role);
}

void diagnostic_crash_task(uint32_t address, uint32_t detail) {
    crash_record_task(&retained, &runtime, get_core_num(), address, detail);
}

void diagnostic_crash_phase(uint32_t detail) {
    crash_record_detail(&retained, &runtime, get_core_num(), detail);
}

void diagnostic_crash_latch(uint32_t cause) {
    if (get_core_num() || !crash_record_begin(&retained, &runtime, cause)) return;
    uint32_t now = time_us_32();
    diagnostic_transport_snapshot_t snapshot = diagnostic_transport_snapshot();
    crash_record_finish(&retained, now, &snapshot);
}

void diagnostic_crash_resumed(void) {
    if (!get_core_num()) crash_record_resumed(&retained);
}

const crash_runtime_t *diagnostic_crash_previous(void) { return &runtime; }
#endif
