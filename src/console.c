/*
 * This file is part of DeskHop (https://github.com/hrvach/deskhop).
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "console.h"
#include "clipboard_cdc.h"
#include "clipboard_diagnostics.h"
#include "diagnostic_history.h"
#include "diagnostic_peer.h"
#include "diagnostic_peer_history.h"
#include "diagnostic_runtime.h"
#include "diagnostic_transport.h"
#include "diagnostic_verify.h"
#include "maintenance.h"
#include "failsafe.h"
#include "diagnostic_crash.h"
#include "test_rig.h"
#include "edge_trace.h"
#include "tusb.h"

#if DH_CONSOLE && CFG_TUD_CDC
#include <stdbool.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#define CONSOLE_RX_BUDGET 32u
#define CONSOLE_TX_BUDGET 64u
#define CONSOLE_LINE_SIZE 64u
#define CONSOLE_TX_SIZE 1344u
#define CONSOLE_PEER_TIMEOUT_US UINT64_C(600000)
#define CONSOLE_HISTORY_TIMEOUT_US UINT64_C(3500000)
#define CONSOLE_VERIFY_TIMEOUT_US UINT64_C(3500000)
#define CONSOLE_BOOTLOADER_TIMEOUT_US UINT64_C(2000000)
#define CONSOLE_BOOTLOADER_PEER_TIMEOUT_US UINT64_C(4000000)

#define STRINGIFY_(x) #x
#define STRINGIFY(x) STRINGIFY_(x)
static const char build[] = STRINGIFY(VERSION_MAJOR) "." STRINGIFY(VERSION_MINOR);
static const char prompt[] = "deskhop> ";

/* No other core or IRQ accesses this state; TinyUSB callbacks run in core 0's
 * tud_task(). One pending response applies USB backpressure to further input. */
static struct {
    char board, board_id[17];
    uint64_t boot_session;
    uint32_t image_crc_at_boot;
    bool connected, previous_cr, clipboard_mode;
    bool edge_stream;
    bool peer_waiting, peer_ready;
    bool history_active, history_metadata_sent;
    unsigned history_count, history_captured, history_local_next, history_peer_next;
    const char *history_outcome;
    peer_history_snapshot_t history_local;
    const peer_history_result_t *history_peer;
    uint32_t query_token;
    uint64_t query_started_us;
    peer_status_result_t peer_result;
    bool verify_active, verify_ready[2], verify_emitted[2];
    bool bootloader_active, bootloader_reply, bootloader_fence, bootloader_drained;
    bool config_request;
    uint8_t bootloader_target;
    uint64_t now_us, bootloader_started_us;
    uint64_t link_due_us, link_until_us;
    uint16_t verify_version;
    uint32_t verify_crc;
    verify_result_t verify_results[2];
    verify_assessment_t verify_assessments[2];
    enum { LINE_OK, LINE_TOO_LONG, LINE_INVALID } line_error;
    char line[CONSOLE_LINE_SIZE], tx[CONSOLE_TX_SIZE];
    unsigned line_used, tx_used, tx_sent;
} console;

static void release_history_peer(void) {
    if (console.history_peer) {
        diagnostic_peer_history_release();
        console.history_peer = NULL;
    }
}

void console_disconnect(void) {
    if (console.edge_stream) {
        edge_trace_stop();
        console.edge_stream = false;
    }
#if DH_TEST_RIG
    test_rig_stop(); /* Recovery deadline deliberately survives controller loss. */
    test_clip_stop();
#endif
    clipboard_cdc_close(console.now_us);
    console.clipboard_mode = false;
    if (console.bootloader_active)
        maintenance_cancel(console.query_token, console.now_us);
    console.bootloader_active = console.bootloader_reply = false;
    console.bootloader_fence = console.bootloader_drained = false;
    console.config_request = false;
    console.connected = false;
    console.previous_cr = false;
    console.line_error = LINE_OK;
    console.line_used = console.tx_used = console.tx_sent = 0;
    console.peer_waiting = console.peer_ready = false;
    console.history_active = false;
    console.verify_active = false;
    console.link_until_us = 0;
    release_history_peer();
    /* TinyUSB resets CDC endpoints BEFORE the unmount callback. read_flush()
     * rearms OUT, so it must never run after that reset (ep_out is then zero).
     * USB reset already clears those FIFOs; a DTR drop still needs a flush. */
    if (tud_mounted()) {
        tud_cdc_read_flush();
        tud_cdc_write_clear();
    }
}

void console_init(uint8_t board_role, const char *board_id,
                  uint64_t boot_session, uint32_t image_crc_at_boot) {
    memset(&console, 0, sizeof(console));
    console.board = board_role == 0 ? 'A' : 'B';
    snprintf(console.board_id, sizeof(console.board_id), "%s", board_id);
    console.boot_session = boot_session;
    console.image_crc_at_boot = image_crc_at_boot;
    console.query_token = (uint32_t)boot_session;
}

static void append(const char *text) {
    size_t count = strlen(text);
    size_t available = sizeof(console.tx) - console.tx_used;
    /* Responses below are fixed and fit alongside one RX budget of echo.
     * Retain a bound here as well so future text edits cannot corrupt memory. */
    if (count > available)
        count = available;
    memcpy(console.tx + console.tx_used, text, count);
    console.tx_used += count;
}

static void appendf(const char *format, ...) {
    unsigned available = sizeof(console.tx) - console.tx_used;
    if (!available)
        return;
    va_list args;
    va_start(args, format);
    int count = vsnprintf(console.tx + console.tx_used, available, format, args);
    va_end(args);
    if (count > 0)
        console.tx_used += (unsigned)count < available ? (unsigned)count : available - 1;
}

static void finish_status(const char *outcome) {
    appendf("peer=%s\r\nverification=available\r\nEND status\r\n", outcome);
    console.peer_waiting = console.peer_ready = false;
}

static const char *update_source_name(unsigned source) {
    switch (source) {
    case DIAGNOSTIC_SOURCE_NONE: return "none";
    case DIAGNOSTIC_SOURCE_PEER: return "peer";
    case DIAGNOSTIC_SOURCE_USB: return "usb";
    default: return "unknown";
    }
}

static const char *update_phase_name(unsigned phase) {
    switch (phase) {
    case DIAGNOSTIC_UPDATE_IDLE: return "idle";
    case DIAGNOSTIC_UPDATE_RECEIVING: return "receiving";
    case DIAGNOSTIC_UPDATE_PAUSED: return "paused";
    case DIAGNOSTIC_UPDATE_VALIDATING: return "validating";
    case DIAGNOSTIC_UPDATE_REBOOT_PENDING: return "reboot_pending";
    case DIAGNOSTIC_UPDATE_FAILED: return "failed";
    case DIAGNOSTIC_UPDATE_ABANDONED: return "abandoned";
    default: return "unknown";
    }
}

static const char *peer_boot_name(unsigned boot) {
    switch (boot) {
    case DIAGNOSTIC_PEER_UNOBSERVED: return "unobserved";
    case DIAGNOSTIC_PEER_FIRST_SEEN: return "first_seen";
    case DIAGNOSTIC_PEER_SAME_BOOT: return "same_boot";
    case DIAGNOSTIC_PEER_NEW_BOOT: return "new_boot";
    case DIAGNOSTIC_PEER_IDENTITY_CHANGED: return "identity_changed";
    default: return "unknown";
    }
}

static const char *progress_name(unsigned progress) {
    switch (progress) {
    case DIAGNOSTIC_PROGRESS_UNAVAILABLE: return "unavailable";
    case DIAGNOSTIC_PROGRESS_BASELINE: return "baseline";
    case DIAGNOSTIC_PROGRESS_ADVANCING: return "advancing";
    case DIAGNOSTIC_PROGRESS_NOT_ADVANCING: return "not_advancing";
    default: return "unknown";
    }
}

static const char *execution_name(unsigned execution) {
    switch (execution) {
    case DIAGNOSTIC_EXECUTION_NOT_OBSERVED: return "not_observed";
    case DIAGNOSTIC_EXECUTION_PENDING_REBOOT: return "pending_reboot";
    case DIAGNOSTIC_EXECUTION_AWAITING_PROGRESS: return "awaiting_progress";
    case DIAGNOSTIC_EXECUTION_CONFIRMED: return "confirmed";
    case DIAGNOSTIC_EXECUTION_UNEXPECTED_BOOT: return "unexpected_boot";
    default: return "unknown";
    }
}

static void append_version(unsigned encoded_version) {
    if (encoded_version < 100) {
        append("unknown");
    } else {
        unsigned version = encoded_version - 100;
        appendf("%u.%u", version / 1000, version % 1000);
    }
}

static void append_runtime(char board, const diagnostic_runtime_snapshot_t *runtime) {
    for (unsigned core = 0; core < 2; ++core) {
        if (runtime->core_valid & (1u << core)) {
            appendf("board=%c core=%u checkpoints=%lu age_ms=%lu\r\n", board, core,
                    (unsigned long)runtime->core_ticks[core],
                    (unsigned long)runtime->core_age_ms[core]);
        } else {
            appendf("board=%c core=%u checkpoints=unavailable age_ms=unavailable\r\n", board, core);
        }
    }
    appendf("board=%c update seen=%u source=%s phase=%s received=%lu total=%lu progress_age_ms=",
            board, (unsigned)runtime->update_seen, update_source_name(runtime->source),
            update_phase_name(runtime->phase), (unsigned long)runtime->received_bytes,
            (unsigned long)runtime->total_bytes);
    if (!runtime->update_seen)
        append("unavailable");
    else
        appendf("%lu", (unsigned long)runtime->progress_age_ms);
    append(" target=");
    append_version(runtime->target_version);
    appendf(" attempt=%lu\r\n", (unsigned long)runtime->update_attempt);
}

static void append_observation(char board, const diagnostic_peer_observation_t *observation) {
    appendf("board=%c observation boot=%s progress=%s update=%s\r\n", board,
            peer_boot_name(observation->boot), progress_name(observation->progress),
            execution_name(observation->update));
}

static void append_local(uint64_t now_us) {
    /* Startup identity describes the executing image, never an incoming update. */
    appendf("board=%c\r\nboard_id=%s\r\nbuild=%s\r\n"
            "image_crc_at_boot=%08lx\r\nboot_session=%08lx%08lx\r\nuptime_ms=%llu\r\n\r\n",
            console.board, console.board_id, build, (unsigned long)console.image_crc_at_boot,
            (unsigned long)(console.boot_session >> 32),
            (unsigned long)(uint32_t)console.boot_session, (unsigned long long)(now_us / 1000));
    const diagnostic_runtime_snapshot_t runtime = diagnostic_runtime_snapshot();
    append_runtime(console.board, &runtime);
}

/* One short, local line for a screen user to transcribe. Values are read
 * sequentially; an unusual live snapshot needs a second observation. */
static unsigned dma_flags(const diagnostic_dma_snapshot_t *dma) {
    return (dma->control & 1u) | ((dma->control >> 23) & 2u)
        | ((dma->control & 0xe0000000u) ? 4u : 0u)
        | (dma->abort_pending ? 8u : 0u) | (!dma->remaining ? 16u : 0u)
        | (dma->dreq ? 32u : 0u) | (!dma->reload ? 64u : 0u);
}
static void link_snapshot(void) {
    const diagnostic_transport_snapshot_t s = diagnostic_transport_snapshot();
    const diagnostic_runtime_snapshot_t r = diagnostic_runtime_snapshot();
    appendf("%c %s C=%lu/%lu U=%lx/%lx/%lx D=%02x/%02x/%02x R=%lu/%lu P=%lu/%lu\r\n",
            console.board, build, (unsigned long)r.core_age_ms[0], (unsigned long)r.core_age_ms[1],
            (unsigned long)s.flags, (unsigned long)s.errors, (unsigned long)s.dma_enabled,
            dma_flags(&s.dma[0]), dma_flags(&s.dma[1]), dma_flags(&s.dma[2]),
            (unsigned long)s.dma[0].remaining, (unsigned long)s.dma[0].dreq,
            (unsigned long)s.phase_before, (unsigned long)s.phase_after);
}

static void append_peer(void) {
    const peer_status_snapshot_t *peer = &console.peer_result.snapshot;
    char board_id[17];
    static const char hex[] = "0123456789ABCDEF";
    for (unsigned i = 0; i < 8; ++i) {
        board_id[2*i] = hex[peer->board_id[i] >> 4];
        board_id[2*i+1] = hex[peer->board_id[i] & 15];
    }
    board_id[16] = 0;
    appendf("\r\nboard=%c\r\nboard_id=%s\r\nbuild=%u.%u\r\n"
            "image_crc_at_boot=%08lx\r\nboot_session=%08lx%08lx\r\n"
            "uptime_ms=%llu\r\n",
            peer->role == 0 ? 'A' : 'B', board_id,
            (unsigned)peer->major, (unsigned)peer->minor,
            (unsigned long)peer->image_crc_at_boot,
            (unsigned long)(peer->boot_session >> 32),
            (unsigned long)(uint32_t)peer->boot_session,
            (unsigned long long)peer->uptime_ms);
    char board = peer->role == 0 ? 'A' : 'B';
    if (peer->protocol == 2)
        append_runtime(board, &peer->runtime);
    else
        appendf("board=%c runtime=unavailable protocol=%u\r\n", board, (unsigned)peer->protocol);
    append_observation(board, &console.peer_result.observation);
}

static bool history_count(const char *line, unsigned *count) {
    if (line[7] == '\0') {
        *count = 16;
        return true;
    }
    /* Do not accept signs, trailing words or wraparound from strtoul(). */
    const char *p = line + 8;
    unsigned value = 0;
    if (!*p)
        return false;
    for (; *p; ++p) {
        if (*p < '0' || *p > '9')
            return false;
        value = value * 10 + (unsigned)(*p - '0');
        if (value > HISTORY_CAPACITY)
            return false;
    }
    *count = value;
    return value != 0;
}

static char output_name(unsigned output) {
    return output == 0 ? 'A' : output == 1 ? 'B' : '?';
}

static void begin_history(unsigned count, uint64_t now_us) {
    peer_history_snapshot_t *local = &console.history_local;
    local->role = console.board == 'A' ? 0 : 1;
    local->boot_session = console.boot_session;
    local->window = diagnostic_history_window_at(count, &local->sampled_at_us);
    local->gap_mask = 0;
    console.history_count = count;
    console.history_captured = console.history_local_next = console.history_peer_next = 0;
    console.history_active = true;
    console.history_metadata_sent = false;
    console.history_outcome = NULL;
    console.query_started_us = now_us;
    if (++console.query_token == 0)
        ++console.query_token;
    if (!diagnostic_peer_history_request(console.query_token, count, now_us))
        console.history_outcome = "busy";
    appendf("BEGIN history\r\nscope=both\r\nrequested_per_board=%u\r\n"
            "timing=approximate_snapshot_alignment\r\ncapacity_per_board=%u\r\n",
            count, HISTORY_CAPACITY);
}

static void poll_history_peer(void) {
    if (console.history_peer)
        return; /* The borrowed result cannot be polled until released. */
    const peer_history_result_t *result = diagnostic_peer_history_poll();
    if (!result)
        return;
    if (!console.history_active || console.history_outcome || result->token != console.query_token) {
        diagnostic_peer_history_release();
        return;
    }
    if (result->outcome == PEER_HISTORY_OK) {
        const peer_history_snapshot_t *peer = &result->snapshot;
        if (peer->role == console.history_local.role || peer->role > 1
            || peer->window.count > console.history_count
            || peer->window.end_seq < peer->window.first_seq
            || peer->window.end_seq - peer->window.first_seq != peer->window.count
            || result->first_response_us < result->requested_at_us) {
            console.history_outcome = "invalid";
            diagnostic_peer_history_release();
        } else {
            console.history_peer = result;
            console.history_outcome = "ok";
        }
    } else {
        console.history_outcome = result->outcome == PEER_HISTORY_TIMEOUT
                                ? "timeout_or_unsupported" : "invalid";
        diagnostic_peer_history_release();
    }
}

static void capture_history_tick(uint64_t now_us) {
    if (!console.history_active)
        return;
    peer_history_snapshot_t *local = &console.history_local;
    if (console.history_captured < local->window.count) {
        unsigned index = console.history_captured++;
        if (!diagnostic_history_read(local->window.first_seq + index, &local->events[index]))
            local->gap_mask |= UINT64_C(1) << index;
    }
    if (!console.history_outcome && now_us - console.query_started_us >= CONSOLE_HISTORY_TIMEOUT_US)
        console.history_outcome = "timeout_or_unsupported";
}

static void append_history_metadata(const peer_history_snapshot_t *snapshot) {
    appendf("board=%c\r\nboot_session=%08lx%08lx\r\nsampled_uptime_ms=%llu\r\n"
            "returned=%u\r\noverwritten=%llu\r\n",
            output_name(snapshot->role), (unsigned long)(snapshot->boot_session >> 32),
            (unsigned long)(uint32_t)snapshot->boot_session,
            (unsigned long long)(snapshot->sampled_at_us / 1000), snapshot->window.count,
            (unsigned long long)snapshot->window.overwritten);
}

static uint64_t history_age(const peer_history_snapshot_t *snapshot, unsigned index) {
    return snapshot->sampled_at_us - snapshot->events[index].time_us;
}

/* The board that evaluated the edge need not be the selected output.
 * Decode both local and peer rows here, never on the mouse-report path. */
static void append_edge_rejection(const history_event_t *event) {
    static const char *const names[] = {
        [EDGE_REJECT_THRESHOLD] = "threshold",
        [EDGE_REJECT_SWITCH_LOCK] = "switch_lock",
        [EDGE_REJECT_GAMING] = "gaming",
        [EDGE_REJECT_POINTER_RETURN] = "pointer_return",
        [EDGE_REJECT_ZOOM] = "zoom",
        [EDGE_REJECT_ZOOM_PENDING] = "zoom_pending",
        [EDGE_REJECT_ZOOM_QUIET] = "zoom_quiet",
        [EDGE_REJECT_BUTTONS] = "buttons",
        [EDGE_REJECT_ZOOM_SCROLL] = "zoom_scroll",
        [EDGE_REJECT_RECOVERY] = "recovery",
        [EDGE_REJECT_CALIBRATION] = "calibration",
    };
    unsigned reason = event->b & EDGE_REJECT_REASON_MASK;
    unsigned sign = event->b & (EDGE_REJECT_ZOOM_POS | EDGE_REJECT_ZOOM_NEG);
    bool zoom = edge_rejection_has_zoom(reason);
    if (event->a > 1 || reason >= sizeof(names) / sizeof(names[0]) || !names[reason]
        || sign == (EDGE_REJECT_ZOOM_POS | EDGE_REJECT_ZOOM_NEG)
        || (!zoom && (sign || event->value))) {
        append("edge_rejected invalid");
        return;
    }
    appendf("edge_rejected output=%c direction=%s reason=%s", output_name(event->a),
            event->b & EDGE_REJECT_RIGHT ? "right" : "left", names[reason]);
    if (zoom)
        appendf(" debt=%u overscroll=%u zoom_in=%d", (unsigned)(event->value & 0xffff),
                (unsigned)(event->value >> 16), sign == EDGE_REJECT_ZOOM_NEG ? -1 : !!sign);
}

static void append_history_row(const peer_history_snapshot_t *snapshot, unsigned index) {
    uint64_t seq = snapshot->window.first_seq + index;
    if (snapshot->gap_mask & (UINT64_C(1) << index)) {
        appendf("GAP board=%c seq=%llu\r\n", output_name(snapshot->role),
                (unsigned long long)seq);
        return;
    }
    const history_event_t event = snapshot->events[index];
    appendf("board=%c seq=%llu uptime_ms=%llu age_ms=%llu event=", output_name(snapshot->role),
            (unsigned long long)event.seq,
            (unsigned long long)(event.time_us / 1000),
            (unsigned long long)(history_age(snapshot, index) / 1000));
    switch (event.type) {
    case HISTORY_BOOT:
        appendf("boot build=%u.%u output=%c", (unsigned)(event.value >> 16),
                (unsigned)(event.value & 0xffff), output_name(event.a));
        break;
    case HISTORY_BOOTLOADER_HOTKEY:
        appendf("bootloader_hotkey target=%c", output_name(event.a));
        break;
    case HISTORY_EDGE_REJECTED:
        append_edge_rejection(&event);
        break;
    case HISTORY_OUTPUT_LOCAL:
    case HISTORY_OUTPUT_PEER:
        appendf("%s old=%c new=%c", event.type == HISTORY_OUTPUT_LOCAL
                ? "output_local" : "output_peer", output_name(event.a),
                output_name(event.b));
        break;
    case HISTORY_USB_MOUNT:
        append("usb_mount");
        break;
    case HISTORY_USB_UNMOUNT:
        append("usb_unmount");
        break;
    case HISTORY_HID_MOUNT:
    case HISTORY_HID_UNMOUNT:
        appendf("%s device=%u instance=%u protocol=%u keyboard=%u mouse=%u",
                event.type == HISTORY_HID_MOUNT ? "hid_mount" : "hid_unmount",
                (unsigned)event.a, (unsigned)event.b, (unsigned)(event.value & 0xff),
                (unsigned)!!(event.value & 0x100), (unsigned)!!(event.value & 0x200));
        break;
    case HISTORY_DESCRIPTOR_REJECTED:
        appendf("descriptor_rejected device=%u instance=%u",
                (unsigned)event.a, (unsigned)event.b);
        break;
    case HISTORY_PACKET_CHECKSUM_ERROR:
    case HISTORY_UART_DROPPED:
        appendf("%s packet_type=%lu", event.type == HISTORY_PACKET_CHECKSUM_ERROR
                ? "packet_checksum_error" : "uart_dropped", (unsigned long)event.value);
        break;
    case HISTORY_UPDATE_BEGIN:
        appendf("update_begin source=%s target=", update_source_name(event.a));
        append_version(event.value);
        break;
    case HISTORY_UPDATE_PROGRESS:
        appendf("update_progress source=%s percent=%u received=%lu", update_source_name(event.a),
                (unsigned)event.b, (unsigned long)event.value);
        break;
    case HISTORY_UPDATE_PHASE:
        appendf("update_phase phase=%s source=%s target=", update_phase_name(event.a),
                update_source_name(event.b));
        append_version(event.value);
        break;
    case HISTORY_PEER_OBSERVED:
        appendf("peer_observed peer=%c boot=%s build=", output_name(event.a), peer_boot_name(event.b));
        append_version(event.value);
        break;
    case HISTORY_PEER_PROGRESS:
        appendf("peer_progress peer=%c progress=%s build=", output_name(event.a), progress_name(event.b));
        append_version(event.value);
        break;
    case HISTORY_CLIPBOARD: {
#define CLIP_DIAG_NAME(name, text) text,
#if DH_TEST_RIG && defined(DH_TEST_RIG_SCRATCH)
        /* Immutable diagnostic pointers use spare scratch Y in bench images.
         * Keep the UART ring location and main runtime reserve unchanged. */
        static const char *const phases[] __attribute__((section(".scratch_y.clipboard_labels")))
            = {CLIPBOARD_DIAGNOSTIC_PHASES(CLIP_DIAG_NAME)};
        static const char *const reasons[] __attribute__((section(".scratch_y.clipboard_labels")))
            = {CLIPBOARD_DIAGNOSTIC_REASONS(CLIP_DIAG_NAME)};
#else
        static const char *const phases[] = {CLIPBOARD_DIAGNOSTIC_PHASES(CLIP_DIAG_NAME)};
        static const char *const reasons[] = {CLIPBOARD_DIAGNOSTIC_REASONS(CLIP_DIAG_NAME)};
#endif
#undef CLIP_DIAG_NAME
        appendf("clipboard phase=%s reason=%s",
                event.a < sizeof(phases) / sizeof(phases[0]) ? phases[event.a] : "invalid",
                event.b < sizeof(reasons) / sizeof(reasons[0]) ? reasons[event.b] : "invalid");
        break;
    }
    case HISTORY_TRANSFER_SOURCE:
    case HISTORY_TRANSFER_TIMING:
    case HISTORY_TRANSFER_COUNT: {
        static const char *const modes[] = {"none", "pages", "words", "mixed"};
        static const char *const phases[] = {"invalid", "caps_queued", "batch_begin",
            "words_begin", "retry", "progress", "batch_end", "words_end"};
        static const char *const timings[] = {"invalid", "elapsed_us", "page_service_us",
            "page_gap_us", "page_max_us"};
        static const char *const counts[] = {"invalid", "page_requests", "word_requests", "page_retries"};
        const char *mode = event.b < sizeof(modes) / sizeof(modes[0]) ? modes[event.b] : "invalid";
        const char *name = "invalid";
        if (event.type == HISTORY_TRANSFER_SOURCE) {
            if (event.a < sizeof(phases) / sizeof(phases[0])) name = phases[event.a];
            appendf("transfer_source phase=%s mode=%s value=%lu", name, mode, (unsigned long)event.value);
        } else {
            if (event.type == HISTORY_TRANSFER_TIMING && event.a < sizeof(timings) / sizeof(timings[0]))
                name = timings[event.a];
            if (event.type == HISTORY_TRANSFER_COUNT && event.a < sizeof(counts) / sizeof(counts[0]))
                name = counts[event.a];
            appendf("transfer_%s metric=%s mode=%s value=%lu",
                    event.type == HISTORY_TRANSFER_TIMING ? "timing" : "count",
                    name, mode, (unsigned long)event.value);
        }
        break;
    }
    default:
        appendf("unknown type=%u a=%u b=%u value=%lu", (unsigned)event.type,
                (unsigned)event.a, (unsigned)event.b, (unsigned long)event.value);
        break;
    }
    append("\r\n");
}

static void emit_history_tick(void) {
    if (console.history_captured != console.history_local.window.count || !console.history_outcome)
        return;
    const peer_history_snapshot_t *local = &console.history_local;
    const peer_history_snapshot_t *peer = console.history_peer ? &console.history_peer->snapshot : NULL;
    if (!console.history_metadata_sent) {
        append_history_metadata(local);
        if (peer) {
            append("\r\n");
            append_history_metadata(peer);
        }
        appendf("peer=%s\r\n", console.history_outcome);
        if (peer)
            appendf("peer_capture_bound_us=%llu\r\n",
                    (unsigned long long)(console.history_peer->first_response_us
                                       - console.history_peer->requested_at_us));
        append("\r\n");
        console.history_metadata_sent = true;
        return;
    }
    unsigned li = console.history_local_next, pi = console.history_peer_next;
    bool have_local = li < local->window.count;
    bool have_peer = peer && pi < peer->window.count;
    if (!have_local && !have_peer) {
        console.history_active = false;
        release_history_peer();
        append("END history\r\n");
        append(prompt);
        return;
    }
    /* GAP has no time to invent. Emit it when it reaches its board's head;
     * otherwise merge event ages oldest first, preserving both sequence orders.
     * A wins equal-age ties regardless of which board owns this terminal. */
    bool choose_local = !have_peer || (have_local && (local->gap_mask & (UINT64_C(1) << li)));
    if (have_local && have_peer && !choose_local && !(peer->gap_mask & (UINT64_C(1) << pi))) {
        uint64_t la = history_age(local, li), pa = history_age(peer, pi);
        choose_local = la > pa || (la == pa && local->role == 0);
    }
    if (choose_local) {
        append_history_row(local, console.history_local_next++);
    } else {
        append_history_row(peer, console.history_peer_next++);
    }
}

static bool verify_number(const char **input, char separator, unsigned maximum, unsigned *number) {
    const char *p = *input;
    unsigned value = 0;
    if (*p < '0' || *p > '9')
        return false;
    while (*p >= '0' && *p <= '9') {
        unsigned digit = (unsigned)(*p++ - '0');
        if (value > maximum / 10 || (value == maximum / 10 && digit > maximum % 10))
            return false;
        value = value * 10 + digit;
    }
    if (*p != separator)
        return false;
    *input = p + 1;
    *number = value;
    return true;
}

static bool verify_arguments(const char *line, uint16_t *version, uint32_t *crc) {
    if (line[6] != ' ')
        return false;
    const char *p = line + 7;
    unsigned major, minor;
    if (!verify_number(&p, '.', 65, &major) || !verify_number(&p, ' ', 999, &minor))
        return false;
    unsigned encoded = major * 1000 + minor + 100;
    if (encoded > UINT16_MAX)
        return false;
    uint32_t value = 0;
    for (unsigned i = 0; i < 8; ++i) {
        unsigned digit;
        if (p[i] >= '0' && p[i] <= '9') digit = (unsigned)(p[i] - '0');
        else if (p[i] >= 'a' && p[i] <= 'f') digit = (unsigned)(p[i] - 'a') + 10;
        else if (p[i] >= 'A' && p[i] <= 'F') digit = (unsigned)(p[i] - 'A') + 10;
        else return false;
        value = (value << 4) | digit;
    }
    if (p[8] != '\0')
        return false;
    *version = (uint16_t)encoded;
    *crc = value;
    return true;
}

static const char *verify_verdict_name(verify_verdict_t verdict) {
    return verdict == VERIFY_PASS ? "PASS" : verdict == VERIFY_FAIL ? "FAIL" : "UNVERIFIED";
}

static const char *verify_reason_name(verify_reason_t reason) {
    switch (reason) {
    case VERIFY_REASON_MATCH: return "match";
    case VERIFY_REASON_BUILD: return "build_mismatch";
    case VERIFY_REASON_CRC: return "crc_mismatch";
    case VERIFY_REASON_METADATA: return "metadata_invalid";
    case VERIFY_REASON_UPDATE_ACTIVE: return "update_active";
    case VERIFY_REASON_CHANGED: return "image_changed";
    case VERIFY_REASON_BUSY: return "busy";
    case VERIFY_REASON_TIMEOUT: return "timeout_or_unsupported";
    case VERIFY_REASON_INVALID: return "invalid_response";
    case VERIFY_REASON_CORE_UNAVAILABLE: return "core_unavailable";
    case VERIFY_REASON_CORE_PROGRESS: return "core_progress_unverified";
    case VERIFY_REASON_EXPIRED: return "expired";
    default: return "invalid_response";
    }
}

static void begin_verify(uint16_t version, uint32_t crc, uint64_t now_us) {
    console.verify_active = true;
    console.verify_version = version;
    console.verify_crc = crc;
    console.query_started_us = now_us;
    if (++console.query_token == 0)
        ++console.query_token;
    bool started = diagnostic_verify_request(console.query_token, now_us);
    for (unsigned i = 0; i < 2; ++i) {
        console.verify_ready[i] = !started;
        console.verify_emitted[i] = false;
        console.verify_results[i] = (verify_result_t){.token = console.query_token,
            .remote = i != 0, .transport = VERIFY_TRANSPORT_BUSY};
    }
    append("BEGIN verify\r\nscope=both\r\nclaim=scan_snapshot\r\nexpected_build=");
    append_version(version);
    appendf("\r\nexpected_crc32=%08lx\r\ncoverage_start=0x10000000\r\ncoverage_bytes=%lu\r\n",
            (unsigned long)crc, (unsigned long)VERIFY_IMAGE_BYTES);
}

static void poll_verify(uint64_t now_us) {
    verify_result_t result;
    if (diagnostic_verify_poll(&result) && console.verify_active && result.token == console.query_token) {
        unsigned index = result.remote ? 1 : 0;
        if (!console.verify_ready[index]) {
            unsigned expected_role = (console.board == 'A' ? 0u : 1u) ^ index;
            if (result.transport == VERIFY_TRANSPORT_OK && result.snapshot.role != expected_role)
                result.transport = VERIFY_TRANSPORT_INVALID;
            console.verify_results[index] = result;
            console.verify_ready[index] = true;
        }
    }
    if (console.verify_active && now_us - console.query_started_us >= CONSOLE_VERIFY_TIMEOUT_US) {
        for (unsigned i = 0; i < 2; ++i) {
            if (!console.verify_ready[i]) {
                console.verify_results[i] = (verify_result_t){.token = console.query_token,
                    .remote = i != 0, .transport = VERIFY_TRANSPORT_TIMEOUT};
                console.verify_ready[i] = true;
            }
        }
    }
}

static bool append_verify_board(unsigned index, uint64_t now_us) {
    verify_result_t *result = &console.verify_results[index];
    char board = index ? (console.board == 'A' ? 'B' : 'A') : console.board;
    bool expired = now_us - console.query_started_us >= CONSOLE_VERIFY_TIMEOUT_US;
    if (!expired && !index && result->transport == VERIFY_TRANSPORT_OK
        && !diagnostic_verify_recheck_local(result))
        return false;
    verify_assessment_t assessment = verification_assess(result, console.verify_version, console.verify_crc);
    if (expired)
        assessment = (verify_assessment_t){VERIFY_UNVERIFIED, VERIFY_REASON_EXPIRED};
    console.verify_assessments[index] = assessment;
    appendf("board=%c result=%s reason=%s\r\n", board, verify_verdict_name(assessment.verdict),
            verify_reason_name(assessment.reason));
    if (result->transport != VERIFY_TRANSPORT_OK) {
        appendf("board=%c evidence=unavailable\r\n", board);
        return true;
    }
    const verify_snapshot_t *snapshot = &result->snapshot;
    char uid[17];
    static const char hex[] = "0123456789ABCDEF";
    for (unsigned i = 0; i < 8; ++i) {
        uid[2 * i] = hex[snapshot->board_id[i] >> 4];
        uid[2 * i + 1] = hex[snapshot->board_id[i] & 15];
    }
    uid[16] = 0;
    appendf("board=%c build=%u.%u board_id=%s boot_session=%08lx%08lx\r\n"
            "board=%c scan_start_us=%llu scan_end_us=%llu bytes=%lu crc32=",
            board, (unsigned)snapshot->major, (unsigned)snapshot->minor, uid,
            (unsigned long)(snapshot->boot_session >> 32), (unsigned long)(uint32_t)snapshot->boot_session,
            board, (unsigned long long)snapshot->started_us, (unsigned long long)snapshot->completed_us,
            (unsigned long)snapshot->bytes_read);
    if (snapshot->outcome == VERIFY_SCAN_COMPLETE && snapshot->bytes_read == VERIFY_IMAGE_BYTES)
        appendf("%08lx", (unsigned long)snapshot->slot_crc32);
    else
        append("unavailable");
    appendf("\r\nboard=%c metadata_magic=%08lx metadata_version=%u metadata_reserved=%u metadata_crc32=%08lx\r\n"
            "board=%c boot_crc32=%08lx generation_start=%llu generation_end=%llu\r\n", board,
            (unsigned long)snapshot->metadata_magic, (unsigned)snapshot->metadata_version,
            (unsigned)snapshot->metadata_reserved, (unsigned long)snapshot->metadata_crc32, board,
            (unsigned long)snapshot->image_crc_at_boot,
            (unsigned long long)snapshot->generation_start, (unsigned long long)snapshot->generation_end);
    for (unsigned core = 0; core < 2; ++core)
        appendf("board=%c core=%u start=%lu end=%lu age_ms=%lu valid=%u\r\n", board, core,
                (unsigned long)snapshot->start.core_ticks[core], (unsigned long)snapshot->end.core_ticks[core],
                (unsigned long)snapshot->end.core_age_ms[core],
                (unsigned)!!((snapshot->start.core_valid & snapshot->end.core_valid) & (1u << core)));
    return true;
}

static void emit_verify_tick(uint64_t now_us) {
    for (unsigned i = 0; i < 2; ++i) {
        if (!console.verify_emitted[i]) {
            if (console.verify_ready[i]) {
                console.verify_emitted[i] = append_verify_board(i, now_us);
            }
            return;
        }
    }
    /* Board rows describe their scan snapshots. Before the final verdict,
     * discard local PASS if a change became known while those rows drained. */
    bool expired = now_us - console.query_started_us >= CONSOLE_VERIFY_TIMEOUT_US;
    if (!expired && console.verify_assessments[0].verdict == VERIFY_PASS) {
        if (!diagnostic_verify_recheck_local(&console.verify_results[0]))
            return;
        console.verify_assessments[0] = verification_assess(&console.verify_results[0],
                                                         console.verify_version, console.verify_crc);
    }
    verify_verdict_t overall = VERIFY_PASS;
    for (unsigned i = 0; i < 2; ++i) {
        verify_verdict_t verdict = console.verify_assessments[i].verdict;
        if (verdict == VERIFY_FAIL || (verdict == VERIFY_UNVERIFIED && overall == VERIFY_PASS))
            overall = verdict;
    }
    if (overall == VERIFY_PASS && expired)
        overall = VERIFY_UNVERIFIED;
    const char *reason = overall == VERIFY_PASS ? "both_match" : overall == VERIFY_FAIL ? "board_failure"
                                                              : expired ? "expired" : "incomplete";
    appendf("result=%s reason=%s\r\nEND verify\r\n", verify_verdict_name(overall), reason);
    console.verify_active = false;
    append(prompt);
}

static void finish_bootloader(const char *outcome, const char *reason) {
    const char *name = console.config_request ? "config" : "bootloader";
    console.bootloader_active = console.bootloader_reply = false;
    console.bootloader_fence = console.bootloader_drained = false;
    appendf("BEGIN %s\r\nboard=%c result=%s reason=%s\r\nEND %s\r\n",
            name, console.bootloader_target == 0 ? 'A' : 'B', outcome, reason, name);
    console.config_request = false;
    append(prompt);
}

static void begin_console_maintenance(uint8_t target, bool config_request, uint64_t now_us) {
    console.bootloader_target = target;
    console.config_request = config_request;
    if (++console.query_token == 0)
        ++console.query_token;
    maintenance_start_t result = config_request
        ? maintenance_request_config(console.query_token, now_us)
        : maintenance_request(target, console.query_token, now_us);
    if (config_request && result == MAINTENANCE_ALREADY_CONFIG) {
        finish_bootloader("already_active", "no_reboot");
        return;
    }
    if (result != MAINTENANCE_STARTED) {
        const char *reason = result == MAINTENANCE_UPDATE_ACTIVE ? "update_active"
                           : result == MAINTENANCE_REBOOT_PENDING ? "reboot_pending"
                           : result == MAINTENANCE_BAD_ARGUMENT ? "bad_argument" : "busy";
        finish_bootloader("rejected", reason);
        return;
    }
    console.bootloader_active = true;
    console.bootloader_reply = console.bootloader_fence = console.bootloader_drained = false;
    console.bootloader_started_us = now_us;
}

static void poll_bootloader(uint64_t now_us) {
    maintenance_result_t result;
    /* Consume stale results too: a closed terminal cannot inherit authority
     * from the previous session. Core callbacks never touch console state. */
    if (maintenance_poll(&result) && console.bootloader_active && result.token == console.query_token
        && result.target == console.bootloader_target) {
        switch (result.outcome) {
        case MAINTENANCE_LOCAL_READY:
            if (console.bootloader_reply)
                break;
            console.bootloader_reply = true;
            console.bootloader_fence = console.bootloader_drained = false;
            console.bootloader_started_us = now_us;
            const char *name = console.config_request ? "config" : "bootloader";
            appendf("BEGIN %s\r\nboard=%c result=accepted scope=local\r\n"
                    "action=%s\r\nEND %s\r", name, console.board,
                    console.config_request ? "enter_configuration_mode_after_reply"
                                           : "enter_disk_free_usb_rom_after_reply", name);
            break;
        case MAINTENANCE_REMOTE_ACCEPTED:
            finish_bootloader("accepted", "peer_admitted_not_boot_proof");
            break;
        case MAINTENANCE_REMOTE_BUSY: finish_bootloader("rejected", "peer_busy"); break;
        case MAINTENANCE_REMOTE_UPDATE_ACTIVE: finish_bootloader("rejected", "peer_update_active"); break;
        case MAINTENANCE_REMOTE_REBOOT_PENDING: finish_bootloader("rejected", "peer_reboot_pending"); break;
        case MAINTENANCE_TIMEOUT_NOT_SENT: finish_bootloader("not_sent", "queue_timeout"); break;
        case MAINTENANCE_TIMEOUT_UNCONFIRMED: finish_bootloader("unconfirmed", "peer_timeout_or_unsupported"); break;
        default: finish_bootloader("cancelled", "maintenance_aborted"); break;
        }
    }
    uint64_t timeout = console.bootloader_reply ? CONSOLE_BOOTLOADER_TIMEOUT_US
                                               : CONSOLE_BOOTLOADER_PEER_TIMEOUT_US;
    if (console.bootloader_active && now_us - console.bootloader_started_us >= timeout) {
        bool local_reply = console.bootloader_reply;
        maintenance_cancel(console.query_token, now_us);
        /* Already submitted USB bytes cannot be recalled. Discard all other
         * bytes and revoke authorization before reporting the cancellation. */
        console.tx_used = console.tx_sent = 0;
        tud_cdc_write_clear();
        finish_bootloader(local_reply ? "cancelled" : "unconfirmed",
                          local_reply ? "usb_reply_timeout" : "console_timeout");
    }
}

static bool failsafe_hex(const char *p, unsigned length, uint64_t *value) {
    *value = 0;
    for (unsigned i = 0; i < length; ++i) {
        unsigned c = (unsigned char)p[i];
        if (c >= '0' && c <= '9') c -= '0';
        else if (c >= 'a' && c <= 'f') c = c - 'a' + 10;
        else return false;
        *value = (*value << 4) | c;
    }
    return true;
}

static void failsafe_command(uint64_t now_us) {
    failsafe_result_t result = FAILSAFE_INVALID;
    if (!strcmp(console.line, "failsafe status")) {
        result = FAILSAFE_OK;
    } else if (!strncmp(console.line, "failsafe arm ", 13)) {
        const char *p = console.line + 13;
        unsigned seconds;
        if (verify_number(&p, '\0', FAILSAFE_MAX_SECONDS, &seconds))
            result = failsafe_arm(seconds, now_us);
    } else if (console.line_used == 41 && !strncmp(console.line, "failsafe cancel ", 16)
               && console.line[32] == ':') {
        uint64_t boot, token;
        if (failsafe_hex(console.line + 16, 16, &boot)
            && failsafe_hex(console.line + 33, 8, &token))
            result = boot == console.boot_session ? failsafe_cancel((uint32_t)token, now_us)
                                                  : FAILSAFE_STALE;
    }
    const failsafe_state_t *f = failsafe_status(now_us);
    static const char *const results[] = {"ok", "busy", "invalid", "stale", "expired"};
    appendf("BEGIN failsafe\r\nboard=%c board_id=%s boot=%08lx%08lx\r\n"
            "result=%s state=%s token=%08lx remaining_ms=%lu\r\nEND failsafe\r\n",
            console.board, console.board_id, (unsigned long)(console.boot_session >> 32),
            (unsigned long)(uint32_t)console.boot_session, results[result],
            f->expired ? "expired" : f->armed ? "armed" : "disarmed",
            (unsigned long)f->token, (unsigned long)failsafe_remaining_ms(now_us));
}

#if DH_TEST_RIG
static TEST_RIG_CODE void paste_bench_command(uint64_t now_us) {
        bool accepted = !strcmp(console.line, "bench paste status");
        bool capture = console.line_used == 45 && !strncmp(console.line, "bench paste capture ", 20);
        bool tap = console.line_used == 43 && !strncmp(console.line, "bench paste tap ", 16)
            && (console.line[16] == 'A' || console.line[16] == 'B') && console.line[17] == ' ';
        if (capture || tap) {
            unsigned start = capture ? 20 : 18;
            uint64_t boot, token;
            if (console.line[start + 16] == ':'
                && failsafe_hex(console.line + start, 16, &boot)
                && failsafe_hex(console.line + start + 17, 8, &token)
                && boot == console.boot_session)
                accepted = capture ? test_clip_capture((uint32_t)token, now_us)
                    : test_clip_schedule(console.line[16] - 'A', (uint32_t)token, now_us);
        }
        test_clip_status_t r = test_clip_status();
        appendf("BEGIN paste\r\nboard=%c board_id=%s boot=%08lx%08lx\r\n"
                "result=%s sink=%lu pending=%lu taps=%lu reports=%lu hash=%08lx down=%lu active=%lu output=%c\r\nEND paste\r\n",
                console.board, console.board_id, (unsigned long)(console.boot_session >> 32),
                (unsigned long)(uint32_t)console.boot_session, accepted ? "ok" : "rejected",
                (unsigned long)r.sink, (unsigned long)r.pending, (unsigned long)r.taps,
                (unsigned long)r.reports, (unsigned long)r.hash, (unsigned long)r.down,
                (unsigned long)r.active, (int)('A' + r.output));
    }
#endif

#if DH_CRASH_RECORD
#if DH_TEST_RIG && defined(DH_TEST_RIG_SCRATCH)
#define CRASH_BRIEF_TEXT __attribute__((section(".scratch_y.crash_brief_text")))
__attribute__((section(".scratch_y.crash_brief"), noinline))
#else
#define CRASH_BRIEF_TEXT
#endif
static void crash_brief(void) {
    /* Human triage uses only the immutable, startup-validated previous record.
     * The full sealed `crash` response remains the machine evidence format. */
    const crash_runtime_t *r = diagnostic_crash_previous();
    static const char prefix[] CRASH_BRIEF_TEXT = "%c %s prev=";
    static const char absent[] CRASH_BRIEF_TEXT = "none reset=%lx\r\n";
    static const char reason[] CRASH_BRIEF_TEXT = " reset=%lx why=%s";
    static const char transport[] CRASH_BRIEF_TEXT = " P=%lu/%lu U=%lx/%lx/%lx";
    static const char image[] CRASH_BRIEF_TEXT = "\r\nI=%08lx T=";
    static const char task[] CRASH_BRIEF_TEXT = "%08lx/%lx";
    static const char dma[] CRASH_BRIEF_TEXT = " D=%02x/%02x/%02x R=%lu/%lu";
    appendf(prefix, console.board, build);
    if (!(r->flags & CRASH_PREVIOUS_HEADER)) {
        appendf(absent, (unsigned long)r->reset_reason);
        return;
    }
    append_version(r->previous.header.build);
    const crash_terminal_t *t = &r->previous.terminal;
    const char *cause = !(r->flags & CRASH_PREVIOUS_TERMINAL) ? "unknown"
        : t->cause == CRASH_DEADLINE ? "deadline" : "core1_stale";
    appendf(reason, (unsigned long)r->reset_reason, cause);
    if (r->flags & CRASH_PREVIOUS_TERMINAL)
        appendf(transport, (unsigned long)t->transport.phase_before,
                (unsigned long)t->transport.phase_after, (unsigned long)t->transport.flags,
                (unsigned long)t->transport.errors, (unsigned long)t->transport.dma_enabled);
    else append(" P=? U=?");
    appendf(image, (unsigned long)r->previous.header.image_crc);
    for (unsigned core = 0; core < 2; ++core) {
        const crash_breadcrumb_t *b = crash_record_latest(&r->previous, core);
        if (core) append(",");
        if (b) appendf(task, (unsigned long)b->task, (unsigned long)b->detail);
        else append("-");
    }
    if (r->flags & CRASH_PREVIOUS_TERMINAL)
        appendf(dma, dma_flags(&t->transport.dma[0]), dma_flags(&t->transport.dma[1]),
                dma_flags(&t->transport.dma[2]), (unsigned long)t->transport.dma[0].remaining,
                (unsigned long)t->transport.dma[0].dreq);
    else append(" D=? R=?");
    append("\r\n");
}
#undef CRASH_BRIEF_TEXT
#endif

/* Two fixed 26-byte lines per tick fit the 64-byte CDC budget. Never wait
 * for output space or allow a stalled reader to prolong the edge hold. */
static void emit_edge(void) {
    bool finished = !edge_trace_armed();
    for (unsigned i = 0; i < 2; ++i) {
        edge_sample_t s;
        if (!edge_trace_read(&s)) {
            if (finished && !tud_cdc_available()) {
                uint32_t count, drops;
                bool invalid;
                edge_trace_result(&count, &drops, &invalid);
                appendf("END edge count=%lu drops=%lu status=%s\r\n",
                        (unsigned long)count, (unsigned long)drops, invalid ? "invalid" : "ok");
                edge_trace_stop();
                console.edge_stream = false;
                append(prompt);
            }
            break;
        }
        appendf("%06lx%04x%04x%04x%04x%02x\r\n", (unsigned long)s.t_us,
                (unsigned)(uint16_t)s.dx, (unsigned)(uint16_t)s.dy,
                (unsigned)s.x, (unsigned)s.y, (unsigned)s.flags);
    }
}

static void command(uint64_t now_us) {
    console.line[console.line_used] = '\0';
    if (console.line_error == LINE_TOO_LONG) {
        append("ERROR line too long (maximum 63 characters)\r\n");
    } else if (console.line_error == LINE_INVALID) {
        append("ERROR command must contain printable ASCII characters\r\n");
    }
#if DH_TEST_RIG
    else if (!strncmp(console.line, "bench paste ", 12)) {
        paste_bench_command(now_us);
    }
    else if (!strncmp(console.line, "bench", 5)) {
        bool accepted = !strcmp(console.line, "bench status");
        /* Fixed-width hex keeps this bounded and avoids sscanf's permissive
         * integer conversions. Boot/token must belong to the current arm. */
        if (console.line_used == 50 && !strncmp(console.line, "bench uart ", 11)
            && console.line[15] == ' ' && console.line[24] == ' '
            && console.line[41] == ':') {
            uint64_t count, interval, boot, token;
            if (failsafe_hex(console.line + 11, 4, &count)
                && failsafe_hex(console.line + 16, 8, &interval)
                && failsafe_hex(console.line + 25, 16, &boot)
                && failsafe_hex(console.line + 42, 8, &token)
                && boot == console.boot_session)
                accepted = test_rig_start((uint32_t)count, (uint32_t)interval,
                                         (uint32_t)token, now_us);
        }
        test_rig_status_t r = test_rig_status();
        appendf("BEGIN bench\r\nboard=%c board_id=%s boot=%08lx%08lx\r\n"
                "result=%s remaining=%lu sent=%lu received=%lu gaps=%lu\r\nEND bench\r\n",
                console.board, console.board_id, (unsigned long)(console.boot_session >> 32),
                (unsigned long)(uint32_t)console.boot_session, accepted ? "ok" : "rejected",
                (unsigned long)r.remaining, (unsigned long)r.sent,
                (unsigned long)r.received, (unsigned long)r.gaps);
    }
#endif
    else if (strcmp(console.line, "help") == 0) {
        append("BEGIN help\r\n"
               "DeskHop console - diagnostics and disruptive maintenance.\r\n"
               "\r\n"
               "  help\r\n"
               "  status\r\n"
               "  link [watch]  UART/DMA; 60s, Ctrl-C stops.\r\n"
               "  history [count]  Events (1..64; default 16).\r\n"
               "  verify <build> <crc32>\r\n"
               "  bootloader A|B DISRUPTIVE: selected board enters disk-free USB ROM.\r\n"
               "  config DISRUPTIVE: connected board enters configuration mode.\r\n"
               "  clipboard <session>   Local binary clipboard helper; close to release port.\r\n"
               "  failsafe status|arm <5..300>|cancel <boot:token>  Local reboot timer.\r\n"
#if DH_CRASH_RECORD
               "  crash [brief]  Previous watchdog record; local, read-only.\r\n"
#endif
               "  edge left|right  Calibration: hold A edges and log motion for 5s.\r\n"
               "\r\n"
               "Diagnostics are read-only. Status/history/verify query both boards\r\n"
               "with bounded peer timeouts; link is local only.\r\n"
               "Bootloader requires physical A or B; no default/both. Upload with picotool\r\n"
               "on the target's USB-connected computer; peer acceptance is not boot proof.\r\n"
               "Core counts are checkpoints; peer progress compares status queries.\r\n"
               "History is volatile; event ages align approximately.\r\n"
               "GAP means unavailable data.\r\n"
               "Verify CRC: full 256KiB firmware including metadata; configuration excluded.\r\n"
               "PASS describes a fresh scan; rerun verify after changes.\r\n"
               "Status image CRC is boot metadata only.\r\n"
               "END help\r\n");
#if DH_CRASH_RECORD
    } else if (!strcmp(console.line, "crash brief")) {
        crash_brief();
    } else if (!strcmp(console.line, "crash")) {
        const crash_runtime_t *r = diagnostic_crash_previous();
        appendf("BEGIN crash\r\nboard=%c board_id=%s boot=%08lx%08lx\r\n"
                "reset_reason=%08lx flags=%08lx words=",
                console.board, console.board_id, (unsigned long)(console.boot_session >> 32),
                (unsigned long)(uint32_t)console.boot_session,
                (unsigned long)r->reset_reason, (unsigned long)r->flags);
        /* Previous data is immutable for this boot, sanitized on startup, and
         * consists solely of fixed-width diagnostic words. No live lock needed. */
        for (unsigned offset = 0; offset < sizeof(r->previous); offset += 4) {
            uint32_t word;
            memcpy(&word, (const uint8_t *)&r->previous + offset, sizeof(word));
            appendf("%08lx", (unsigned long)word);
        }
        append("\r\nEND crash\r\n");
#endif
    } else if (!strcmp(console.line, "edge left") || !strcmp(console.line, "edge right")) {
        console.edge_stream = console.board == 'A' && edge_trace_start(console.line[5] == 'l', now_us);
        if (console.edge_stream)
            appendf("BEGIN %s\r\n", console.line);
        else
            append("ERROR edge unavailable\r\n");
    } else if (!strcmp(console.line, "failsafe") || !strncmp(console.line, "failsafe ", 9)) {
        failsafe_command(now_us);
    } else if (strncmp(console.line, "clipboard", 9) == 0) {
        uint64_t session = 0;
        bool valid = console.line_used == 26 && console.line[9] == ' ';
        for (unsigned i = 10; valid && i < 26; ++i) {
            unsigned c = (unsigned char)console.line[i];
            if (c >= '0' && c <= '9') c -= '0';
            else if (c >= 'a' && c <= 'f') c = c - 'a' + 10;
            else { valid = false; break; }
            session = (session << 4) | c;
        }
        if (valid && session
            && clipboard_cdc_open(session, console.boot_session, now_us)) {
            console.clipboard_mode = true;
            console.line_used = 0;
            console.line_error = LINE_OK;
            return; /* Binary HELLO follows the command echo, with no prompt. */
        }
        append("ERROR clipboard unavailable\r\n");
    } else if (strcmp(console.line, "link") == 0) {
        link_snapshot();
    } else if (strcmp(console.line, "link watch") == 0) {
        link_snapshot();
        console.link_until_us = now_us + UINT64_C(60000000);
        console.link_due_us = now_us + UINT64_C(1000000);
    } else if (strcmp(console.line, "status") == 0) {
        append("BEGIN status\r\n");
        append_local(now_us);
        if (++console.query_token == 0)
            ++console.query_token;
        console.query_started_us = now_us;
        console.peer_ready = false;
        console.peer_waiting = diagnostic_peer_request(console.query_token, now_us);
        if (!console.peer_waiting)
            finish_status("busy");
    } else if (strcmp(console.line, "history") == 0
               || strncmp(console.line, "history ", 8) == 0) {
        unsigned count;
        if (history_count(console.line, &count))
            begin_history(count, now_us);
        else
            append("ERROR usage: history [count] (decimal 1..64)\r\n");
    } else if (strcmp(console.line, "verify") == 0 || strncmp(console.line, "verify ", 7) == 0) {
        uint16_t version;
        uint32_t crc;
        if (verify_arguments(console.line, &version, &crc))
            begin_verify(version, crc, now_us);
        else
            append("ERROR usage: verify <major.minor> <8 hex CRC32 digits>\r\n");
    } else if (strcmp(console.line, "bootloader") == 0 || strncmp(console.line, "bootloader ", 11) == 0) {
        if (strcmp(console.line, "bootloader A") == 0 || strcmp(console.line, "bootloader B") == 0) {
            begin_console_maintenance((uint8_t)(console.line[11] - 'A'), false, now_us);
            console.line_used = 0;
            console.line_error = LINE_OK;
            return; /* The asynchronous response (or rejection) owns its prompt. */
        }
        append("ERROR usage: bootloader A|B (physical board; exactly one target)\r\n");
    } else if (strcmp(console.line, "config") == 0 || strncmp(console.line, "config ", 7) == 0) {
        if (strcmp(console.line, "config") == 0) {
            begin_console_maintenance((uint8_t)(console.board - 'A'), true, now_us);
            console.line_used = 0;
            console.line_error = LINE_OK;
            return;
        }
        append("ERROR usage: config (connected board; no arguments)\r\n");
    } else if (console.line_used != 0) {
        append("ERROR unknown command; type help\r\n");
    }
    console.line_used = 0;
    console.line_error = LINE_OK;
    if (!console.peer_waiting && !console.history_active && !console.verify_active
        && !console.bootloader_active && !console.link_until_us && !console.edge_stream)
        append(prompt);
}

static void transmit(void) {
    unsigned remaining = console.tx_used - console.tx_sent;
    unsigned available = tud_cdc_write_available();
    unsigned count = remaining < available ? remaining : available;
    if (count > CONSOLE_TX_BUDGET)
        count = CONSOLE_TX_BUDGET;
    if (count) {
        console.bootloader_drained = false;
        console.tx_sent += tud_cdc_write(console.tx + console.tx_sent, count);
    }
    /* Flush only asks TinyUSB to submit what fits; it never waits for a host. */
    tud_cdc_write_flush();
    if (console.tx_sent == console.tx_used)
        console.tx_sent = console.tx_used = 0;
}

void console_task(uint64_t now_us) {
    console.now_us = now_us;
    if (!tud_cdc_connected()) {
        if (console.connected)
            console_disconnect();
        poll_history_peer();
        poll_verify(now_us);
        poll_bootloader(now_us);
        return;
    }
    if (!console.connected) {
        console.connected = true;
        append("\r\nDeskHop diagnostic console. Type help.\r\n");
        append(prompt);
    }

    if (console.clipboard_mode) {
        /* Mode remains latched after an error: never interpret binary text as
         * console commands. DTR close/reopen is the sole way back to diagnostics.
         * No clipboard byte is echoed or passed to the text line parser. */
        if (console.tx_used) { transmit(); return; }
        bool alive = clipboard_cdc_alive(now_us);
        for (unsigned i = 0; i < CONSOLE_RX_BUDGET; ++i) {
            int value = tud_cdc_read_char();
            if (value < 0) break;
            if (alive) clipboard_cdc_receive((uint8_t)value, now_us);
        }
        size_t length;
        const uint8_t *bytes = clipboard_cdc_output(&length, now_us);
        unsigned available = tud_cdc_write_available();
        if (length > available) length = available;
        if (length > CONSOLE_TX_BUDGET) length = CONSOLE_TX_BUDGET;
        if (length) clipboard_cdc_consumed(tud_cdc_write(bytes, (uint32_t)length));
        tud_cdc_write_flush();
        return;
    }

    /* The result queue crosses cores. Consume at most one per tick, including
       late replies from a disconnected terminal; only this query can finish. */
    peer_status_result_t result;
    if (diagnostic_peer_poll(&result) && console.peer_waiting && !console.peer_ready
        && result.token == console.query_token) {
        console.peer_result = result;
        console.peer_ready = true;
    }

    poll_history_peer();
    poll_verify(now_us);
    poll_bootloader(now_us);
    /* Capture continues even while USB output is stalled. */
    capture_history_tick(now_us);
    if (console.edge_stream) {
        /* Don't defer pasted commands until an unattended calibration
         * finishes. Drop RX even when a blocked host cannot accept TX. */
        for (unsigned i = 0; i < CONSOLE_RX_BUDGET; ++i)
            if (tud_cdc_read_char() < 0) break;
        console.previous_cr = false;
        edge_trace_tick(now_us);
    }

    transmit();
    if (console.tx_used)
        return;

    if (console.edge_stream) {
        emit_edge();
        return;
    }
    if (console.link_until_us) {
        /* Human-operated observation survives loss of the DeskHop keyboard:
         * after starting watch, the terminal needs no more key input. Never
         * queue old samples or query the peer; slow readers get fresh samples
         * at most once per second. All other firmware tasks continue. */
        for (unsigned i = 0; i < CONSOLE_RX_BUDGET; ++i) {
            int value = tud_cdc_read_char();
            if (value < 0) break;
            if (value == 3) {
                console.link_until_us = 0;
                append("^C\r\n");
                append(prompt);
                return;
            }
        }
        if (now_us >= console.link_until_us) {
            console.link_until_us = 0;
            append(prompt);
        } else if (now_us >= console.link_due_us) {
            link_snapshot();
            console.link_due_us = now_us + UINT64_C(1000000);
        }
        return;
    }

    if (console.bootloader_active) {
        if (console.bootloader_reply && console.bootloader_drained) {
            console.bootloader_drained = false;
            if (!console.bootloader_fence) {
                /* A final one-byte transfer is necessarily short. Waiting for
                 * its completion also covers TinyUSB's preceding full-packet
                 * ZLP, which may be submitted after the earlier callback. */
                console.bootloader_fence = true;
                append("\n");
            } else {
                maintenance_console_reply_complete(console.query_token, now_us);
                console.bootloader_reply = false;
            }
        }
        return;
    }

    if (console.verify_active) {
        emit_verify_tick(now_us);
        return;
    }

    if (console.history_active) {
        emit_history_tick();
        return;
    }

    if (console.peer_waiting) {
        if (console.peer_ready) {
            if (console.peer_result.outcome == PEER_STATUS_OK) {
                append_peer();
                finish_status("ok");
            } else {
                finish_status(console.peer_result.outcome == PEER_STATUS_TIMEOUT
                              ? "timeout_or_unsupported" : "invalid");
            }
        } else if (now_us - console.query_started_us >= CONSOLE_PEER_TIMEOUT_US) {
            /* Remain bounded even if core 1 cannot deliver a result. */
            finish_status("timeout_or_unsupported");
        } else {
            return;
        }
        append(prompt);
        return;
    }

    /* Stop after one completed command or a fixed number of input bytes.
     * Leaving the remaining bytes in TinyUSB lets bulk OUT apply backpressure. */
    for (unsigned i = 0; i < CONSOLE_RX_BUDGET; ++i) {
        int value = tud_cdc_read_char();
        if (value < 0)
            break;
        char c = (char)value;
        if (console.previous_cr && c == '\n') {
            console.previous_cr = false;
            continue;
        }
        console.previous_cr = c == '\r';
        if (c == '\r' || c == '\n') {
            append("\r\n");
            command(now_us);
            break;
        }
        if (c == 3) { /* Ctrl-C */
            console.line_used = 0;
            console.line_error = LINE_OK;
            append("^C\r\n");
            append(prompt);
            break;
        }
        if (console.line_error != LINE_OK)
            continue;
        if (c == '\b' || c == 127) {
            if (console.line_used) {
                --console.line_used;
                append("\b \b");
            }
        } else if (value < 32 || value > 126) {
            console.line_error = LINE_INVALID;
        } else if (console.line_used == sizeof(console.line) - 1) {
            console.line_error = LINE_TOO_LONG;
        } else {
            console.line[console.line_used++] = c;
            console.tx[console.tx_used++] = c;
        }
    }
}

void tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts) {
    (void)rts;
    if (itf == 0 && !dtr)
        console_disconnect();
}

void tud_cdc_tx_complete_cb(uint8_t itf) {
    /* This callback is actual host IN-transfer completion, not a FIFO flush.
     * It only marks evidence; the next core-0 task may authorize maintenance. */
    if (itf == 0 && console.bootloader_active && console.bootloader_reply
        && console.tx_used == 0 && tud_cdc_write_available() == CFG_TUD_CDC_TX_BUFSIZE)
        console.bootloader_drained = true;
}
#endif
