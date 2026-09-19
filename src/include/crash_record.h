/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "diagnostic_transport.h"

/* Fixed word-only layout: no pointers, padding, clipboard data or SDK scratch.
 * Retained memory is accepted only after a watchdog reset and a valid header.
 * Two slots per core preserve the earlier commit if reset interrupts a write.
 * Each core alone owns its breadcrumb slots and sequence counter. */
#define CRASH_RECORD_SCHEMA UINT32_C(0x44484301)
typedef struct {
    uint32_t sequence, task, detail, seal;
} crash_breadcrumb_t;
typedef struct {
    uint32_t schema, build, image_crc, boot_lo, boot_hi, role, seal;
} crash_header_t;
typedef struct {
    uint32_t cause, uptime_us;
    diagnostic_transport_snapshot_t transport;
    uint32_t seal;
} crash_terminal_t;
typedef struct {
    crash_header_t header;
    crash_breadcrumb_t cores[2][2];
    crash_terminal_t terminal;
} crash_record_t;
typedef struct {
    crash_record_t previous;
    uint32_t sequence[2], flags, reset_reason;
} crash_runtime_t;

enum { CRASH_ACTIVE = 1u, CRASH_PREVIOUS_HEADER = 2u, CRASH_PREVIOUS_TERMINAL = 4u };
enum { CRASH_DEADLINE = 1u, CRASH_CORE1_STALE = 2u };
enum {
    CRASH_TASK_ENTER = 1, CRASH_TASK_EXIT = 2,
    CRASH_FW_LOCK_WAIT = 0x100, CRASH_FW_LOCK_HELD, CRASH_FW_LOCK_RELEASED, CRASH_FW_LOCK_BUSY,
    CRASH_RUNTIME_LOCK_WAIT = 0x200, CRASH_RUNTIME_LOCK_HELD, CRASH_RUNTIME_LOCK_RELEASED,
    CRASH_HISTORY_LOCK_WAIT = 0x300, CRASH_HISTORY_LOCK_HELD, CRASH_HISTORY_LOCK_RELEASED,
    CRASH_RX_PHASE = 0x400,
};

/* Before core 1 starts. reset_reason is the raw watchdog REASON register;
 * zero means retained bytes must be ignored (including ordinary power-up).
 * Starts a fresh record even when the previous one is unusable. */
void crash_record_init(volatile crash_record_t *, crash_runtime_t *,
                       uint32_t reset_reason, uint32_t build, uint32_t image_crc,
                       uint64_t boot, uint32_t role);
void crash_record_task(volatile crash_record_t *, crash_runtime_t *,
                       unsigned core, uint32_t task, uint32_t detail);
void crash_record_detail(volatile crash_record_t *, crash_runtime_t *,
                         unsigned core, uint32_t detail);
/* Core 0 only. Set the cause first to freeze further breadcrumbs, then finish
 * the bounded register snapshot. There is no lock or retry; another cause never
 * overwrites the first. A reset during this write leaves an invalid terminal. */
bool crash_record_begin(volatile crash_record_t *, const crash_runtime_t *, uint32_t cause);
void crash_record_finish(volatile crash_record_t *, uint32_t uptime_us,
                         const diagnostic_transport_snapshot_t *);
/* Core 0 only, immediately before successfully refreshing the watchdog.
 * A recovered stale-core episode is not the cause of a later reset. */
void crash_record_resumed(volatile crash_record_t *);
bool crash_breadcrumb_valid(const crash_breadcrumb_t *);
const crash_breadcrumb_t *crash_record_latest(const crash_record_t *, unsigned core);

_Static_assert(sizeof(crash_record_t) == 184, "retained record wire layout");
_Static_assert(sizeof(crash_record_t) + sizeof(crash_runtime_t) <= 384,
               "initial failure recorder static RAM budget");
