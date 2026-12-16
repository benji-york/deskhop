/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "main.h"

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

/* Core 1, before constructing a physical report. First land at X=0 using
 * absolute HID. Only continued outward motion can start the excursion. */
void pointer_return_input(device_t *state, int32_t dx, uint8_t previous_buttons) {
    pointer_return_t *p = &state->pointer_return;
    if (!p->active && (!p->route_here || !CURRENT_BOARD_IS_ACTIVE_OUTPUT
        || dx >= 0 || state->pointer_x != MIN_SCREEN_COORD
        || previous_buttons || combined_mouse_buttons(state)
        || state->switch_lock || mouse_uses_relative_mode(state) || !eligible_output(state)))
        return;

    bool can_take_over = p->active && !previous_buttons && !state->gaming_mode
        && !state->relative_mouse && !zoom_assist_is_active(state);
    firmware_update_lock();
    /* A trackpad may have returned and then moved again while the trackball
       was idle. Keep refreshing the seed until real DeskHop input takes over. */
    if (can_take_over && p->enabled && time_us_64() < p->position_until) {
        p->active = false;
    } else if (!p->active && p->enabled) {
        p->active = true;
        p->keep_awake = false;  // Wait for this trip's screensaver policy check.
        if (++p->excursion == 0)
            ++p->excursion;
        /* Let the final absolute report reach WindowServer before sampling. */
        p->query_after = time_us_64() + _MS(60);
    }
    /* Invalidate even a reply that arrived between two input reports. Never
       relocate the next click using a sample taken before that movement. */
    p->held = combined_mouse_buttons(state) != 0;
    p->position_until = 0;
    p->query = 0;
    p->x = 0;
    firmware_update_unlock();
}

void pointer_return_cancel(device_t *state) {
    pointer_return_t *p = &state->pointer_return;
    if (!p->active)
        return;
    firmware_update_lock();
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
    bool moved = false;
    bool can_resume = p->active && CURRENT_BOARD_IS_ACTIVE_OUTPUT
        && !combined_mouse_buttons(state) && !state->gaming_mode
        && !state->relative_mouse && !zoom_assist_is_active(state)
        && queue_is_empty(&state->mouse_queue);
    firmware_update_lock();
    bool enabled = p->enabled;
    if (p->x) {
        if (enabled && can_resume && time_us_64() < p->reply_deadline) {
            moved = state->pointer_x != p->x || state->pointer_y != p->y;
            state->pointer_x = p->x;
            state->pointer_y = p->y;
            /* Cover one 30 ms poll period plus serial/worker jitter. A
               missing observation leaves the pointer in relative mode. */
            p->position_until = time_us_64() + _MS(45);
        }
        p->x = 0;
    }
    firmware_update_unlock();

    if (moved)
        sync_pointer_position(state);

    /* If the helper disappears mid-trip, keep working like gaming mode
       until it reconnects or the user switches outputs with F24. */
    bool route = p->active || (enabled && eligible_output(state));
    if (route != p->route_here) {
        p->route_here = route;
        sync_mouse_buttons(state);
    }
}
