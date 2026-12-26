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

#include <stdint.h>
#include "flash.h"
#include "fw_update.h"
#include "fw_batch_state.h"
#include "failsafe.h"
#include "packet.h"
#include "reboot_hotkey.h"
#include "screen.h"
#include "selection.h"
#include "zoom_tracker.h"

typedef void (*action_handler_t)();

typedef struct { // Maps message type -> message handler function
    enum packet_type_e type;
    action_handler_t handler;
} uart_handler_t;

typedef struct {
    uint8_t modifier;                 // Which modifier is pressed
    uint8_t keys[KEYS_IN_USB_REPORT]; // Which keys need to be pressed
    uint8_t key_count;                // How many keys are pressed
    action_handler_t action_handler;  // What to execute when the key combination is detected
    bool pass_to_os;                  // True if we are to pass the key to the OS too
    bool acknowledge;                 // True if we are to notify the user about registering keypress
    bool exact;                       // Maintenance: no extras, trigger only on a new press
} hotkey_combo_t;

typedef struct TU_ATTR_PACKED {
    uint8_t buttons;
    int16_t x;
    int16_t y;
    int8_t wheel;
    int8_t pan;
    uint8_t mode;
} mouse_report_t;

/* What the host will see when the mouse queue drains. Reports stay queued
 * until USB accepts them; a bus reset discards both queue and history. */
typedef struct {
    uint32_t generation;    // Identify a remount during a blocking focus change.
    int16_t absolute_x, absolute_y;
    uint16_t wake_through;  // Number of queued entries through the last non-repair.
    uint8_t buttons[2];     // ABSOLUTE and RELATIVE have independent button latches.
    uint8_t pending_up;     // Release bits that did not fit at the FIFO tail.
} mouse_output_t;

typedef struct TU_ATTR_PACKED {
    uint8_t buttons;
    int8_t wheel;
    int8_t pan;
    uint8_t mode;
} mouse_nonmotion_report_t;

typedef struct {
    uint8_t tip_pressure;
    uint8_t buttons; // Digitizer buttons
    uint16_t x;      // X coordinate (0-32767)
    uint16_t y;      // Y coordinate (0-32767)
} touch_report_t;

typedef struct {
    uint8_t instance;
    uint8_t report_id;
    uint8_t type;
    uint8_t len;
    uint8_t data[CONFIG_PACKET_LENGTH];
} hid_generic_pkt_t;

typedef enum { IDLE, READING_PACKET, PROCESSING_PACKET } receiver_state_t;

typedef struct {
    uint32_t address;         // Address we're sending to the other box
    uint32_t checksum;
    uint32_t peer_checksum;   // Build-time checksum advertised by the source
    uint32_t requested_at_us; // When the outstanding word was last requested
    uint32_t progressed_at_us;// When the last valid word was received
    uint16_t version;
    fw_update_source_t source;// Peer pull and host UF2 drop must never be mixed
    bool image_dirty;         // At least one page of the running image was overwritten
    bool request_pending;     // Only an outstanding request may accept a response
    bool byte_done;           // Has the byte been successfully transferred
    bool page_pending;        // One validated complete page owns the next flash write
    bool upgrade_in_progress; // True if firmware transfer from the other box is in progress
} fw_upgrade_state_t;

typedef struct {
    uint32_t magic_header;
    uint32_t version;

    uint8_t force_mouse_boot_mode;
    uint8_t force_kbd_boot_protocol;

    uint8_t kbd_led_as_indicator;
    uint8_t hotkey_toggle;
    uint8_t enable_acceleration;

    uint8_t enforce_ports;
    uint16_t jump_threshold;

    output_t output[NUM_SCREENS];
    uint32_t screensaver_system_timeout_sec;

    // Keep checksum at the end of the struct
    uint32_t checksum;
} config_t;


/* Core 1 owns pointer integration. Helper ownership and position exchanges
 * with core 0 use firmware_update_lock. Never persisted. */
typedef struct {
    bool route_here, peer_routes;  // Core 1, negotiated via mouse button sync
    bool enabled;                  // Core 0, scoped to a live helper connection
    bool uc_owned;                 // Universal Control took A's pointer this session
    bool active, held, keep_awake; // Core 1 publishes to core 0
    bool edge_only;                // Only rightward motion since this query
    uint32_t excursion, query;
    uint64_t query_after, reply_deadline, position_until;
    uint64_t recover_after;        // Grace for a fresh helper session after disconnect
    uint16_t x, y;                 // x == 0 means no answer
} pointer_return_t;

/*==============================================================================
 *  Device State
 *==============================================================================*/
typedef struct {
    uint8_t kbd_dev_addr; // Address of the Keyboard device
    uint8_t kbd_instance; // Keyboard instance (d'uh - isn't this a useless comment)

    uint8_t keyboard_leds_desired[NUM_SCREENS];  // Raw host LED state (index 0 = A, index 1 = B)
    uint8_t keyboard_leds_actual[NUM_SCREENS];   // Actual state of keyboard LEDs
    uint64_t last_activity[NUM_SCREENS];   // Activity delivered to each output
    uint64_t direct_activity[NUM_SCREENS]; // Physical input originating on this Pico
    uint64_t peer_activity[NUM_SCREENS];   // Physical input originating on the peer Pico
    uint8_t direct_activity_valid;          // Bitmask for direct_activity
    uint8_t peer_activity_valid;            // Bitmask for peer_activity
    // Only this Pico drives its host. Protected by the config lock, never persisted.
    bool screensaver_override_active;       // DISABLED is itself a valid override
    uint8_t screensaver_override_mode;
    bool led_input_seen;                    // A local input edge occurred, even at time zero
    uint64_t led_input_local, led_input_peer; // Core 1, both in this Pico's clock
    uint32_t core1_last_loop_pass;       // Timestamp of last core1 loop execution
    uint8_t active_output;               // Currently selected output (0 = A, 1 = B)
    selection_state_t selection;         // Runtime token; short firmware-lock snapshots
    uint8_t board_role;                  // Which board are we running on? (0 = A, 1 = B, etc.)

    hid_keyboard_report_t local_kbd_states[MAX_DEVICES]; // Store keyboard states
    hid_keyboard_report_t remote_kbd_state;              // Store combined remote keyboard state
    reboot_hotkey_sequence_t reboot_hotkey_sequence;     // Guarded reboot tap progress
    reboot_hotkey_source_t reboot_hotkey_source[MAX_DEVICES]; // Per-keyboard held-Q state
    uint8_t max_kbd_idx;                                 // Store largest kbd_idx seen
    uint8_t local_modifiers;                             // Modifier state from locally attached keyboards
    uint8_t peer_modifiers;                              // Modifier state mirrored by the other Pico
    uint64_t peer_modifiers_last_seen;                   // Local receipt time of the peer's latest heartbeat

    int16_t pointer_x; // Store and update the location of our mouse pointer
    int16_t pointer_y;
    int16_t mouse_buttons; // Store and update the state of mouse buttons
    uint8_t local_mouse_buttons; // OR of attached interfaces; never includes peer input.
    uint8_t peer_mouse_buttons;
    bool peer_mouse_state_known; // Peer understands source-owned mouse reports.
    pointer_return_t pointer_return;

    config_t config;       // Device configuration, loaded from flash or defaults used
    queue_t hid_queue_out; // Queue that stores outgoing hid messages
    queue_t kbd_queue;     // Queue that stores keyboard reports
    hid_keyboard_report_t kbd_latest; // Durable tail if the FIFO fills
    bool kbd_latest_pending;
    uint32_t kbd_host_generation;
    uint32_t kbd_remote_generation;
    queue_t mouse_queue;   // Queue that stores mouse reports
    mouse_output_t mouse_output;
    queue_t uart_tx_queue; // Queue that stores outgoing packets

    hid_interface_t iface[MAX_DEVICES][MAX_INTERFACES]; // Store info about HID interfaces
    uart_packet_t in_packet;

    /* DMA */
    uint32_t dma_ptr;             // Stores info about DMA ring buffer last checked position
    uint64_t uart_partial_since; // Bounded lifetime for an incomplete wire frame
    uint32_t uart_partial_cursor;
    bool uart_partial;
    uint64_t uart_idle_since;
    uint32_t uart_idle_writer;
    uint16_t uart_idle_scrub, uart_idle_scan;
    bool uart_idle_seen;
    uint32_t dma_rx_channel;      // DMA RX channel we're using to receive
    uint32_t dma_control_channel; // DMA channel that controls the RX transfer channel
    uint32_t dma_tx_channel;      // DMA TX channel we're using to send

    /* Firmware */
    fw_upgrade_state_t fw;           // State of the firmware upgrader
    fw_batch_state_t batch;          // Optional, negotiated UART-v1 page transfer
    firmware_metadata_t _running_fw; // RAM copy of running fw metadata
    uint32_t peer_fw_last_seen_us;    // Last heartbeat, used for stalled-pull recovery
    bool reboot_requested;           // If set, stop updating watchdog
    /* Only core 0's validated WebHID callback and UART TX task own these flags.
       Keep bootloader sequencing separate from watchdog-driven reboots. */
    bool config_bootloader_peer_pending;
    bool config_bootloader_local_pending;
    /* Protected by firmware_update_lock; console maintenance reserves a clean
       image while it waits for USB/UART completion, without arming watchdog. */
    bool maintenance_reserved;
    failsafe_state_t failsafe;
    bool maintenance_source_seen;
    uint64_t maintenance_source_last_us;
    uint64_t config_mode_timer;      // Counts how long are we to remain in config mode

    uint8_t page_buffer[FLASH_PAGE_SIZE]; // For firmware-over-serial upgrades
    uint32_t uf2_blocks_received[STAGING_PAGES_CNT / 32];
    uint32_t uf2_sectors_erased[STAGING_PAGES_CNT / 16 / 32];
    uint16_t uf2_blocks_received_count;

    /* Connection status flags */
    bool tud_connected;      // True when TinyUSB device successfully connects
    bool keyboard_connected; // True when our keyboard is connected locally
    bool mouse_connected;    // True when our mouse is connected locally

    /* Feature flags */
    bool mouse_zoom;         // True when "mouse zoom" is enabled
    bool switch_lock;        // True when device is prevented from switching
    bool onboard_led_idle;   // Core 1 computes this; firmware lock protects GPIO arbitration.
    bool relative_mouse;     // True when relative mouse mode is used
    bool gaming_mode;        // True when gaming mode is on (relative passthru + lock)
    bool config_mode_active; // True when config mode is active
    bool digitizer_active;   // True when digitizer Win/Mac workaround is active

    /* Runtime-only inferred macOS Zoom state, kept independently per output. */
    zoom_tracker_t zoom_assist[NUM_SCREENS];
    bool zoom_activation_pending[NUM_SCREENS]; // Non-owner waits for authoritative state sync

    /* Core 1 only. Coalesce repeated wired-edge reports within one push. */
    struct {
        uint64_t last_us;
        uint32_t selection;
        uint16_t seen;
        uint8_t output, direction;
    } edge_rejection;

    /* Onboard LED blinky (provide feedback when e.g. mouse connected) */
    int32_t  blinks_left;     // How many blink transitions are left
    uint32_t last_led_change; // Timestamp of the last time led state transitioned
} device_t;
/*==============================================================================*/


typedef struct {
    void (*exec)(device_t *state);
    uint64_t frequency;
    uint64_t next_run;
    bool *enabled;
} task_t;

enum os_type_e {
    LINUX   = 1,
    MACOS   = 2,
    WINDOWS = 3,
    ANDROID = 4,
    OTHER   = 255,
};

enum screen_pos_e {
    NONE   = 0,
    LEFT   = 1,
    RIGHT  = 2,
    MIDDLE = 3,
};

enum screensaver_mode_e {
    DISABLED   = 0,
    PONG       = 1,
    JITTER     = 2,
    MAX_SS_VAL = JITTER,
};

extern const config_t default_config;
extern const config_t ADDR_CONFIG[];
extern const uint8_t ADDR_FW_METADATA[];
extern const uint8_t ADDR_FW_RUNNING[];
extern const uint8_t ADDR_FW_STAGING[];
extern const uint8_t ADDR_DISK_IMAGE[];
