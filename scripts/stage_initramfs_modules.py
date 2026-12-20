#!/usr/bin/env python3
"""Stage a release-matched module dependency closure into an initramfs root."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Iterable

try:
    from .generate_firmware_inventory import validate_firmware_path
    from .module_staging import ModuleStagingError, select_module_paths
    from .validate_firmware_policy import validate_policy
    from .validate_module_dependencies import (
        is_module_path,
        validate as validate_modules,
    )
except ImportError:
    from generate_firmware_inventory import validate_firmware_path
    from module_staging import ModuleStagingError, select_module_paths
    from validate_firmware_policy import validate_policy
    from validate_module_dependencies import (
        is_module_path,
        validate as validate_modules,
    )


_MODULE_SUFFIXES = (".ko", ".ko.gz", ".ko.xz", ".ko.zst")
_RELEASE_RE = re.compile(r"[A-Za-z0-9._+-]+\Z")


class InitramfsModuleError(RuntimeError):
    pass


def _read_regular(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise InitramfsModuleError(f"required module metadata is not a regular file: {path}")
    return path.read_bytes()


def _validate_release(release: str) -> None:
    if not release or _RELEASE_RE.fullmatch(release) is None:
        raise InitramfsModuleError(f"invalid kernel release: {release!r}")


def _module_files(module_dir: Path) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for path in sorted(module_dir.rglob("*")):
        if not path.name.endswith(_MODULE_SUFFIXES):
            continue
        relative = path.relative_to(module_dir).as_posix()
        if path.is_symlink() or not path.is_file() or not is_module_path(relative):
            raise InitramfsModuleError(f"module is not a safe regular file: {relative}")
        result[relative] = path
    return result


def _module_metadata(module_dir: Path) -> dict[str, bytes]:
    names = ("modules.dep", "modules.alias", "modules.softdep", "modules.builtin")
    metadata = {name: _read_regular(module_dir / name) for name in names}
    builtin_modinfo = module_dir / "modules.builtin.modinfo"
    if builtin_modinfo.exists() or builtin_modinfo.is_symlink():
        metadata["modules.builtin.modinfo"] = _read_regular(builtin_modinfo)
    return metadata


def _parse_dependencies(data: bytes) -> dict[str, list[str]]:
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise InitramfsModuleError("modules.dep is not UTF-8") from error
    dependencies: dict[str, list[str]] = {}
    for line_number, line in enumerate(lines, start=1):
        if not line:
            continue
        if line.count(":") != 1:
            raise InitramfsModuleError(f"malformed modules.dep line {line_number}")
        path, raw_dependencies = line.split(":", 1)
        if not is_module_path(path) or path in dependencies:
            raise InitramfsModuleError(f"invalid modules.dep path on line {line_number}")
        deps = raw_dependencies.split()
        if any(not is_module_path(dep) for dep in deps):
            raise InitramfsModuleError(f"invalid dependency path on line {line_number}")
        dependencies[path] = deps
    return dependencies


def _decompress(path: str, payload: bytes) -> bytes:
    if path.endswith(".ko"):
        return payload
    commands = {
        ".ko.zst": "zstd",
        ".ko.xz": "xz",
        ".ko.gz": "gzip",
    }
    suffix = next((suffix for suffix in commands if path.endswith(suffix)), None)
    if suffix is None:
        raise InitramfsModuleError(f"unsupported module compression: {path}")
    executable = shutil.which(commands[suffix])
    if executable is None:
        raise InitramfsModuleError(
            f"{commands[suffix]} is required to decompress {path}"
        )
    arguments = [executable, "-q", "-d", "-c"]
    if suffix == ".ko.gz":
        arguments = [executable, "-d", "-c"]
    completed = subprocess.run(
        arguments,
        input=payload,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        raise InitramfsModuleError(
            f"could not decompress {path}: "
            f"{completed.stderr.decode(errors='replace').strip()}"
        )
    return completed.stdout


def _modinfo(
    payload: bytes,
    field: str,
    *,
    modinfo_command: str,
    temporary_directory: Path,
    relative_path: str,
) -> list[str]:
    name = hashlib_name(relative_path)
    module_path = temporary_directory / f"{name}.ko"
    module_path.write_bytes(payload)
    completed = subprocess.run(
        [modinfo_command, "-F", field, str(module_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode:
        raise InitramfsModuleError(
            f"modinfo could not read {relative_path}: "
            f"{completed.stderr.strip() or completed.returncode}"
        )
    return [line for line in completed.stdout.splitlines() if line]


def hashlib_name(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _ensure_directory(root: Path, relative: PurePosixPath) -> Path:
    current = root
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise InitramfsModuleError(f"refusing to stage through symlink: {current}")
        current.mkdir(exist_ok=True)
        if not current.is_dir():
            raise InitramfsModuleError(f"staging path is not a directory: {current}")
    try:
        current.resolve(strict=True).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as error:
        raise InitramfsModuleError(f"staging path escapes initramfs root: {relative}") from error
    return current


def _copy_firmware(
    requested: Iterable[str],
    firmware_root: Path,
    policy_path: Path,
    initramfs_root: Path,
) -> int:
    paths = sorted(set(requested))
    if not paths:
        return 0
    try:
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InitramfsModuleError(f"cannot read firmware policy: {error}") from error
    policy_entries = policy.get("firmware", [])
    if not isinstance(policy_entries, list):
        raise InitramfsModuleError("firmware policy entries must be an array")
    relevant_policy = [
        entry
        for entry in policy_entries
        if isinstance(entry, dict) and entry.get("path") in paths
    ]
    inventory = {
        "schema_version": 1,
        "firmware": [],
    }
    for path in paths:
        try:
            validate_firmware_path(path)
        except ValueError as error:
            raise InitramfsModuleError(str(error)) from error
        source = firmware_root / PurePosixPath(path)
        status = "present" if source.is_file() else "missing"
        inventory["firmware"].append(
            {"path": path, "status": status, "drivers": []}
        )
    filtered_policy = dict(policy)
    filtered_policy["firmware"] = relevant_policy
    report, errors = validate_policy(inventory, filtered_policy, firmware_root)
    if errors:
        raise InitramfsModuleError(
            "firmware policy rejected selected module requests: " + "; ".join(errors)
        )

    copied = 0
    for item in report["firmware"]:
        status = item["status"]
        if status in {"unavailable_optional"}:
            print(f"NOTICE: optional initramfs firmware unavailable: {item['path']}")
            continue
        if status != "available_required" and status != "available_optional":
            raise InitramfsModuleError(
                f"selected module firmware is not approved and available: "
                f"{item['path']} ({status})"
            )
        source = firmware_root / PurePosixPath(item["path"])
        destination = initramfs_root / "lib/firmware" / PurePosixPath(item["path"])
        parent = _ensure_directory(initramfs_root, destination.parent.relative_to(initramfs_root))
        destination = parent / destination.name
        if destination.is_symlink() or destination.exists():
            raise InitramfsModuleError(
                f"refusing to overwrite staged firmware: {item['path']}"
            )
        with source.open("rb") as source_stream, destination.open("xb") as target_stream:
            shutil.copyfileobj(source_stream, target_stream)
        copied += 1
    return copied


def stage_modules(
    module_dir: Path,
    release: str,
    requested_modules: list[str],
    initramfs_root: Path,
    *,
    firmware_root: Path | None = None,
    requested_firmware: list[str] | None = None,
    firmware_policy: Path,
    modinfo_command: str = "modinfo",
) -> tuple[int, int]:
    _validate_release(release)
    module_dir = module_dir.resolve(strict=True)
    initramfs_root = initramfs_root.resolve(strict=True)
    if module_dir.name != release:
        raise InitramfsModuleError(
            f"module directory release mismatch: expected {release}, found {module_dir.name}"
        )
    if not requested_modules:
        raise InitramfsModuleError("at least one early module must be requested")
    module_files = _module_files(module_dir)
    metadata = _module_metadata(module_dir)
    try:
        selected = select_module_paths(
            module_files,
            metadata["modules.dep"],
            requested_modules,
            builtin_data=metadata["modules.builtin"],
            alias_data=metadata["modules.alias"],
            softdep_data=metadata["modules.softdep"],
        )
    except ModuleStagingError as error:
        raise InitramfsModuleError(f"could not resolve module closure: {error}") from error
    dependencies = _parse_dependencies(metadata["modules.dep"])
    module_root = initramfs_root / "lib/modules" / release
    if module_root.exists() or module_root.is_symlink():
        raise InitramfsModuleError(f"refusing to replace existing module directory: {module_root}")
    modules_parent = _ensure_directory(
        initramfs_root, PurePosixPath("lib/modules")
    )

    firmware_requests: set[str] = {
        validate_firmware_path(value) for value in requested_firmware or []
    }
    with tempfile.TemporaryDirectory(prefix="aero-module-check-") as check_name:
        check_directory = Path(check_name)
        with tempfile.TemporaryDirectory(
            prefix=f".{release}.staging-", dir=modules_parent
        ) as staging_name:
            staged_module_root = Path(staging_name) / release
            staged_module_root.mkdir()

            for relative in sorted(selected):
                source = module_files[relative]
                try:
                    source.resolve(strict=True).relative_to(module_dir)
                except (OSError, ValueError) as error:
                    raise InitramfsModuleError(
                        f"module source escapes release directory: {relative}"
                    ) from error
                payload = _decompress(relative, _read_regular(source))
                vermagic = _modinfo(
                    payload,
                    "vermagic",
                    modinfo_command=modinfo_command,
                    temporary_directory=check_directory,
                    relative_path=relative,
                )
                if not vermagic or vermagic[0].split()[0] != release:
                    found = vermagic[0].split()[0] if vermagic else "missing"
                    raise InitramfsModuleError(
                        f"module release mismatch for {relative}: expected {release}, found {found}"
                    )
                firmware_requests.update(
                    validate_firmware_path(value)
                    for value in _modinfo(
                        payload,
                        "firmware",
                        modinfo_command=modinfo_command,
                        temporary_directory=check_directory,
                        relative_path=relative,
                    )
                )
                destination_relative = relative
                for suffix in (".zst", ".xz", ".gz"):
                    if destination_relative.endswith(f".ko{suffix}"):
                        destination_relative = destination_relative[: -len(suffix)]
                        break
                target_parent = staged_module_root / PurePosixPath(
                    destination_relative
                ).parent
                target_parent.mkdir(parents=True, exist_ok=True)
                destination = staged_module_root / PurePosixPath(
                    destination_relative
                )
                if destination.exists() or destination.is_symlink():
                    raise InitramfsModuleError(
                        f"refusing to overwrite staged module: {destination_relative}"
                    )
                with destination.open("xb") as stream:
                    stream.write(payload)

            dep_lines = []
            for relative in sorted(selected):
                installed_path = relative
                for suffix in (".zst", ".xz", ".gz"):
                    if installed_path.endswith(f".ko{suffix}"):
                        installed_path = installed_path[: -len(suffix)]
                        break
                installed_dependencies = []
                for dependency in dependencies[relative]:
                    installed_dependency = dependency
                    for suffix in (".zst", ".xz", ".gz"):
                        if installed_dependency.endswith(f".ko{suffix}"):
                            installed_dependency = installed_dependency[: -len(suffix)]
                            break
                    installed_dependencies.append(installed_dependency)
                dep_lines.append(
                    f"{installed_path}: {' '.join(installed_dependencies)}".rstrip()
                )
            staged_metadata = dict(metadata)
            staged_metadata["modules.dep"] = (
                "\n".join(dep_lines) + "\n"
            ).encode("utf-8")
            for name, payload in staged_metadata.items():
                destination = staged_module_root / name
                if destination.is_symlink() or destination.exists():
                    raise InitramfsModuleError(
                        f"refusing to overwrite module metadata: {name}"
                    )
                with destination.open("xb") as stream:
                    stream.write(payload)

            stats, errors = validate_modules(
                staged_module_root, release, modinfo_command
            )
            if errors:
                raise InitramfsModuleError(
                    "staged module validation failed: " + "; ".join(errors[:10])
                )

            if firmware_root is None:
                with tempfile.TemporaryDirectory(
                    prefix="aero-empty-firmware-"
                ) as empty_firmware:
                    copied_firmware = _copy_firmware(
                        firmware_requests,
                        Path(empty_firmware),
                        firmware_policy,
                        initramfs_root,
                    )
            else:
                if firmware_root.is_symlink():
                    raise InitramfsModuleError(
                        f"firmware source root must not be a symlink: {firmware_root}"
                    )
                copied_firmware = _copy_firmware(
                    firmware_requests,
                    firmware_root.resolve(strict=True),
                    firmware_policy,
                    initramfs_root,
                )

            if module_root.exists() or module_root.is_symlink():
                raise InitramfsModuleError(
                    f"refusing to replace existing module directory: {module_root}"
                )
            os.rename(staged_module_root, module_root)
    return stats["module_files"], copied_firmware


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module-dir", type=Path, required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--module", action="append", dest="modules", required=True)
    parser.add_argument("--initramfs-root", type=Path, required=True)
    parser.add_argument("--firmware-root", type=Path)
    parser.add_argument("--firmware", action="append", dest="firmware")
    parser.add_argument(
        "--firmware-policy",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "configs/aero-firmware-policy.json",
    )
    args = parser.parse_args(argv)
    try:
        modules, firmware = stage_modules(
            args.module_dir,
            args.release,
            args.modules,
            args.initramfs_root,
            firmware_root=args.firmware_root,
            requested_firmware=args.firmware,
            firmware_policy=args.firmware_policy,
        )
    except (InitramfsModuleError, ModuleStagingError, OSError, ValueError) as error:
        print(f"ERROR: initramfs module staging failed: {error}", file=sys.stderr)
        return 1
    print(
        f"Staged {modules} release-matched initramfs module(s) and "
        f"{firmware} approved firmware file(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
