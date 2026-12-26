/*
 * This file is part of DeskHop (https://github.com/hrvach/deskhop).
 * Copyright (c) 2025 Hrvoje Cavrak
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, version 3.
 *
 * See the file LICENSE for the full license text.
 */

#include "main.h"
#include "clipboard.h"
#include "diagnostic_history.h"
#include "edge_trace.h"
#include <math.h>
#include <limits.h>

#define MACOS_SWITCH_MOVE_X 10
#define MACOS_SWITCH_MOVE_COUNT 5
#define ACCEL_POINTS 7
#define MOUSE_CRITICAL_QUEUE_TIMEOUT_US 100000
#define EDGE_PUSH_GAP_US 500000u

/* One event per reason during a continuous push, even if e.g. scrolling
 * alternates with movement. The deciding Pico can be driving the other Mac.
 * No allocation, serial traffic or formatting on the motion path. */
static void reject_edge(device_t *state, int direction, edge_reject_reason_t reason) {
    _Static_assert(EDGE_REJECT_CALIBRATION < 16, "edge reason mask is too small");
    uint8_t output = state->active_output;
    uint64_t now = time_us_64();
    uint16_t bit = 1u << reason;
    if (now - state->edge_rejection.last_us >= EDGE_PUSH_GAP_US
        || state->edge_rejection.selection != state->selection.counter
        || state->edge_rejection.output != output || state->edge_rejection.direction != direction) {
        state->edge_rejection.seen = 0;
        state->edge_rejection.selection = state->selection.counter;
        state->edge_rejection.output = output;
        state->edge_rejection.direction = direction;
    }
    state->edge_rejection.last_us = now;
    if (state->edge_rejection.seen & bit)
        return;
    state->edge_rejection.seen |= bit;

    uint8_t flags = reason | (direction == RIGHT ? EDGE_REJECT_RIGHT : 0);
    uint32_t value = 0;
    if (edge_rejection_has_zoom(reason)) {
        const zoom_tracker_t *z = &state->zoom_assist[output];
        flags |= z->zoom_in_direction > 0 ? EDGE_REJECT_ZOOM_POS
               : z->zoom_in_direction < 0 ? EDGE_REJECT_ZOOM_NEG : 0;
        value = z->debt | ((uint32_t)z->overscroll << 16);
    }
    diagnostic_history_record(HISTORY_EDGE_REJECTED, output, flags, value);
}

/* Only the main desktop's shared edge can reach the other computer.
 * An outer edge or a local desktop transition is not a rejected hop. */
static bool wired_edge(const output_t *output, int direction) {
    return output->screen_index == 1 && output->pos != direction
        && (output->pos == LEFT || output->pos == RIGHT);
}

/* Move mouse coordinate 'position' by 'offset', but don't fall off the screen */
int32_t move_and_keep_on_screen(int position, int offset) {
    /* Lowest we can go is 0 */
    if ((int64_t)position + offset < MIN_SCREEN_COORD)
        return MIN_SCREEN_COORD;

    /* Highest we can go is MAX_SCREEN_COORD */
    else if ((int64_t)position + offset > MAX_SCREEN_COORD)
        return MAX_SCREEN_COORD;

    /* We're still on screen, all good */
    return position + offset;
}

/* Implement basic mouse acceleration based on actual 2D movement magnitude.
   Returns the acceleration factor to apply to both x and y components. */
static float mouse_acceleration_factor(int32_t offset_x, int32_t offset_y, bool enabled) {
    const struct curve {
        int value;
        float factor;
    } acceleration[ACCEL_POINTS] = {
                   // 4 |                                        *
        {2, 1},    //   |                                  *
        {5, 1.1},  // 3 |
        {15, 1.4}, //   |                       *
        {30, 1.9}, // 2 |                *
        {45, 2.6}, //   |        *
        {60, 3.4}, // 1 |  *
        {70, 4.0}, //    -------------------------------------------
    };             //        10    20    30    40    50    60    70

    if (offset_x == 0 && offset_y == 0)
        return 1.0;

    if (!enabled)
        return 1.0;

    // Calculate the 2D movement magnitude
    const float movement_magnitude = sqrtf((float)offset_x * offset_x + (float)offset_y * offset_y);

    if (movement_magnitude <= acceleration[0].value)
        return acceleration[0].factor;

    if (movement_magnitude >= acceleration[ACCEL_POINTS-1].value)
        return acceleration[ACCEL_POINTS-1].factor;

    const struct curve *lower = NULL;
    const struct curve *upper = NULL;

    for (int i = 0; i < ACCEL_POINTS-1; i++) {
        if (movement_magnitude < acceleration[i + 1].value) {
            lower = &acceleration[i];
            upper = &acceleration[i + 1];
            break;
        }
    }

    // Should never happen, but just in case
    if (lower == NULL || upper == NULL)
        return 1.0;

    const float interpolation_pos = (movement_magnitude - lower->value) /
                                  (upper->value - lower->value);

    return lower->factor + interpolation_pos * (upper->factor - lower->factor);
}

float calculate_mouse_acceleration_factor(int32_t offset_x, int32_t offset_y) {
    config_t config;
    config_snapshot(&global_state, &config);
    return mouse_acceleration_factor(offset_x, offset_y, config.enable_acceleration);
}

/* Published settings are validated, but also keep consumers safe when a bad
   runtime fixture or damaged RAM bypasses the publication boundary. */
static void normalize_screen_index(output_t *output) {
    if (output->screen_count < 1)
        output->screen_count = 1;
    if (output->screen_count > CONFIG_SCREEN_COUNT_MAX)
        output->screen_count = CONFIG_SCREEN_COUNT_MAX;
    if (output->screen_index < 1)
        output->screen_index = 1;
    if (output->screen_index > output->screen_count)
        output->screen_index = output->screen_count;
}

/* Keep descriptor/config extremes from overflowing float-to-int conversion.
   Ordinary mouse deltas retain their existing rounding and acceleration. */
static int scaled_mouse_offset(int32_t delta, float factor, int32_t speed) {
    double scaled = round(delta * factor * speed);
    if (scaled >= INT_MAX)
        return INT_MAX;
    if (scaled <= INT_MIN)
        return INT_MIN;
    return (int)scaled;
}

static int32_t canonical_mouse_axis(int32_t value) {
    if (value > INT16_MAX)
        return INT16_MAX;
    if (value < INT16_MIN)
        return INT16_MIN;
    return value;
}

/* Returns LEFT if need to jump left, RIGHT if right, NONE otherwise */
static enum screen_pos_e update_mouse_position(device_t *state, mouse_values_t *values,
                                              bool *wired) {
    uint8_t active_output = state->active_output;
    if (active_output >= NUM_SCREENS)
        return NONE;

    config_t config;
    config_snapshot(state, &config);
    output_t *current = &config.output[active_output];
    normalize_screen_index(current);
    uint8_t reduce_speed = 0;

    /* Check if we are configured to move slowly */
    if (state->mouse_zoom)
        reduce_speed = MOUSE_ZOOM_SCALING_FACTOR;

    /* Calculate movement */
    float acceleration_factor = mouse_acceleration_factor(values->move_x, values->move_y,
                                                          config.enable_acceleration);
    int offset_x = scaled_mouse_offset(values->move_x, acceleration_factor, current->speed_x >> reduce_speed);
    int offset_y = scaled_mouse_offset(values->move_y, acceleration_factor, current->speed_y >> reduce_speed);

    /* Reaching the last pixel isn't a crossing. Preserve the old strict
     * overshoot test, including the per-report threshold on wired edges. */
    int64_t next_x = (int64_t)state->pointer_x + offset_x;
    enum screen_pos_e switch_direction = NONE;
    if (offset_x && (next_x < MIN_SCREEN_COORD || next_x > MAX_SCREEN_COORD)) {
        switch_direction = next_x < MIN_SCREEN_COORD ? LEFT : RIGHT;
        *wired = wired_edge(current, switch_direction);
        if (*wired && next_x >= MIN_SCREEN_COORD - config.jump_threshold
            && next_x <= MAX_SCREEN_COORD + config.jump_threshold) {
            reject_edge(state, switch_direction, EDGE_REJECT_THRESHOLD);
            switch_direction = NONE;
        }
    }

    /* Update movement */
    state->pointer_x = move_and_keep_on_screen(state->pointer_x, offset_x);
    state->pointer_y = move_and_keep_on_screen(state->pointer_y, offset_y);

    /* Update buttons state */
    state->mouse_buttons = combined_mouse_buttons(state);

    return switch_direction;
}

/* If we are active output, queue packet to mouse queue, else send them through UART */
void output_mouse_report(mouse_report_t *report, device_t *state) {
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT) {
        queue_mouse_report(report, state);
    } else {
        enum packet_type_e type = state->peer_mouse_state_known
            ? MOUSE_SYNTHETIC_REPORT_MSG : MOUSE_REPORT_MSG;
        queue_packet((uint8_t *)report, type, MOUSE_REPORT_LENGTH);
    }
}

uint8_t combined_mouse_buttons(const device_t *state) {
    return state->local_mouse_buttons | state->peer_mouse_buttons;
}

static void refresh_local_mouse_buttons(hid_interface_t *changed, device_t *state) {
    uint8_t buttons = changed ? changed->mouse_buttons : 0;
    for (unsigned dev = 0; dev < MAX_DEVICES; dev++)
        for (unsigned itf = 0; itf < MAX_INTERFACES; itf++)
            buttons |= state->iface[dev][itf].mouse_buttons;
    state->local_mouse_buttons = buttons;
    state->mouse_buttons = combined_mouse_buttons(state);
}

static void publish_mouse_buttons(device_t *state, bool detached) {
    /* Older peers ignore this formerly zero padding byte. A set bit asks
       for raw motion on our output, including before and after a trip. */
    uint8_t data[] = {state->local_mouse_buttons, detached, state->pointer_return.route_here};
    if (detached)
        queue_packet_blocking(data, MOUSE_BUTTONS_SYNC_MSG, sizeof(data));
    else
        queue_packet(data, MOUSE_BUTTONS_SYNC_MSG, sizeof(data));
}

/* Also advertises source-report support to a peer. Old firmware ignores this
 * new message and continues receiving the original physical report format. */
void sync_mouse_buttons(device_t *state) {
    publish_mouse_buttons(state, false);
}

void mouse_interface_removed(hid_interface_t *iface, device_t *state) {
    uint8_t before = state->local_mouse_buttons;
    iface->mouse_buttons = 0;
    refresh_local_mouse_buttons(NULL, state);
    if (before == state->local_mouse_buttons)
        return;
    publish_mouse_buttons(state, true);
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT)
        pointer_return_input(state, 0, before);
    reconcile_mouse_releases(state);
}

/* Serialize producers, reset and pending-tail admission, never USB or waits.
 * Account for presses still waiting behind a busy endpoint: any repair must
 * follow those presses and precede a subsequent re-press. */
static bool append_mouse_locked(device_t *state, const mouse_report_t *report, bool repair) {
    if (!queue_try_add(&state->mouse_queue, report))
        return false;
    mouse_output_t *out = &state->mouse_output;
    if (!repair)
        out->wake_through = queue_get_level(&state->mouse_queue);
    bool relative = report->mode == RELATIVE;
    out->buttons[relative ? RELATIVE : ABSOLUTE] = report->buttons;
    if (!relative) {
        out->absolute_x = report->x;
        out->absolute_y = report->y;
    }
    return true;
}

static bool flush_mouse_releases_locked(device_t *state) {
    mouse_output_t *out = &state->mouse_output;
    if (!out->pending_up)
        return true;
    for (uint8_t mode = ABSOLUTE; mode <= RELATIVE; mode++) {
        if (!(out->buttons[mode] & out->pending_up))
            continue;
        /* Clear only bits already held on this interface. Never replay a
           delta, a scroll, or an absolute position from the other Pico. */
        mouse_report_t release = {
            .buttons = out->buttons[mode] & ~out->pending_up,
            .x = mode == ABSOLUTE ? out->absolute_x : 0,
            .y = mode == ABSOLUTE ? out->absolute_y : 0,
            .mode = mode,
        };
        if (!append_mouse_locked(state, &release, true))
            return false;
    }
    out->pending_up = 0;
    return true;
}

static void reconcile_mouse_locked(device_t *state) {
    mouse_output_t *out = &state->mouse_output;
    uint8_t held = CURRENT_BOARD_IS_ACTIVE_OUTPUT ? combined_mouse_buttons(state) : 0;
    out->pending_up |= (out->buttons[ABSOLUTE] | out->buttons[RELATIVE]) & ~held;
    flush_mouse_releases_locked(state);
}

void reconcile_mouse_releases(device_t *state) {
    firmware_update_lock();
    if (state->tud_connected)
        reconcile_mouse_locked(state);
    firmware_update_unlock();
}

static bool queue_focus_release(device_t *state, const mouse_report_t *report, uint32_t generation) {
    uint64_t started = time_us_64();
    for (;;) {
        firmware_update_lock();
        if (!state->tud_connected || generation != state->mouse_output.generation) {
            firmware_update_unlock();
            return false;
        }
        if (flush_mouse_releases_locked(state) && append_mouse_locked(state, report, false)) {
            firmware_update_unlock();
            return true;
        }
        if (time_us_64() - started >= MOUSE_CRITICAL_QUEUE_TIMEOUT_US) {
            /* Do not race a serial maintenance transaction's bounded drain.
             * Ordinary queue-timeout behavior is unchanged outside it. */
            if (!state->maintenance_reserved)
                state->reboot_requested = true;
            firmware_update_unlock();
            return false;
        }
        firmware_update_unlock();
        tight_loop_contents();
    }
}

/* A focus change ends a drag on both HID interfaces of the old host. Physical
 * source masks remain authoritative for subsequent input on the new host. */
void release_mouse_host_buttons(device_t *state) {
    if (!combined_mouse_buttons(state))
        return;
    mouse_report_t absolute = {.x = state->pointer_x, .y = state->pointer_y, .mode = ABSOLUTE};
    mouse_report_t relative = {.mode = RELATIVE};
    firmware_update_lock();
    uint32_t generation = state->mouse_output.generation;
    firmware_update_unlock();
    if (queue_focus_release(state, &absolute, generation))
        queue_focus_release(state, &relative, generation);
}

/* Physical reports carry only this Pico's source state across UART. Synthetic
 * parking/desktop reports retain the original exact-output message semantics. */
static void output_source_mouse_report(mouse_report_t *report, device_t *state) {
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT) {
        report->buttons = combined_mouse_buttons(state);
        queue_mouse_report(report, state);
    } else {
        enum packet_type_e type = state->peer_mouse_state_known
            ? MOUSE_SOURCE_REPORT_MSG : MOUSE_REPORT_MSG;
        queue_packet((uint8_t *)report, type, MOUSE_REPORT_LENGTH);
    }
}

/* Calculate and return Y coordinate when moving from screen out_from to screen out_to */
static bool usable_border(const border_size_t *border) {
    return border->top >= MIN_SCREEN_COORD && border->top < border->bottom
        && border->bottom <= MAX_SCREEN_COORD;
}

static int16_t scale_y_with_config(int screen_from, int screen_to, int pointer_y,
                                  const config_t *config) {
    int32_t y = move_and_keep_on_screen(pointer_y, 0);
    if (screen_from < 0 || screen_from >= NUM_SCREENS
        || screen_to < 0 || screen_to >= NUM_SCREENS)
        return y;

    const output_t *from = &config->output[screen_from];
    const output_t *to = &config->output[screen_to];
    if (!usable_border(&from->border) || !usable_border(&to->border))
        return y;

    int size_to   = to->border.bottom - to->border.top;
    int size_from = from->border.bottom - from->border.top;

    /* If sizes match, there is nothing to do */
    if (size_from == size_to)
        return y;

    /* Moving from smaller ==> bigger screen
       y_a = top + (((bottom - top) * y_b) / HEIGHT) */

    if (size_from > size_to) {
        return to->border.top + (((int64_t)size_to * y) / MAX_SCREEN_COORD);
    }

    /* Moving from bigger ==> smaller screen
       y_b = ((y_a - top) * HEIGHT) / (bottom - top) */

    if (y < from->border.top)
        return MIN_SCREEN_COORD;

    if (y > from->border.bottom)
        return MAX_SCREEN_COORD;

    return ((int64_t)(y - from->border.top) * MAX_SCREEN_COORD) / size_from;
}

int16_t scale_y_coordinate(int screen_from, int screen_to, device_t *state) {
    config_t config;
    config_snapshot(state, &config);
    return scale_y_with_config(screen_from, screen_to, state->pointer_y, &config);
}

static void switch_to_another_pc(device_t *state, const config_t *config,
                                 uint8_t output_from, uint8_t output_to, int direction) {
    if (output_from >= NUM_SCREENS || output_to >= NUM_SCREENS
        || (direction != LEFT && direction != RIGHT))
        return;

    uint8_t mouse_park_pos = config->output[output_from].mouse_park_pos;
    int16_t next_y = scale_y_with_config(output_from, output_to, state->pointer_y, config);

    int16_t mouse_y = (mouse_park_pos == 0) ? MIN_SCREEN_COORD : /* Top */
                      (mouse_park_pos == 1) ? MAX_SCREEN_COORD : /* Bottom */
                                               state->pointer_y;  /* Previous */

    mouse_report_t hidden_pointer = {.y = mouse_y, .x = MAX_SCREEN_COORD};

    output_mouse_report(&hidden_pointer, state);
    set_active_output(state, output_to);
    state->pointer_x = (direction == LEFT) ? MAX_SCREEN_COORD : MIN_SCREEN_COORD;
    state->pointer_y = next_y;

    /* Tell the other board where the cursor actually ended up. There is only one
       cursor but each board tracks it separately, and a pointing device may well be
       attached to the other board (e.g. a keyboard with an integrated trackball).
       This also overwrites the parking coordinates the hidden_pointer report above
       just left there, which would otherwise be picked up as a real cursor position. */
    sync_pointer_position(state);
}

/* Send our current cursor position to the other board so both agree where it is */
void sync_pointer_position(device_t *state) {
    uart_packet_t packet = {
        .type = POINTER_SYNC_MSG,
        .data16 = {
            [0] = (uint16_t)state->pointer_x,
            [1] = (uint16_t)state->pointer_y,
        },
    };

    queue_try_add(&state->uart_tx_queue, &packet);
}

void switch_virtual_desktop_macos(device_t *state, int direction) {
    /*
     * Fix for MACOS: Before sending new absolute report setting X to 0:
     * 1. Move the cursor to the edge of the screen directly in the middle to handle screens
     *    of different heights
     * 2. Send relative mouse movement one or two pixels in the direction of movement to get
     *    the cursor onto the next screen
     */
    mouse_report_t edge_position = {
        .x = (direction == LEFT) ? MIN_SCREEN_COORD : MAX_SCREEN_COORD,
        .y = MAX_SCREEN_COORD / 2,
        .mode = ABSOLUTE,
        .buttons = state->mouse_buttons,
    };

    uint16_t move = (direction == LEFT) ? -MACOS_SWITCH_MOVE_X : MACOS_SWITCH_MOVE_X;
    mouse_report_t move_relative_one = {
        .x = move,
        .mode = RELATIVE,
        /* Force buttons to 0 for relative movement to avoid duplicating the button 
           press state, which would leave the relative HID mouse permanently stuck 
           down if the user is dragging an item while switching desktops. */
        .buttons = 0,
    };

    output_mouse_report(&edge_position, state);

    /* Once doesn't seem reliable enough, do it a few times */
    for (int i = 0; i < MACOS_SWITCH_MOVE_COUNT; i++)
        output_mouse_report(&move_relative_one, state);
}

static void switch_virtual_desktop(device_t *state, uint8_t output_index,
                                    const output_t *output, uint32_t new_index, int direction) {
    if (output_index >= NUM_SCREENS || (direction != LEFT && direction != RIGHT))
        return;

    /* The count may have changed since the switching decision. The setter
       clamps under the publication lock; no HID/queue operation holds it. */
    config_set_screen_index(state, output_index, new_index);
    config_t current;
    config_snapshot(state, &current);
    normalize_screen_index(&current.output[output_index]);
    new_index = current.output[output_index].screen_index;

    switch (output->os) {
        case MACOS:
            switch_virtual_desktop_macos(state, direction);
            break;

        case WINDOWS:
            /* TODO: Switch to relative-only if index > 1, but keep tabs to switch back */
            state->relative_mouse = (new_index > 1);
            break;

        case LINUX:
        case ANDROID:
        case OTHER:
            /* Linux should treat all desktops as a single virtual screen, so you should leave
            screen_count at 1 and it should just work */
            break;
    }

    state->pointer_x       = (direction == RIGHT) ? MIN_SCREEN_COORD : MAX_SCREEN_COORD;
}

/*                               BORDER
                                   |
       .---------.    .---------.  |  .---------.    .---------.    .---------.
      ||    B2   ||  ||    B1   || | ||    A1   ||  ||    A2   ||  ||    A3   ||   (output, index)
      ||  extra  ||  ||   main  || | ||   main  ||  ||  extra  ||  ||  extra  ||   (main or extra)
       '---------'    '---------'  |  '---------'    '---------'    '---------'
          )___(          )___(     |     )___(          )___(          )___(
*/
void do_screen_switch(device_t *state, int direction) {
    uint8_t active_output = state->active_output;
    if (active_output >= NUM_SCREENS || (direction != LEFT && direction != RIGHT))
        return;

    config_t config;
    config_snapshot(state, &config);
    output_t *output = &config.output[active_output];
    if (output->pos != LEFT && output->pos != RIGHT)
        return;
    normalize_screen_index(output);

    /* Zoom assist uses relative reports so macOS can keep panning a zoomed
       viewport at the physical screen edge. Pointer-based switching must stay
       disabled until the user deliberately zooms all the way back out. */
    edge_reject_reason_t reason = 0;
    if (state->switch_lock)
        reason = EDGE_REJECT_SWITCH_LOCK;
    else if (state->gaming_mode)
        reason = EDGE_REJECT_GAMING;
    else if (state->pointer_return.active)
        reason = EDGE_REJECT_POINTER_RETURN;
    else if (zoom_assist_is_active(state)) {
        if (state->zoom_activation_pending[active_output])
            reason = EDGE_REJECT_ZOOM_PENDING;
        else if (state->zoom_assist[active_output].exit_pending)
            reason = EDGE_REJECT_ZOOM_QUIET;
        else
            reason = EDGE_REJECT_ZOOM;
    }
    if (reason) {
        if (wired_edge(output, direction))
            reject_edge(state, direction, reason);
        return;
    }

    /* We want to jump in the direction of the other computer */
    if (output->pos != direction) {
        if (output->screen_index == 1) { /* We are at the border -> switch outputs */
            /* No switching allowed if mouse button is held. Should only apply to the border! */
            if (state->mouse_buttons) {
                reject_edge(state, direction, EDGE_REJECT_BUTTONS);
                return;
            }

            switch_to_another_pc(state, &config, active_output, 1 - active_output, direction);
        }
        /* If here, this output has multiple desktops and we are not on the main one */
        else
            switch_virtual_desktop(state, active_output, output, output->screen_index - 1, direction);
    }

    /* We want to jump away from the other computer, only possible if there is another screen to jump to */
    else if (output->screen_index < output->screen_count)
        switch_virtual_desktop(state, active_output, output, output->screen_index + 1, direction);
}

static inline bool extract_value(bool uses_id, int32_t *dst, report_val_t *src, uint8_t *raw_report, int len) {
    /* If HID Report ID is used, the report is prefixed by the report ID so we have to move by 1 byte */
    if (uses_id) {
        if (len <= 0 || *raw_report++ != src->report_id)
            return false;
        len--;
    }

    *dst = get_report_value(raw_report, len, src);
    return true;
}

void extract_report_values(uint8_t *raw_report, int len, device_t *state, mouse_values_t *values, hid_interface_t *iface) {
    /* Interpret values depending on the current protocol used. */
    if (iface->protocol == HID_PROTOCOL_BOOT) {
        /* USB boot mouse guarantees only buttons, X and Y. Wheels are common
           extensions, but reading them from a three-byte transfer is invalid. */
        if (!raw_report || len < 3)
            return;
        values->buttons = raw_report[0];
        values->move_x  = (int8_t)raw_report[1];
        values->move_y  = (int8_t)raw_report[2];
        values->wheel   = len > 3 ? (int8_t)raw_report[3] : 0;
        values->pan     = len > 4 ? (int8_t)raw_report[4] : 0;
        return;
    }
    mouse_t *mouse = &iface->mouse;
    bool uses_id = iface->uses_report_id;

    extract_value(uses_id, &values->move_x, &mouse->move_x, raw_report, len);
    extract_value(uses_id, &values->move_y, &mouse->move_y, raw_report, len);
    extract_value(uses_id, &values->wheel, &mouse->wheel, raw_report, len);
    extract_value(uses_id, &values->pan, &mouse->pan, raw_report, len);

    if (!mouse->buttons.size || !extract_value(uses_id, &values->buttons, &mouse->buttons, raw_report, len)) {
        values->buttons = iface->mouse_buttons;
    }
}

mouse_report_t create_mouse_report(device_t *state, mouse_values_t *values) {
    mouse_report_t mouse_report = {
        .buttons = values->buttons,
        .x       = state->pointer_x,
        .y       = state->pointer_y,
        .wheel   = values->wheel,
        .pan     = values->pan,
        .mode    = ABSOLUTE,
    };

    /* Workaround for Windows multiple desktops, gaming mode, and inferred
       macOS zoom assist. */
    if (mouse_uses_relative_mode(state)) {
        mouse_report.x = values->move_x;
        mouse_report.y = values->move_y;
        mouse_report.mode = RELATIVE;
    }

    return mouse_report;
}

/* A partial transfer is neither a zero-motion report nor a button release.
   Validate all fields belonging to this ID before changing state/activity. */
static bool mouse_report_complete(const uint8_t *raw_report, int len, const hid_interface_t *iface) {
    if (!raw_report || len <= 0)
        return false;
    if (iface->protocol == HID_PROTOCOL_BOOT)
        return len >= 3;
    int payload_len = len - iface->uses_report_id;
    if (payload_len <= 0)
        return false;
    const mouse_t *mouse = &iface->mouse;
    const report_val_t *fields[] = {&mouse->buttons, &mouse->move_x, &mouse->move_y,
                                   &mouse->wheel, &mouse->pan};
    bool found = false;
    for (unsigned i = 0; i < ARRAY_SIZE(fields); i++) {
        const report_val_t *field = fields[i];
        if (!field->size || (iface->uses_report_id && field->report_id != raw_report[0]))
            continue;
        if (field->size > 32 || (uint32_t)field->offset + field->size > (uint64_t)payload_len * 8)
            return false;
        found = true;
    }
    return found;
}

static void route_mouse_values(device_t *state, mouse_values_t values, uint8_t previous_buttons);

/* When opted in, keep integration, handoff and return on one Pico. The
 * trackball is normally on B and the Mac reporting its real cursor is on A.
 * No mode-change packet has to race the next report in the other direction. */
void handle_mouse_delta_msg(uart_packet_t *packet, device_t *state) {
    mouse_report_t motion;
    memcpy(&motion, packet->data, sizeof(motion));
    if (motion.mode != RELATIVE || (!motion.x && !motion.y))
        return;
    uint8_t before = combined_mouse_buttons(state);
    if (state->peer_mouse_buttons != motion.buttons)
        clipboard_remote_input(state);
    state->peer_mouse_buttons = motion.buttons;
    state->mouse_buttons = combined_mouse_buttons(state);
    if (!CURRENT_BOARD_IS_ACTIVE_OUTPUT)
        return;
    record_remote_activity(state, BOARD_ROLE);
    mouse_values_t values = {.move_x = motion.x, .move_y = motion.y,
        .wheel = motion.wheel, .pan = motion.pan, .buttons = motion.buttons};
    route_mouse_values(state, values, before);
}

void process_mouse_report(uint8_t *raw_report, int len, uint8_t itf, hid_interface_t *iface) {
    mouse_values_t values = {0};
    device_t *state = &global_state;

    if (state->active_output >= NUM_SCREENS || !mouse_report_complete(raw_report, len, iface))
        return;

    /* Interpret the mouse HID report, extract and save values we need. */
    extract_report_values(raw_report, len, state, &values, iface);

    /* Compare the real interface before aggregation: a second held mouse can
     * hide another device's button edge in the combined button mask. */
    clipboard_mouse_buttons(iface, iface->mouse_buttons, (uint8_t)values.buttons, state);

    /* The output protocol carries signed 16-bit motion; saturate wider HID
       fields once so local and forwarded relative reports cannot wrap. */
    values.move_x = canonical_mouse_axis(values.move_x);
    values.move_y = canonical_mouse_axis(values.move_y);

    /* DeskHop's device and UART mouse reports carry an int8 wheel. Clamp a
       wider source field once so local and forwarded inference see identical
       magnitudes and can never disagree about direction through truncation. */
    values.wheel = zoom_canonicalize_wheel(values.wheel);

    /* If nothing changed, don't send a report. This prevents composite keyboards
       (e.g. QMK) that expose a mouse HID interface from generating spurious
       absolute position reports when they send zero-movement mouse reports during
       keyboard events. */
    if (values.move_x == 0 && values.move_y == 0 &&
        values.wheel == 0 && values.pan == 0 &&
        values.buttons == iface->mouse_buttons) {
        return;
    }

    uint8_t previous_buttons = combined_mouse_buttons(state);
    uint8_t previous_local = state->local_mouse_buttons;
    iface->mouse_buttons = (uint8_t)values.buttons;
    refresh_local_mouse_buttons(iface, state);
    values.buttons = state->local_mouse_buttons;
    /* An inactive source sends its state with the routed physical report.
     * The active source must mirror its own holds for future output switches. */
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT && previous_local != state->local_mouse_buttons)
        sync_mouse_buttons(state);

    record_led_input(state);
    record_local_activity(state, state->active_output);

    if (!CURRENT_BOARD_IS_ACTIVE_OUTPUT && state->pointer_return.peer_routes
        && (values.move_x || values.move_y)) {
        mouse_report_t motion = {.buttons = values.buttons, .mode = RELATIVE,
            .x = values.move_x, .y = values.move_y, .wheel = values.wheel, .pan = values.pan};
        queue_packet((uint8_t *)&motion, MOUSE_DELTA_MSG, sizeof(motion));
        return;
    }
    route_mouse_values(state, values, previous_buttons);
}

static void route_mouse_values(device_t *state, mouse_values_t values, uint8_t previous_buttons) {
    /* Command-scroll is macOS's built-in accessibility zoom gesture. Observe
       it before constructing this mouse report so the activating wheel event
       itself is emitted through the relative helper interface. */
    bool zoom_scroll = is_macos_zoom_scroll(state, values.wheel);
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT)
        observe_zoom_scroll(state, values.wheel);
    else if (zoom_scroll)
        state->zoom_activation_pending[state->active_output] = true;

    bool position_changed = values.move_x != 0 || values.move_y != 0;
    bool recovering = false;
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT) {
        /* A scroll with incidental rightward motion is not an edge push. */
        bool scrolling_right = values.move_x > 0 && (values.wheel || values.pan);
        recovering = pointer_return_input(state, scrolling_right ? 0 : values.move_x, previous_buttons);
    }

    /* Calculate and update mouse pointer movement. */
    uint16_t before_x = state->pointer_x;
    bool wired = false;
    enum screen_pos_e switch_direction = update_mouse_position(state, &values, &wired);
    if (edge_trace_armed() && CURRENT_BOARD_IS_ACTIVE_OUTPUT) {
        uint8_t flags = (previous_buttons || state->mouse_buttons ? EDGE_BUTTON : 0)
                      | (values.wheel || values.pan ? EDGE_SCROLL : 0);
        if (edge_trace_record(values.move_x, values.move_y, before_x,
                              state->pointer_x, state->pointer_y, flags,
                              switch_direction == RIGHT && !state->mouse_buttons,
                              time_us_64())) {
            if (wired && switch_direction != NONE)
                reject_edge(state, switch_direction, EDGE_REJECT_CALIBRATION);
            switch_direction = NONE;
        }
    }

    if (!CURRENT_BOARD_IS_ACTIVE_OUTPUT && !position_changed) {
        /* Buttons and wheels do not carry a position. Let the active board attach
           its authoritative coordinates instead of forwarding our cached copy. */
        mouse_nonmotion_report_t report = {
            .buttons = values.buttons,
            .wheel   = values.wheel,
            .pan     = values.pan,
            .mode    = mouse_uses_relative_mode(state) ? RELATIVE : ABSOLUTE,
        };
        queue_packet((uint8_t *)&report, MOUSE_NONMOTION_MSG, sizeof(report));
    } else {
        /* Create the report for the output PC based on the updated values */
        mouse_report_t report = create_mouse_report(state, &values);

        /* A remote mouse may initiate zoom assist before the owner's state
           mirror makes the round trip. Preserve the raw deltas in that first
           combined Command-scroll report instead of forwarding absolute x/y. */
        if (zoom_scroll) {
            report.x = values.move_x;
            report.y = values.move_y;
            report.mode = RELATIVE;
        }

        /* Move the mouse, depending where the output is supposed to go */
        output_source_mouse_report(&report, state);
    }

    /* There is one cursor, but each board tracks its position separately. Absolute
       reports forwarded to the active board already carry our coordinates. Relative
       reports carry only deltas, so a separately attached keyboard/mouse button on
       that board would otherwise reuse stale absolute coordinates and make the cursor
       jump after zoom assist exits. Mirror the logical position in both cases. */
    if (CURRENT_BOARD_IS_ACTIVE_OUTPUT
        || (position_changed && (mouse_uses_relative_mode(state) || zoom_scroll)))
        sync_pointer_position(state);

    /* We use the mouse to switch outputs, if switch_direction is LEFT or RIGHT */
    /* On the first forwarded Command-scroll event, the active-output Pico has
       not mirrored the newly active state back yet. Suppress a coincident edge
       crossing locally so that first zoom gesture cannot hop computers. */
    if (switch_direction == NONE)
        return;
    if (zoom_scroll || recovering) {
        if (wired)
            reject_edge(state, switch_direction,
                        zoom_scroll ? EDGE_REJECT_ZOOM_SCROLL : EDGE_REJECT_RECOVERY);
    } else {
        do_screen_switch(state, switch_direction);
    }
}

/* ==================================================== *
 * Mouse Queue Section
 * ==================================================== */

void process_mouse_queue_task(device_t *state) {
    mouse_report_t report = {0};

    /* We need to be connected to the host to send messages */
    if (!state->tud_connected)
        return;

    /* Peek first, if there is anything there... */
    if (!queue_try_peek(&state->mouse_queue, &report))
        return;

    /* A repair alone must not wake a sleeping host. A real report waiting
       behind it still can, without reordering the two. */
    if (tud_suspended()) {
        firmware_update_lock();
        bool wake = state->mouse_output.wake_through != 0;
        firmware_update_unlock();
        if (wake)
            tud_remote_wakeup();
        return;
    }

    /* Absolute and relative reports use separate HID interfaces. Check the
       interface this queued report will actually use. */
    uint8_t instance = report.mode == RELATIVE ? ITF_NUM_HID_REL_M : ITF_NUM_HID;
    if (!tud_hid_n_ready(instance))
        return;

    /* Try sending it to the host, if it's successful */
    bool succeeded
        = tud_mouse_report(report.mode, report.buttons, report.x, report.y, report.wheel, report.pan);

    /* ... then we can remove it from the queue */
    if (succeeded) {
        firmware_update_lock();
        if (queue_try_remove(&state->mouse_queue, &report) && state->mouse_output.wake_through)
            state->mouse_output.wake_through--;
        flush_mouse_releases_locked(state);
        firmware_update_unlock();
    }
}

void queue_mouse_report(mouse_report_t *report, device_t *state) {
    firmware_update_lock();
    if (state->tud_connected) {
        /* Motion can be dropped on overflow. Preserve any release even if
           its physical report was dropped or used the other HID interface. */
        if (flush_mouse_releases_locked(state))
            append_mouse_locked(state, report, false);
        reconcile_mouse_locked(state);
    }
    firmware_update_unlock();
}

void mouse_host_reset(device_t *state) {
    firmware_update_lock();
    mouse_report_t discarded;
    while (queue_try_remove(&state->mouse_queue, &discarded)) {}
    state->mouse_output = (mouse_output_t){.generation = state->mouse_output.generation + 1};
    firmware_update_unlock();
}
