# 81330FT_unlock

Unlock the MTS 81330FT 4G modem (ZXIC ZX297520V3 / ZTE MF910W) without an NCK code.

The stock MTS firmware keeps the SIM lock flag in
/etc_ro/default/default_parameter_sys (use_lock_net=yes). The tool enables
debug/ADB, changes the flag to no, runs nv restore, reboots and performs a
factory reset so NV is rebuilt from the patched defaults. No unlock code is
generated or needed.

Tested on MTS 81330FT, firmware 81330FT_V2.4_1203, USB 19d2:1557
(Harvilon D926 / ZTE MF910W). Verified with a non-MTS SIM: LTE registration
and data.

What it does:

- removes the carrier SIM lock
- backs up default_parameter_sys before writing
- does not change IMEI
- does not touch TTL
- does not use or generate NCK codes

Requirements:

- Python 3.8 or newer.
- ADB:
  - Windows: adb.exe, AdbWinApi.dll, AdbWinUsbApi.dll and the ADB driver.
    Put adb.exe next to the script, in platform-tools or tools, or pass
    --adb PATH. The script also looks in
    %LOCALAPPDATA%\Android\Sdk\platform-tools.
  - Linux: adb with a udev rule, or Docker. If USB access is denied, the
    script can use a privileged mts-adb container.
  - macOS: adb, for example brew install android-platform-tools.
- The modem connected over USB with the stock MTS firmware.

Usage:

    python3 unlock_81330ft.py --check
    python3 unlock_81330ft.py
    python3 unlock_81330ft.py --yes
    python3 unlock_81330ft.py --disable-debug

Windows:

    python unlock_81330ft.py --check

Warning:

- The factory reset erases modem settings such as Wi-Fi name and password,
  LAN subnet and APN.
- Use it only on a device you own. Do not use it to bypass IMEI or TTL
  restrictions.
- There is a risk of bricking. The script backs up the original config to
  ~/mts_unlock_work and aborts if on-device verification fails.
- After unlocking, the web API may still report lock_status=yes. That field
  is stale. Verify with a non-MTS SIM: modem_main_state=modem_init_complete,
  ppp_connected, network_type=LTE.

How it works:

1. SET_DEVICE_MODE&debug_enable=1, then reboot to get ADB root.
2. Pull /etc_ro/default/default_parameter_sys and change use_lock_net=yes to
   use_lock_net=no.
3. Mount / rw, push the file and verify it on the device.
4. Run adb shell nv restore and check that nv get use_lock_net returns no.
5. Reboot, run RESTORE_FACTORY_SETTINGS and let NV rebuild from the patched
   defaults.
6. Disable debug and print the final status.

The method came from the 4PDA community tool for this model. This repository
is an independent cross-platform implementation of the same verified steps.

License: MIT
