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

/* ==================================================== *
 * ========== Update pico and keyboard LEDs  ========== *
 * ==================================================== */

void set_keyboard_leds(uint8_t requested_led_state, device_t *state) {
    static uint8_t new_led_value;

    if (BOARD_ROLE >= NUM_SCREENS)
        return;

    new_led_value = requested_led_state;
    if (state->keyboard_connected) {
        if(tuh_hid_set_report(state->kbd_dev_addr,
                              state->kbd_instance,
                              0,
                              HID_REPORT_TYPE_OUTPUT,
                              &new_led_value,
                              sizeof(uint8_t)))

            state->keyboard_leds_actual[BOARD_ROLE] = requested_led_state;
    }
}

static uint8_t active_keyboard_leds(device_t *state) {
    uint8_t active_output = state->active_output;
    if (active_output >= NUM_SCREENS)
        return 0;

    config_t config;
    config_snapshot(state, &config);
    uint8_t leds = state->keyboard_leds_desired[active_output];

    if (config.kbd_led_as_indicator) {
        leds &= ~KEYBOARD_LED_CAPSLOCK;

        if (active_output == OUTPUT_B)
            leds |= KEYBOARD_LED_CAPSLOCK;
    }

    return leds;
}

/* Called under the firmware lock. The updater owns GP25 until it finishes
 * or abandons the transfer; the normal 30 Hz refresh must leave its pulses alone. */
static void restore_onboard_led_locked(device_t *state) {
    if (!state->fw.upgrade_in_progress && !state->reboot_requested && !state->blinks_left)
        gpio_put(GPIO_LED_PIN, state->active_output == BOARD_ROLE && !state->onboard_led_idle);
}

void restore_leds(device_t *state) {
    firmware_update_lock();
    restore_onboard_led_locked(state);
    firmware_update_unlock();

    /* Light up appropriate keyboard leds (if it's connected locally) */
    if (state->keyboard_connected) {
        uint8_t leds = active_keyboard_leds(state);
        set_keyboard_leds(leds, state);
    }
}

uint8_t toggle_led(void) {
    uint8_t new_led_state = gpio_get(GPIO_LED_PIN) ^ 1;
    gpio_put(GPIO_LED_PIN, new_led_state);

    return new_led_state;
}

void blink_led(device_t *state) {
    /* Both WebHID (core 0) and physical input (core 1) can request a blink. */
    firmware_update_lock();
    state->blinks_left     = 5;
    state->last_led_change = time_us_32();
    firmware_update_unlock();
}

void led_sync_task(device_t *state) {
    if (BOARD_ROLE >= NUM_SCREENS)
        return;

    /* The 64-bit input clocks belong to core 1. Publish just the idle
     * decision for focus changes and host LED reports arriving on either core. */
    bool idle = led_idle_timed_out(state, time_us_64());
    if (!firmware_update_try_lock())
        return;
    state->onboard_led_idle = idle;
    restore_onboard_led_locked(state);
    bool blinking = state->blinks_left != 0;
    firmware_update_unlock();
    if (blinking)
        return;

    /* Check if keyboard LEDs need to be updated */
    if (state->keyboard_connected) {
        uint8_t desired_leds = active_keyboard_leds(state);

        if (state->keyboard_leds_actual[BOARD_ROLE] != desired_leds)
            set_keyboard_leds(desired_leds, state);
    }
}

void led_blinking_task(device_t *state) {
    const int blink_interval_us = 80000; /* 80 ms off, 80 ms on */
    if (!firmware_update_try_lock())
        return;
    /* A user-requested reboot still acknowledges the final hotkey tap. */
    if (state->fw.upgrade_in_progress)
        state->blinks_left = 0;
    uint32_t now = time_us_32();
    if (!state->blinks_left || now - state->last_led_change < blink_interval_us) {
        firmware_update_unlock();
        return;
    }

    uint8_t leds = toggle_led() * 0x07; /* Numlock, capslock, scrollock */
    bool finished = --state->blinks_left == 0;
    state->last_led_change = now;
    firmware_update_unlock();

    if (state->keyboard_connected)
        set_keyboard_leds(leds, state);
    if (finished)
        restore_leds(state);
}
