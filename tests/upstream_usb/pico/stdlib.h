/* Native builds of the vendor CRC code need no Pico RAM placement. */
#pragma once
#define __not_in_flash(name)
#define __not_in_flash_func(name) name
#define __time_critical_func(name) name
