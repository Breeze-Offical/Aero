import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
import tarfile
from unittest import mock

from scripts import prepare_wireless_regdb as regdb


class PrepareWirelessRegdbTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.kernel_source = self.root / "linux"
        certificate = self.kernel_source / regdb.SIGNER_CERTIFICATE
        certificate.parent.mkdir(parents=True)
        certificate.write_text("0x00,\n", encoding="ascii")
        self.database = b"signed regulatory database fixture"
        self.signature = b"detached signature fixture"
        self.license = (
            "ISC License\n"
            "Permission to use, copy, modify, and/or distribute this software\n"
            "THE SOFTWARE IS PROVIDED \"AS IS\"\n"
        )
        self.archive = self.root / "wireless-regdb.tar.xz"
        with tarfile.open(self.archive, mode="w:xz") as output:
            self._add(output, "regulatory.db", self.database)
            self._add(output, "regulatory.db.p7s", self.signature)
            self._add(output, "LICENSE", self.license.encode())

        self.hashes = {
            "regulatory.db": hashlib.sha256(self.database).hexdigest(),
            "regulatory.db.p7s": hashlib.sha256(self.signature).hexdigest(),
        }
        self.destination = self.root / "firmware"

    def tearDown(self):
        self.temporary.cleanup()

    @staticmethod
    def _add(archive, name, content):
        info = tarfile.TarInfo(f"wireless-regdb-2026.09.03/{name}")
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))

    def _prepare_with_pinned_fixture(self):
        archive_hash = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        with (
            mock.patch.object(regdb, "ARCHIVE_SHA256", archive_hash),
            mock.patch.object(
                regdb, "LICENSE_SHA256", hashlib.sha256(self.license.encode()).hexdigest()
            ),
            mock.patch.object(regdb, "FILES", self.hashes),
            mock.patch.object(regdb, "_verify_signature") as verify,
        ):
            regdb.prepare(
                kernel_source=self.kernel_source,
                destination=self.destination,
                archive_path=self.archive,
            )
        return verify

    def test_pinned_licensed_files_are_verified_before_atomic_staging(self):
        verify = self._prepare_with_pinned_fixture()

        verify.assert_called_once()
        self.assertEqual(
            (self.destination / "regulatory.db").read_bytes(),
            self.database,
        )
        self.assertEqual(
            (self.destination / "regulatory.db.p7s").read_bytes(),
            self.signature,
        )
        self.assertEqual(
            (self.destination / "wireless-regdb-LICENSE").read_text(
                encoding="utf-8"
            ),
            self.license,
        )

    def test_archive_checksum_mismatch_stages_nothing(self):
        with mock.patch.object(regdb, "ARCHIVE_SHA256", "0" * 64):
            with self.assertRaisesRegex(regdb.RegdbError, "archive SHA-256 mismatch"):
                regdb.prepare(
                    kernel_source=self.kernel_source,
                    destination=self.destination,
                    archive_path=self.archive,
                )

        self.assertEqual(list(self.destination.iterdir()), [])

    def test_pinned_source_directory_is_verified_without_network(self):
        source_dir = self.root / "vendor"
        source_dir.mkdir()
        (source_dir / "regulatory.db").write_bytes(self.database)
        (source_dir / "regulatory.db.p7s").write_bytes(self.signature)
        (source_dir / "LICENSE").write_text(self.license, encoding="utf-8")
        with (
            mock.patch.object(regdb, "LICENSE_SHA256", hashlib.sha256(self.license.encode()).hexdigest()),
            mock.patch.object(regdb, "FILES", self.hashes),
            mock.patch.object(regdb, "_verify_signature"),
        ):
            regdb.prepare(
                kernel_source=self.kernel_source,
                destination=self.destination,
                source_dir=source_dir,
            )

        self.assertEqual((self.destination / "regulatory.db").read_bytes(), self.database)
        self.assertEqual((self.destination / "regulatory.db.p7s").read_bytes(), self.signature)

    def test_existing_firmware_file_is_never_overwritten(self):
        self.destination.mkdir()
        existing = self.destination / "regulatory.db"
        existing.write_bytes(b"preserve existing file")
        with (
            mock.patch.object(
                regdb, "ARCHIVE_SHA256", hashlib.sha256(self.archive.read_bytes()).hexdigest()
            ),
            mock.patch.object(
                regdb, "LICENSE_SHA256", hashlib.sha256(self.license.encode()).hexdigest()
            ),
            mock.patch.object(regdb, "FILES", self.hashes),
            mock.patch.object(regdb, "_verify_signature"),
        ):
            with self.assertRaisesRegex(regdb.RegdbError, "refusing to overwrite"):
                regdb.prepare(
                    kernel_source=self.kernel_source,
                    destination=self.destination,
                    archive_path=self.archive,
                )

        self.assertEqual(existing.read_bytes(), b"preserve existing file")

    @unittest.skipUnless(shutil.which("openssl"), "requires OpenSSL signature verification")
    def test_signature_verification_rejects_invalid_detached_signature(self):
        repository = Path(__file__).resolve().parents[1]
        certificate = self.root / "wens.der"
        database = self.root / "regulatory.db"
        signature = self.root / "regulatory.db.p7s"
        regdb._extract_certificate(repository / "kernel/source/linux", certificate)
        database.write_bytes(self.database)
        signature.write_bytes(b"not a PKCS#7 signature")

        with self.assertRaisesRegex(
            regdb.RegdbError, r"openssl smime -verify .*failed"
        ):
            regdb._verify_signature(database, signature, certificate)


if __name__ == "__main__":
    unittest.main()
