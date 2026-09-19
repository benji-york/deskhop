/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include "crash_record.h"
#ifndef DH_CRASH_RECORD
#define DH_CRASH_RECORD 0
#endif

#if DH_CRASH_RECORD
void diagnostic_crash_init(uint32_t role, uint64_t boot, uint32_t image_crc,
                           uint32_t build, uint32_t reset_reason);
void diagnostic_crash_task(uint32_t address, uint32_t detail);
void diagnostic_crash_phase(uint32_t detail);
void diagnostic_crash_latch(uint32_t cause);
void diagnostic_crash_resumed(void);
const crash_runtime_t *diagnostic_crash_previous(void);
#else
static inline void diagnostic_crash_init(uint32_t r, uint64_t b, uint32_t c, uint32_t v, uint32_t w) {
    (void)r; (void)b; (void)c; (void)v; (void)w;
}
static inline void diagnostic_crash_task(uint32_t a, uint32_t d) { (void)a; (void)d; }
static inline void diagnostic_crash_phase(uint32_t d) { (void)d; }
static inline void diagnostic_crash_latch(uint32_t c) { (void)c; }
static inline void diagnostic_crash_resumed(void) {}
#endif
