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
#pragma once

#include "structs.h"

/*==============================================================================
 *  Core Task Scheduling
 *==============================================================================*/

 void task_scheduler(device_t *, task_t *);

/*==============================================================================
 *  Individual Task Functions
 *==============================================================================*/

void firmware_upgrade_task(device_t *);
void heartbeat_output_task(device_t *);
void record_local_activity(device_t *, uint8_t);
void record_led_input(device_t *);
bool led_idle_timed_out(const device_t *, uint64_t now);
void record_remote_activity(device_t *, uint8_t);
void kick_watchdog_task(device_t *);
void led_blinking_task(device_t *);
void led_sync_task(device_t *);
void packet_receiver_task(device_t *);
void process_hid_queue_task(device_t *);
void process_kbd_queue_task(device_t *);
void process_mouse_queue_task(device_t *);
void pointer_return_task(device_t *);
void process_uart_tx_task(device_t *);
void screensaver_task(device_t *);
void usb_device_task(device_t *);
void diagnostic_console_task(device_t *);
void diagnostic_peer_status_task(device_t *);
void usb_host_task(device_t *);
