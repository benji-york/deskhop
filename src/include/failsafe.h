/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define FAILSAFE_MIN_SECONDS 5u
#define FAILSAFE_MAX_SECONDS 300u

typedef struct {
    uint64_t deadline_us;
    uint32_t token;
    /* Core 0 owns this state. Other cores read armed only under the updater
     * lock, to exclude flash/maintenance while a reboot deadline is active. */
    bool armed, expired;
} failsafe_state_t;

typedef enum {
    FAILSAFE_OK, FAILSAFE_BUSY, FAILSAFE_INVALID, FAILSAFE_STALE, FAILSAFE_EXPIRED
} failsafe_result_t;

/* Core-0-only, bounded operations. Disconnect never calls cancel. The caller
 * must also match the current boot ID before accepting a cancellation token. */
failsafe_result_t failsafe_arm(uint32_t seconds, uint64_t now_us);
failsafe_result_t failsafe_cancel(uint32_t token, uint64_t now_us);
bool failsafe_expired(uint64_t now_us);
const failsafe_state_t *failsafe_status(uint64_t now_us);
uint32_t failsafe_remaining_ms(uint64_t now_us);
void failsafe_watchdog_debug_pause(bool pause);
