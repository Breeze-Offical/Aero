"""Shared dependency-closure logic for QEMU and initramfs module staging."""

from __future__ import annotations

import fnmatch
from pathlib import PurePosixPath
import re
from typing import Iterable

try:
    from .validate_module_dependencies import is_module_path
except ImportError:
    from validate_module_dependencies import is_module_path


class ModuleStagingError(ValueError):
    pass


def module_basename(path: str) -> str:
    name = PurePosixPath(path).name
    for suffix in (".ko.zst", ".ko.xz", ".ko.gz", ".ko"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name.replace("-", "_")


def _read_metadata(data: bytes, name: str) -> list[str]:
    try:
        return data.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ModuleStagingError(f"{name} metadata is not UTF-8") from error


def _builtin_names(data: bytes) -> set[str]:
    names: set[str] = set()
    for line in _read_metadata(data, "modules.builtin"):
        path = line.strip()
        if path:
            if not is_module_path(path):
                raise ModuleStagingError(f"unsafe modules.builtin path: {path!r}")
            names.add(module_basename(path))
    return names


def _soft_dependencies(data: bytes) -> dict[str, list[str]]:
    softdeps: dict[str, list[str]] = {}
    for line_number, raw_line in enumerate(
        _read_metadata(data, "modules.softdep"), start=1
    ):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) < 3 or fields[0] != "softdep":
            raise ModuleStagingError(
                f"malformed modules.softdep line {line_number}"
            )
        module = fields[1].replace("-", "_")
        phase = "pre"
        for field in fields[2:]:
            if field in {"pre:", "post:"}:
                phase = field
            else:
                if not re.fullmatch(r"[A-Za-z0-9_.:+-]+", field):
                    raise ModuleStagingError(
                        f"invalid soft dependency name on line {line_number}: {field!r}"
                    )
                softdeps.setdefault(module, []).append(field)
    return softdeps


def _alias_targets(data: bytes) -> list[tuple[str, str]]:
    aliases: list[tuple[str, str]] = []
    for line_number, raw_line in enumerate(
        _read_metadata(data, "modules.alias"), start=1
    ):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) != 3 or fields[0] != "alias":
            raise ModuleStagingError(f"malformed modules.alias line {line_number}")
        if any(not value or any(char.isspace() for char in value) for value in fields[1:]):
            raise ModuleStagingError(f"invalid modules.alias line {line_number}")
        aliases.append((fields[1], fields[2].replace("-", "_")))
    return aliases


def select_module_paths(
    module_paths: Iterable[str],
    modules_dep_data: bytes,
    requested_modules: Iterable[str],
    *,
    builtin_data: bytes = b"",
    alias_data: bytes = b"",
    softdep_data: bytes = b"",
    include_softdeps: bool = True,
) -> set[str]:
    paths = set(module_paths)
    if any(not is_module_path(path) for path in paths):
        raise ModuleStagingError("module inventory contains an unsafe module path")
    try:
        dep_lines = modules_dep_data.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ModuleStagingError("modules.dep metadata is not UTF-8") from error

    dependencies: dict[str, list[str]] = {}
    names: dict[str, list[str]] = {}
    for line_number, line in enumerate(dep_lines, start=1):
        if not line:
            continue
        if line.count(":") != 1:
            raise ModuleStagingError(f"malformed modules.dep line {line_number}")
        path, raw_dependencies = line.split(":", 1)
        if not is_module_path(path) or path in dependencies:
            raise ModuleStagingError(
                f"invalid or duplicate modules.dep path on line {line_number}"
            )
        dependency_paths = raw_dependencies.split()
        if any(not is_module_path(dependency) for dependency in dependency_paths):
            raise ModuleStagingError(
                f"unsafe dependency path on modules.dep line {line_number}"
            )
        dependencies[path] = dependency_paths
        names.setdefault(module_basename(path), []).append(path)

    builtins = _builtin_names(builtin_data)
    aliases = _alias_targets(alias_data)
    softdeps = _soft_dependencies(softdep_data) if include_softdeps else {}
    selected: set[str] = set()
    processed_names: set[str] = set()
    pending_names: list[str] = []
    pending_paths: list[str] = []
    for module in requested_modules:
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+", module):
            raise ModuleStagingError(f"invalid requested module name: {module!r}")
        pending_names.append(module.replace("-", "_"))

    while pending_names or pending_paths:
        if pending_names:
            name = pending_names.pop()
            if name in processed_names:
                continue
            processed_names.add(name)
            if name in builtins:
                continue
            matches = names.get(name, [])
            if not matches:
                raise ModuleStagingError(
                    f"requested module is neither staged nor built in: {name}"
                )
            for path in matches:
                if path not in selected:
                    pending_paths.append(path)
            continue

        path = pending_paths.pop()
        if path in selected:
            continue
        if path not in paths:
            raise ModuleStagingError(f"module dependency is absent: {path}")
        if path not in dependencies:
            raise ModuleStagingError(f"module has no modules.dep entry: {path}")
        selected.add(path)
        pending_paths.extend(dependencies[path])
        if include_softdeps:
            name = module_basename(path)
            for softdep in softdeps.get(name, []):
                normalized_softdep = softdep.replace("-", "_")
                if normalized_softdep in builtins or normalized_softdep in names:
                    pending_names.append(normalized_softdep)
                    continue
                targets = {
                    target
                    for pattern, target in aliases
                    if fnmatch.fnmatchcase(softdep, pattern)
                    or fnmatch.fnmatchcase(normalized_softdep, pattern)
                }
                if not targets:
                    raise ModuleStagingError(
                        f"softdep {softdep} for {name} has no module or alias"
                    )
                pending_names.extend(sorted(targets))

    return selected
