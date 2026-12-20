import json
import tempfile
import unittest
from pathlib import Path

from scripts.collect_hardware_inventory import InventoryError, collect_inventory


class HardwareInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.pci = self.root / "bus/pci/devices"
        self.usb = self.root / "bus/usb/devices"
        self.pci.mkdir(parents=True)
        self.usb.mkdir(parents=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_collects_ids_and_driver_bindings_without_device_secrets(self):
        pci_device = self.pci / "0000:00:02.0"
        pci_device.mkdir()
        (pci_device / "vendor").write_text("0x1af4\n", encoding="ascii")
        (pci_device / "device").write_text("0x1050\n", encoding="ascii")
        (pci_device / "class").write_text("0x030000\n", encoding="ascii")
        driver = self.root / "bus/pci/drivers/virtio_gpu"
        driver.mkdir(parents=True)
        (pci_device / "driver").symlink_to(driver)

        usb_device = self.usb / "1-1"
        usb_device.mkdir()
        (usb_device / "idVendor").write_text("1234\n", encoding="ascii")
        (usb_device / "idProduct").write_text("abcd\n", encoding="ascii")
        (usb_device / "serial").write_text("must-not-be-read\n", encoding="ascii")

        inventory = collect_inventory(self.root)
        rendered = json.dumps(inventory)
        self.assertEqual(inventory["pci_devices"][0]["driver"], "virtio_gpu")
        self.assertEqual(inventory["usb_devices"][0]["vendor_id"], "1234")
        self.assertNotIn("must-not-be-read", rendered)
        self.assertNotIn('"serial":', rendered)

    def test_malformed_device_ids_are_reported(self):
        device = self.pci / "0000:00:02.0"
        device.mkdir()
        (device / "vendor").write_text("not-an-id\n", encoding="ascii")
        (device / "device").write_text("0x1050\n", encoding="ascii")
        (device / "class").write_text("0x030000\n", encoding="ascii")
        with self.assertRaisesRegex(InventoryError, "invalid device ID"):
            collect_inventory(self.root)

    def test_incomplete_pci_and_usb_sysfs_roots_fail(self):
        (self.usb).rmdir()
        with self.assertRaisesRegex(InventoryError, "directories must both exist"):
            collect_inventory(self.root)


if __name__ == "__main__":
    unittest.main()
