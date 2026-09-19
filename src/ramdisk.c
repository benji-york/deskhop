/*
 * This file is part of DeskHop (https://github.com/hrvach/deskhop).
 * Copyright (c) 2025 Hrvoje Cavrak
 * Based on the TinyUSB example by Ha Thach.
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, version 3.
 *
 * See the file LICENSE for the full license text.
 */

#include "main.h"

#define NUMBER_OF_BLOCKS 4096
#define ACTUAL_NUMBER_OF_BLOCKS 128
#define BLOCK_SIZE       512

void tud_msc_inquiry_cb(uint8_t lun, uint8_t vendor_id[8], uint8_t product_id[16], uint8_t product_rev[4]) {
    strcpy((char *)vendor_id, "DeskHop");
    strcpy((char *)product_id, "Config Mode");
    strcpy((char *)product_rev, "1.0");
}

bool tud_msc_test_unit_ready_cb(uint8_t lun) {
    return true;
}

void tud_msc_capacity_cb(uint8_t lun, uint32_t *block_count, uint16_t *block_size) {
    *block_count = NUMBER_OF_BLOCKS;
    *block_size  = BLOCK_SIZE;
}

bool tud_msc_start_stop_cb(uint8_t lun, uint8_t power_condition, bool start, bool load_eject) {
    return true;
}

/* Return the requested data, or -1 if out-of-bounds */
int32_t tud_msc_read10_cb(uint8_t lun, uint32_t lba, uint32_t offset, void *buffer, uint32_t bufsize) {
    if (lba >= NUMBER_OF_BLOCKS)
        return -1;

    /* We lie about the image size - actually it's 64 kB, not 512 kB, so if we're out of bounds, return zeros */
    else if (lba >= ACTUAL_NUMBER_OF_BLOCKS)
        memset(buffer, 0x00, bufsize);

    else {
        const uint8_t *addr = &ADDR_DISK_IMAGE[lba * BLOCK_SIZE + offset];
        read_flash_bytes(addr, buffer, bufsize);
    }

    return (int32_t)bufsize;
}

/* We're writable, so return true */
bool tud_msc_is_writable_cb(uint8_t lun) {
    return true;
}

/* Simple firmware write routine, we get 512-byte uf2 blocks with 256 byte payload */
int32_t tud_msc_write10_cb(uint8_t lun, uint32_t lba, uint32_t offset, uint8_t *buffer, uint32_t bufsize) {
    const uint32_t MAX_BLOCK_NO = (STAGING_IMAGE_SIZE / FLASH_PAGE_SIZE) - 1;
    const uint32_t EXPECTED_BLOCK_COUNT = STAGING_IMAGE_SIZE / FLASH_PAGE_SIZE;
    uf2_t *uf2 = (uf2_t *)&buffer[0];

    if (lba >= NUMBER_OF_BLOCKS)
        return -1;

    /* If we're not detecting UF2 magic constants, we have nothing to do... */
    if (bufsize < sizeof(uf2_t)
        || uf2->magicStart0 != UF2_MAGIC_START0
        || uf2->magicStart1 != UF2_MAGIC_START1
        || uf2->magicEnd != UF2_MAGIC_END)
        return (int32_t)bufsize;

    if (uf2->payloadSize != FLASH_PAGE_SIZE
        || uf2->numBlocks != EXPECTED_BLOCK_COUNT
        || uf2->blockNo > MAX_BLOCK_NO
        || uf2->targetAddr != XIP_BASE + uf2->blockNo * FLASH_PAGE_SIZE)
        return (int32_t)bufsize;

    firmware_update_lock();

    if (global_state.failsafe.armed) {
        firmware_update_unlock();
        tud_msc_set_sense(lun, SCSI_SENSE_ILLEGAL_REQUEST, 0x20, 0x00);
        return -1;
    }

    /* A coordinated reboot reserves the running image until reset. Do not let
       a late host write dirty flash or refresh the watchdog during the grace
       period after that decision. */
    if (global_state.reboot_requested || global_state.maintenance_reserved) {
        firmware_update_unlock();
        return (int32_t)bufsize;
    }

    /* Any valid UF2 block claims the updater before touching flash. This makes
       reordered host writes safe and atomically stops a peer pull on core 1. */
    if (global_state.fw.source != FW_UPDATE_SOURCE_DROP) {
        global_state.fw = (fw_upgrade_state_t) {
            .upgrade_in_progress = true,
            .source = FW_UPDATE_SOURCE_DROP,
            .progressed_at_us = time_us_32(),
        };
        memset(global_state.uf2_blocks_received, 0,
               sizeof(global_state.uf2_blocks_received));
        memset(global_state.uf2_sectors_erased, 0,
               sizeof(global_state.uf2_sectors_erased));
        global_state.uf2_blocks_received_count = 0;
        diagnostic_update_begin(DIAGNOSTIC_SOURCE_USB, 0);
    }

    /* Mass-storage hosts may duplicate writes. Count and program every UF2 block
       once, and finalize only after all 1,024 blocks have arrived in any order. */
    if (fw_update_mark_block(global_state.uf2_blocks_received,
                             &global_state.uf2_blocks_received_count,
                             uf2->blockNo)) {
        uint32_t flash_addr = (uint32_t)ADDR_FW_RUNNING
            + uf2->blockNo * FLASH_PAGE_SIZE - XIP_BASE;
        uint32_t sector_number = uf2->blockNo / (FLASH_SECTOR_SIZE / FLASH_PAGE_SIZE);
        bool erase_sector = fw_update_mark_block(global_state.uf2_sectors_erased,
                                                 NULL, sector_number);

        global_state.fw.image_dirty = true;
        write_flash_page_erasing(flash_addr, &buffer[32], erase_sector);
        global_state.fw.progressed_at_us = time_us_32();
        diagnostic_update_progress(global_state.uf2_blocks_received_count * FLASH_PAGE_SIZE);
    }

    if (global_state.uf2_blocks_received_count == EXPECTED_BLOCK_COUNT) {
        /* The build-time metadata checksum is independent of write order and of
           the bytes just received, so a complete but mixed image cannot pass. */
        diagnostic_update_phase(DIAGNOSTIC_UPDATE_VALIDATING);
        if (!firmware_image_is_valid(0, 0, false)) {
            diagnostic_update_phase(DIAGNOSTIC_UPDATE_FAILED);
            enter_firmware_recovery();
        }
        else {
            global_state.fw.image_dirty = false;
            diagnostic_update_phase(DIAGNOSTIC_UPDATE_REBOOT_PENDING);
            global_state.reboot_requested = true;
        }
    }

    firmware_update_unlock();

    /* Provide some visual indication that fw is being uploaded */
    toggle_led();
    kick_watchdog_task(&global_state);

    return (int32_t)bufsize;
}

/* This is a super-dumb, rudimentary disk, any other scsi command is simply rejected */
int32_t tud_msc_scsi_cb(uint8_t lun, uint8_t const scsi_cmd[16], void *buffer, uint16_t bufsize) {
    tud_msc_set_sense(lun, SCSI_SENSE_ILLEGAL_REQUEST, 0x20, 0x00);
    return -1;
}
