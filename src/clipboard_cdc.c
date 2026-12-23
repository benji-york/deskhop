/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "main.h"
#include "clipboard_cdc.h"
#include "clipboard.h"
#include <string.h>

static struct {
    bool active, request_valid, pointer_enabled;
    uint64_t session, boot, next_query;
    uint32_t query;
    clipboard_request_t request;
    uint8_t rx[64], tx[64];
    unsigned rx_used, tx_used, tx_sent;
} channel;

static void wipe(void *memory, size_t length) {
    volatile uint8_t *p = memory;
    while (length--) *p++ = 0;
}
static uint64_t get(const uint8_t *p, unsigned count) {
    uint64_t value = 0;
    for (unsigned i = 0; i < count; ++i) value |= (uint64_t)p[i] << (8 * i);
    return value;
}
static void put(uint8_t *p, uint64_t value, unsigned count) {
    for (unsigned i = 0; i < count; ++i) p[i] = value >> (8 * i);
}
static bool zeros(const uint8_t *p, unsigned count) {
    for (unsigned i = 0; i < count; ++i) if (p[i]) return false;
    return true;
}
static void frame(uint8_t opcode) {
    wipe(channel.tx, sizeof(channel.tx));
    memcpy(channel.tx, "DHC2", 4);
    channel.tx[4] = opcode;
    channel.tx_used = sizeof(channel.tx);
    channel.tx_sent = 0;
}
void clipboard_cdc_close(uint64_t now) {
    if (channel.pointer_enabled) {
        pointer_return_t *r = &global_state.pointer_return;
        firmware_update_lock();
        r->enabled = false;
        r->uc_owned = false;
        r->position_until = 0;
        r->query = 0;
        r->x = 0;
        /* Allow a fresh handshake after a short USB interruption. A new
           opt-in supersedes this deadline; do not move the cursor here. */
        r->recover_after = now + _MS(2000);
        firmware_update_unlock();
    }
    clipboard_helper_close(now);
    wipe(&channel, sizeof(channel));
}
bool clipboard_cdc_open(uint64_t session, uint64_t boot, uint64_t now) {
    clipboard_cdc_close(now);
    if (!session || !clipboard_helper_open(session, now)) return false;
    channel.active = true;
    channel.session = session;
    channel.boot = boot;
    frame(0);
    put(channel.tx + 8, boot, 8);
    put(channel.tx + 16, session, 8);
    return true;
}
bool clipboard_cdc_alive(uint64_t now) {
    if (channel.active && !clipboard_helper_active(now)) clipboard_cdc_close(now);
    return channel.active;
}
static bool dispatch(uint64_t now) {
    const uint8_t *p = channel.rx + 8;
    if (memcmp(channel.rx, "DHC2", 4) || !zeros(channel.rx + 5, 3)) return false;
    unsigned used;
    switch (channel.rx[4]) {
    case 2: {
        clipboard_request_t request = {
            .boot_source = get(p, 8), .boot_target = get(p + 8, 8),
            .helper_session = get(p + 16, 8), .nonce = get(p + 24, 8),
            .focus = get(p + 32, 8),
        };
        if (!channel.request_valid || memcmp(&request, &channel.request, sizeof(request))
            || !zeros(p + 47, 9)) return false;
        bool valid = clipboard_helper_reply_begin(&request, p[40], (uint16_t)get(p + 41, 2),
                                                   (uint32_t)get(p + 43, 4), now);
        if (valid && p[40] != CLIPBOARD_OK) channel.request_valid = false;
        return valid;
    }
    case 3:
        used = p[10];
        if (!channel.request_valid || get(p, 8) != channel.request.nonce
            || used == 0 || used > 40 || !zeros(p + 11 + used, 45 - used)) return false;
        return clipboard_helper_reply_chunk((uint16_t)get(p + 8, 2), p + 11, used, now);
    case 4:
        if (!channel.request_valid || get(p, 8) != channel.request.nonce
            || !zeros(p + 8, 48)) return false;
        channel.request_valid = false;
        return clipboard_helper_reply_commit(now);
    case 5:
        if (get(p, 8) != channel.session || !zeros(p + 8, 48)) return false;
        clipboard_helper_keepalive(now);
        return true;
    case 6:  // Explicit opt-in for this helper connection only.
        if (channel.pointer_enabled || get(p, 8) != channel.session || !zeros(p + 8, 48))
            return false;
        channel.pointer_enabled = true;
        firmware_update_lock();
        global_state.pointer_return.enabled = true;
        firmware_update_unlock();
        return true;
    case 8: {
        uint32_t excursion = get(p + 8, 4), query = get(p + 12, 4);
        uint16_t x = get(p + 16, 2), y = get(p + 18, 2);
        if (!channel.pointer_enabled || get(p, 8) != channel.session || !excursion || !query
            || !x || x > MAX_SCREEN_COORD || y > MAX_SCREEN_COORD || !zeros(p + 20, 36))
            return false;
        /* A valid answer can cross new motion, a change of output or another
           query. Discard it without interrupting the clipboard session. */
        pointer_return_t *r = &global_state.pointer_return;
        firmware_update_lock();
        if (r->active && !r->uc_owned && r->excursion == excursion && r->query == query
            && now < r->reply_deadline) {
            r->query = 0;
            if (!r->edge_only || x == MAX_SCREEN_COORD) {
                r->x = x;
                r->y = y;
                /* The query is spent. Allow one poll period for a physical
                   push even if this edge reply arrived near the deadline. */
                if (r->edge_only)
                    r->reply_deadline = now + _MS(30);
            }
        }
        firmware_update_unlock();
        return true;
    }
    case 9: {  // A's helper reports a Universal Control takeover or return.
        if (!channel.pointer_enabled || get(p, 8) != channel.session || p[8] > 1
            || !zeros(p + 9, 47))
            return false;
        pointer_return_t *r = &global_state.pointer_return;
        firmware_update_lock();
        bool owned = p[8] && global_state.board_role == OUTPUT_A
            && global_state.active_output == OUTPUT_A;
        if (owned != r->uc_owned) {
            r->uc_owned = owned;
            /* Invalidate outstanding polls, exact-edge replies and already
               staged positions on BOTH transitions. Show is not a position:
               only a new query can authorize a return to absolute input. */
            r->query = 0;
            r->x = 0;
            r->position_until = 0;
        }
        firmware_update_unlock();
        return true;
    }
    default: return false;
    }
}
void clipboard_cdc_receive(uint8_t byte, uint64_t now) {
    if (!clipboard_cdc_alive(now)) return;
    channel.rx[channel.rx_used++] = byte;
    if (channel.rx_used != sizeof(channel.rx)) return;
    bool valid = dispatch(now);
    wipe(channel.rx, sizeof(channel.rx));
    channel.rx_used = 0;
    if (!valid) clipboard_cdc_close(now);
}
static void poll_pointer(uint64_t now) {
    if (!channel.pointer_enabled || now < channel.next_query || channel.query == UINT32_MAX)
        return;
    pointer_return_t *r = &global_state.pointer_return;
    uint32_t excursion = 0;
    uint8_t flags = 0;
    firmware_update_lock();
    if (r->active && !r->x && now >= r->query_after) {
        excursion = r->excursion;
        /* A stationary drag still needs power updates. A status-only
           frame has a sequence number but cannot accept a position. */
        flags = (r->keep_awake ? 1 : 0) | (r->held ? 2 : 0);
        ++channel.query;
        r->query = r->held ? 0 : channel.query;
        r->edge_only = false;
        r->reply_deadline = now + _MS(30);
    }
    firmware_update_unlock();
    if (!excursion) return;
    channel.next_query = now + _MS(30);
    frame(7);
    put(channel.tx + 8, channel.boot, 8);
    put(channel.tx + 16, channel.session, 8);
    put(channel.tx + 24, excursion, 4);
    put(channel.tx + 28, channel.query, 4);
    channel.tx[32] = flags;
}

const uint8_t *clipboard_cdc_output(size_t *length, uint64_t now) {
    *length = 0;
    if (!clipboard_cdc_alive(now)) return NULL;
    if (!channel.tx_used && clipboard_helper_poll(&channel.request)) {
        channel.request_valid = true;
        frame(1);
        put(channel.tx + 8, channel.request.boot_source, 8);
        put(channel.tx + 16, channel.request.boot_target, 8);
        put(channel.tx + 24, channel.request.helper_session, 8);
        put(channel.tx + 32, channel.request.nonce, 8);
        put(channel.tx + 40, channel.request.focus, 8);
    }
    if (!channel.tx_used) poll_pointer(now);
    *length = channel.tx_used - channel.tx_sent;
    return *length ? channel.tx + channel.tx_sent : NULL;
}
void clipboard_cdc_consumed(size_t length) {
    if (length > channel.tx_used - channel.tx_sent) return;
    wipe(channel.tx + channel.tx_sent, length);
    channel.tx_sent += length;
    if (channel.tx_sent == channel.tx_used) channel.tx_used = channel.tx_sent = 0;
}
