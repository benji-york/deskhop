#!/usr/bin/env python3
"""Build an ad-hoc-signed local HID collector app. Never launch or access USB."""
from pathlib import Path
import hashlib
import json
import plistlib
import subprocess

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'build/clipboard-rig'
APP = OUTPUT / 'DeskHop Rig.app'
SOURCE = ROOT / 'scripts/clipboard_rig/hid_capture.swift'


def main():
    executable = APP / 'Contents/MacOS/DeskHopRig'
    executable.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['xcrun', 'swiftc', '-module-cache-path', str(OUTPUT / 'module-cache'),
                    '-O', str(SOURCE), '-o', str(executable)], check=True)
    info = {'CFBundleIdentifier': 'org.deskhop.clipboard-rig',
            'CFBundleName': 'DeskHop Rig', 'CFBundleDisplayName': 'DeskHop Rig',
            'CFBundleExecutable': 'DeskHopRig', 'CFBundlePackageType': 'APPL',
            'CFBundleVersion': '1', 'CFBundleShortVersionString': '0.1',
            'LSUIElement': True, 'LSMinimumSystemVersion': '13.0'}
    (APP / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    subprocess.run(['codesign', '--force', '--sign', '-', str(APP)], check=True)
    subprocess.run(['codesign', '--verify', '--strict', str(APP)], check=True)
    subprocess.run([str(executable), 'selftest'], check=True)
    (OUTPUT / 'capture-build.json').write_text(json.dumps({
        'app': str(APP), 'executable': str(executable),
        'source_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        'executable_sha256': hashlib.sha256(executable.read_bytes()).hexdigest(),
    }, indent=2) + '\n')
    print(APP)


if __name__ == '__main__':
    main()
