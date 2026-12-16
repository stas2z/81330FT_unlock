#!/usr/bin/env python3
"""
81330FT_unlock — unlock the MTS 81330FT (ZXIC ZX297520V3 / ZTE MF910W).

The tool does NOT generate or ask for an NCK. It unlocks the modem by:
  1. enabling debug/ADB through the stock web UI (SET_DEVICE_MODE),
  2. patching use_lock_net=yes -> no in
     /etc_ro/default/default_parameter_sys,
  3. remounting / rw, pushing the file, verifying it on the device,
  4. running `nv restore` and rebooting,
  5. performing a factory reset so NV is rebuilt from the patched defaults,
  6. restoring LAN 192.168.42.1/24 (optional) and disabling debug.

It never touches IMEI or TTL.

Cross-platform: Linux, macOS, Windows (Python 3.8+). On Windows the script
looks for adb.exe next to itself, in platform-tools/ or tools/, in PATH and
in %LOCALAPPDATA%\\Android\\Sdk\\platform-tools; you can also pass --adb PATH.

Tested on MTS 81330FT, firmware 81330FT_V2.4_1203, USB 19d2:1557.
"""

import argparse
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

VERSION = "1.0"

CONFIG_PATH = "/etc_ro/default/default_parameter_sys"
KEY = "use_lock_net"
OLD = "yes"
NEW = "no"
MODEL_PREFIX = "81330FT"
ADB_IMAGE = os.environ.get("ADB_IMAGE", "mts-adb")
HOSTS = ("192.168.42.1", "192.168.1.1", "192.168.0.1")

LAN_IP = "192.168.42.1"
LAN_MASK = "255.255.255.0"
DHCP_START = "192.168.42.100"
DHCP_END = "192.168.42.200"
DHCP_LEASE = 24


class Log:
    def __init__(self, path):
        self.fh = open(path, "a", encoding="utf-8")

    def __call__(self, msg):
        line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
        print(line, flush=True)
        self.fh.write(line + "\n")
        self.fh.flush()

    def close(self):
        try:
            self.fh.close()
        except Exception:
            pass


class Modem:
    def __init__(self, log):
        self.log = log
        self.host = None
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar())
        )

    def _open(self, url, data=None, timeout=8):
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "User-Agent": "81330FT_unlock/" + VERSION,
                "Accept": "*/*",
            },
        )
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")

    def get(self, cmd, host=None, timeout=8):
        h = host or self.host
        if not h:
            raise RuntimeError("modem host is not known")
        url = (
            "http://%s/goform/goform_get_cmd_process"
            "?isTest=false&multi_data=1&cmd=%s"
            % (h, urllib.parse.quote(cmd, safe=","))
        )
        return self._open(url, timeout=timeout)

    def get_json(self, cmd, host=None, timeout=8):
        try:
            return json.loads(self.get(cmd, host=host, timeout=timeout))
        except Exception:
            return {}

    def set(self, fields, host=None, timeout=12):
        h = host or self.host
        if not h:
            raise RuntimeError("modem host is not known")
        body = urllib.parse.urlencode(fields).encode("utf-8")
        return self._open(
            "http://%s/goform/goform_set_cmd_process" % h,
            data=body,
            timeout=timeout,
        )

    def set_json(self, fields):
        try:
            return json.loads(self.set(fields))
        except Exception:
            return {}

    def find_host(self, timeout=2):
        for h in HOSTS:
            d = self.get_json("cr_version", host=h, timeout=timeout)
            if "cr_version" in d:
                self.host = h
                return h
        return None

    def wait_web(self, timeout=180):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.find_host():
                return True
            time.sleep(3)
        return False

    def login(self):
        user = base64.b64encode(
            os.environ.get("MODEM_USER", "admin").encode()
        ).decode()
        pwd = base64.b64encode(
            os.environ.get("MODEM_PASS", "admin").encode()
        ).decode()
        r = self.set_json(
            {
                "isTest": "false",
                "goformId": "LOGIN",
                "username": user,
                "password": pwd,
            }
        )
        if r.get("result") != "0":
            raise RuntimeError("login failed: %s" % (r,))

    def reboot(self):
        try:
            self.set({"isTest": "false", "goformId": "REBOOT_DEVICE"})
        except Exception:
            pass

    def enable_debug(self):
        self.login()
        raw = self._open(
            "http://%s/goform/goform_set_cmd_process"
            "?goformId=SET_DEVICE_MODE&debug_enable=1" % self.host
        )
        if "success" not in raw.lower():
            raise RuntimeError("failed to enable debug: %s" % raw)
        self.log("Debug mode enabled.")

    def disable_debug(self):
        if not self.find_host():
            raise RuntimeError("modem not found")
        try:
            self.login()
        except Exception:
            pass
        try:
            raw = self._open(
                "http://%s/goform/goform_set_cmd_process"
                "?goformId=SET_DEVICE_MODE&debug_enable=0" % self.host
            )
            self.log("Debug mode disabled: %s" % (raw.strip() or "(no reply)"))
        except Exception as e:
            self.log("Debug disable request failed: %s" % e)
        self.reboot()
        if not self.wait_web(120):
            self.log("WARNING: modem did not come back after reboot")

    def status(self):
        d = self.get_json(
            "cr_version,wa_inner_version,imei,modem_main_state,"
            "lock_status,unlock_times,network_type,sim_imsi,"
            "wan_ipaddr,lan_ipaddr"
        )
        for k in (
            "cr_version",
            "wa_inner_version",
            "imei",
            "modem_main_state",
            "lock_status",
            "unlock_times",
            "network_type",
            "sim_imsi",
            "wan_ipaddr",
            "lan_ipaddr",
        ):
            print("  %-16s %s" % (k, d.get(k, "")))

    def wait_reset(self):
        time.sleep(8)
        for _ in range(20):
            try:
                self.get("restore_flag", timeout=2)
            except Exception:
                break
            time.sleep(2)
        return self.wait_web(180)

    def set_lan(self, ip, mask, start, end, lease):
        self.login()
        r = self.set_json(
            {
                "isTest": "false",
                "goformId": "DHCP_SETTING",
                "lanIp": ip,
                "lanNetmask": mask,
                "lanDhcpType": "SERVER",
                "dhcpStart": start,
                "dhcpEnd": end,
                "dhcpLease": str(lease),
                "dhcp_reboot_flag": "1",
            }
        )
        if r.get("result") != "success":
            raise RuntimeError("LAN setting failed: %s" % (r,))
        deadline = time.time() + 120
        while time.time() < deadline:
            if self.find_host() and self.host == ip:
                self.log("LAN restored: %s/24" % ip)
                return
            time.sleep(3)
        raise RuntimeError("modem did not come up on %s" % ip)


class Adb:
    def __init__(self, log, workdir, explicit=None):
        self.log = log
        self.workdir = Path(workdir)
        self.cmd = self._find(explicit)
        self.mode = "host" if self.cmd else None

    @staticmethod
    def _names():
        return ["adb.exe", "adb"] if os.name == "nt" else ["adb"]

    def _find(self, explicit):
        if explicit:
            return [explicit]
        env = os.environ.get("ADB")
        if env:
            return [env]
        here = Path(__file__).resolve().parent
        dirs = [here, here / "platform-tools", here / "tools"]
        if os.name == "nt":
            local = os.environ.get("LOCALAPPDATA")
            if local:
                dirs.append(Path(local) / "Android" / "Sdk" / "platform-tools")
        for d in dirs:
            for n in self._names():
                p = d / n
                if p.is_file():
                    return [str(p)]
        for n in self._names():
            w = shutil.which(n)
            if w:
                return [w]
        return None

    def _docker_cmd(self):
        if os.name == "nt" or not shutil.which("docker"):
            return None
        try:
            subprocess.run(
                ["docker", "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                check=True,
            )
        except Exception:
            return None
        try:
            subprocess.run(
                ["docker", "image", "inspect", ADB_IMAGE],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
        except Exception:
            self.log("Building Docker image %s ..." % ADB_IMAGE)
            dockerfile = (
                b"FROM ubuntu:24.04\n"
                b"RUN apt-get update && DEBIAN_FRONTEND=noninteractive "
                b"apt-get install -y --no-install-recommends adb ca-certificates "
                b"&& rm -rf /var/lib/apt/lists/*\n"
            )
            try:
                subprocess.run(
                    ["docker", "build", "-q", "-t", ADB_IMAGE, "-"],
                    input=dockerfile,
                    check=True,
                )
            except Exception as e:
                self.log("Docker build failed: %s" % e)
                return None
        return [
            "docker",
            "run",
            "--rm",
            "--privileged",
            "-v",
            "/dev/bus/usb:/dev/bus/usb",
            "-v",
            "%s:/work" % self.workdir,
            "-w",
            "/work",
            ADB_IMAGE,
            "adb",
        ]

    def setup(self):
        if self.cmd:
            try:
                self._run(["kill-server"], timeout=15)
            except Exception:
                pass
            try:
                out = self._run(["devices"], timeout=15)
                if re.search(r"\tdevice\s*$", out, re.M) and "uid=0" in self._run(
                    ["shell", "id"], timeout=15
                ):
                    self.mode = "host"
                    return
            except Exception:
                pass
        docker = self._docker_cmd()
        if docker:
            self.cmd = docker
            self.mode = "docker"
            return
        raise RuntimeError(
            "ADB is not available. Install adb/adb.exe and the USB driver, "
            "or pass --adb PATH. On Linux you can also run with sudo or "
            "install Docker (the script can use a privileged container)."
        )

    def _run(self, args, timeout=60):
        res = subprocess.run(
            self.cmd + args,
            cwd=str(self.workdir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if res.returncode != 0:
            raise RuntimeError(
                "adb %s failed: %s" % (" ".join(args), res.stderr.strip())
            )
        return res.stdout

    def wait_device(self, timeout=180):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                out = self._run(["devices"], timeout=15)
                if re.search(r"\tdevice\s*$", out, re.M):
                    if "uid=0" in self._run(["shell", "id"], timeout=15):
                        return
            except Exception:
                pass
            time.sleep(2)
        raise RuntimeError("ADB device did not appear within %ss" % timeout)

    def shell(self, *args, **kw):
        timeout = kw.pop("timeout", 60)
        return self._run(["shell"] + list(args), timeout=timeout)

    def pull(self, remote, local, timeout=60):
        return self._run(["pull", remote, local], timeout=timeout)

    def push(self, local, remote, timeout=60):
        return self._run(["push", local, remote], timeout=timeout)

    def reboot(self):
        try:
            self._run(["reboot"], timeout=30)
        except Exception:
            pass


def read_setting(data):
    text = data.decode("cp1251", "replace")
    vals = re.findall(
        r"^[ \t]*use_lock_net[ \t]*=[ \t]*(\S+)[ \t\r]*$", text, re.MULTILINE
    )
    return vals[0] if vals else ""


def patch_config(src, dst):
    data = Path(src).read_bytes()
    text = data.decode("cp1251")
    pat = re.compile(
        r"^([ \t]*use_lock_net[ \t]*=[ \t]*)(yes)([ \t\r]*)$", re.MULTILINE
    )
    before = len(pat.findall(text))
    out = []
    changed = 0
    for line in text.splitlines(keepends=True):
        core = line.rstrip("\r\n")
        m = pat.match(core)
        if m:
            out.append(m.group(1) + "no" + m.group(3) + line[len(core):])
            changed += 1
        else:
            out.append(line)
    new_text = "".join(out)
    new = new_text.encode("cp1251")
    Path(dst).write_bytes(new)
    vals = re.findall(
        r"^[ \t]*use_lock_net[ \t]*=[ \t]*(\S+)[ \t\r]*$",
        new_text,
        re.MULTILINE,
    )
    if changed != 1 or vals != ["no"]:
        raise RuntimeError(
            "patch verification failed: changed=%d values=%s" % (changed, vals)
        )
    return len(data), len(new), before


def set_default_route(log):
    if platform.system() != "Linux":
        log("--default-route is only implemented for Linux/NetworkManager.")
        return
    try:
        route = subprocess.run(
            ["ip", "route", "get", "192.168.42.1"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=True,
        ).stdout
    except Exception as e:
        log("Cannot detect modem interface: %s" % e)
        return
    m = re.search(r"\bdev\s+(\S+)", route)
    if not m:
        log("Modem route not found; skipping default-route change.")
        return
    dev = m.group(1)
    try:
        out = subprocess.run(
            ["nmcli", "-t", "-f", "UUID,DEVICE", "connection", "show", "--active"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=True,
        ).stdout
    except Exception as e:
        log("nmcli failed: %s" % e)
        return
    uuid = None
    for line in out.splitlines():
        parts = line.split(":", 1)
        if len(parts) == 2 and parts[1] == dev:
            uuid = parts[0]
            break
    if not uuid:
        log("No active NetworkManager profile for %s; skipping." % dev)
        return
    subprocess.run(
        [
            "nmcli",
            "connection",
            "modify",
            uuid,
            "ipv4.never-default",
            "no",
            "ipv4.ignore-auto-dns",
            "no",
        ],
        check=False,
    )
    subprocess.run(
        ["nmcli", "connection", "up", uuid],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    log("NetworkManager profile %s: never-default=no, DNS from modem." % uuid)


def parse_args():
    p = argparse.ArgumentParser(
        description=(
            "Unlock MTS 81330FT (ZXIC ZX297520V3 / ZTE MF910W) without an NCK."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 unlock_81330ft.py --check\n"
            "  python3 unlock_81330ft.py\n"
            "  python3 unlock_81330ft.py --yes\n"
            "  python3 unlock_81330ft.py --keep-stock-lan\n"
            "  python3 unlock_81330ft.py --default-route\n"
            "  python3 unlock_81330ft.py --disable-debug\n"
            "\n"
            "Windows: put adb.exe (+ AdbWinApi.dll, AdbWinUsbApi.dll) next to\n"
            "this script, in platform-tools/ or tools/, or pass --adb PATH.\n"
        ),
    )
    p.add_argument("--check", action="store_true", help="read-only status, change nothing")
    p.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
    p.add_argument("--disable-debug", action="store_true", help="only disable debug/ADB and reboot")
    p.add_argument("--keep-stock-lan", action="store_true", help="do not restore 192.168.42.1/24")
    p.add_argument("--default-route", action="store_true", help="make the modem the default route (Linux/NM)")
    p.add_argument("--force", action="store_true", help="skip the model check")
    p.add_argument("--adb", help="path to adb/adb.exe")
    p.add_argument(
        "--workdir",
        default=str(Path.home() / "mts_unlock_work"),
        help="directory for backups and logs",
    )
    p.add_argument("--version", action="version", version=VERSION)
    return p.parse_args()


def main():
    args = parse_args()
    workdir = Path(args.workdir).expanduser()
    workdir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    log = Log(workdir / ("unlock-%s.log" % ts))

    try:
        log("81330FT_unlock v%s" % VERSION)
        modem = Modem(log)
        if not modem.find_host():
            raise RuntimeError(
                "Modem web UI not found (tried %s)" % ", ".join(HOSTS)
            )
        log("Interface: http://%s" % modem.host)
        ver = modem.get_json("cr_version").get("cr_version") or modem.get_json(
            "wa_inner_version"
        ).get("wa_inner_version")
        log("Firmware: %s" % (ver or "?"))
        if not (ver or "").startswith(MODEL_PREFIX) and not args.force:
            raise RuntimeError(
                "This is not an %s device (firmware: %s). Use --force to override."
                % (MODEL_PREFIX, ver or "?")
            )

        if args.check:
            modem.status()
            log("--check: no changes made.")
            return 0

        if args.disable_debug:
            modem.disable_debug()
            modem.find_host()
            modem.status()
            return 0

        print(
            """
This will:
  1. enable debug/ADB and back up %s
  2. patch %s=%s -> %s
  3. remount rw, push, verify, nv restore, reboot
  4. factory reset (modem settings will be erased)
  5. %s
  6. disable debug

IMEI and TTL are not touched. Workdir: %s
"""
            % (
                CONFIG_PATH,
                KEY,
                OLD,
                NEW,
                "keep stock LAN"
                if args.keep_stock_lan
                else "restore LAN to 192.168.42.1/24",
                workdir,
            )
        )
        if not args.yes:
            if not sys.stdin.isatty():
                raise RuntimeError("No TTY for confirmation; use --yes.")
            if input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
                log("Cancelled.")
                return 1

        modem.enable_debug()
        modem.reboot()
        time.sleep(5)
        modem.wait_web(60)

        adb = Adb(log, workdir, args.adb)
        adb.setup()
        log("ADB mode: %s" % adb.mode)
        adb.wait_device(180)
        adb.shell("ls", "-l", CONFIG_PATH)

        orig = "cfg.orig"
        new = "cfg.new"
        check = "cfg.check"
        for n in (orig, new, check):
            try:
                (workdir / n).unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

        adb.pull(CONFIG_PATH, orig)
        backup = workdir / ("default_parameter_sys.%s.orig" % ts)
        shutil.copyfile(str(workdir / orig), str(backup))
        log("Backup: %s" % backup)

        cur = read_setting((workdir / orig).read_bytes())
        log("%s=%s" % (KEY, cur))
        if cur == NEW:
            log("Already unlocked (%s=%s). Nothing to do." % (KEY, NEW))
            modem.disable_debug()
            return 0
        if cur != OLD:
            raise RuntimeError(
                "Expected %s=%s, got %r; aborting." % (KEY, OLD, cur)
            )

        size_before, size_after, occurrences = patch_config(
            workdir / orig, workdir / new
        )
        log(
            "Patch: %s=%s -> %s (%d occurrence, %d -> %d bytes)"
            % (KEY, OLD, NEW, occurrences, size_before, size_after)
        )
        shutil.copyfile(
            str(workdir / new), str(workdir / ("default_parameter_sys.%s.new" % ts))
        )

        adb.shell("mount", "-o", "remount,rw", "/")
        adb.push(new, CONFIG_PATH)
        adb.pull(CONFIG_PATH, check)
        if read_setting((workdir / check).read_bytes()) != NEW:
            raise RuntimeError("On-device verification failed; aborting.")
        log("On-device: %s=%s" % (KEY, NEW))

        adb.shell("nv", "restore", timeout=180)
        nv = adb.shell("nv", "get", KEY).strip().replace("\r", "").replace("\n", "")
        log("nv get %s -> %s" % (KEY, nv or "?"))
        if nv != NEW:
            raise RuntimeError("nv restore did not apply %s=%s" % (KEY, NEW))

        adb.reboot()
        time.sleep(8)
        if not modem.wait_web(180):
            raise RuntimeError("Modem did not come back after reboot.")

        log("Factory reset...")
        modem.login()
        try:
            modem.set({"isTest": "false", "goformId": "RESTORE_FACTORY_SETTINGS"})
        except Exception as e:
            log("Factory reset request returned: %s" % e)
        if not modem.wait_reset():
            raise RuntimeError("Factory reset was not confirmed.")
        if not modem.find_host():
            raise RuntimeError("Modem not found after factory reset.")

        if not args.keep_stock_lan:
            modem.set_lan(LAN_IP, LAN_MASK, DHCP_START, DHCP_END, DHCP_LEASE)

        log("Disabling debug...")
        modem.disable_debug()
        if not modem.find_host():
            raise RuntimeError("Modem not found after disabling debug.")
        modem.status()

        if args.default_route:
            set_default_route(log)

        log("Done.")
        return 0
    except Exception as e:
        log("ERROR: %s" % e)
        log(
            "If the script stopped after enabling debug, run: %s --disable-debug"
            % sys.argv[0]
        )
        return 1
    finally:
        log.close()


if __name__ == "__main__":
    sys.exit(main())
