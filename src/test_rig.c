/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "test_rig.h"
#if DH_TEST_RIG
#include "failsafe.h"
#include <string.h>

/* Core 0 owns TX; core 1 owns RX. Snapshots read aligned single words and are
 * not an atomic transport transaction. Compare final counts after wire drain. */
static uint32_t remaining, sent, interval, arm_token;
static uint64_t next_us;
static volatile uint32_t received, gaps, last_sequence;

TEST_RIG_CODE bool test_rig_start(uint32_t count, uint32_t interval_us, uint32_t token, uint64_t now) {
    const failsafe_state_t *f = failsafe_status(now);
    if (remaining || !count || count > 20000 || interval_us < 100 || interval_us > 100000
        || !f->armed || f->expired || !token || token != f->token
        || f->deadline_us - now <= (uint64_t)count * interval_us + 1000000u)
        return false;
    remaining = count;
    interval = interval_us;
    arm_token = token;
    next_us = now;
    return true;
}

TEST_RIG_CODE void test_rig_stop(void) { remaining = 0; }

TEST_RIG_CODE test_rig_status_t test_rig_status(void) {
    return (test_rig_status_t){remaining, sent, received, gaps};
}

TEST_RIG_CODE bool test_rig_next(uint8_t payload[8], uint64_t now) {
    if (!remaining) return false;
    const failsafe_state_t *f = failsafe_status(now);
    if (!f->armed || f->expired || f->token != arm_token) {
        remaining = 0;
        return false;
    }
    if (now < next_us) return false;
    next_us = now + interval; /* No catch-up burst after a delayed scheduler pass. */
    --remaining;
    uint32_t sequence = ++sent;
    const uint8_t marker[4] = {0, 0xa7, 0x52, 0x47}; /* kind 0 is always rejected */
    memcpy(payload, marker, sizeof(marker));
    for (unsigned i = 0; i < 4; ++i) payload[4 + i] = sequence >> (8 * i);
    return true;
}

TEST_RIG_CODE void test_rig_receive(const uint8_t payload[8]) {
    if (payload[0] || payload[1] != 0xa7 || payload[2] != 0x52 || payload[3] != 0x47) return;
    uint32_t sequence = 0;
    for (unsigned i = 0; i < 4; ++i) sequence |= (uint32_t)payload[4 + i] << (8 * i);
    if (sequence != last_sequence + 1u) ++gaps;
    last_sequence = sequence;
    ++received;
}
#endif
