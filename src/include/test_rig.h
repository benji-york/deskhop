/* SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#ifndef DH_TEST_RIG
#define DH_TEST_RIG 0
#endif
#if DH_TEST_RIG
#if defined(DH_TEST_RIG_SCRATCH)
/* Test code uses the unused lower half of scratch X. The linker keeps it
 * below the unchanged 2 KiB core-1 stack; SDK startup copies it from flash. */
#define TEST_RIG_CODE __attribute__((section(".scratch_x.test_rig"), noinline))
#else
#define TEST_RIG_CODE
#endif
/* No helper reads or HID ingress. These frames have a deliberately invalid
 * clipboard kind, but valid UART framing/CRC, so they exercise RX cleanup. */
typedef struct { uint32_t remaining, sent, received, gaps; } test_rig_status_t;
bool test_rig_start(uint32_t count, uint32_t interval_us, uint32_t token, uint64_t now);
void test_rig_stop(void);
test_rig_status_t test_rig_status(void);
bool test_rig_next(uint8_t payload[8], uint64_t now);
void test_rig_receive(const uint8_t payload[8]);
/* Clipboard-only sink is sticky until reboot, including CDC loss or expiry.
 * Normal physical keyboard/mouse reports are never redirected. */
typedef struct { uint32_t sink, pending, taps, reports, hash, down, active, output; } test_clip_status_t;
bool test_clip_capture(uint32_t token, uint64_t now);
bool test_clip_schedule(uint32_t target, uint32_t token, uint64_t now);
test_clip_status_t test_clip_status(void);
void test_clip_task(void);
void test_clip_stop(void);
#endif
