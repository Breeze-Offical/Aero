import unittest
from pathlib import Path
import os
import subprocess
import tempfile


ROOTFS = Path(__file__).resolve().parents[1] / "rootfs"


class VelocityIdentityTests(unittest.TestCase):
    def test_rootfs_uses_velocity_identity(self):
        os_release = (ROOTFS / "etc/os-release").read_text(encoding="utf-8")
        hostname = (ROOTFS / "etc/hostname").read_text(encoding="utf-8")
        boot_banner = (ROOTFS / "etc/boot-banner").read_text(encoding="utf-8")
        shutdown = (ROOTFS / "sbin/shutdown").read_text(encoding="utf-8")

        self.assertIn('NAME="Velocity"\n', os_release)
        self.assertIn('PRETTY_NAME="Velocity"\n', os_release)
        self.assertIn("ID=velocity\n", os_release)
        self.assertIn('VARIANT="Velocity"\n', os_release)
        self.assertIn("VARIANT_ID=velocity\n", os_release)
        self.assertIn('ANSI_COLOR="36"\n', os_release)
        self.assertEqual(hostname, "velocity\n")
        self.assertIn("Velocity", boot_banner)
        self.assertIn("Aero Kernel ", boot_banner)
        self.assertIn("Breeze", boot_banner)
        self.assertIn("Velocity shutdown:", shutdown)

    def test_init_starts_busybox_and_prints_velocity_branding(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            fake_bin = base / "bin"
            fake_bin.mkdir()
            fake_busybox = fake_bin / "busybox"
            fake_busybox.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = init ]; then\n"
                "  echo VELOCITY_BUSYBOX_INIT_STARTED\n"
                "  exit 0\n"
                "fi\n"
                "exit 1\n",
                encoding="utf-8",
            )
            fake_busybox.chmod(0o755)
            fake_mount = fake_bin / "mount"
            fake_mount.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_mount.chmod(0o755)
            fake_uname = fake_bin / "uname"
            fake_uname.write_text("#!/bin/sh\necho 6.18.65-Aero+\n", encoding="utf-8")
            fake_uname.chmod(0o755)
            cmdline_file = base / "cmdline"
            cmdline_file.write_text("", encoding="ascii")

            environment = dict(os.environ)
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
            environment["VELOCITY_INIT_BUSYBOX"] = str(fake_busybox)
            environment["VELOCITY_INIT_MOUNT"] = str(fake_mount)
            environment["VELOCITY_INIT_CMDLINE_FILE"] = str(cmdline_file)
            result = subprocess.run(
                ["/bin/sh", str(ROOTFS / "init")],
                capture_output=True,
                text=True,
                env=environment,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Velocity", result.stdout)
            self.assertRegex(result.stdout, r"Aero Kernel [^\n]+")
            self.assertIn("Starting system...", result.stdout)
            self.assertIn("VELOCITY_BUSYBOX_INIT_STARTED", result.stdout)

    def test_init_reports_critical_mount_failure_and_enters_emergency(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            fake_bin = base / "bin"
            fake_bin.mkdir()
            fake_busybox = fake_bin / "busybox"
            fake_busybox.write_text(
                "#!/bin/sh\n"
                "echo VELOCITY_BUSYBOX_INIT_STARTED\n",
                encoding="utf-8",
            )
            fake_busybox.chmod(0o755)
            fake_mount = fake_bin / "mount"
            fake_mount.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fake_mount.chmod(0o755)
            fake_uname = fake_bin / "uname"
            fake_uname.write_text("#!/bin/sh\necho unknown\n", encoding="utf-8")
            fake_uname.chmod(0o755)
            cmdline_file = base / "cmdline"
            cmdline_file.write_text("", encoding="ascii")

            environment = dict(os.environ)
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
            environment["VELOCITY_INIT_BUSYBOX"] = str(fake_busybox)
            environment["VELOCITY_INIT_MOUNT"] = str(fake_mount)
            environment["VELOCITY_INIT_CMDLINE_FILE"] = str(cmdline_file)
            result = subprocess.run(
                ["/bin/sh", str(ROOTFS / "init")],
                capture_output=True,
                text=True,
                env=environment,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Velocity startup error:", result.stderr)
            self.assertNotIn("VELOCITY_BUSYBOX_INIT_STARTED", result.stdout)

    def test_init_reports_missing_busybox_and_preserves_emergency_shell(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            fake_mount = Path(temp_dir) / "mount"
            fake_mount.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_mount.chmod(0o755)
            cmdline_file = Path(temp_dir) / "cmdline"
            cmdline_file.write_text("", encoding="ascii")
            environment = dict(os.environ)
            environment["VELOCITY_INIT_MOUNT"] = str(fake_mount)
            environment["VELOCITY_INIT_BUSYBOX"] = "/missing/velocity-busybox"
            environment["VELOCITY_INIT_CMDLINE_FILE"] = str(cmdline_file)
            result = subprocess.run(
                ["/bin/sh", str(ROOTFS / "init")],
                capture_output=True,
                text=True,
                env=environment,
                check=False,
            )
            self.assertIn("Velocity startup error: BusyBox init is unavailable", result.stderr)

    def test_init_parses_injected_kernel_cmdline_and_rejects_unsafe_root_flags(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            fake_mount = base / "mount"
            fake_mount.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_mount.chmod(0o755)
            cmdline_file = base / "cmdline"
            cmdline_file.write_text(
                "root=UUID=test-root rootflags=rw;reboot\n", encoding="ascii"
            )
            environment = dict(os.environ)
            environment["VELOCITY_INIT_MOUNT"] = str(fake_mount)
            environment["VELOCITY_INIT_BUSYBOX"] = "/missing/velocity-busybox"
            environment["VELOCITY_INIT_CMDLINE_FILE"] = str(cmdline_file)
            result = subprocess.run(
                ["/bin/sh", str(ROOTFS / "init")],
                capture_output=True,
                text=True,
                env=environment,
                check=False,
            )
            self.assertIn("Velocity startup error: invalid rootflags", result.stderr)

    def test_inittab_starts_identity_banner_without_duplicate_mounts(self):
        inittab = (ROOTFS / "etc/inittab").read_text(encoding="utf-8")
        self.assertIn("::sysinit:/bin/hostname -F /etc/hostname", inittab)
        self.assertIn("::sysinit:/etc/boot-banner", inittab)
        self.assertNotIn("mount -t devtmpfs", inittab)
        self.assertNotIn("mount -t proc", inittab)
        self.assertNotIn("mount -t sysfs", inittab)


if __name__ == "__main__":
    unittest.main()
