import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
BRAND_TERMS = ("Aero Kernel", "Velocity", "Breeze")
OBSOLETE_OS_TERMS = (
    "Aero" + "OS",
    "aero" + "os",
    "kit" + "OS",
    "KiT" + " OS",
    "KiT" + "-OS",
)


class AeroBrandingConsistencyTests(unittest.TestCase):
    def test_project_owned_paths_use_current_names(self):
        renames = {
            "kernel/config/kit_defconfig": "kernel/config/aero_defconfig",
            "kit-usb-grub.cfg": "aero-usb-grub.cfg",
            "docs/distribution-compliance.md": "docs/velocity-distribution-compliance.md",
            "docs/aeroos-distribution-compliance.md": "docs/velocity-distribution-compliance.md",
            "docs/kernel-security-policy.md": "docs/aero-kernel-security-policy.md",
            "scripts/record-build-info.sh": "scripts/record-aero-build-info.sh",
            "tests/test_branding_consistency.py": "tests/test_aero_branding_consistency.py",
            "tests/test_build_info.py": "tests/test_aero_build_info.py",
            "tests/test_os_identity.py": "tests/test_velocity_identity.py",
        }
        for old_path, current_path in renames.items():
            with self.subTest(path=old_path):
                self.assertFalse((ROOT / old_path).exists())
                self.assertTrue((ROOT / current_path).is_file())

    def test_document_titles_use_current_branding(self):
        documents = {
            "README.md": "# Aero Kernel",
            "docs/aero-kernel-security-policy.md": "# Aero Kernel Security Policy",
            "docs/velocity-distribution-compliance.md": "# Velocity Distribution Compliance",
            "docs/aero-kernel-firmware-policy.md": "# Aero Kernel Firmware Policy",
        }
        for path, expected_title in documents.items():
            with self.subTest(path=path):
                first_line = (ROOT / path).read_text(encoding="utf-8").splitlines()[0]
                self.assertEqual(first_line, expected_title)

    def test_workflow_and_job_display_names_use_current_branding(self):
        for path in sorted(WORKFLOWS.glob("*.yml")):
            content = path.read_text(encoding="utf-8")
            lines = content.splitlines()
            display_names = [
                line.split(":", 1)[1].strip()
                for line in lines
                if line.startswith("name:")
            ]
            display_names.extend(
                match.group(1).strip()
                for line in lines
                if (match := re.match(r"^    name:\s*(.+)$", line))
            )
            with self.subTest(workflow=path.name):
                self.assertGreaterEqual(len(display_names), 2)
                self.assertTrue(
                    all(any(term in name for term in BRAND_TERMS) for name in display_names),
                    display_names,
                )
                jobs_section = content.split("\njobs:\n", 1)[1]
                job_ids = re.findall(
                    r"^  ([a-z0-9][a-z0-9-]*):\s*$", jobs_section, re.MULTILINE
                )
                self.assertTrue(job_ids)
                prefix = (
                    "aero-"
                    if path.name in {"kernel-build.yml", "module-dependency-tests.yml"}
                    else "velocity-"
                )
                self.assertTrue(
                    all(job_id.startswith(prefix) for job_id in job_ids), job_ids
                )

    def test_active_os_surfaces_do_not_reintroduce_obsolete_branding(self):
        scan_paths = (
            ROOT / "rootfs",
            ROOT / "kernel/config/aero_defconfig",
            ROOT / "docs",
            ROOT / "scripts",
            ROOT / ".github" / "workflows",
            ROOT / "README.md",
            ROOT / "build-rootfs.sh",
            ROOT / "aero-usb-grub.cfg",
        )
        for path in scan_paths:
            candidates = [path] if path.is_file() else sorted(path.rglob("*"))
            for candidate in candidates:
                if not candidate.is_file() or candidate.suffix == ".pyc":
                    continue
                content = candidate.read_text(encoding="utf-8", errors="replace")
                with self.subTest(path=candidate):
                    for obsolete_term in OBSOLETE_OS_TERMS:
                        self.assertNotIn(obsolete_term.casefold(), content.casefold())

    def test_rootfs_identity_and_boot_messages_use_velocity(self):
        boot_banner = (ROOT / "rootfs/etc/boot-banner").read_text()
        os_release = (ROOT / "rootfs/etc/os-release").read_text()
        hostname = (ROOT / "rootfs/etc/hostname").read_text()
        shutdown = (ROOT / "rootfs/sbin/shutdown").read_text()
        build_rootfs = (ROOT / "build-rootfs.sh").read_text()
        configure_console = (ROOT / "scripts/configure_root_console.py").read_text()

        self.assertIn("Velocity", boot_banner)
        self.assertIn("Aero Kernel ", boot_banner)
        self.assertIn("Breeze", boot_banner)
        self.assertIn('NAME="Velocity"', os_release)
        self.assertIn("ID=velocity", os_release)
        self.assertEqual(hostname, "velocity\n")
        self.assertIn("Velocity shutdown:", shutdown)
        self.assertIn("Velocity initramfs ready:", build_rootfs)
        self.assertIn("Velocity build error:", build_rootfs)
        self.assertIn("Velocity {args.mode} console configured.", configure_console)

    def test_local_qemu_helper_defaults_to_separate_aero_paths(self):
        helper = (ROOT / "scripts/test-qemu-local.sh").read_text(encoding="utf-8")
        self.assertIn(
            'AERO_TEST_ROOT="${AERO_TEST_ROOT:-${XDG_DATA_HOME:-$HOME/.local/share}/aero/testing}"',
            helper,
        )
        self.assertIn('TEST_DIR="$AERO_TEST_ROOT/qemu-test"', helper)


if __name__ == "__main__":
    unittest.main()
