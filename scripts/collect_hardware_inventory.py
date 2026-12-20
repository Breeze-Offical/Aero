#!/usr/bin/env python3
"""Collect a read-only PCI/USB ID and driver inventory from Linux sysfs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any


_PCI_ADDRESS_RE = re.compile(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]\Z")
_PCI_ID_RE = re.compile(r"0x[0-9a-fA-F]{4}\Z")
_PCI_CLASS_RE = re.compile(r"0x[0-9a-fA-F]{6}\Z")
_USB_ID_RE = re.compile(r"[0-9a-fA-F]{4}\Z")


class InventoryError(ValueError):
    pass


def _read_id(entry: Path, filename: str, pattern: re.Pattern[str]) -> str:
    path = entry / filename
    try:
        value = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError) as error:
        raise InventoryError(f"cannot read {path}: {error}") from error
    if pattern.fullmatch(value) is None:
        raise InventoryError(f"invalid device ID in {path}: {value!r}")
    return value.lower()


def _driver_name(entry: Path) -> str | None:
    driver = entry / "driver"
    if not driver.exists() and not driver.is_symlink():
        return None
    if not driver.is_symlink():
        raise InventoryError(f"sysfs driver binding is not a symlink: {driver}")
    return driver.resolve(strict=True).name


def collect_inventory(sysfs_root: Path) -> dict[str, Any]:
    sysfs_root = sysfs_root.resolve(strict=True)
    if not sysfs_root.is_dir():
        raise InventoryError(f"sysfs root is not a directory: {sysfs_root}")
    pci_root = sysfs_root / "bus/pci/devices"
    usb_root = sysfs_root / "bus/usb/devices"
    if not pci_root.is_dir() or not usb_root.is_dir():
        raise InventoryError("PCI and USB sysfs device directories must both exist")

    pci_devices = []
    for entry in sorted(pci_root.iterdir()):
        if _PCI_ADDRESS_RE.fullmatch(entry.name) is None:
            raise InventoryError(f"unexpected PCI sysfs entry name: {entry.name}")
        pci_devices.append(
            {
                "address": entry.name.lower(),
                "vendor_id": _read_id(entry, "vendor", _PCI_ID_RE),
                "device_id": _read_id(entry, "device", _PCI_ID_RE),
                "class": _read_id(entry, "class", _PCI_CLASS_RE),
                "driver": _driver_name(entry),
            }
        )

    usb_devices = []
    for entry in sorted(usb_root.iterdir()):
        vendor_path = entry / "idVendor"
        product_path = entry / "idProduct"
        if not vendor_path.exists() and not product_path.exists():
            continue
        if not vendor_path.exists() or not product_path.exists():
            raise InventoryError(f"incomplete USB ID fields for {entry.name}")
        usb_devices.append(
            {
                "address": entry.name,
                "vendor_id": _read_id(entry, "idVendor", _USB_ID_RE),
                "product_id": _read_id(entry, "idProduct", _USB_ID_RE),
                "driver": _driver_name(entry),
            }
        )

    return {
        "schema_version": 1,
        "source": "read-only Linux sysfs inventory",
        "privacy": "PCI/USB IDs and bound driver names only; no serial numbers, MAC addresses, or device labels",
        "pci_devices": pci_devices,
        "usb_devices": usb_devices,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sysfs-root", type=Path, default=Path("/sys"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        inventory = collect_inventory(args.sysfs_root)
        rendered = json.dumps(inventory, indent=2, sort_keys=True) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(rendered)
        else:
            sys.stdout.write(rendered)
    except (InventoryError, OSError) as error:
        print(f"ERROR: hardware inventory collection failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
