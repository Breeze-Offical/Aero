import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts.module_staging import ModuleStagingError, select_module_paths
from scripts.stage_initramfs_modules import (
    InitramfsModuleError,
    stage_modules,
)


class ModuleClosureTests(unittest.TestCase):
    def test_selects_hard_dependencies_softdeps_and_builtin_providers(self):
        paths = {
            "kernel/drivers/block/virtio_blk.ko",
            "kernel/drivers/virtio/virtio_pci.ko",
            "kernel/drivers/virtio/virtio.ko",
        }
        selected = select_module_paths(
            paths,
            (
                "kernel/drivers/block/virtio_blk.ko: "
                "kernel/drivers/virtio/virtio_pci.ko\n"
                "kernel/drivers/virtio/virtio_pci.ko: kernel/drivers/virtio/virtio.ko\n"
                "kernel/drivers/virtio/virtio.ko:\n"
            ).encode(),
            ["virtio_blk"],
            builtin_data=(
                b"kernel/crypto/sha256.ko\n"
                b"kernel/crypto/crc32c_generic.ko\n"
            ),
            alias_data=b"alias crc32c crc32c_generic\n",
            softdep_data=b"softdep virtio_blk pre: sha256 post: crc32c\n",
        )
        self.assertEqual(selected, paths)

    def test_missing_hard_dependency_fails_closed(self):
        with self.assertRaisesRegex(ModuleStagingError, "absent"):
            select_module_paths(
                {"kernel/drivers/block/virtio_blk.ko"},
                b"kernel/drivers/block/virtio_blk.ko: kernel/missing.ko\n",
                ["virtio_blk"],
            )

    def test_softdep_alias_must_resolve(self):
        with self.assertRaisesRegex(ModuleStagingError, "no module or alias"):
            select_module_paths(
                {"kernel/drivers/block/virtio_blk.ko"},
                b"kernel/drivers/block/virtio_blk.ko:\n",
                ["virtio_blk"],
                softdep_data=b"softdep virtio_blk pre: absent_alias\n",
            )

    def test_legacy_untagged_softdep_is_treated_as_pre_dependency(self):
        paths = {
            "kernel/drivers/block/virtio_blk.ko",
            "kernel/crypto/gcm.ko",
        }
        selected = select_module_paths(
            paths,
            (
                "kernel/drivers/block/virtio_blk.ko:\n"
                "kernel/crypto/gcm.ko:\n"
            ).encode(),
            ["virtio_blk"],
            softdep_data=b"softdep virtio_blk gcm\n",
        )
        self.assertEqual(selected, paths)

    def test_hyphenated_softdep_resolves_module_alias_before_normalization(self):
        paths = {
            "kernel/fs/btrfs/btrfs.ko",
            "kernel/crypto/blake2b_generic.ko",
        }
        selected = select_module_paths(
            paths,
            (
                "kernel/fs/btrfs/btrfs.ko:\n"
                "kernel/crypto/blake2b_generic.ko:\n"
            ).encode(),
            ["btrfs"],
            alias_data=b"alias blake2b-256 blake2b_generic\n",
            softdep_data=b"softdep btrfs pre: blake2b-256\n",
        )
        self.assertEqual(selected, paths)


class InitramfsModuleStageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.release = "6.18.65-Aero+"
        self.module_dir = self.root / "source" / self.release
        self.module_dir.mkdir(parents=True)
        self.initramfs_root = self.root / "initramfs"
        self.initramfs_root.mkdir()
        self.modinfo = self.root / "modinfo"
        self.modinfo.write_text(
            """#!/usr/bin/env python3
import os
import sys
field = sys.argv[2]
if field == "vermagic":
    print(os.environ.get("AERO_TEST_VERMAGIC", "6.18.65-Aero+ SMP"))
elif field == "firmware":
    value = os.environ.get("AERO_TEST_FIRMWARE", "")
    if value:
        print(value)
""",
            encoding="utf-8",
        )
        self.modinfo.chmod(0o755)
        self.environment = os.environ.copy()
        self.environment["AERO_TEST_VERMAGIC"] = f"{self.release} SMP"
        self.environment.pop("AERO_TEST_FIRMWARE", None)
        self._write_module_fixture()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_module_fixture(self):
        dependency = self.module_dir / "kernel/drivers/virtio/virtio.ko"
        target = self.module_dir / "kernel/drivers/block/virtio_blk.ko"
        dependency.parent.mkdir(parents=True)
        target.parent.mkdir(parents=True)
        dependency.write_bytes(b"virtio dependency")
        target.write_bytes(b"virtio block")
        (self.module_dir / "modules.dep").write_text(
            "kernel/drivers/block/virtio_blk.ko: kernel/drivers/virtio/virtio.ko\n"
            "kernel/drivers/virtio/virtio.ko:\n",
            encoding="utf-8",
        )
        (self.module_dir / "modules.alias").write_text(
            "alias pci:v00001AF4d* virtio_blk\n", encoding="utf-8"
        )
        (self.module_dir / "modules.softdep").write_text("", encoding="utf-8")
        (self.module_dir / "modules.builtin").write_text(
            "kernel/crypto/sha256.ko\n", encoding="utf-8"
        )
        (self.module_dir / "modules.builtin.modinfo").write_bytes(b"")

    def _write_compressed_module_fixture(self, *, corrupt_dependency=False):
        zstd = shutil.which("zstd")
        self.assertIsNotNone(
            zstd, "zstd is required to exercise real .ko.zst staging fixtures"
        )
        modules = {
            "kernel/drivers/block/virtio_blk.ko.zst": b"compressed virtio block module",
            "kernel/drivers/virtio/virtio.ko.zst": b"compressed virtio core module",
        }
        for relative, payload in modules.items():
            path = self.module_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if corrupt_dependency and relative.endswith("/virtio.ko.zst"):
                path.write_bytes(b"not a zstd stream")
                continue
            compressed = subprocess.run(
                [zstd, "-q", "-c"],
                input=payload,
                capture_output=True,
                check=False,
            )
            self.assertEqual(compressed.returncode, 0, compressed.stderr.decode())
            path.write_bytes(compressed.stdout)
        (self.module_dir / "modules.dep").write_text(
            "kernel/drivers/block/virtio_blk.ko.zst: "
            "kernel/drivers/virtio/virtio.ko.zst\n"
            "kernel/drivers/virtio/virtio.ko.zst:\n",
            encoding="utf-8",
        )
        (self.module_dir / "modules.alias").write_text(
            "alias pci:v00001AF4d* virtio_blk\n", encoding="utf-8"
        )
        (self.module_dir / "modules.softdep").write_text(
            "softdep virtio_blk pre: virtio\n", encoding="utf-8"
        )

    def _assert_no_partial_module_stage(self):
        modules_parent = self.initramfs_root / "lib/modules"
        self.assertFalse(
            (modules_parent / self.release).exists(),
            "failed staging must not publish a partial release directory",
        )
        if modules_parent.exists():
            self.assertEqual(
                list(modules_parent.glob(".*.staging-*")),
                [],
                "failed staging must clean its temporary module directory",
            )

    def _policy(self, firmware=()):
        policy_path = self.root / "policy.json"
        policy_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "hardware_targets": [
                        {
                            "name": "qemu",
                            "status": "verified",
                            "release_scope": False,
                            "hardware_ids": [],
                            "device_models": ["QEMU VirtIO"],
                        }
                    ],
                    "firmware": list(firmware),
                }
            ),
            encoding="utf-8",
        )
        return policy_path

    def test_stages_dependency_closure_metadata_and_exact_release(self):
        count, firmware_count = stage_modules(
            self.module_dir,
            self.release,
            ["virtio_blk"],
            self.initramfs_root,
            firmware_policy=self._policy(),
            modinfo_command=str(self.modinfo),
        )
        staged = self.initramfs_root / "lib/modules" / self.release
        self.assertEqual((count, firmware_count), (2, 0))
        self.assertEqual(
            (staged / "modules.dep").read_text(encoding="utf-8"),
            "kernel/drivers/block/virtio_blk.ko: kernel/drivers/virtio/virtio.ko\n"
            "kernel/drivers/virtio/virtio.ko:\n",
        )
        self.assertEqual(
            (staged / "kernel/drivers/block/virtio_blk.ko").read_bytes(),
            b"virtio block",
        )
        self.assertEqual(
            (staged / "modules.builtin").read_text(encoding="utf-8"),
            "kernel/crypto/sha256.ko\n",
        )

    def test_stages_real_zstd_modules_uncompressed_with_paths_and_dependencies(self):
        self._write_compressed_module_fixture()
        with mock.patch.dict(os.environ, self.environment, clear=True):
            count, firmware_count = stage_modules(
                self.module_dir,
                self.release,
                ["virtio_blk"],
                self.initramfs_root,
                firmware_policy=self._policy(),
                modinfo_command=str(self.modinfo),
            )

        staged = self.initramfs_root / "lib/modules" / self.release
        self.assertEqual((count, firmware_count), (2, 0))
        self.assertEqual(
            (staged / "kernel/drivers/block/virtio_blk.ko").read_bytes(),
            b"compressed virtio block module",
        )
        self.assertEqual(
            (staged / "kernel/drivers/virtio/virtio.ko").read_bytes(),
            b"compressed virtio core module",
        )
        self.assertFalse((staged / "kernel/drivers/block/virtio_blk.ko.zst").exists())
        self.assertEqual(
            (staged / "modules.dep").read_text(encoding="utf-8"),
            "kernel/drivers/block/virtio_blk.ko: "
            "kernel/drivers/virtio/virtio.ko\n"
            "kernel/drivers/virtio/virtio.ko:\n",
        )
        self.assertEqual(
            (staged / "modules.softdep").read_text(encoding="utf-8"),
            "softdep virtio_blk pre: virtio\n",
        )

    def test_missing_zstd_decompressor_fails_without_partial_module_tree(self):
        self._write_compressed_module_fixture()
        original_which = shutil.which

        def without_zstd(command):
            return None if command == "zstd" else original_which(command)

        with (
            mock.patch.dict(os.environ, self.environment, clear=True),
            mock.patch("scripts.stage_initramfs_modules.shutil.which", without_zstd),
        ):
            with self.assertRaisesRegex(InitramfsModuleError, "zstd is required"):
                stage_modules(
                    self.module_dir,
                    self.release,
                    ["virtio_blk"],
                    self.initramfs_root,
                    firmware_policy=self._policy(),
                    modinfo_command=str(self.modinfo),
                )
        self._assert_no_partial_module_stage()

    def test_corrupt_zstd_dependency_fails_atomically_after_target_decompression(self):
        self._write_compressed_module_fixture(corrupt_dependency=True)
        with mock.patch.dict(os.environ, self.environment, clear=True):
            with self.assertRaisesRegex(InitramfsModuleError, "could not decompress"):
                stage_modules(
                    self.module_dir,
                    self.release,
                    ["virtio_blk"],
                    self.initramfs_root,
                    firmware_policy=self._policy(),
                    modinfo_command=str(self.modinfo),
                )
        self._assert_no_partial_module_stage()

    def test_compressed_module_vermagic_must_match_kernel_release(self):
        self._write_compressed_module_fixture()
        self.environment["AERO_TEST_VERMAGIC"] = "6.18.64-Aero+ SMP"
        with mock.patch.dict(os.environ, self.environment, clear=True):
            with self.assertRaisesRegex(InitramfsModuleError, "release mismatch"):
                stage_modules(
                    self.module_dir,
                    self.release,
                    ["virtio_blk"],
                    self.initramfs_root,
                    firmware_policy=self._policy(),
                    modinfo_command=str(self.modinfo),
                )
        self._assert_no_partial_module_stage()

    def test_module_vermagic_must_match_kernel_release(self):
        self.environment["AERO_TEST_VERMAGIC"] = "6.18.64-Aero+ SMP"
        with mock.patch.dict(os.environ, self.environment, clear=True):
            with self.assertRaisesRegex(InitramfsModuleError, "release mismatch"):
                stage_modules(
                    self.module_dir,
                    self.release,
                    ["virtio_blk"],
                    self.initramfs_root,
                    firmware_policy=self._policy(),
                    modinfo_command=str(self.modinfo),
                )

    def test_selected_module_firmware_is_copied_only_with_approval_and_hash(self):
        self.environment["AERO_TEST_FIRMWARE"] = "virtio/test.bin"
        firmware_root = self.root / "firmware"
        (firmware_root / "virtio").mkdir(parents=True)
        firmware_bytes = b"reviewed firmware"
        (firmware_root / "virtio/test.bin").write_bytes(firmware_bytes)
        entry = {
            "path": "virtio/test.bin",
            "classification": "required",
            "targets": ["qemu"],
            "source": "verified source reference",
            "sha256": hashlib.sha256(firmware_bytes).hexdigest(),
            "license": "verified license",
            "redistribution_approved": True,
            "redistribution_evidence": "explicit permission reference",
        }
        with mock.patch.dict(os.environ, self.environment, clear=True):
            count, firmware_count = stage_modules(
                self.module_dir,
                self.release,
                ["virtio_blk"],
                self.initramfs_root,
                firmware_root=firmware_root,
                firmware_policy=self._policy([entry]),
                modinfo_command=str(self.modinfo),
            )
        staged_firmware = self.initramfs_root / "lib/firmware/virtio/test.bin"
        self.assertEqual((count, firmware_count), (2, 1))
        self.assertEqual(staged_firmware.read_bytes(), firmware_bytes)

    def test_explicit_early_firmware_is_copied_without_a_requesting_module(self):
        firmware_bytes = b"signed regulatory database fixture"
        firmware_root = self.root / "firmware"
        firmware_root.mkdir()
        (firmware_root / "regulatory.db").write_bytes(firmware_bytes)
        entry = {
            "path": "regulatory.db",
            "classification": "required",
            "targets": ["qemu"],
            "source": "verified source reference",
            "sha256": hashlib.sha256(firmware_bytes).hexdigest(),
            "license": "verified license",
            "redistribution_approved": True,
            "redistribution_evidence": "explicit permission reference",
        }

        count, firmware_count = stage_modules(
            self.module_dir,
            self.release,
            ["virtio_blk"],
            self.initramfs_root,
            firmware_root=firmware_root,
            requested_firmware=["regulatory.db"],
            firmware_policy=self._policy([entry]),
            modinfo_command=str(self.modinfo),
        )

        staged_firmware = self.initramfs_root / "lib/firmware/regulatory.db"
        self.assertEqual((count, firmware_count), (2, 1))
        self.assertEqual(staged_firmware.read_bytes(), firmware_bytes)

    def test_explicit_unreviewed_early_firmware_fails_without_partial_stage(self):
        firmware_root = self.root / "firmware"
        firmware_root.mkdir()
        (firmware_root / "unknown.bin").write_bytes(b"unreviewed")

        with self.assertRaisesRegex(InitramfsModuleError, "no explicit policy approval"):
            stage_modules(
                self.module_dir,
                self.release,
                ["virtio_blk"],
                self.initramfs_root,
                firmware_root=firmware_root,
                requested_firmware=["unknown.bin"],
                firmware_policy=self._policy(),
                modinfo_command=str(self.modinfo),
            )

        self._assert_no_partial_module_stage()

    def test_selected_unreviewed_module_firmware_is_rejected(self):
        self.environment["AERO_TEST_FIRMWARE"] = "virtio/unknown.bin"
        with mock.patch.dict(os.environ, self.environment, clear=True):
            with self.assertRaisesRegex(InitramfsModuleError, "not approved"):
                stage_modules(
                    self.module_dir,
                    self.release,
                    ["virtio_blk"],
                    self.initramfs_root,
                    firmware_policy=self._policy(),
                    modinfo_command=str(self.modinfo),
                )


if __name__ == "__main__":
    unittest.main()
