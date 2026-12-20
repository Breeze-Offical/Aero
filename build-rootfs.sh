#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for command_name in realpath python3 cpio gzip find mkdir mktemp cp ln chmod mv rm sort; do
    if ! command -v "$command_name" >/dev/null 2>&1; then
        echo "Velocity build error: required tool not found: $command_name." >&2
        exit 1
    fi
done
BUILD_DIR="$(realpath -m "${VELOCITY_BUILD_DIR:-$PROJECT_DIR/build}")"
case "$BUILD_DIR/" in
    "$PROJECT_DIR/build/"*) ;;
    *)
        echo "Velocity build error: VELOCITY_BUILD_DIR must be inside $PROJECT_DIR/build." >&2
        exit 1
        ;;
esac
ROOTFS_DIR="$BUILD_DIR/rootfs"
INITRAMFS_IMAGE="$BUILD_DIR/initramfs-velocity.img"
BUSYBOX_BIN="${VELOCITY_BUSYBOX:-$(command -v busybox || true)}"
VELOCITY_CONSOLE_MODE="${VELOCITY_CONSOLE_MODE:-development}"
AERO_MODULE_SOURCE_DIR="${AERO_MODULE_SOURCE_DIR:-}"
AERO_KERNEL_RELEASE="${AERO_KERNEL_RELEASE:-}"
VELOCITY_EARLY_MODULES="${VELOCITY_EARLY_MODULES:-}"
VELOCITY_EARLY_FIRMWARE="${VELOCITY_EARLY_FIRMWARE:-}"
VELOCITY_FIRMWARE_SOURCE_DIR="${VELOCITY_FIRMWARE_SOURCE_DIR:-}"
VELOCITY_ROOT_BOOT="${VELOCITY_ROOT_BOOT:-0}"

for output in "$ROOTFS_DIR" "$INITRAMFS_IMAGE"; do
    if [[ -e "$output" || -L "$output" ]]; then
        echo "Velocity build error: refusing to replace existing build output: $output" >&2
        exit 1
    fi
done
if [[ -z "$BUSYBOX_BIN" || ! -x "$BUSYBOX_BIN" ]]; then
    echo "Velocity build error: BusyBox not found." >&2
    exit 1
fi

for cmd in python3 cpio gzip find realpath mkdir mktemp cp ln chmod mv rm; do
    command -v "$cmd" >/dev/null || {
        echo "Velocity build error: required tool not found: $cmd." >&2
        exit 1
    }
done

python3 "$PROJECT_DIR/scripts/stage_rootfs.py" \
    --check-source "$PROJECT_DIR/rootfs"

mkdir -p "$BUILD_DIR"
STAGING_DIR="$(mktemp -d "$BUILD_DIR/.rootfs-velocity.XXXXXX")"
STAGING_SOURCE="$STAGING_DIR"
INITRAMFS_TMP="$(mktemp "$BUILD_DIR/.initramfs-velocity.XXXXXX")"
PUBLISHED_ROOTFS=0
PUBLISHED_INITRAMFS=0

cleanup_partial_outputs() {
    status="${1:-$?}"
    trap - EXIT
    if [[ $status -ne 0 && $PUBLISHED_ROOTFS -eq 1 ]]; then
        if mv -T -- "$ROOTFS_DIR" "$STAGING_SOURCE"; then
            STAGING_DIR="$STAGING_SOURCE"
            PUBLISHED_ROOTFS=0
            if [[ $PUBLISHED_INITRAMFS -eq 1 && -e "$INITRAMFS_IMAGE" ]]; then
                rm -f -- "$INITRAMFS_IMAGE"
                PUBLISHED_INITRAMFS=0
            fi
            echo "ERROR: interrupted publication rolled back; no complete Velocity build was published." >&2
        else
            echo "ERROR: interrupted publication rollback failed; partial rootfs may remain at $ROOTFS_DIR" >&2
        fi
    fi
    if [[ -n "${STAGING_DIR:-}" && -d "$STAGING_DIR" ]]; then
        rm -rf -- "$STAGING_DIR"
    fi
    if [[ -n "${INITRAMFS_TMP:-}" && -e "$INITRAMFS_TMP" ]]; then
        rm -f -- "$INITRAMFS_TMP"
    fi
    exit "$status"
}
trap cleanup_partial_outputs EXIT
trap 'cleanup_partial_outputs 129' HUP
trap 'cleanup_partial_outputs 130' INT
trap 'cleanup_partial_outputs 143' TERM

python3 "$PROJECT_DIR/scripts/stage_rootfs.py" \
    "$PROJECT_DIR/rootfs" "$STAGING_DIR"
cp "$BUSYBOX_BIN" "$STAGING_DIR/bin/busybox"
chmod 0755 "$STAGING_DIR/bin/busybox"

APPLET_LIST="$("$STAGING_DIR/bin/busybox" --list)" || {
    echo "Velocity build error: could not enumerate BusyBox applets." >&2
    exit 1
}
while IFS= read -r applet; do
    [[ -z "$applet" || "$applet" == "busybox" ]] && continue
    ln -sfn busybox "$STAGING_DIR/bin/$applet"
done <<< "$APPLET_LIST"

python3 "$PROJECT_DIR/scripts/configure_root_console.py" \
    --rootfs "$STAGING_DIR" \
    --mode "$VELOCITY_CONSOLE_MODE"
printf '%s\n' "$VELOCITY_CONSOLE_MODE" > "$STAGING_DIR/etc/velocity-console-mode"
ln -sfn ../bin/busybox "$STAGING_DIR/sbin/init"

if [[ -n "$AERO_MODULE_SOURCE_DIR" ]]; then
    if [[ -z "$AERO_KERNEL_RELEASE" || ! -d "$AERO_MODULE_SOURCE_DIR" ]]; then
        echo "Velocity build error: module source and exact kernel release are both required." >&2
        exit 1
    fi
    if [[ "$(basename "$AERO_MODULE_SOURCE_DIR")" != "$AERO_KERNEL_RELEASE" ]]; then
        echo "Velocity build error: module directory does not match release $AERO_KERNEL_RELEASE." >&2
        exit 1
    fi
    if [[ -z "$VELOCITY_EARLY_MODULES" ]]; then
        echo "Velocity build error: VELOCITY_EARLY_MODULES is required with module staging." >&2
        exit 1
    fi
    read -r -a EARLY_MODULES <<< "$VELOCITY_EARLY_MODULES"
    STAGE_MODULE_ARGS=()
    for module in "${EARLY_MODULES[@]}"; do
        if [[ ! "$module" =~ ^[A-Za-z0-9_.+-]+$ ]]; then
            echo "Velocity build error: invalid early module name: $module" >&2
            exit 1
        fi
        STAGE_MODULE_ARGS+=(--module "$module")
    done
    read -r -a EARLY_FIRMWARE <<< "$VELOCITY_EARLY_FIRMWARE"
    for firmware in "${EARLY_FIRMWARE[@]}"; do
        STAGE_MODULE_ARGS+=(--firmware "$firmware")
    done
    MODULE_STAGE_ARGS=(
        --module-dir "$AERO_MODULE_SOURCE_DIR"
        --release "$AERO_KERNEL_RELEASE"
        --initramfs-root "$STAGING_DIR"
        "${STAGE_MODULE_ARGS[@]}"
    )
    if [[ -n "$VELOCITY_FIRMWARE_SOURCE_DIR" ]]; then
        MODULE_STAGE_ARGS+=(--firmware-root "$VELOCITY_FIRMWARE_SOURCE_DIR")
    fi
    python3 "$PROJECT_DIR/scripts/stage_initramfs_modules.py" \
        "${MODULE_STAGE_ARGS[@]}"
    printf '%s\n' "${EARLY_MODULES[@]}" > "$STAGING_DIR/etc/velocity-early-modules"
elif [[ -n "$VELOCITY_EARLY_MODULES" || -n "$VELOCITY_EARLY_FIRMWARE" || "$VELOCITY_ROOT_BOOT" == 1 ]]; then
    echo "Velocity build error: persistent-root boot requires staged kernel modules." >&2
    exit 1
fi

(
    cd "$STAGING_DIR"
    find . -print0 \
        | LC_ALL=C sort -z \
        | cpio --null --create --format=newc --reproducible --owner=0:0 \
        | gzip -n -9 > "$INITRAMFS_TMP"
)

if [[ -e "$ROOTFS_DIR" || -L "$ROOTFS_DIR" ]]; then
    echo "Velocity build error: refusing to publish because destination appeared: $ROOTFS_DIR" >&2
    exit 1
fi
if [[ -e "$INITRAMFS_IMAGE" || -L "$INITRAMFS_IMAGE" ]]; then
    echo "Velocity build error: refusing to publish because destination appeared: $INITRAMFS_IMAGE" >&2
    exit 1
fi

if command -v mv >/dev/null 2>&1; then
    MV_ARGS=(-T --)
else
    echo "Velocity build error: mv is required." >&2
    exit 1
fi

if mv "${MV_ARGS[@]}" "$STAGING_DIR" "$ROOTFS_DIR"; then
    PUBLISHED_ROOTFS=1
else
    echo "Velocity build error: could not publish rootfs directory: $ROOTFS_DIR" >&2
    exit 1
fi
STAGING_DIR=""

if mv "${MV_ARGS[@]}" "$INITRAMFS_TMP" "$INITRAMFS_IMAGE"; then
    INITRAMFS_TMP=""
    PUBLISHED_INITRAMFS=1
else
    echo "ERROR: initramfs publication failed; attempting rootfs rollback." >&2
    if mv -T -- "$ROOTFS_DIR" "$STAGING_SOURCE"; then
        STAGING_DIR="$STAGING_SOURCE"
        echo "ERROR: rootfs rollout rolled back; no complete Velocity build was published." >&2
        PUBLISHED_ROOTFS=0
        exit 1
    fi
    echo "ERROR: rootfs remains partially published at $ROOTFS_DIR; initramfs is absent at $INITRAMFS_IMAGE" >&2
    PUBLISHED_ROOTFS=1
    exit 1
fi

PUBLISHED_ROOTFS=0
PUBLISHED_INITRAMFS=0
echo "Velocity initramfs ready: $INITRAMFS_IMAGE"
