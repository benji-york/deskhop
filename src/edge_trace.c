/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "main.h"
#include "edge_trace.h"
#include <stdatomic.h>

#define EDGE_DURATION_US 5000000u
#define EDGE_CAPACITY 32u

/* Only the fast disarmed check is lock-free. The existing cross-core
 * lock covers a bounded copy, never CDC, formatting or a wait for space. */
static atomic_bool armed;
static struct {
    edge_sample_t samples[EDGE_CAPACITY];
    uint64_t start;
    uint32_t produced, consumed, drops;
    bool left, invalid;
} trace;

bool edge_trace_armed(void) {
    return atomic_load_explicit(&armed, memory_order_relaxed);
}

static bool eligible(void) {
    const device_t *s = &global_state;
    return s->board_role == OUTPUT_A && s->active_output == OUTPUT_A
        && !s->pointer_return.active && !s->pointer_return.enabled
        && !s->switch_lock && !s->gaming_mode && !s->relative_mouse
        && !s->zoom_assist[OUTPUT_A].active && !s->zoom_activation_pending[OUTPUT_A]
        && !s->config_mode_active && !s->fw.upgrade_in_progress
        && !s->maintenance_reserved && !s->reboot_requested;
}

bool edge_trace_start(bool left, uint64_t now_us) {
    config_t config;
    config_snapshot(&global_state, &config);
    const output_t *a = &config.output[OUTPUT_A];
    if (a->pos != LEFT || a->os != MACOS || a->screen_count != 1)
        return false;
    firmware_update_lock();
    bool ok = !edge_trace_armed() && eligible();
    if (ok) {
        trace.produced = trace.consumed = trace.drops = 0;
        trace.start = now_us;
        trace.left = left;
        trace.invalid = false;
        atomic_store_explicit(&armed, true, memory_order_relaxed);
    }
    firmware_update_unlock();
    return ok;
}

void edge_trace_stop(void) {
    firmware_update_lock();
    atomic_store_explicit(&armed, false, memory_order_relaxed);
    memset(&trace, 0, sizeof(trace));
    firmware_update_unlock();
}

static bool live_locked(uint64_t now) {
    if (!edge_trace_armed() || now < trace.start)
        return false;
    trace.invalid = !eligible();
    if (trace.invalid || now - trace.start >= EDGE_DURATION_US)
        atomic_store_explicit(&armed, false, memory_order_relaxed);
    return edge_trace_armed();
}

void edge_trace_tick(uint64_t now) {
    firmware_update_lock();
    live_locked(now);
    firmware_update_unlock();
}

void edge_trace_missing_raw(void) {
    firmware_update_lock();
    if (edge_trace_armed())
        ++trace.drops;
    firmware_update_unlock();
}

bool edge_trace_record(int16_t dx, int16_t dy, uint16_t before_x,
                       uint16_t x, uint16_t y, uint8_t flags,
                       bool wired_cross, uint64_t now_us) {
    firmware_update_lock();
    bool hold = live_locked(now_us);
    if (hold) {
        if (trace.produced - trace.consumed == EDGE_CAPACITY) {
            ++trace.drops;
        } else {
            /* Model opted-in UC entry (land, then push), even though the
             * normal helper is paused. The right side uses the real
             * scaled, accelerated, jump-threshold decision from mouse.c. */
            if (before_x == (trace.left ? MIN_SCREEN_COORD : MAX_SCREEN_COORD))
                flags |= EDGE_AT_BOUNDARY;
            if (trace.left ? (dx < 0 && (flags & EDGE_AT_BOUNDARY)
                              && !(flags & EDGE_BUTTON)) : wired_cross)
                flags |= EDGE_BASELINE;
            trace.samples[trace.produced++ % EDGE_CAPACITY] = (edge_sample_t){
                .t_us = now_us - trace.start, .dx = dx, .dy = dy,
                .x = x, .y = y, .flags = flags
            };
        }
    }
    firmware_update_unlock();
    return hold;
}

bool edge_trace_read(edge_sample_t *sample) {
    firmware_update_lock();
    bool queued = trace.consumed != trace.produced;
    if (queued)
        *sample = trace.samples[trace.consumed++ % EDGE_CAPACITY];
    firmware_update_unlock();
    return queued;
}

void edge_trace_result(uint32_t *count, uint32_t *drops, bool *invalid) {
    firmware_update_lock();
    *count = trace.consumed;
    *drops = trace.drops;
    *invalid = trace.invalid;
    firmware_update_unlock();
}
