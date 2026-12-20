import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_firmware_policy import FirmwarePolicyError, main, validate_policy


def approved_entry(path, classification, checksum):
    return {
        "path": path,
        "classification": classification,
        "targets": ["qemu-q35-virtio"],
        "source": "verified upstream source reference",
        "sha256": checksum,
        "license": "license verified from source",
        "redistribution_approved": True,
        "redistribution_evidence": "explicit permission record",
    }


class FirmwarePolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.firmware_root = self.root / "firmware"
        self.firmware_root.mkdir()
        self.policy = {
            "schema_version": 1,
            "hardware_targets": [
                {
                    "name": "qemu-q35-virtio",
                    "kind": "virtual",
                    "release_scope": False,
                    "status": "verified",
                    "hardware_ids": [],
                    "device_models": ["QEMU VirtIO"],
                },
                {
                    "name": "reported-hp-laptop",
                    "kind": "physical",
                    "release_scope": True,
                    "status": "not_verified",
                    "hardware_ids": [],
                    "device_models": [],
                },
            ],
            "firmware": [],
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_repository_hp_target_records_established_compatibility(self):
        policy = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "configs/aero-firmware-policy.json"
            ).read_text(encoding="utf-8")
        )
        hp = next(
            target
            for target in policy["hardware_targets"]
            if target["name"] == "reported-hp-laptop"
        )
        self.assertEqual(hp["status"], "verified")
        self.assertTrue(hp["device_models"])
        self.assertIn("i7-6500U", hp["device_models"][0])
        self.assertIn("prior", hp["evidence"].lower())

    def inventory(self, *entries):
        return {"schema_version": 1, "firmware": list(entries)}

    def entry(self, path, status):
        return {"path": path, "status": status, "drivers": []}

    def test_unreviewed_firmware_blocks_readiness_with_verified_targets(self):
        qemu_target = dict(self.policy["hardware_targets"][0])
        qemu_target["release_scope"] = True
        self.policy["hardware_targets"] = [qemu_target]
        inventory = self.inventory(self.entry("device/opaque.bin", "missing"))
        report, errors = validate_policy(inventory, self.policy, self.firmware_root)
        self.assertEqual(errors, [])
        self.assertEqual(report["readiness"], "BLOCKED")
        self.assertEqual(report["unresolved_release_targets"], [])
        self.assertEqual(report["unreviewed_request_count"], 1)
        self.assertEqual(
            report["firmware"][0]["status"], "unavailable_unreviewed"
        )

        inventory_path = self.root / "inventory.json"
        policy_path = self.root / "policy.json"
        inventory_path.write_text(json.dumps(inventory), encoding="utf-8")
        policy_path.write_text(json.dumps(self.policy), encoding="utf-8")
        stdout = io.StringIO()
        stderr = io.StringIO()

        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = main([
                "--inventory", str(inventory_path),
                "--policy", str(policy_path),
                "--firmware-root", str(self.firmware_root),
                "--require-ready",
            ])

        self.assertEqual(result, 1)
        self.assertIn("readiness=BLOCKED", stdout.getvalue())
        self.assertIn("1 unreviewed firmware request(s)", stderr.getvalue())

    def test_missing_optional_firmware_is_not_a_development_build_failure(self):
        self.policy["firmware"] = [
            approved_entry("device/optional.bin", "optional", "0" * 64)
        ]
        report, errors = validate_policy(
            self.inventory(self.entry("device/optional.bin", "missing")),
            self.policy,
            self.firmware_root,
        )
        self.assertEqual(errors, [])
        self.assertEqual(report["firmware"][0]["status"], "unavailable_optional")

    def test_missing_required_firmware_is_an_error(self):
        self.policy["firmware"] = [
            approved_entry("device/required.bin", "required", "0" * 64)
        ]
        report, errors = validate_policy(
            self.inventory(self.entry("device/required.bin", "missing")),
            self.policy,
            self.firmware_root,
        )
        self.assertEqual(report["firmware"][0]["status"], "missing_required")
        self.assertIn("device/required.bin: required firmware is missing", errors)

    def test_missing_required_firmware_blocks_readiness_for_resolved_targets(self):
        self.policy["hardware_targets"] = self.policy["hardware_targets"][:1]
        self.policy["firmware"] = [
            approved_entry("device/required.bin", "required", "0" * 64)
        ]
        report, errors = validate_policy(
            self.inventory(self.entry("device/required.bin", "missing")),
            self.policy,
            self.firmware_root,
        )
        self.assertIn("device/required.bin: required firmware is missing", errors)
        self.assertEqual(report["readiness"], "BLOCKED")

    def test_required_firmware_bytes_must_match_approved_checksum(self):
        content = b"licensed fixture firmware"
        (self.firmware_root / "approved.bin").write_bytes(content)
        checksum = hashlib.sha256(content).hexdigest()
        self.policy["firmware"] = [
            approved_entry("approved.bin", "required", checksum)
        ]
        report, errors = validate_policy(
            self.inventory(self.entry("approved.bin", "present")),
            self.policy,
            self.firmware_root,
        )
        self.assertEqual(errors, [])
        self.assertEqual(report["firmware"][0]["status"], "available_required")

    def test_missing_redistribution_evidence_is_rejected(self):
        entry = approved_entry("device.bin", "required", "0" * 64)
        entry["redistribution_approved"] = False
        self.policy["firmware"] = [entry]
        with self.assertRaisesRegex(FirmwarePolicyError, "redistribution_approved"):
            validate_policy(
                self.inventory(self.entry("device.bin", "missing")),
                self.policy,
                self.firmware_root,
            )

    def test_verified_capability_target_can_scope_signed_regulatory_data(self):
        self.policy["hardware_targets"] = [
            {
                "name": "cfg80211-regdb",
                "kind": "capability",
                "release_scope": False,
                "status": "verified",
                "hardware_ids": [],
                "device_models": [],
                "capabilities": ["signed cfg80211 regulatory database"],
            }
        ]
        entry = approved_entry("regulatory.db", "required", "0" * 64)
        entry["targets"] = ["cfg80211-regdb"]
        self.policy["firmware"] = [entry]

        report, errors = validate_policy(
            self.inventory(self.entry("regulatory.db", "missing")),
            self.policy,
            self.firmware_root,
        )

        self.assertEqual(errors, ["regulatory.db: required firmware is missing"])
        self.assertEqual(report["readiness"], "BLOCKED")
        self.assertEqual(report["firmware"][0]["status"], "missing_required")

    def test_capability_target_cannot_satisfy_release_hardware_readiness(self):
        self.policy["hardware_targets"] = [
            {
                "name": "cfg80211-regdb",
                "kind": "capability",
                "release_scope": True,
                "status": "verified",
                "hardware_ids": [],
                "device_models": [],
                "capabilities": ["signed cfg80211 regulatory database"],
            }
        ]

        report, errors = validate_policy(
            self.inventory(),
            self.policy,
            self.firmware_root,
        )

        self.assertEqual(errors, [])
        self.assertEqual(report["readiness"], "BLOCKED")
        self.assertEqual(
            report["unresolved_release_targets"],
            ["cfg80211-regdb"],
        )

    def test_approved_firmware_cannot_target_unverified_hardware(self):
        target = dict(self.policy["hardware_targets"][0])
        target["status"] = "not_verified"
        target["hardware_ids"] = ["pci:1234:5678"]
        self.policy["hardware_targets"] = [target]
        self.policy["firmware"] = [
            approved_entry("device.bin", "required", "0" * 64)
        ]

        with self.assertRaisesRegex(FirmwarePolicyError, "no verified hardware"):
            validate_policy(
                self.inventory(self.entry("device.bin", "missing")),
                self.policy,
                self.firmware_root,
            )

    def test_invalid_classification_is_rejected(self):
        self.policy["firmware"] = [
            approved_entry("device.bin", "not_optional", "0" * 64)
        ]
        with self.assertRaisesRegex(FirmwarePolicyError, "classification"):
            validate_policy(
                self.inventory(self.entry("device.bin", "missing")),
                self.policy,
                self.firmware_root,
            )

    def test_intentionally_excluded_file_must_not_be_staged(self):
        self.policy["firmware"] = [
            {
                "path": "excluded.bin",
                "classification": "intentionally_excluded",
                "reason": "No redistribution permission",
                "evidence": "Source license review",
            }
        ]
        (self.firmware_root / "excluded.bin").write_bytes(b"fixture")
        report, errors = validate_policy(
            self.inventory(self.entry("excluded.bin", "present")),
            self.policy,
            self.firmware_root,
        )
        self.assertEqual(report["firmware"][0]["status"], "intentionally_excluded")
        self.assertIn("excluded.bin: intentionally excluded firmware is staged", errors)

    def test_unapproved_present_blob_fails_closed(self):
        (self.firmware_root / "unreviewed.bin").write_bytes(b"fixture")
        _, errors = validate_policy(
            self.inventory(self.entry("unreviewed.bin", "present")),
            self.policy,
            self.firmware_root,
        )
        self.assertIn(
            "unreviewed.bin: staged firmware has no explicit policy approval", errors
        )


if __name__ == "__main__":
    unittest.main()
