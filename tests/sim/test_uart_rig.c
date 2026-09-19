#include "main.h"
#include "clipboard.h"
#include "test_rig.h"
#include <assert.h>
#include <stdio.h>
void sim_init(uint8_t, void (*)(int,int,int,const void *,int));
void sim_destroy(void);
void sim_set_time(uint64_t);
void sim_host(int,int);
void sim_rx_byte(uint8_t);

static unsigned hid, uart_frames, ordinary;
static void event(int kind, int a, int b, const void *data, int length) {
    (void)a; (void)b;
    if (kind == 1) ++hid;
    if (kind != 2) return;
    assert(length == RAW_PACKET_LENGTH);
    uart_packet_t packet;
    assert(read_raw_packet(data, &packet));
    if (packet.type != CLIPBOARD_MSG) { ++ordinary; return; }
    assert(packet.data[0] == 0 && packet.data[1] == 0xa7); /* Cannot admit a paste. */
    ++uart_frames;
    for (int i = 0; i < length; ++i) sim_rx_byte(((const uint8_t *)data)[i]);
}

int main(void) {
    sim_init(0, event);
    sim_host(1, 0);
    uint64_t now = 1000000;
    sim_set_time(now);
    uint8_t payload[8];
    assert(!test_rig_start(1000, 1000, 1, now));
    assert(failsafe_arm(5, now) == FAILSAFE_OK);
    for (unsigned n = 0; n < 6; ++n) {
        const uint32_t invalid[][3] = {{0,1000,1},{20001,100,1},{1,99,1},
                                      {1,100001,1},{1000,1000,2},{20000,1000,1}};
        assert(!test_rig_start(invalid[n][0], invalid[n][1], invalid[n][2], now));
    }
    assert(test_rig_start(1000, 1000, 1, now));
    assert(!test_rig_start(1, 1000, 1, now));
    unsigned before_hid = hid;
    /* Ordinary traffic wins over the bench stream. */
    assert(queue_packet_try(NULL, FLASH_LED_MSG, 0));
    process_uart_tx_task(&global_state);
    assert(ordinary && uart_frames == 0);
    for (unsigned i = 0; i < 1000; ++i) {
        now += 1000; sim_set_time(now);
        process_uart_tx_task(&global_state);
        packet_receiver_task(&global_state);
        clipboard_usb_task(&global_state);
        assert(test_rig_status().sent == i + 1);
        assert(test_rig_status().received == i + 1);
        assert(test_rig_status().gaps == 0);
        assert(!test_rig_next(payload, now)); /* No catch-up at identical time. */
    }
    assert(uart_frames == 1000 && hid == before_hid);
    assert(test_rig_status().remaining == 0);
    assert(test_rig_start(10, 1000, 1, now));
    assert(test_rig_next(payload, now));
    assert(failsafe_cancel(1, now) == FAILSAFE_OK);
    assert(!test_rig_next(payload, now + 1000) && test_rig_status().remaining == 0);
    assert(failsafe_arm(5, now) == FAILSAFE_OK);
    assert(test_rig_start(10, 1000, 2, now));
    test_rig_stop();
    assert(!test_rig_next(payload, now));
    assert(global_state.failsafe.armed); /* Controller loss cannot cancel recovery. */
    assert(test_rig_start(10, 1000, 2, now));
    now = global_state.failsafe.deadline_us;
    assert(!test_rig_next(payload, now));
    assert(!test_rig_start(1, 1000, 2, now));
    sim_destroy();
    puts("UART rig: guarded bounds, 1000 real framed/parsed/erased packets, no HID, priority and loss/expiry stop passed");
}
