# Velocity Distribution Compliance

Breeze distribution compliance for Velocity.

This document records technical compliance improvements and unresolved legal
questions. It is not legal advice or legal clearance.

## Implemented improvements

The following describes the configured pipeline and repository changes. The
retained artifact predates these changes; validation of the updated outputs
must be tied to a fresh CI artifact from the exact committed source.

- CI build workflows are configured to emit `compliance/third-party-license-inventory.csv`,
  `compliance/third-party-license-inventory.json`, and
  `compliance/SOURCE-DELIVERY.txt` alongside binary artifacts.
- The output includes the Aero Kernel project GPL-2.0 text, Linux `COPYING` and the full
  Linux `LICENSES/` directory, BusyBox license text, and the copyright files
  installed for the exact GRUB packages used by that run.
- A Breeze Aero Kernel source archive is generated from the exact repository commit. It
  includes Aero Kernel build scripts, configuration, patches, and notices, but omits
  the Linux submodule contents and rootfs module directory. Generation fails
  if either unresolved rootfs asset appears in the source tree or committed
  archive.
- The archive is named `corresponding-source/aero-source-<commit>.tar`, and the
  Aero Kernel's project license text is delivered as
  `licenses/aero-kernel-gpl-2.0.txt`.
- BusyBox source is downloaded from the versioned upstream archive, checked
  against its SHA-256, patched/configured, and archived before compilation.
  The resulting corresponding-source archive contains the applied source
  changes and resolved `.config`; its hash and the original source hash are
  recorded in the inventory. CI artifact retention is not a long-term
  corresponding-source distribution policy.
- CI records each installed GRUB binary package version and source package
  version from `dpkg-query`, copies its package copyright file, and records an
  exact source-package reference. GRUB is tracked separately as a
  GPL-3.0-or-later component, not under Aero Kernel's or Linux's GPL-2.0 terms.
  This pipeline records package/source references and notices; it does not by
  itself establish durable corresponding-source access for public binary
  distribution.
- The inventory records package owners, versions, and copyright notices for
  GCC-discovered `libc.a`, `libm.a`, `libresolv.a`, and `libgcc.a` static-link
  candidates. The BusyBox configuration is static; without a linker map, the
  inventory does not claim which archive members were incorporated.
- The Mbed TLS executable and CA bundle have been removed from the current
  distribution tree because their provenance remains unverified. No
  replacement binary or certificate bundle is included.
- Rootfs staging fails clearly if either asset is reintroduced. The files
  remain in prior Git history; the compliance generator also refuses a
  committed source archive that still contains them.
- Rootfs staging rejects any content under `rootfs/lib/modules`. Kernel module
  artifacts are separately installed to a fresh CI staging directory; the
  validator checks the release directory and every module's `vermagic`, then
  records the kernel source commit and `.config` hash. Existing local module
  files are not deleted.

## Component inventory

| Component | Version/revision evidence | License and source delivery |
|---|---|---|
| Aero Kernel-authored repository files | Exact Aero Kernel Git commit in each artifact | Root `LICENSE` is GPL-2.0; the Aero Kernel source archive and license text are included. |
| Linux kernel | Exact submodule commit and kernel release recorded | `GPL-2.0 WITH Linux-syscall-note` at tree level; file-specific licenses can differ. `COPYING` and `LICENSES/` are included. Source is referenced by immutable commit but not bundled; legal review must confirm the retrieval method and artifact retention satisfy the applicable obligation. |
| BusyBox | Version 1.37.0; upstream source archive SHA-256 verified | GPL-2.0. Patched source, resolved configuration, and license are included in the same CI artifact as the binary. |
| GNU GRUB | Installed binary package versions and source package revisions recorded per CI run | GPL-3.0-or-later for GRUB core; package copyright files are included. The exact source package is referenced, not bundled; durable corresponding-source access is a release blocker until source is bundled or an equivalent public written-offer/source route is implemented. |
| Static-link runtime candidates | Exact installed package/source versions for GCC-discovered `libc.a`, `libm.a`, `libresolv.a`, and `libgcc.a` paths | Package copyright notices and source references are included. Actual linked archive members are unverified without a linker map. |
| musl in the removed test binary | DWARF paths identify musl 1.2.6 and a Fedora `2.fc45` build path; exact package hash/link provenance is not preserved | Fedora's `f45` musl spec declares MIT. The containing executable is absent from the distribution tree; this does not establish the binary's exact linked inputs. |
| Mbed TLS test binary | Version, source revision, and build recipe not established from history or binary metadata | License and notices remain unknown. The binary was removed and is preserved outside the repository; staging and compliance generation reject its reintroduction. |
| CA trust bundle | Source/version/generation process not established | Applicable data terms and attribution remain unknown. The bundle was removed and is preserved outside the repository; staging and compliance generation reject its reintroduction. |
| Firmware | Only the signed upstream wireless regulatory database and detached signature are staged after archive hash, file hashes, ISC license, and kernel-embedded signer verification | `regulatory.db` and `regulatory.db.p7s` are approved only for the cfg80211 regulatory-database capability. Their ISC license accompanies the artifact firmware files. The preserved artifact predates this policy and has 1,693 missing requests; against the current policy these resolve to 2 missing required capability files and 1,691 still-unreviewed requests. HP physical compatibility is established from the prior recorded test, while repeat current-change hardware evidence and exact device/firmware IDs remain necessary for a final release determination. |

## Source delivery and remaining requirements

- The kernel artifact contains an immutable Linux commit reference and the
  matching Aero Kernel source/configuration archive. It does **not** contain the full
  Linux source tree. Public source availability alone is not treated as proof
  that every corresponding-source obligation is satisfied. Confirm the
  delivery route, source availability period, and recipient access before
  distributing kernel binaries outside the CI artifact context.
- GRUB's exact Ubuntu binary/source package revisions and copyright notices
  are recorded. The source package itself is referenced rather than included;
  public binary distribution requires exact-source availability for the
  distribution lifetime and audience, through bundled source or a durable
  written-offer/source route.
- BusyBox's patched corresponding source and resolved configuration accompany
  each CI artifact. Public binary distribution requires source retention beyond
  ephemeral CI artifacts (or an equivalent durable source-access mechanism)
  for the same practical period that the binary is distributed.
- The Mbed TLS binary was added in commit `4f60d56`; that commit added the
  executable and application source but not the Mbed TLS source tree or a
  build recipe. Its debug information identifies musl/Fedora build paths and
  GCC versions, but does not establish Mbed TLS's version or the executable's
  complete source inputs. A replacement requires a verified Mbed TLS source
  revision, license and copyright notices, exact musl/toolchain provenance,
  and a reproducible build recipe; none is selected here.
- No source/package metadata or generation record for the CA bundle was found.
  Do not restore a bundle until its versioned source package and checksum,
  applicable data terms and attribution, reproducible generation procedure,
  and update process are verified and recorded.
- `tests/https/mbedtls-test.c` and `tests/https/https-test.c` still name the
  former CA path, but current workflows do not compile them. The BusyBox
  regression workflow verifies that HTTPS is disabled because BusyBox's
  internal TLS client does not validate certificates.
- No certificate-validating HTTPS client or rootfs CA bundle is currently
  provided. Any future HTTPS implementation must select an explicitly pinned
  TLS source and toolchain, verify certificate chains and hostnames, and use a
  verifiable versioned trust store with its attribution and update process.
  Checksums, license texts, notices, and build provenance must accompany that
  selection.
- The current source archive is generated from the committed Aero Kernel revision;
  uncommitted changes are not represented. Local ignored kernel modules are
  rejected from rootfs staging and are not copied or deleted.
- `validation/aero-build-firmware-required.json` is a technical requirements
  inventory only; it is not a license decision. The default-deny firmware
  policy and validator do not approve any blobs. Do not bundle firmware until
  exact device requirements and redistribution permissions are documented.

## Qualified legal review still needed

1. Whether the Intel/Realtek patent condition is met by the intended complete
   Velocity distribution; the repository GPL-2.0 license alone does not establish
   that.
2. Whether immutable source references for Linux and GRUB are sufficient for
   each intended distribution channel, retention period, and recipient group.
3. Per-file firmware legal/distribution classifications and any unresolved or
   wildcard firmware requirements before considering firmware distribution.
4. The Mbed TLS binary's exact source/license and the CA bundle's source and
   applicable terms, before either is reintroduced into a distributed image.
