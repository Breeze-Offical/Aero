#!/usr/bin/env python3
"""Validate firmware approvals against a generated request inventory and staged files."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from typing import Any

try:
    from .generate_firmware_inventory import validate_firmware_path
except ImportError:
    from generate_firmware_inventory import validate_firmware_path

_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_CLASSIFICATIONS = {"required", "optional", "intentionally_excluded"}


class FirmwarePolicyError(ValueError):
    pass


def _read_json(path: Path, description: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FirmwarePolicyError(f"cannot read {description}: {error}") from error
    if not isinstance(value, dict):
        raise FirmwarePolicyError(f"{description} must be a JSON object")
    return value


def _safe_file(root: Path, relative_path: str) -> Path | None:
    candidate = root
    for component in PurePosixPath(relative_path).parts:
        candidate = candidate / component
        if candidate.is_symlink():
            raise FirmwarePolicyError(f"firmware path is a symlink: {relative_path}")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise FirmwarePolicyError(
            f"firmware path escapes staging or cannot be resolved: {relative_path}"
        ) from error
    if not resolved.is_file():
        raise FirmwarePolicyError(f"firmware path is not a regular file: {relative_path}")
    return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validated_policy(policy: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if policy.get("schema_version") != 1:
        raise FirmwarePolicyError("unsupported firmware policy schema_version")
    targets = policy.get("hardware_targets")
    entries = policy.get("firmware")
    if not isinstance(targets, list) or not targets:
        raise FirmwarePolicyError("hardware_targets must be a non-empty array")
    if not isinstance(entries, list):
        raise FirmwarePolicyError("firmware must be an array")

    target_map: dict[str, dict[str, Any]] = {}
    unresolved_release_targets: list[str] = []
    for target in targets:
        if not isinstance(target, dict):
            raise FirmwarePolicyError("each hardware target must be an object")
        name = target.get("name")
        if not isinstance(name, str) or not name or name in target_map:
            raise FirmwarePolicyError("hardware target names must be unique non-empty strings")
        if target.get("status") not in {"verified", "not_verified"}:
            raise FirmwarePolicyError(f"{name}: status must be verified or not_verified")
        hardware_ids = target.get("hardware_ids", [])
        device_models = target.get("device_models", [])
        target_kind = target.get("kind")
        capabilities = target.get("capabilities", [])
        if not isinstance(hardware_ids, list) or not all(
            isinstance(value, str) and value for value in hardware_ids
        ):
            raise FirmwarePolicyError(f"{name}: hardware_ids must be an array of strings")
        if not isinstance(device_models, list) or not all(
            isinstance(value, str) and value for value in device_models
        ):
            raise FirmwarePolicyError(f"{name}: device_models must be an array of strings")
        if target_kind == "capability" and (
            not isinstance(capabilities, list)
            or not capabilities
            or not all(isinstance(value, str) and value for value in capabilities)
        ):
            raise FirmwarePolicyError(
                f"{name}: capability targets require a non-empty capabilities array"
            )
        if target.get("release_scope") is True and (
            target.get("status") != "verified"
            or target_kind == "capability"
            or not (hardware_ids or device_models)
        ):
            unresolved_release_targets.append(name)
        target_map[name] = target

    policy_map: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise FirmwarePolicyError("each firmware policy entry must be an object")
        try:
            path = validate_firmware_path(entry.get("path", ""))
        except (TypeError, ValueError) as error:
            raise FirmwarePolicyError(f"invalid firmware policy path: {error}") from error
        if path in policy_map:
            raise FirmwarePolicyError(f"duplicate firmware policy path: {path}")
        classification = entry.get("classification")
        if classification not in _CLASSIFICATIONS:
            raise FirmwarePolicyError(
                f"{path}: classification must be one of {sorted(_CLASSIFICATIONS)}"
            )
        if classification == "intentionally_excluded":
            if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
                raise FirmwarePolicyError(f"{path}: intentional exclusion requires a reason")
            if not isinstance(entry.get("evidence"), str) or not entry["evidence"].strip():
                raise FirmwarePolicyError(f"{path}: intentional exclusion requires evidence")
        else:
            for key in ("source", "license", "redistribution_evidence"):
                if not isinstance(entry.get(key), str) or not entry[key].strip():
                    raise FirmwarePolicyError(f"{path}: approved firmware requires {key}")
            if entry.get("redistribution_approved") is not True:
                raise FirmwarePolicyError(
                    f"{path}: redistribution_approved must be explicitly true"
                )
            checksum = entry.get("sha256")
            if not isinstance(checksum, str) or _SHA256_RE.fullmatch(checksum) is None:
                raise FirmwarePolicyError(f"{path}: approved firmware requires a SHA-256")
            scoped_targets = entry.get("targets")
            if (
                not isinstance(scoped_targets, list)
                or not scoped_targets
                or not all(isinstance(value, str) and value for value in scoped_targets)
            ):
                raise FirmwarePolicyError(f"{path}: approved firmware requires target scope")
            unknown_targets = sorted(set(scoped_targets) - target_map.keys())
            if unknown_targets:
                raise FirmwarePolicyError(
                    f"{path}: unknown hardware target(s): {', '.join(unknown_targets)}"
                )
            for target_name in scoped_targets:
                target = target_map[target_name]
                target_has_evidence = (
                    bool(target.get("capabilities"))
                    if target.get("kind") == "capability"
                    else bool(target.get("hardware_ids") or target.get("device_models"))
                )
                if target.get("status") != "verified" or not target_has_evidence:
                    raise FirmwarePolicyError(
                        f"{path}: target {target_name} has no verified hardware or capability evidence"
                    )
        policy_map[path] = entry
    return policy_map, unresolved_release_targets


def validate_policy(
    inventory: dict[str, Any],
    policy: dict[str, Any],
    firmware_root: Path,
) -> tuple[dict[str, Any], list[str]]:
    if inventory.get("schema_version") != 1 or not isinstance(inventory.get("firmware"), list):
        raise FirmwarePolicyError("unsupported or malformed firmware inventory")
    if firmware_root.is_symlink():
        raise FirmwarePolicyError(f"firmware root is a symlink: {firmware_root}")
    firmware_root = firmware_root.resolve(strict=True)
    if not firmware_root.is_dir():
        raise FirmwarePolicyError(f"firmware root is not a directory: {firmware_root}")
    policy_map, unresolved_targets = _validated_policy(policy)
    inventory_entries: dict[str, dict[str, Any]] = {}
    for entry in inventory["firmware"]:
        if not isinstance(entry, dict):
            raise FirmwarePolicyError("each inventory entry must be an object")
        try:
            path = validate_firmware_path(entry.get("path", ""))
        except (TypeError, ValueError) as error:
            raise FirmwarePolicyError(f"invalid inventory path: {error}") from error
        if path in inventory_entries:
            raise FirmwarePolicyError(f"duplicate firmware inventory path: {path}")
        inventory_entries[path] = entry

    stale_policy_paths = sorted(policy_map.keys() - inventory_entries.keys())
    if stale_policy_paths:
        raise FirmwarePolicyError(
            "policy references firmware not requested by this build: "
            + ", ".join(stale_policy_paths)
        )

    errors: list[str] = []
    decisions: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for path in sorted(inventory_entries):
        source_entry = inventory_entries[path]
        staged = _safe_file(firmware_root, path)
        inventory_status = source_entry.get("status")
        actual_inventory_status = "present" if staged else "missing"
        if inventory_status != actual_inventory_status:
            errors.append(
                f"{path}: inventory says {inventory_status!r}, staging is "
                f"{actual_inventory_status!r}"
            )
        decision = policy_map.get(path)
        if decision is None:
            status = "unapproved_present" if staged else "unavailable_unreviewed"
            if staged:
                errors.append(f"{path}: staged firmware has no explicit policy approval")
            item: dict[str, Any] = {
                "path": path,
                "classification": "unreviewed",
                "status": status,
            }
        elif decision["classification"] == "intentionally_excluded":
            status = "intentionally_excluded"
            if staged:
                errors.append(f"{path}: intentionally excluded firmware is staged")
            item = {
                "path": path,
                "classification": "intentionally_excluded",
                "status": status,
                "reason": decision["reason"],
            }
        else:
            expected_hash = decision["sha256"]
            if staged and _sha256(staged) != expected_hash:
                errors.append(f"{path}: SHA-256 does not match approved policy")
            classification = decision["classification"]
            if staged:
                status = f"available_{classification}"
            elif classification == "required":
                status = "missing_required"
                errors.append(f"{path}: required firmware is missing")
            else:
                status = "unavailable_optional"
            item = {
                "path": path,
                "classification": classification,
                "status": status,
                "targets": decision["targets"],
                "license": decision["license"],
                "sha256": expected_hash,
            }
        counts[status] = counts.get(status, 0) + 1
        decisions.append(item)

    unreviewed_request_count = sum(
        decision["classification"] == "unreviewed" for decision in decisions
    )
    report = {
        "schema_version": 1,
        "readiness": (
            "BLOCKED"
            if unresolved_targets or errors or unreviewed_request_count
            else "READY"
        ),
        "unresolved_release_targets": unresolved_targets,
        "unreviewed_request_count": unreviewed_request_count,
        "summary": counts,
        "firmware": decisions,
        "errors": errors,
    }
    return report, errors


def write_report(path: Path, report: dict[str, Any]) -> None:
    if path.is_symlink():
        raise FirmwarePolicyError(f"refusing to write through report symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write("\n")
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--firmware-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-ready", action="store_true")
    args = parser.parse_args(argv)
    try:
        inventory = _read_json(args.inventory, "firmware inventory")
        policy = _read_json(args.policy, "firmware policy")
        report, errors = validate_policy(inventory, policy, args.firmware_root)
        if args.output:
            write_report(args.output, report)
    except (OSError, FirmwarePolicyError) as error:
        print(f"ERROR: firmware policy validation failed: {error}", file=sys.stderr)
        return 1

    print(
        f"Firmware policy: readiness={report['readiness']} "
        f"requests={len(report['firmware'])} classifications={report['summary']}"
    )
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors or (args.require_ready and report["readiness"] != "READY"):
        if args.require_ready and report["readiness"] != "READY":
            blockers = []
            if report["unresolved_release_targets"]:
                blockers.append(
                    "unresolved hardware targets: "
                    + ", ".join(report["unresolved_release_targets"])
                )
            if report["unreviewed_request_count"]:
                blockers.append(
                    f"{report['unreviewed_request_count']} unreviewed firmware request(s)"
                )
            if errors:
                blockers.append(f"{len(errors)} firmware validation error(s)")
            print(
                "ERROR: release firmware validation is blocked by "
                + "; ".join(blockers),
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
