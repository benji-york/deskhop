"""Strict v1 retained-recorder decoder. Does not open a serial port."""
import re
from deskhop_update.console import frame_body, hex_value, ordered_fields, require, version


def seal(words):
    result = 2166136261
    for word in words:
        result = ((result ^ word) * 16777619) & 0xffffffff
    return result or 1


def parse_crash(raw):
    lines = frame_body(raw, 'crash', 'crash')
    require(len(lines) == 2, 'Expected two crash rows')
    identity = ordered_fields(lines[0], ('board', 'board_id', 'boot'))
    require(identity['board'] in ('A', 'B'), 'Invalid crash board')
    identity['board_id'] = hex_value(identity['board_id'], 16, 'crash UID').upper()
    identity['boot'] = hex_value(identity['boot'], 16, 'crash boot')
    require(int(identity['boot'], 16) != 0, 'Missing current crash boot')
    fields = ordered_fields(lines[1], ('reset_reason', 'flags', 'words'))
    reason = int(hex_value(fields['reset_reason'], 8, 'watchdog reason'), 16)
    flags = int(hex_value(fields['flags'], 8, 'crash flags'), 16)
    require(reason <= 3 and flags in (1, 3, 7), 'Invalid crash reset/validity flags')
    require(re.fullmatch('[0-9a-f]{368}', fields['words']) is not None, 'Invalid crash record size/encoding')
    words = [int(fields['words'][i:i+8], 16) for i in range(0, 368, 8)]
    result = {**identity, 'reset_reason': reason, 'previous': None}
    if not flags & 2:
        require(not any(words), 'Unvalidated retained data was exposed')
        return result
    require(reason != 0, 'Cold boot cannot validate retained data')
    h = words[:7]
    require(h[0] == 0x44484301 and h[6] == seal(h[:6]), 'Invalid crash schema/header seal')
    require(h[5] == ('A', 'B').index(identity['board']), 'Previous crash role mismatch')
    boot = f'{h[4]:08x}{h[3]:08x}'
    require(int(boot, 16) and boot != identity['boot'], 'Missing or unchanged previous boot')
    require(100 <= h[1] <= 65535, 'Invalid previous build code')
    build = f'{(h[1] - 100) // 1000}.{(h[1] - 100) % 1000}'
    version(build)
    previous = {'boot': boot, 'build': build, 'image_crc_at_boot': f'{h[2]:08x}', 'cores': [], 'terminal': None}
    for core in range(2):
        slots = []
        for slot in range(2):
            start = 7 + core * 8 + slot * 4
            row = words[start:start+4]
            if not any(row):
                continue
            require(row[3] == seal(row[:3]), 'Invalid crash breadcrumb seal')
            require(row[1] == 0 or (0x20000001 <= row[1] <= 0x20041fff and row[1] & 1),
                    'Invalid task code address')
            slots.append({'sequence': row[0], 'task': f'{row[1]:08x}', 'detail': row[2]})
        latest = slots[0] if slots else None
        if len(slots) == 2:
            delta = (slots[1]['sequence'] - slots[0]['sequence']) & 0xffffffff
            require(delta in (1, 0xffffffff), 'Nonadjacent crash breadcrumb commits')
            latest = slots[1] if delta == 1 else slots[0]
        previous['cores'].append({'core': core, 'latest': latest})
    t = words[23:]
    if flags & 4:
        require(t[0] in (1, 2) and t[-1] == seal(t[:-1]), 'Invalid crash terminal seal/cause')
        require(t[5] <= 4 and t[6] <= 4, 'Invalid DMA cleanup phase')
        previous['terminal'] = {'cause': 'deadline' if t[0] == 1 else 'core1_stale',
            'uptime_us32': t[1], 'uart_flags': t[2], 'uart_errors': t[3], 'uart_dma_enabled': t[4],
            'phase_before': t[5], 'phase_after': t[6], 'dma': []}
        for index, channel in enumerate(('rx', 'reload', 'tx')):
            data = t[7+index*5:12+index*5]
            require(data[4] in (0, 1), 'Invalid DMA abort flag')
            previous['terminal']['dma'].append(dict(channel=channel, **dict(zip(
                ('control', 'remaining', 'dreq', 'reload', 'abort_pending'), data))))
    else:
        require(not any(t), 'Unvalidated terminal data was exposed')
    result['previous'] = previous
    return result
