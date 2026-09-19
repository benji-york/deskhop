/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "crash_record.h"
#include <stddef.h>
#include <stdatomic.h>
#include <string.h>

/* Small word hash for detecting torn/corrupt retained records, not authenticity.
 * Zero is always an uncommitted seal. No lookup table, lock or allocation. */
static uint32_t seal(const void *input, unsigned count) {
    const unsigned char *bytes = input;
    uint32_t hash = UINT32_C(2166136261);
    while (count--) {
        uint32_t word;
        memcpy(&word, bytes, sizeof(word));
        bytes += sizeof(word);
        hash = (hash ^ word) * UINT32_C(16777619);
    }
    return hash ? hash : 1;
}

bool crash_breadcrumb_valid(const crash_breadcrumb_t *b) {
    return b->seal && b->seal == seal(b, 3);
}

const crash_breadcrumb_t *crash_record_latest(const crash_record_t *r, unsigned core) {
    if (core > 1) return NULL;
    const crash_breadcrumb_t *a = &r->cores[core][0], *b = &r->cores[core][1];
    bool va = crash_breadcrumb_valid(a), vb = crash_breadcrumb_valid(b);
    if (!va) return vb ? b : NULL;
    if (!vb) return a;
    /* Only adjacent committed sequences can occupy this pair, including wrap. */
    if (a->sequence + 1u == b->sequence) return b;
    if (b->sequence + 1u == a->sequence) return a;
    return NULL;
}

void crash_record_init(volatile crash_record_t *r, crash_runtime_t *s,
                       uint32_t reset_reason, uint32_t build, uint32_t image_crc,
                       uint64_t boot, uint32_t role) {
    memset(s, 0, sizeof(*s));
    s->reset_reason = reset_reason;
    /* Core 1 is not running and DMA never points here during startup. */
    crash_header_t old = r->header;
    if (reset_reason && old.schema == CRASH_RECORD_SCHEMA && old.role == role
        && (old.boot_lo || old.boot_hi) && old.seal == seal(&old, 6)) {
        s->previous = *r;
        s->flags |= CRASH_PREVIOUS_HEADER;
        for (unsigned core = 0; core < 2; ++core)
            for (unsigned slot = 0; slot < 2; ++slot)
                if (!crash_breadcrumb_valid(&s->previous.cores[core][slot]))
                    memset(&s->previous.cores[core][slot], 0, sizeof(crash_breadcrumb_t));
        crash_terminal_t *t = &s->previous.terminal;
        if (t->cause >= CRASH_DEADLINE && t->cause <= CRASH_CORE1_STALE
            && t->seal == seal(t, (sizeof(*t) / 4) - 1))
            s->flags |= CRASH_PREVIOUS_TERMINAL;
        else
            memset(t, 0, sizeof(*t));
    }
    /* Invalidate the header before touching any other retained word. */
    r->header.seal = 0;
    atomic_thread_fence(memory_order_release);
    volatile unsigned char *bytes = (volatile unsigned char *)r;
    for (unsigned i = 0; i < sizeof(*r); ++i) bytes[i] = 0;
    crash_header_t fresh = {CRASH_RECORD_SCHEMA, build, image_crc, (uint32_t)boot,
                           (uint32_t)(boot >> 32), role, 0};
    fresh.seal = seal(&fresh, 6);
    r->header.schema = fresh.schema;
    r->header.build = fresh.build;
    r->header.image_crc = fresh.image_crc;
    r->header.boot_lo = fresh.boot_lo;
    r->header.boot_hi = fresh.boot_hi;
    r->header.role = fresh.role;
    atomic_thread_fence(memory_order_release);
    r->header.seal = fresh.seal;
    s->flags |= CRASH_ACTIVE;
}

void crash_record_task(volatile crash_record_t *r, crash_runtime_t *s,
                       unsigned core, uint32_t task, uint32_t detail) {
    if (core > 1 || !(s->flags & CRASH_ACTIVE) || r->terminal.cause) return;
    uint32_t sequence = ++s->sequence[core];
    crash_breadcrumb_t b = {sequence, task, detail, 0};
    b.seal = seal(&b, 3);
    volatile crash_breadcrumb_t *slot = &r->cores[core][sequence & 1u];
    slot->seal = 0;
    atomic_thread_fence(memory_order_release);
    slot->sequence = b.sequence;
    slot->task = b.task;
    slot->detail = b.detail;
    atomic_thread_fence(memory_order_release);
    slot->seal = b.seal;
}

void crash_record_detail(volatile crash_record_t *r, crash_runtime_t *s,
                         unsigned core, uint32_t detail) {
    if (core > 1 || !(s->flags & CRASH_ACTIVE) || r->terminal.cause) return;
    /* Same-core single writer; a phase retains the enclosing task address. */
    uint32_t task = r->cores[core][s->sequence[core] & 1u].task;
    crash_record_task(r, s, core, task, detail);
}

bool crash_record_begin(volatile crash_record_t *r, const crash_runtime_t *s, uint32_t cause) {
    if (!(s->flags & CRASH_ACTIVE) || r->terminal.cause
        || cause < CRASH_DEADLINE || cause > CRASH_CORE1_STALE) return false;
    r->terminal.cause = cause;
    atomic_thread_fence(memory_order_release);
    return true;
}

void crash_record_finish(volatile crash_record_t *r, uint32_t uptime_us,
                         const diagnostic_transport_snapshot_t *transport) {
    if (!r->terminal.cause || r->terminal.seal) return;
    crash_terminal_t t = {.cause = r->terminal.cause, .uptime_us = uptime_us, .transport = *transport};
    t.seal = seal(&t, (sizeof(t) / 4) - 1);
    r->terminal.uptime_us = t.uptime_us;
    r->terminal.transport = t.transport;
    atomic_thread_fence(memory_order_release);
    r->terminal.seal = t.seal;
}

void crash_record_resumed(volatile crash_record_t *r) {
    if (r->terminal.cause != CRASH_CORE1_STALE) return;
    /* Invalidate the snapshot before allowing either core to write again.
     * Startup sanitizes this unsealed terminal if reset interrupts recovery. */
    r->terminal.seal = 0;
    atomic_thread_fence(memory_order_release);
    r->terminal.cause = 0;
}
