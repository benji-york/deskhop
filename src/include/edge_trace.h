/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* Calibration is a short, explicitly requested console session on A.
 * No key data, button identities, wheel contents or persistent settings. */
enum {
    EDGE_BASELINE = 1, EDGE_BUTTON = 2, EDGE_SCROLL = 4,
    EDGE_BLOCKED = 8, EDGE_AT_BOUNDARY = 16
};
typedef struct {
    uint32_t t_us;
    int16_t dx, dy;
    uint16_t x, y;
    uint8_t flags;
} edge_sample_t;

bool edge_trace_start(bool left, uint64_t now_us);
void edge_trace_stop(void);
bool edge_trace_armed(void);
void edge_trace_missing_raw(void);
void edge_trace_tick(uint64_t now_us);
bool edge_trace_read(edge_sample_t *sample);
void edge_trace_result(uint32_t *count, uint32_t *drops, bool *invalid);

/* Core 1. True only while a calibration report must stay on A. */
bool edge_trace_record(int16_t dx, int16_t dy, uint16_t before_x,
                       uint16_t x, uint16_t y, uint8_t flags,
                       bool wired_cross, uint64_t now_us);
