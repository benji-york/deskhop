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
#include "console.h"
#include "clipboard.h"
#include "ram_clear.h"
#include "diagnostic_peer.h"
#include "diagnostic_crash.h"
#include "test_rig.h"

_Static_assert(ACTIVITY_OUTPUT_COUNT == NUM_SCREENS,
               "activity synchronization must cover every DeskHop output");

void task_scheduler(device_t *state, task_t *task) {
    uint64_t current_time = time_us_64();

    if (current_time < task->next_run)
        return;

    task->next_run = current_time + task->frequency;
    diagnostic_crash_task((uint32_t)(uintptr_t)task->exec, CRASH_TASK_ENTER);
    task->exec(state);
    diagnostic_crash_phase(CRASH_TASK_EXIT);
}

/* ================================================== *
 * ==============  Watchdog Functions  ============== *
 * ================================================== */

void kick_watchdog_task(device_t *state) {
    /* Read the timer AFTER duplicating the core1 timestamp,
       so it doesn't get updated in the meantime. */
    uint32_t core1_last_loop_pass = state->core1_last_loop_pass;
    uint32_t current_time         = time_us_32();

    /* If a reboot is requested, we'll stop updating watchdog */
    if (state->reboot_requested)
        return;
    if (failsafe_expired(time_us_64())) {
        diagnostic_crash_latch(CRASH_DEADLINE);
        return;
    }

    /* If core1 stops updating the timestamp, we'll stop kicking the watchog and reboot */
    if ((uint32_t)(current_time - core1_last_loop_pass) < CORE1_HANG_TIMEOUT_US) {
        diagnostic_crash_resumed();
        watchdog_update();
    } else
        diagnostic_crash_latch(CRASH_CORE1_STALE);
}

/* ================================================== *
 * ===============  USB Device / Host  ============== *
 * ================================================== */

void usb_device_task(device_t *state) {
    tud_task();
}

void diagnostic_console_task(device_t *state) {
    clipboard_task(state);
    diagnostic_runtime_checkpoint(0);
#if DH_CONSOLE && CFG_TUD_CDC
    console_task(time_us_64());
#endif
}

void diagnostic_peer_status_task(device_t *state) {
    (void)state;
    diagnostic_runtime_checkpoint(1);
    diagnostic_peer_task(time_us_64());
}

void usb_host_task(device_t *state) {
    if (tuh_inited())
        tuh_task();
}

/* Record real input at its physical source. The separate direct timestamp is
   authoritative for this Pico and is the only activity we broadcast, which
   prevents timestamps from echoing back and becoming artificially newer. */
void record_local_activity(device_t *state, uint8_t output) {
    if (output >= NUM_SCREENS)
        return;

    uint64_t now = time_us_64();
    state->last_activity[output] = now;
    state->direct_activity[output] = now;
    state->direct_activity_valid |= (1u << output);
}

/* A routed HID report is proof of peer-originated activity. Keep it out of the
   direct array so the next activity packet never rebroadcasts it. */
void record_remote_activity(device_t *state, uint8_t output) {
    if (output >= NUM_SCREENS)
        return;

    uint64_t now = time_us_64();
    state->last_activity[output] = now;
    state->peer_activity[output] = now;
    state->peer_activity_valid |= (1u << output);
}

static void sync_activity(device_t *state) {
    uint64_t now = time_us_64();
    uart_packet_t packet = {.type = ACTIVITY_MSG};

    for (uint8_t output = 0; output < NUM_SCREENS; output++) {
        uint8_t mask = 1u << output;
        packet.data32[output] = activity_age_seconds(
            now, state->direct_activity[output], state->direct_activity_valid & mask);
    }

    /* This repeats every second, so a full queue or a corrupt UART packet only
       delays convergence; it cannot permanently lose the activity update. */
    queue_try_add(&state->uart_tx_queue, &packet);
}

/* Only core 1 observes physical input and peer ages. Age zero at boot is
   the start of the local grace period, never a reason to wake the peer. */
bool led_idle_timed_out(const device_t *state, uint64_t now) {
    uint64_t latest = state->led_input_local > state->led_input_peer
        ? state->led_input_local : state->led_input_peer;
    return screensaver_system_idle_timed_out(now, latest, LED_IDLE_TIMEOUT_SEC);
}

static void sync_led_input(device_t *state, uint64_t now) {
    if (!state->led_input_seen || now < state->led_input_local
        || screensaver_system_idle_timed_out(now, state->led_input_local, LED_IDLE_TIMEOUT_SEC))
        return;
    if (queue_get_level(&state->uart_tx_queue) >= UART_QUEUE_LENGTH / 2)
        return;  // Give HID and control traffic room. The next heartbeat retries.

    uart_packet_t packet = {.type = UART_TX_LED_TIMESTAMP};
    /* Copy the timestamp across cores in the queue. TX converts it to an
       age at dispatch so time spent under backpressure never looks fresh. */
    memcpy(packet.data, &state->led_input_local, sizeof(state->led_input_local));
    queue_try_add(&state->uart_tx_queue, &packet);
}

void record_led_input(device_t *state) {
    uint64_t now = time_us_64();
    bool was_quiet = screensaver_system_idle_timed_out(now, state->led_input_local, LED_IDLE_TIMEOUT_SEC);
    state->led_input_local = now;
    state->led_input_seen = true;
    /* Expedite the first edge after a blanking interval. The heartbeat
       repairs a lost packet and covers a recently restarted sender. */
    if (was_quiet)
        sync_led_input(state, now);
}

void handle_led_activity_msg(uart_packet_t *packet, device_t *state) {
    uint64_t age_us;
    memcpy(&age_us, packet->data, sizeof(age_us));
    if (age_us < LED_IDLE_TIMEOUT_US)
        activity_merge_age_us(time_us_64(), age_us, &state->led_input_peer);
}

mouse_report_t *screensaver_pong(device_t *state) {
    static mouse_report_t report = {0};
    static int dx = 20, dy = 25;

    /* Check if we are bouncing off the walls and reverse direction in that case. */
    if (report.x + dx < MIN_SCREEN_COORD || report.x + dx > MAX_SCREEN_COORD)
        dx = -dx;

    if (report.y + dy < MIN_SCREEN_COORD || report.y + dy > MAX_SCREEN_COORD)
        dy = -dy;

    report.x += dx;
    report.y += dy;

    return &report;
}

mouse_report_t *screensaver_jitter(device_t *state) {
    static mouse_report_t report = {
        .y = JITTER_DISTANCE,
        .mode = RELATIVE,
    };
    report.y = -report.y;

    return &report;
}

/* Keep both policies on core 1, where real input timestamps are recorded. */
static uint8_t screensaver_mode(const device_t *state) {
    screensaver_t screensaver;
    uint32_t system_timeout_sec;
    if (!screensaver_snapshot(state, &screensaver, &system_timeout_sec))
        return DISABLED;

    uint64_t now = time_us_64();
    uint64_t last_activity = state->last_activity[BOARD_ROLE];
    uint64_t inactivity_period = now >= last_activity ? now - last_activity : 0;

    if (screensaver.mode == DISABLED || screensaver.mode > MAX_SS_VAL)
        return DISABLED;

    /* During a handoff, real input may go to the other Mac. Protect the
       local display immediately, even during continuous typing or movement.
       Keep the configured maximum relative to the original idle threshold. */
    if (inactivity_period < screensaver.idle_time_us) {
        if (!state->pointer_return.active)
            return DISABLED;
    } else if (screensaver.max_time_us
               && inactivity_period - screensaver.idle_time_us > screensaver.max_time_us) {
        return DISABLED;
    }

    /* If we're the selected output and we can only run on inactive output, nothing to do here. */
    if (screensaver.only_if_inactive && CURRENT_BOARD_IS_ACTIVE_OUTPUT)
        return DISABLED;

    /* Keep both computers awake while either is genuinely in use, but stop all
       synthetic motion after the configured system-wide idle period. */
    if (screensaver_system_idle_timed_out(
            now,
            activity_latest_timestamp(state->direct_activity,
                                      state->direct_activity_valid,
                                      state->peer_activity,
                                      state->peer_activity_valid),
            system_timeout_sec))
        return DISABLED;

    return screensaver.mode;
}

void screensaver_task(device_t *state) {
    const uint32_t delays[] = {
        0,        /* DISABLED, unused index 0 */
        5000,     /* PONG, move mouse every 5 ms for a high framerate */
        10000000, /* JITTER, once every 10 sec is more than enough */
    };
    static uint32_t last_pointer_move = 0;
    uint8_t mode = screensaver_mode(state);
    if (state->pointer_return.active) {
        /* Publish only a decision to the serial worker. Never inject mouse
           movement or a button release into a Universal Control session. */
        bool keep_awake = mode != DISABLED && tud_ready();
        firmware_update_lock();
        state->pointer_return.keep_awake = keep_awake;
        firmware_update_unlock();
        return;
    }
    /* Both movement generators report all buttons up. Don't release a
       stationary drag on the focused host; the other host can still move. */
    if (mode == DISABLED || (CURRENT_BOARD_IS_ACTIVE_OUTPUT && combined_mouse_buttons(state)))
        return;

    /* We're active! Now check if it's time to move the cursor yet. */
    if (time_us_32() - last_pointer_move < delays[mode])
        return;

    /* Return, if we're not connected or the host is suspended */
    if(!tud_ready()) {
        return;
    }

    mouse_report_t *report;
    switch (mode) {
        case PONG:
            report = screensaver_pong(state);
            break;

        case JITTER:
            report = screensaver_jitter(state);
            break;

        default:
            return;
    }

    /* Move mouse pointer */
    queue_mouse_report(report, state);

    /* Update timer of the last pointer move */
    last_pointer_move = time_us_32();
}

/* Periodically emit heartbeat packets */
void heartbeat_output_task(device_t *state) {
    firmware_update_lock();

    /* A host UF2 drop is actively replacing the advertised image. Remain silent
       until reboot so the peer cannot start pulling a changing flash slot. */
    if (state->fw.source == FW_UPDATE_SOURCE_DROP) {
        firmware_update_unlock();
        return;
    }

    /* Config-mode timeout and BOOTSEL probing touch flash state. Heartbeats do
       not, and must continue during a pull so a stalled peer can recover. */
    bool config_blink = !state->fw.upgrade_in_progress && !state->maintenance_reserved
        && !state->failsafe.armed && state->config_mode_active;
    if (config_blink && time_us_64() > state->config_mode_timer)
        reboot();

#ifdef DH_DEBUG
    /* Holding the button invokes bootsel firmware upgrade */
    if (!state->fw.upgrade_in_progress && !state->maintenance_reserved && !state->failsafe.armed && is_bootsel_pressed())
        reset_usb_boot(1 << PICO_DEFAULT_LED_PIN, 0);
#endif

    uint16_t running_version = state->_running_fw.version;
    uint32_t running_checksum = state->_running_fw.checksum;
    firmware_update_unlock();
    if (config_blink)
        blink_led(state);

    /* Initial USB-host enumeration can block this core for 500 ms. Let it
     * settle before inviting a peer into its short firmware-response timers.
     * Do not sleep or defer the unrelated state synchronization below. */
    if (time_us_64() >= FW_UPDATE_ADVERTISE_DELAY_US) {
        uart_packet_t packet = {.type = HEARTBEAT_MSG};
        packet.data16[0] = running_version;
        packet.data16[1] = FW_UPDATE_PROTOCOL_MARKER;
        packet.data32[1] = running_checksum;
        queue_try_add(&global_state.uart_tx_queue, &packet);
    }
    sync_activity(state);
    sync_mouse_buttons(state);
    sync_owned_zoom_assist(state);
    sync_output_selection(state);
    sync_led_input(state, time_us_64());
}


/* Process other outgoing hid report messages. */
void process_hid_queue_task(device_t *state) {
    hid_generic_pkt_t packet;

    if (!queue_try_peek(&state->hid_queue_out, &packet))
        return;

    if (!tud_hid_n_ready(packet.instance))
        return;

    /* ... try sending it to the host, if it's successful */
    bool succeeded = tud_hid_n_report(packet.instance, packet.report_id, packet.data, packet.len);

    /* ... then we can remove it from the queue. Race conditions shouldn't happen [tm] */
    if (succeeded)
        queue_try_remove(&state->hid_queue_out, &packet);
}

static void commit_pending_firmware_page(device_t *state) {
    if (!state->fw.page_pending)
        return;
    uint32_t page_start_addr = state->fw.address - FLASH_PAGE_SIZE;
    write_flash_page((uint32_t)ADDR_FW_RUNNING + page_start_addr - XIP_BASE, state->page_buffer);
    state->fw.image_dirty = true;
    state->fw.page_pending = false;
}

/* Task that handles copying firmware from the other device to ours */
static void firmware_upgrade_task_locked(device_t *state) {
    if (state->reboot_requested || !state->fw.upgrade_in_progress)
        return;

    uint32_t now = time_us_32();
    fw_update_action_t action = fw_update_next_action(state->fw.source,
                                                      state->fw.byte_done,
                                                      state->fw.image_dirty,
                                                      now,
                                                      state->fw.requested_at_us,
                                                      state->fw.progressed_at_us,
                                                      state->peer_fw_last_seen_us);

    if (action == FW_UPDATE_WAIT)
        return;

    if (action == FW_UPDATE_ABANDON) {
        diagnostic_update_phase(DIAGNOSTIC_UPDATE_ABANDONED);
        state->fw = (fw_upgrade_state_t){0};
        return;
    }

    if (action == FW_UPDATE_RESTART) {
        bool image_dirty = state->fw.image_dirty;
        uint16_t version = state->fw.version;
        uint32_t peer_checksum = state->fw.peer_checksum;
        state->fw = (fw_upgrade_state_t) {
            .upgrade_in_progress = true,
            /* Drain replies from the old transfer generation before requesting
               address zero. request_pending=false rejects them in the meantime. */
            .byte_done = false,
            .image_dirty = image_dirty,
            .source = FW_UPDATE_SOURCE_PULL,
            .version = version,
            .peer_checksum = peer_checksum,
            .checksum = 0xffffffff,
            .requested_at_us = now,
            .progressed_at_us = now,
        };
        diagnostic_update_begin(DIAGNOSTIC_SOURCE_PEER, version);
        firmware_batch_begin_locked(state);
        return;
    }

    if (action == FW_UPDATE_PAUSE) {
        /* Keep executing safely from RAM and advertising heartbeats. When the
           peer returns, its heartbeat will restart the repair from address 0. */
        state->fw.source = FW_UPDATE_SOURCE_PULL_PAUSED;
        state->fw.request_pending = false;
        state->fw.byte_done = false;
        diagnostic_update_phase(DIAGNOSTIC_UPDATE_PAUSED);
        return;
    }

    /* A timeout asks for the same address again. Do not run the completed-word
       page/finalization logic until a response has actually advanced it. */
    if (!state->fw.byte_done) {
        firmware_batch_request_locked(state, state->fw.address);
        return;
    }

    /* A batch response is 2080 wire bytes, larger than the 1KiB RX DMA ring.
       Finish programming/erasing BEFORE asking for the next burst. Its page
       ownership flag survives queue pressure and fallback to legacy words. */
    if (state->batch.mode == FW_BATCH_PAGES)
        commit_pending_firmware_page(state);

    /* Legacy words keep their one-word prefetch. Other cores can also
       produce UART traffic, so request_byte must atomically succeed before it
       marks this word consumed. The response cannot update page_buffer until this
       task returns because packet_receiver_task runs on the same core. */
    bool transfer_complete = state->fw.address >= STAGING_IMAGE_SIZE;
    if (!transfer_complete && !firmware_batch_request_locked(state, state->fw.address))
        return;

    /* A response advances address past the four bytes it supplied. At each page
       boundary, commit the page that has just finished. Address zero is the start
       of the transfer, not a completed page. */
    commit_pending_firmware_page(state);

    /* The final response leaves address exactly at the image size. Finalize now;
       requesting that out-of-range address would never receive a response. */
    if (transfer_complete) {
        state->fw.upgrade_in_progress = 0;
        state->fw.source = FW_UPDATE_SOURCE_NONE;
        state->fw.checksum = ~state->fw.checksum;

        /* Checksum mismatch, we wipe the stage 2 bootloader and rely on ROM recovery */
        diagnostic_update_phase(DIAGNOSTIC_UPDATE_VALIDATING);
        if(state->fw.checksum != state->fw.peer_checksum
           || !firmware_image_is_valid(state->fw.version, state->fw.checksum, true)) {
            diagnostic_update_phase(DIAGNOSTIC_UPDATE_FAILED);
            enter_firmware_recovery();
        }

        else {
            state->fw.image_dirty = false;
            state->_running_fw = (firmware_metadata_t) {
                .magic = FIRMWARE_METADATA_MAGIC,
                .version = state->fw.version,
                .checksum = state->fw.checksum,
            };
            diagnostic_update_phase(DIAGNOSTIC_UPDATE_REBOOT_PENDING);
            global_state.reboot_requested = true;
        }

        return;
    }
}

void firmware_upgrade_task(device_t *state) {
    firmware_update_lock();
    firmware_upgrade_task_locked(state);
    firmware_update_unlock();
}

void packet_receiver_task(device_t *state) {
#if DH_TEST_RIG
    test_clip_task();
#endif
    uint32_t current_pointer
        = (uint32_t)DMA_RX_BUFFER_SIZE - dma_channel_hw_addr(state->dma_rx_channel)->transfer_count;
    uint32_t delta = get_ptr_delta(current_pointer, state);
    uint64_t now = time_us_64();
    current_pointer &= DMA_RX_BUFFER_SIZE - 1u;
    if (!state->uart_idle_seen || current_pointer != state->uart_idle_writer
        || now < state->uart_idle_since) {
        state->uart_idle_seen = true;
        state->uart_idle_writer = current_pointer;
        state->uart_idle_since = now;
        state->uart_idle_scrub = state->uart_idle_scan = 0;
    }
    if (!delta) {
        if (state->uart_idle_scrub < DMA_RX_BUFFER_SIZE
            && now - state->uart_idle_since >= 50000u) {
            /* Idle cleanup also removes unparsed residue after a whole-ring
             * producer lap. Recheck ownership after DMA stops: a newly arrived
             * physical report must survive this optimistic empty snapshot. */
            uart_rx_erase_consumed(state, state->uart_idle_scrub, 32);
            state->uart_idle_scrub += 32;
        } else if (state->uart_idle_scrub == DMA_RX_BUFFER_SIZE) {
            /* The legacy modulo producer pointer cannot observe an exact lap.
             * New nonzero wire symbols in an erased idle ring prove activity
             * even when that pointer is unchanged. This bounded read-only scan
             * causes no repeated DMA pauses while the cleaned ring stays idle. */
            for (unsigned i = 0; i < 32; ++i) {
                uint32_t index = state->uart_idle_scan;
                state->uart_idle_scan = NEXT_RING_IDX(state->uart_idle_scan);
                if (*(volatile uint8_t *)&uart_rxbuf[index]) {
                    state->uart_idle_since = now;
                    state->uart_idle_scrub = state->uart_idle_scan = 0;
                    break;
                }
            }
        }
        return;
    }
    uint32_t start = state->dma_ptr;
    unsigned scanned = 0;
    bool discarded = false;

    /* Scan at most one frame of junk, with one valid dispatch per pass. The
       ownership-safe wipe therefore spans at most 31 junk + 32 valid bytes.
       Failed candidates advance ONE byte, preserving the next delimiter after
       corruption/truncation. No byte pattern negotiates a weaker protocol. */
    while (delta && scanned < RAW_PACKET_LENGTH) {
        if (is_start_of_packet(state)) {
            if (state->uart_partial && state->uart_partial_cursor == state->dma_ptr
                && now >= state->uart_partial_since
                && now - state->uart_partial_since >= 50000u) {
                state->uart_partial = false;
                state->dma_ptr = NEXT_RING_IDX(state->dma_ptr);
                --delta;
                ++scanned;
                discarded = true;
                continue;
            }
            if (delta < RAW_PACKET_LENGTH) {
                if (!state->uart_partial || state->uart_partial_cursor != state->dma_ptr
                    || now < state->uart_partial_since) {
                    state->uart_partial = true;
                    state->uart_partial_cursor = state->dma_ptr;
                    state->uart_partial_since = now;
                }
                /* A complete contiguous DMA frame takes 87 us at this baud.
                 * Even a truncated/malformed frame may not retain text forever. */
                if (discarded)
                    uart_rx_erase_consumed(state, start,
                        (state->dma_ptr - start) & (DMA_RX_BUFFER_SIZE - 1u));
                return;
            }
            state->uart_partial = false;
            if (fetch_packet(state)) {
                if (discarded || state->in_packet.type == CLIPBOARD_MSG)
                    uart_rx_erase_consumed(state, start,
                        (state->dma_ptr - start) & (DMA_RX_BUFFER_SIZE - 1u));
                process_packet(&state->in_packet, state);
                ram_clear(&state->in_packet, sizeof(state->in_packet));
                return;
            }
        }

        /* No packet found, advance to next position and decrement delta */
        state->dma_ptr = NEXT_RING_IDX(state->dma_ptr);
        delta--;
        ++scanned;
        discarded = true;
        state->uart_partial = false;
    }
    if (discarded)
        uart_rx_erase_consumed(state, start,
            (state->dma_ptr - start) & (DMA_RX_BUFFER_SIZE - 1u));
}
