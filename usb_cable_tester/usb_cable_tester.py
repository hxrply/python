#!/usr/bin/env python3
"""USB cable tester: find out whether a cable charges, carries data, or both.

Plug a phone (or any other USB device) into this computer through the cable
you want to test:

  * DATA    The script watches for a new USB device to appear. The computer
            can only see the device if the cable's data wires work.
  * CHARGE  The script asks whether the phone says it is charging. A computer
            can't tell that on its own, so you look at the phone's screen.
  * SPEED   On Linux and macOS the script also shows the link speed. 5 Gbps or
            more means the cable has the extra USB 3 wires. 480 Mbps is USB 2,
            which can also be the limit of the phone or the port.

Each result is added to a CSV file, and a summary table is printed at the end.

Only the Python standard library is used (Python 3.9+). Works on Windows,
macOS and Linux.

    python usb_cable_tester.py              test cables one after another
    python usb_cable_tester.py --list       show the USB devices seen right now
    python usb_cable_tester.py --wiggle 8   also do an 8 second wiggle test
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

POLL_SECONDS = 0.5
SETTLE_SECONDS = 1.5  # let a device that shows up in several parts finish


@dataclass(frozen=True)
class UsbDevice:
    key: str                     # unique for one connection of one device
    name: str
    speed_mbps: float | None  # None when the OS doesn't report it
    is_interface: bool = False   # Windows also lists each part of a device


Snapshot = dict[str, UsbDevice]
Reader = Callable[[], Snapshot]


# ---------------------------------------------------------------------------
# Listing the connected USB devices: one reader per operating system
# ---------------------------------------------------------------------------

def linux_devices(base: Path = Path("/sys/bus/usb/devices")) -> Snapshot:
    """Read USB devices from sysfs (no extra tools or root needed)."""
    if not base.is_dir():
        raise RuntimeError(f"{base} not found, so USB devices can't be listed.")
    devices: Snapshot = {}
    for entry in base.iterdir():
        def read(attr: str, entry: Path = entry) -> str:
            try:
                return (entry / attr).read_text(errors="replace").strip()
            except OSError:
                return ""

        vendor = read("idVendor")
        if not vendor:  # interfaces such as 1-2:1.0 have no idVendor
            continue
        name = " ".join(p for p in (read("manufacturer"), read("product")) if p)
        name = name or f"USB device {vendor}:{read('idProduct')}"
        try:
            speed: float | None = float(read("speed"))
        except ValueError:
            speed = None
        # devnum changes on every connection, so a replug gets a new key
        key = f"{entry.name}#{read('devnum')}"
        devices[key] = UsbDevice(key, name, speed)
    return devices


MAC_SPEEDS = {0: 1.5, 1: 12.0, 2: 480.0, 3: 5000.0, 4: 10000.0, 5: 20000.0}
_IOREG_NODE = re.compile(
    r"\+-o (?P<name>.+?)@(?P<loc>[0-9a-fA-F]+)\s+"
    r"<class (?P<cls>[^,>]+), id (?P<id>0x[0-9a-fA-F]+)"
)
_IOREG_PROP = re.compile(r'"(?P<key>[^"]+)" = (?P<value>.*)$')


def _unquote(value: str | None) -> str:
    if not value:
        return ""
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def parse_ioreg(text: str) -> Snapshot:
    """Parse the output of `ioreg -p IOUSB -l -w0` (macOS)."""
    nodes: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        if "+-o " in line:
            match = _IOREG_NODE.search(line)
            current = None
            if match:
                current = {"name": match["name"], "id": match["id"], "props": {}}
                nodes.append(current)
        elif current is not None:
            prop = _IOREG_PROP.search(line)
            if prop:
                current["props"].setdefault(prop["key"], prop["value"].strip())

    devices: Snapshot = {}
    for node in nodes:
        props = node["props"]
        if "idVendor" not in props:  # USB controllers, not devices
            continue
        name = (_unquote(props.get("USB Product Name"))
                or _unquote(props.get("kUSBProductString"))
                or node["name"])
        vendor = (_unquote(props.get("USB Vendor Name"))
                  or _unquote(props.get("kUSBVendorString")))
        if vendor and not name.startswith(vendor):
            name = f"{vendor} {name}"
        try:
            speed = MAC_SPEEDS.get(int(props.get("Device Speed", "")))
        except ValueError:
            speed = None
        # the registry id is new each time a device is connected
        devices[node["id"]] = UsbDevice(node["id"], name, speed)
    return devices


_WINDOWS_PS = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "ConvertTo-Json -Compress -InputObject @("
    "Get-CimInstance Win32_PnPEntity "
    "| Where-Object { $_.PNPDeviceID -like 'USB\\*' } "
    "| Select-Object PNPDeviceID, Name)"
)


def parse_windows_json(text: str) -> Snapshot:
    """Parse the JSON list of USB devices that _WINDOWS_PS prints."""
    text = text.strip()
    if not text:
        return {}
    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    devices: Snapshot = {}
    for item in data:
        dev_id = item.get("PNPDeviceID") or ""
        if not dev_id:
            continue
        is_part = "&MI_" in dev_id.upper()  # one function of a bigger device
        devices[dev_id] = UsbDevice(dev_id, item.get("Name") or dev_id, None, is_part)
    return devices


def _run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, timeout=30, check=False)
    if result.returncode != 0:
        error = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"`{cmd[0]}` failed: {error}")
    return result.stdout.decode("utf-8", errors="replace")


def pick_reader() -> Reader:
    system = platform.system()
    if system == "Linux":
        return linux_devices
    if system == "Darwin":
        return lambda: parse_ioreg(_run(["ioreg", "-p", "IOUSB", "-l", "-w0"]))
    if system == "Windows":
        return lambda: parse_windows_json(_run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_PS]))
    raise SystemExit(f"Sorry, {system} isn't supported (only Windows, macOS, Linux).")


# ---------------------------------------------------------------------------
# Testing
# ---------------------------------------------------------------------------

def new_devices(snapshot: Snapshot, baseline: Snapshot) -> Snapshot:
    return {k: d for k, d in snapshot.items() if k not in baseline}


def describe_speed(mbps: float | None) -> str:
    if mbps is None:
        return "unknown"
    if mbps >= 5000:
        return f"USB 3 ({mbps / 1000:g} Gbps)"
    if mbps >= 480:
        return "USB 2 (480 Mbps)"
    return f"USB 1 ({mbps:g} Mbps)"


def summarize(found: Snapshot) -> tuple:
    """Return (device names, fastest speed) for the devices that appeared."""
    main = [d for d in found.values() if not d.is_interface] or list(found.values())
    names = list(dict.fromkeys(d.name for d in main))
    speeds = [d.speed_mbps for d in found.values() if d.speed_mbps is not None]
    return ", ".join(names[:3]), (max(speeds) if speeds else None)


def _clear_line() -> None:
    print("\r" + " " * 70 + "\r", end="", flush=True)


def wait_for_device(read: Reader, baseline: Snapshot, timeout: float) -> Snapshot:
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _clear_line()
            return {}
        print(f"\r  Waiting for the computer to see a device... {remaining:3.0f}s ",
              end="", flush=True)
        found = new_devices(read(), baseline)
        if found:
            time.sleep(SETTLE_SECONDS)
            found = new_devices(read(), baseline) or found
            _clear_line()
            return found
        time.sleep(POLL_SECONDS)


def wiggle_test(read: Reader, baseline: Snapshot, seconds: float) -> int:
    """Count how often the device drops off while the user wiggles the cable."""
    print(f"  WIGGLE TEST: for {seconds:g}s, gently bend the cable near BOTH plugs.")
    print("  (Also watch the phone: a charging icon that flickers means a bad cable.)")
    drops = 0
    was_connected = True
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        connected = bool(new_devices(read(), baseline))
        if was_connected and not connected:
            drops += 1
            print(f"\r  Dropped! ({drops})   ", end="", flush=True)
        was_connected = connected
        time.sleep(POLL_SECONDS)
    _clear_line()
    return drops


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        raise KeyboardInterrupt from None


def ask_yes_no(prompt: str) -> bool:
    while True:
        answer = ask(prompt).lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        print("  Please type y or n.")


VERDICTS = {
    (True, True): ("CHARGE + DATA", "Good for everything."),
    (False, True): ("CHARGE ONLY", ("Fine for charging, but no file transfer or "
                                    "connecting devices to a computer.")),
    (True, False): ("DATA ONLY?", ("Unusual. Check the phone isn't full or pausing "
                                   "charging, or try another USB port.")),
    (False, False): ("DEAD", "Neither worked. Try one other port to be sure."),
}


def test_one_cable(read: Reader, label: str, timeout: float, wiggle: float,
                   last_keys: set) -> tuple:
    print("  1. Plug this cable into the phone (or other USB device).")
    while True:
        ask("  2. Make sure the other end is NOT in the computer, then press Enter.")
        baseline = read()
        if not last_keys & baseline.keys():
            break
        print("  The device from the last test still looks connected. Unplug it first.")
    print("  3. Plug the cable into the computer now.")

    found = wait_for_device(read, baseline, timeout)
    if found:
        device, speed = summarize(found)
        print(f"  DATA: yes. The computer sees: {device}")
        if speed is not None:
            print(f"  SPEED: {describe_speed(speed)}")
    else:
        device, speed = "", None
        print(f"  DATA: no. No new USB device appeared within {timeout:g}s.")

    charges = ask_yes_no("  Does the phone show that it's charging? [y/n] ")

    drops: int | None = None
    if wiggle > 0 and found:
        drops = wiggle_test(read, baseline, wiggle)
        print(f"  Wiggle test: {'no drops' if drops == 0 else f'{drops} drop(s)'}")

    result, advice = VERDICTS[(bool(found), charges)]
    if drops:
        result += " (FLAKY)"
        advice = ("It lost connection when wiggled: a loose plug or a broken "
                  "wire. Don't rely on it.")
    print(f"\n  >>> {label}: {result}\n      {advice}")

    record = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cable": label,
        "result": result,
        "data": "yes" if found else "no",
        "charges": "yes" if charges else "no",
        "speed": describe_speed(speed) if found else "",
        "device": device,
        "wiggle_drops": "" if drops is None else drops,
    }
    return record, set(found)


FIELDS = ["time", "cable", "result", "data", "charges", "speed", "device", "wiggle_drops"]


def save(record: dict, csv_path: Path) -> None:
    is_new = not csv_path.exists() or csv_path.stat().st_size == 0
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow(record)


def print_table(records: list[dict]) -> None:
    cols = ["cable", "result", "speed", "device"]
    rows = [[str(r[c]) for c in cols] for r in records]
    widths = [max(len(c), *(len(row[i]) for row in rows)) for i, c in enumerate(cols)]
    line = "  ".join(f"{{:<{w}}}" for w in widths)
    print(line.format(*(c.upper() for c in cols)))
    print(line.format(*("-" * w for w in widths)))
    for row in rows:
        print(line.format(*row))


def list_devices(read: Reader) -> None:
    devices = read()
    if not devices:
        print("No USB devices found.")
    for d in sorted(devices.values(), key=lambda d: d.name.lower()):
        speed = "" if d.speed_mbps is None else f"  [{describe_speed(d.speed_mbps)}]"
        print(f"  {d.name}{speed}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Test whether USB cables charge, carry data, or both.")
    parser.add_argument("--timeout", type=float, default=15,
                        help="seconds to wait for a device after plugging in (default 15)")
    parser.add_argument("--wiggle", type=float, default=0, metavar="SECONDS",
                        help="also run a wiggle test for this many seconds (default off)")
    parser.add_argument("--csv", type=Path, default=Path("usb_cable_results.csv"),
                        help="file to add results to (default usb_cable_results.csv)")
    parser.add_argument("--list", action="store_true",
                        help="list the USB devices seen right now and exit")
    args = parser.parse_args(argv)

    read = pick_reader()
    try:
        read()
    except Exception as error:  # noqa: BLE001 - show any OS problem plainly
        print(f"Couldn't list USB devices: {error}", file=sys.stderr)
        return 1

    if args.list:
        list_devices(read)
        return 0

    print(__doc__.split("\n\n")[0])
    print(f"""
You need: a phone (or other USB device) that fits one end of the cable, and a
USB port on this computer that fits the other end. Skip hubs and adapters if
you can: they can hide a cable's faults or slow it down.
Tip: use a phone that isn't at 100%, or it may not show that it's charging.
Results are added to: {args.csv.resolve()}
Type q at the cable name prompt (or press Ctrl+C) to finish.""")

    records: list[dict] = []
    last_keys: set = set()
    try:
        while True:
            number = len(records) + 1
            label = ask(f"\nCable {number}: name or label (Enter = 'Cable {number}', "
                        "q = finish): ")
            if label.lower() in ("q", "quit", "exit"):
                break
            record, last_keys = test_one_cable(
                read, label or f"Cable {number}", args.timeout, args.wiggle, last_keys)
            save(record, args.csv)
            records.append(record)
    except KeyboardInterrupt:
        print()

    if records:
        print(f"\nTested {len(records)} cable(s):\n")
        print_table(records)
        print(f"\nSaved to {args.csv.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
