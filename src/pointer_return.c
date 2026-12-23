/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "main.h"
#include "edge_trace.h"

/* A Mac sees the actual cursor. Neither Pico can infer a round trip from
 * integrated deltas (host acceleration, edge clipping, other input devices).
 * Only the selected host's Pico decides when to change HID interfaces. */
static bool eligible_output(device_t *state) {
    if (state->board_role >= NUM_SCREENS || state->config_mode_active)
        return false;
    config_t config;
    config_snapshot(state, &config);
    const output_t *output = &config.output[state->board_role];
    return output->os == MACOS && output->pos == LEFT && output->screen_count == 1;
}

/* Core 1, both before a physical report and when the trackball is idle.
 * Universal Control can take the cursor without an outward push at X=0.
 * Never change HID interfaces under an existing drag, even on its release. */
static void try_begin(device_t *state, int32_t dx, uint8_t previous_buttons) {
    pointer_return_t *p = &state->pointer_return;
    if (!CURRENT_BOARD_IS_ACTIVE_OUTPUT || previous_buttons || state->switch_lock
        || edge_trace_armed())
        return;
    bool pressed = combined_mouse_buttons(state) != 0;
    bool push = p->route_here && dx < 0 && state->pointer_x == MIN_SCREEN_COORD && !pressed;
    if (!push && state->board_role != OUTPUT_A)
        return;

    /* Keep config snapshots outside the firmware lock and off the ordinary
       motion path. Recheck the session before publishing an excursion. */
    firmware_update_lock();
    bool requested = p->enabled && (push || p->uc_owned);
    firmware_update_unlock();
    if (!requested || mouse_uses_relative_mode(state) || !eligible_output(state))
        return;

    firmware_update_lock();
    if (p->enabled && (push || p->uc_owned)) {
        p->active = true;
        p->held = pressed;
        p->keep_awake = false;  // Wait for this trip's screensaver policy check.
        if (++p->excursion == 0)
            ++p->excursion;
        /* Let the final absolute report reach WindowServer before sampling. */
        p->query_after = time_us_64() + _MS(60);
    }
    firmware_update_unlock();
}

/* Return true when re-anchoring offline: this report must stay on A. */
bool pointer_return_input(device_t *state, int32_t dx, uint8_t previous_buttons) {
    pointer_return_t *p = &state->pointer_return;
    if (!p->active) {
        try_begin(state, dx, previous_buttons);
        return false;
    }
    bool can_take_over = !previous_buttons && !state->gaming_mode
        && !state->relative_mouse && !zoom_assist_is_active(state);
    bool pushing_right = can_take_over && dx > 0 && !state->switch_lock
        && !combined_mouse_buttons(state);
    firmware_update_lock();
    bool recovering = pushing_right && !p->enabled && time_us_64() >= p->recover_after;
    if (recovering) {
        /* We cannot see the host cursor anymore. Resume at the departure
           edge, not at a guessed X that could already be pinned to B. */
        state->pointer_x = MIN_SCREEN_COORD;
        p->active = false;
    }
    /* When macOS clamps X at the right edge, the trackball can still report
       motion faster than a serial round trip or the 5 ms position task.
       Consume a fresh edge observation on the next physical push. Normal
       integration still applies the jump threshold and output guards. */
    if (pushing_right && p->enabled && p->x == MAX_SCREEN_COORD
        && time_us_64() < p->reply_deadline) {
        state->pointer_x = MAX_SCREEN_COORD;
        state->pointer_y = p->y;
        p->active = false;
    } else if (can_take_over && p->enabled && time_us_64() < p->position_until) {
        /* The trackpad may have moved again while the trackball was idle.
           Use the latest stable position sampled by the return task. */
        p->active = false;
    }
    /* Only an exact right edge survives intervening rightward reports.
       A reversal, click or scroll discards it like any other stale answer. */
    p->held = combined_mouse_buttons(state) != 0;
    p->position_until = 0;
    if (pushing_right && p->active)
        p->edge_only = true;
    else
        p->query = 0;
    p->x = 0;
    firmware_update_unlock();
    return recovering;
}

void pointer_return_cancel(device_t *state) {
    pointer_return_t *p = &state->pointer_return;
    firmware_update_lock();
    p->uc_owned = false;  // Also cancel a takeover not yet observed by core 1.
    p->active = false;
    p->position_until = 0;
    p->query = 0;
    p->x = 0;
    firmware_update_unlock();
}

/* Core 1. Never synthesize motion or a click from a serial response. Seed
 * DeskHop's accumulator for the NEXT physical report and mirror it normally. */
void pointer_return_task(device_t *state) {
    pointer_return_t *p = &state->pointer_return;
    if (!p->active)
        try_begin(state, 0, combined_mouse_buttons(state));
    bool moved = false;
    bool can_resume = p->active && CURRENT_BOARD_IS_ACTIVE_OUTPUT
        && !combined_mouse_buttons(state) && !state->gaming_mode
        && !state->relative_mouse && !zoom_assist_is_active(state);
    bool drained = can_resume && queue_is_empty(&state->mouse_queue);
    firmware_update_lock();
    bool enabled = p->enabled;
    if (p->x) {
        if (!enabled || !can_resume || time_us_64() >= p->reply_deadline) {
            p->x = 0;
        } else if (drained && !p->edge_only) {
            moved = state->pointer_x != p->x || state->pointer_y != p->y;
            state->pointer_x = p->x;
            state->pointer_y = p->y;
            /* Cover one 30 ms poll period plus serial/worker jitter. A
               missing observation leaves the pointer in relative mode. */
            p->position_until = time_us_64() + _MS(45);
            p->x = 0;
        } else if (p->x != MAX_SCREEN_COORD) {
            p->x = 0;
        }
    }
    firmware_update_unlock();

    if (moved)
        sync_pointer_position(state);

    /* Keep routing physical deltas here until a trip finishes, including
       the recovery report after a lost helper. */
    /* Calibration uses the same B -> A raw-delta route as the helper,
       without enabling relative handoff or requiring the helper's port. */
    bool route = p->active || edge_trace_armed() || (enabled && eligible_output(state));
    if (route != p->route_here) {
        p->route_here = route;
        sync_mouse_buttons(state);
    }
}
