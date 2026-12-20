# Aero Kernel

The Aero Kernel repository builds the Linux kernel for Velocity, Breeze's
operating system.

Public repository: https://github.com/Breeze-Offical/Aero

This repository contains Aero Kernel build integration and is not a replacement
for the upstream Linux source. Linux remains upstream and is tracked through
`kernel/source/linux`.

## Repository layout

- `kernel/config/aero_defconfig` — the source input for Aero Kernel's KernelConfig.
- `kernel/source/linux/` — the upstream Linux kernel Git submodule.
- `build/` — local build output (ignored by Git).
- `scripts/` — optional local build and maintenance scripts.
- `.github/workflows/kernel-build.yml` — continuous integration build workflow.

## Linux source submodule

The `kernel/source/linux` submodule tracks Linux 6.18.65 and must be recorded from
the parent repository's submodule revision. Verify the exact commit with:

```text
git ls-tree HEAD kernel/source/linux
git -C kernel/source/linux rev-parse HEAD
```

```text
https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
```

Clone it with submodules:

```bash
git clone --recurse-submodules https://github.com/Breeze-Offical/Aero.git
```

Existing checkouts can initialize it with:

```bash
git submodule update --init --recursive
```

Do not update the submodule pin unless it is intentionally changed as part of a separate project decision.

## KernelConfig

KernelConfig is Aero's user-facing kernel configuration interface, backed by
upstream Linux Kconfig. The intended source input is
`kernel/config/aero_defconfig`; Linux's `.config`, Kconfig files, symbols, and
build interfaces retain their upstream names and compatibility.

Before building, preserve the repository root as the working directory.

## Intended build process

```bash
git submodule update --init --recursive
cp kernel/config/aero_defconfig kernel/source/linux/.config
make -C kernel/source/linux olddefconfig
make -C kernel/source/linux -j"$(nproc)"
make -C kernel/source/linux -j"$(nproc)" modules
```

Build outputs remain in `kernel/source/linux` unless a separate build directory is configured. The repository-level `build/` directory is reserved for generated build artifacts and is excluded from Git.

## Build validation and local QEMU testing

The configuration validator uses a temporary out-of-tree build directory and does
not modify the Linux source tree or an existing `.config`:

```text
scripts/validate-kernel-config.sh
scripts/validate-modules.sh <kernel-dir> <staging-dir> <validation-dir>
scripts/record-aero-build-info.sh <kernel-dir> <artifact-dir>
scripts/test-qemu-boot.sh <bzImage> <initramfs.img> <expected-kernel-release>
scripts/test-qemu-gui.sh <bzImage> <initramfs.img> <expected-kernel-release> <work-dir>
scripts/test-qemu-runtime.py [kernel-artifact.tar.gz]
```

The kernel workflow records the Aero Kernel commit, Linux submodule commit, compiler/toolchain
versions, defconfig/resolved-config hashes, module metadata, firmware references and
SHA-256 checksums in the uploaded artifact. `validation/aero-build-firmware-required.json`
inventories firmware requests from built-in drivers and loadable modules.
`validation/aero-build-firmware-policy-validation.json` applies the explicit
default-deny policy in `configs/aero-firmware-policy.json`; missing optional or
unreviewed firmware is reported accurately, while missing required firmware,
unapproved staged blobs, excluded blobs, and checksum mismatches fail. Physical
HP firmware requirements remain blocked until exact device IDs and licensing
evidence are available.
The artifact also records the CI package versions in `aero-build-dependencies.txt`.
Module validation checks each `modules.dep` module and dependency path against the
staged tree; synthetic-tree regression tests run in CI. The initramfs wraps BusyBox
`modprobe` to honor recursive `modules.softdep` pre/post entries for individual
module requests. The QEMU runtime harness stages `modules.builtin` alongside module
metadata so built-in providers such as SHA-256 are recognized during dependency
loading.

The workflow emits Aero Kernel images and `aero-kernel-x86_64.tar.gz`.
Boot media uses `/Velocity/`; archive members include `boot/aero-vmlinuz-*`,
`boot/initramfs-velocity.img`, and `modules/<kernel-release>`. The rootfs
builder writes `build/initramfs-velocity.img`. CI stages the exact release's
`virtio_blk` module dependency closure into the initramfs, verifies vermagic,
preserves dependency/softdep metadata, and includes only approved requested
firmware. For persistent-root boot, pass `root=/dev/...`, `root=UUID=...`, or
`root=LABEL=...`; `rootfstype=ext4` is the default and `rootwait=N` is bounded
to 300 seconds. A boot without `root=` retains the existing initramfs/development
path. Persistent-root errors do not fall through to a release-mode shell.
The local boot helper accepts an explicit archive path. Set `AERO_TEST_ROOT`
to choose an evidence directory; otherwise it uses
`$XDG_DATA_HOME/aero/testing` (or `~/.local/share/aero/testing`). The default
artifact name is `aero-kernel-x86_64.tar.gz`.

The QEMU runtime suite uses disposable disks and writes uniquely named run
directories, logs and summaries under `${AERO_TEST_ROOT}/qemu-runtime-suite`
by default. Set `AERO_TEST_ROOT` or `AERO_QEMU_RUNTIME_ROOT` to choose another
output directory, as CI does. Skipped
filesystem format/mount tests are listed explicitly. Artifact SHA-256 manifests cover
all regular artifact files except the manifest itself; they detect corruption but do
not establish who produced the artifact or authenticate its source.
Initramfs and outer artifact packaging normalize ordering, ownership, and archive
timestamps. The pipeline does not claim bit-for-bit kernel reproducibility; build
logs and provenance include run-specific information.

Headless QEMU validation boots the generated kernel and initramfs through OVMF and
GRUB. It verifies the Linux release and that the kernel starts `/init`, and preserves
the serial boot log. Kernel logs are sent to both `ttyS0` and `tty0`. Boot and GUI
helpers refuse to reuse existing output directories; provide a fresh path per run.

The initramfs build defaults to `VELOCITY_CONSOLE_MODE=development`, which provides a
direct root shell on `tty0`. Release builds must explicitly set
`VELOCITY_CONSOLE_MODE=release` and provide `VELOCITY_ROOT_PASSWORD_HASH`; release mode
starts BusyBox login instead. The development console bypasses the root password and must not be
represented as authenticated.
The rootfs builder refuses to replace an existing `build/rootfs` or
`build/initramfs-velocity.img`; use an unused `VELOCITY_BUILD_DIR` under `build/` for a
fresh local build.

BusyBox's internal TLS implementation does not validate HTTPS certificates. Velocity
therefore builds BusyBox wget without HTTPS support; HTTPS URLs fail closed before
network access, while HTTP remains available. Do not use this wget for authenticated
downloads. A certificate-validating client and a provenance-verified trust store are
not currently part of the rootfs.

The Aero Kernel workflow also creates a standalone x86_64 UEFI GRUB executable embedding
`aero-usb-grub.cfg`, creates an EFI system partition, and runs a fullscreen GTK QEMU
test under Xvfb. The test focuses the GTK window, types a command into the guest shell,
and requires its output to appear in the serial log. CI uploads the EFI executable,
ESP image, embedded GRUB config and serial log in the kernel artifact.

The local GUI test requires the following host packages (the CI workflow installs
the same dependencies):

```bash
sudo apt-get install qemu-system-gui qemu-utils e2fsprogs xvfb xdotool openbox ovmf \
  grub-common grub-efi-amd64-bin grub-pc-bin mtools xorriso
```

With a downloaded artifact under `${AERO_TEST_ROOT:-$HOME/.local/share/aero/testing}`,
extract it and run the test helper under Xvfb. Use a fresh output directory for
each run:

```bash
AERO_TEST_ROOT="${AERO_TEST_ROOT:-${XDG_DATA_HOME:-$HOME/.local/share}/aero/testing}"
mkdir -p "$AERO_TEST_ROOT"
AERO_TEST_DIR="$(mktemp -d "$AERO_TEST_ROOT/gui-test.XXXXXX")"
mkdir "$AERO_TEST_DIR/extracted"
tar -xzf "$AERO_TEST_ROOT/aero-kernel-x86_64.tar.gz" \
  -C "$AERO_TEST_DIR/extracted"
KERNEL_RELEASE="$(cat "$AERO_TEST_DIR/extracted/boot/aero-kernel-release.txt")"
xvfb-run --auto-servernum --server-args="-screen 0 1280x800x24" \
  bash -c 'openbox --sm-disable & exec "$@"' bash \
  scripts/test-qemu-gui.sh \
  "$AERO_TEST_DIR/extracted/boot/aero-vmlinuz-$KERNEL_RELEASE" \
  "$AERO_TEST_DIR/extracted/boot/initramfs-velocity.img" \
  "$KERNEL_RELEASE" "$AERO_TEST_DIR/gui-run"
```

The helper verifies keyboard input in the guest and preserves serial output and
its generated EFI media in `gui-run`.

Kernel security policy dependencies are documented in
[docs/aero-kernel-security-policy.md](docs/aero-kernel-security-policy.md). Lockdown, mandatory
module signing, IMA, trusted keys and Secure Boot are not enabled without a viable
signing and recovery strategy.

## License

See `LICENSE` for the repository license.
See [Aero licensing scope](docs/aero-kernel-license-policy.md).
See [distribution compliance status](docs/velocity-distribution-compliance.md) for
third-party source delivery, blocked rootfs assets, and unresolved licensing
questions.
