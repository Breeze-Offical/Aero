#!/usr/bin/env python3
"""Fetch, pin, and cryptographically verify upstream wireless regulatory data."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

ARCHIVE_NAME = "wireless-regdb-2026.09.03.tar.xz"
ARCHIVE_URL = (
    "https://mirrors.edge.kernel.org/pub/software/network/wireless-regdb/"
    + ARCHIVE_NAME
)
ARCHIVE_SHA256 = "b22e0901227b820cd1c280abe681a15b773a5103a5e10dc442e94ebb34cbf58d"
LICENSE_SHA256 = "678b0df753c86198fc496d1f1033429bbd57f101472132ee7eaaf9f5e0a7fae1"
FILES = {
    "regulatory.db": "7e236caecd939c8ec98be4870bf30422f28ffef2565a38aaaa2d9ddabd0c2641",
    "regulatory.db.p7s": "50332f0db09b8bcc719235ec4985c27377f2cc2f42abb7b5dcf951866c5a888a",
}
SIGNER_CERTIFICATE = "net/wireless/certs/wens.hex"


class RegdbError(ValueError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(command: list[str]) -> bytes:
    try:
        result = subprocess.run(command, capture_output=True, check=False)
    except OSError as error:
        raise RegdbError(f"could not execute {command[0]}: {error}") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RegdbError(
            f"{' '.join(command)} failed with exit status {result.returncode}: {detail}"
        )
    return result.stdout


def _extract_certificate(kernel_source: Path, destination: Path) -> None:
    source = kernel_source / SIGNER_CERTIFICATE
    if not source.is_file() or source.is_symlink():
        raise RegdbError(f"pinned kernel signer certificate is missing: {source}")
    try:
        certificate_source = source.read_text(encoding="ascii")
    except (OSError, UnicodeError, ValueError) as error:
        raise RegdbError(f"pinned kernel signer certificate is invalid: {error}") from error
    uncommented = re.sub(r"/\*.*?\*/", "", certificate_source, flags=re.DOTALL)
    tokens = re.findall(r"0x([0-9a-fA-F]{2})", uncommented)
    residue = re.sub(r"0x[0-9a-fA-F]{2}|[\s,]", "", uncommented)
    if not tokens or residue:
        raise RegdbError("pinned kernel signer certificate is not a valid byte array")
    certificate = bytes(int(token, 16) for token in tokens)
    if not certificate or len(certificate) > 1024 * 1024:
        raise RegdbError("pinned kernel signer certificate has an invalid size")
    destination.write_bytes(certificate)


def _verify_signature(database: Path, signature: Path, certificate: Path) -> None:
    trusted_certificate = certificate.with_suffix(".pem")
    _run(
        [
            "openssl",
            "x509",
            "-inform",
            "DER",
            "-in",
            str(certificate),
            "-out",
            str(trusted_certificate),
        ]
    )
    _run(
        [
            "openssl",
            "smime",
            "-verify",
            "-in",
            str(signature),
            "-inform",
            "DER",
            "-content",
            str(database),
            "-CAfile",
            str(trusted_certificate),
            "-out",
            os.devnull,
        ]
    )


def prepare(
    *,
    kernel_source: Path,
    destination: Path,
    archive_path: Path | None = None,
    source_dir: Path | None = None,
) -> None:
    kernel_source = kernel_source.resolve(strict=True)
    if not kernel_source.is_dir():
        raise RegdbError(f"kernel source is not a directory: {kernel_source}")
    if destination.is_symlink():
        raise RegdbError(
            f"refusing to write through firmware destination symlink: {destination}"
        )
    if archive_path is not None and archive_path.is_symlink():
        raise RegdbError(f"refusing to read archive through symlink: {archive_path}")
    if source_dir is not None and source_dir.is_symlink():
        raise RegdbError(f"refusing to read source directory through symlink: {source_dir}")
    if archive_path is not None and source_dir is not None:
        raise RegdbError("archive_path and source_dir are mutually exclusive")
    archive_path = archive_path.resolve(strict=True) if archive_path else None
    source_dir = source_dir.resolve(strict=True) if source_dir else None
    destination = destination.resolve(strict=False)
    if archive_path is not None and (
        archive_path == destination or archive_path in destination.parents
    ):
        raise RegdbError("archive source must not be inside the firmware destination")
    if destination.exists() and not destination.is_dir():
        raise RegdbError(f"firmware destination is not a directory: {destination}")
    destination.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix=".aero-wireless-regdb-", dir=destination.parent
    ) as temporary_name:
        temporary = Path(temporary_name)
        if source_dir is not None:
            if not source_dir.is_dir():
                raise RegdbError(f"wireless-regdb source directory is not a directory: {source_dir}")
            extracted = temporary / "source"
            extracted.mkdir()
            for name in (*FILES, "LICENSE"):
                source = source_dir / name
                if not source.is_file() or source.is_symlink():
                    raise RegdbError(f"pinned wireless-regdb source is missing: {source}")
                shutil.copyfile(source, extracted / name)
            actual_archive_hash = None
        else:
            extracted = temporary / "source"
            extracted.mkdir()
            archive = temporary / ARCHIVE_NAME
            if archive_path is not None:
                shutil.copyfile(archive_path, archive)
            else:
                try:
                    with urllib.request.urlopen(ARCHIVE_URL, timeout=30) as response:
                        with archive.open("xb") as output:
                            shutil.copyfileobj(response, output)
                except (OSError, TimeoutError) as error:
                    raise RegdbError(
                        f"could not download pinned wireless-regdb archive: {error}"
                    ) from error

            actual_archive_hash = _sha256(archive)
            if actual_archive_hash != ARCHIVE_SHA256:
                raise RegdbError(
                    f"wireless-regdb archive SHA-256 mismatch: expected {ARCHIVE_SHA256}, "
                    f"found {actual_archive_hash}"
                )

            wanted = {
                f"wireless-regdb-2026.09.03/{name}"
                for name in (*FILES, "LICENSE")
            }
            try:
                with tarfile.open(archive, mode="r:xz") as source:
                    found: set[str] = set()
                    for member in source.getmembers():
                        if member.name not in wanted:
                            continue
                        if not member.isfile() or member.issym() or member.islnk():
                            raise RegdbError(
                                f"unexpected upstream archive member type: {member.name}"
                            )
                        stream = source.extractfile(member)
                        if stream is None:
                            raise RegdbError(
                                f"could not read upstream archive member: {member.name}"
                            )
                        target = extracted / Path(member.name).name
                        with target.open("xb") as output:
                            shutil.copyfileobj(stream, output)
                        found.add(member.name)
            except (tarfile.TarError, OSError) as error:
                raise RegdbError(
                    f"could not read pinned wireless-regdb archive: {error}"
                ) from error
            if found != wanted:
                raise RegdbError(
                    "pinned wireless-regdb archive is missing required files: "
                    + ", ".join(sorted(wanted - found))
                )

        license_text = (extracted / "LICENSE").read_text(encoding="utf-8")
        if (
            _sha256(extracted / "LICENSE") != LICENSE_SHA256
            or "Permission to use, copy, modify, and/or distribute" not in license_text
            or "THE SOFTWARE IS PROVIDED \"AS IS\"" not in license_text
        ):
            raise RegdbError("upstream wireless-regdb license is not the reviewed ISC grant")
        for name, expected_hash in FILES.items():
            actual_hash = _sha256(extracted / name)
            if actual_hash != expected_hash:
                raise RegdbError(
                    f"{name} SHA-256 mismatch: expected {expected_hash}, found {actual_hash}"
                )

        certificate = temporary / "wens.der"
        _extract_certificate(kernel_source, certificate)
        _verify_signature(
            extracted / "regulatory.db",
            extracted / "regulatory.db.p7s",
            certificate,
        )

        staged = temporary / "staged"
        staged.mkdir()
        for name in FILES:
            shutil.copyfile(extracted / name, staged / name)
        shutil.copyfile(extracted / "LICENSE", staged / "wireless-regdb-LICENSE")
        names = (*FILES, "wireless-regdb-LICENSE")
        for name in names:
            target = destination / name
            if target.exists() or target.is_symlink():
                raise RegdbError(
                    f"refusing to overwrite existing firmware asset: {target}"
                )
        created: list[Path] = []
        try:
            for name in names:
                target = destination / name
                os.link(staged / name, target)
                created.append(target)
        except OSError as error:
            for target in created:
                target.unlink(missing_ok=True)
            raise RegdbError(f"could not publish verified regulatory data: {error}") from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel-source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument(
        "--archive",
        type=Path,
        help="verify this local archive instead of downloading",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        help="verify pinned unpacked wireless-regdb source files instead of downloading",
    )
    args = parser.parse_args(argv)
    try:
        prepare(
            kernel_source=args.kernel_source,
            destination=args.destination,
            archive_path=args.archive,
            source_dir=args.source_dir,
        )
    except (OSError, UnicodeError, ValueError, RegdbError) as error:
        print(
            f"ERROR: wireless regulatory database preparation failed: {error}",
            file=sys.stderr,
        )
        return 1
    print(
        "Prepared signed wireless regulatory database and signature; "
        "verified upstream archive, ISC license, pinned hashes, and kernel signer certificate."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())