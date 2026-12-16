# 81330FT_unlock

Unlock the **MTS 81330FT** 4G modem (ZXIC ZX297520V3 / ZTE MF910W) **without an NCK code**.

The stock MTS firmware keeps the SIM-lock flag in
`/etc_ro/default/default_parameter_sys` (`use_lock_net=yes`). The tool enables the
hidden debug/ADB mode, patches this flag to `no`, runs `nv restore`, reboots and
performs a factory reset so NV is rebuilt from the patched defaults. No unlock code
is generated or needed.

**Tested on:** MTS 81330FT, firmware `81330FT_V2.4_1203`, USB `19d2:1557`
(Harvilon D926 / ZTE MF910W). Verified with a non-MTS SIM: LTE registration and data.

## What it does / doesn't

- ✅ removes the carrier SIM lock
- ✅ backs up `default_parameter_sys` before writing
- ✅ can restore LAN `192.168.42.1/24`
- ❌ does not change IMEI
- ❌ does not touch TTL
- ❌ does not use or generate NCK codes

## Requirements

- Python 3.8+
- ADB:
  - **Windows:** `adb.exe` + `AdbWinApi.dll` + `AdbWinUsbApi.dll` and the ADB driver.
    Put `adb.exe` next to the script, in `platform-tools/` or `tools/`, or pass
    `--adb PATH`. The script looks for `adb.exe` in these places and in
    `%LOCALAPPDATA%\Android\Sdk\platform-tools`.
  - **Linux:** `adb` with a udev rule, or Docker. If USB access is denied, the
    script automatically uses a privileged `mts-adb` container.
  - **macOS:** `adb` (e.g. `brew install android-platform-tools`).
- The modem connected over USB with the stock MTS firmware.

## Usage

```bash
python3 unlock_81330ft.py --check           # read-only status
python3 unlock_81330ft.py                   # unlock (asks for confirmation)
python3 unlock_81330ft.py --yes             # no confirmation
python3 unlock_81330ft.py --keep-stock-lan  # keep the stock LAN after reset
python3 unlock_81330ft.py --default-route   # Linux/NM: modem as default route
python3 unlock_81330ft.py --disable-debug   # recover if debug was left on
```

Windows:

```bat
python unlock_81330ft.py --check
```

## Warning

- **Factory reset:** modem settings (Wi-Fi SSID/key, LAN subnet, APN) are erased.
- Use only on a device you own. Do not use it to bypass IMEI/TTL restrictions.
- There is a risk of bricking. The script backs up the original config to
  `~/mts_unlock_work/` and aborts if on-device verification fails.
- After unlocking, the web API may still report `lock_status=yes`; that field is
  stale. Verify with a non-MTS SIM: `modem_main_state=modem_init_complete`,
  `ppp_connected`, `network_type=LTE`.

## How it works (short)

1. `SET_DEVICE_MODE&debug_enable=1` → reboot → ADB root.
2. `adb pull /etc_ro/default/default_parameter_sys` → replace
   `use_lock_net=yes` with `use_lock_net=no`.
3. `mount -o remount,rw /` → `adb push` → verify on device.
4. `adb shell nv restore` → `nv get use_lock_net` must be `no`.
5. Reboot → `RESTORE_FACTORY_SETTINGS` → NV rebuilt from patched defaults.
6. Disable debug and print the final status.

The method came from the 4PDA community tool for this model; this repository is an
independent cross-platform implementation of the same verified steps.

## License

MIT
