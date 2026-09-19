/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "main.h"
#include "failsafe.h"
#include "maintenance.h"

bool failsafe_expired(uint64_t now_us) {
    failsafe_state_t *f = &global_state.failsafe;
    if (f->armed && now_us >= f->deadline_us)
        f->expired = true;
    return f->expired;
}

uint32_t failsafe_remaining_ms(uint64_t now_us) {
    if (failsafe_expired(now_us) || !global_state.failsafe.armed)
        return 0;
    return (uint32_t)((global_state.failsafe.deadline_us - now_us + 999) / 1000);
}

const failsafe_state_t *failsafe_status(uint64_t now_us) {
    failsafe_expired(now_us);
    return &global_state.failsafe;
}

failsafe_result_t failsafe_arm(uint32_t seconds, uint64_t now_us) {
    failsafe_state_t *f = &global_state.failsafe;
    if (seconds < FAILSAFE_MIN_SECONDS || seconds > FAILSAFE_MAX_SECONDS
        || now_us > UINT64_MAX - (uint64_t)seconds * 1000000)
        return FAILSAFE_INVALID;
    if (failsafe_expired(now_us))
        return FAILSAFE_EXPIRED;
    if (!firmware_update_try_lock())
        return FAILSAFE_BUSY;
    device_t *s = &global_state;
    bool busy = f->armed || f->token == UINT32_MAX || s->reboot_requested
        || s->fw.upgrade_in_progress || s->fw.image_dirty || s->batch.tx.active
        || s->maintenance_reserved || s->config_mode_active
        || s->config_bootloader_local_pending || s->config_bootloader_peer_pending
        || (s->maintenance_source_seen
            && now_us - s->maintenance_source_last_us < MAINTENANCE_SOURCE_LEASE_US);
    if (!busy) {
        ++f->token;
        f->deadline_us = now_us + (uint64_t)seconds * 1000000;
        f->armed = true;
        /* An armed automatic recovery must survive a debugger halting a core.
         * Explicit postmortem debugging instead leaves the deadline disarmed. */
        failsafe_watchdog_debug_pause(false);
    }
    firmware_update_unlock();
    return busy ? FAILSAFE_BUSY : FAILSAFE_OK;
}

failsafe_result_t failsafe_cancel(uint32_t token, uint64_t now_us) {
    failsafe_state_t *f = &global_state.failsafe;
    if (failsafe_expired(now_us))
        return FAILSAFE_EXPIRED;
    if (!f->armed || !token || token != f->token)
        return FAILSAFE_STALE;
    if (!firmware_update_try_lock())
        return FAILSAFE_BUSY;
    f->armed = false;
    failsafe_watchdog_debug_pause(true);
    firmware_update_unlock();
    return FAILSAFE_OK;
}
