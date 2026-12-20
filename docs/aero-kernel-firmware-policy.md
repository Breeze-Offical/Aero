# Aero Kernel Firmware Policy

This policy governs firmware selected for Aero Kernel's supported targets
running Velocity.

## Current scope and status

Firmware is denied by default. The policy in
[`configs/aero-firmware-policy.json`](../configs/aero-firmware-policy.json)
contains an evidence-backed QEMU test target and the previously established
physical HP laptop target. The prior HP compatibility test is retained as
hardware evidence, including successful boot and RAM, PCI/USB, Synaptics,
DRM/display-connector, and network-interface observations. Raw logs and exact
PCI/USB IDs are not retained with the repository, so device-specific firmware
requirements remain undetermined and release readiness is not implied.
The checked artifact's generated firmware inventory contains no firmware
requests attributable to its VirtIO QEMU test devices.

The policy approves only the signed upstream `regulatory.db` and
`regulatory.db.p7s` for the kernel's cfg80211 regulatory-database capability.
They are fetched from the official wireless-regdb 2026.09.03 archive, whose
SHA-256 and ISC license are checked; each payload hash is pinned, and the
detached signature is verified against the `wens` certificate in the pinned
Linux source. The build stages the unchanged files only after all checks pass.
No specific Wi-Fi device or physical target is thereby approved.

An absent, unreviewed request is reported as `unavailable_unreviewed`; it is
not silently classified as optional or intentionally excluded. An
intentionally excluded file must have a specific reason and evidence.
Required and optional device firmware entries must identify the exact
requested path, target device/model, source, SHA-256, license, and evidence
explicitly permitting redistribution. Never infer any of these from a
filename or driver name, and never add a binary without that evidence.

The preserved pre-remediation artifact inventory has 1,693 firmware requests
across 1,693 unique paths, all reported missing. Under the current policy,
the two signed regulatory database files are the only classified approvals;
the remaining **1,691 requests stay unreviewed and default-deny**. These
figures describe the artifact's configured
driver set, not a verified list of firmware needed by supported physical
devices. The existing artifact has not been rebuilt with the new staging path.

## Classification semantics

- **Required**: evidenced as necessary for a named, identified release target.
  Missing files fail validation.
- **Optional**: evidenced as useful but not required for the named target.
  Missing files are reported as `unavailable_optional` without failing a
  development build.
- **Intentionally excluded**: the exact path is excluded for a documented
  reason. If present in the staging tree, validation fails.
- **Unavailable/unreviewed**: a requested path has no approved policy entry.
  A missing file is reported, not mislabeled as optional. A present file fails
  validation until explicitly approved.

No additional firmware redistribution permission is assumed. The policy
validator requires explicit licensing and redistribution evidence and checks
each approved file's SHA-256 against the staged bytes. Release validation also
requires every `release_scope` target to have verified identifiers and a
verified status and target identity evidence. The established HP target retains
undetermined firmware requirements; hardware compatibility establishment does
not itself classify or approve those firmware requests.
Capability-scoped data such as the kernel regulatory database is not a
substitute for a verified physical hardware target and cannot satisfy the
release readiness gate.

## Validation

The build workflow generates the driver's firmware request inventory and
validates it against the policy and staged firmware directory:

```sh
python3 scripts/validate_firmware_policy.py \
  --inventory build/aero-build-firmware-required.json \
  --policy configs/aero-firmware-policy.json \
  --firmware-root /path/to/staged/lib/firmware \
  --output build/aero-build-firmware-policy-validation.json
```

Add `--require-ready` only for a release gate. Development validation returns
success when missing requests remain unreviewed or optional, while the report
states that readiness is blocked. Malformed policy, a missing required file,
an unapproved staged blob, an excluded staged blob, or a checksum mismatch is
an error in all modes.

## Completing the physical target inventory

Collect PCI and USB vendor/device IDs and driver bindings on the target using
the repository's [`collect_hardware_inventory.py`](../scripts/collect_hardware_inventory.py)
tool or an equivalent audited read-only inventory procedure.
Correlate those exact IDs with kernel firmware requests and upstream driver
documentation. Obtain original license and redistribution terms for each
candidate blob before recording any policy approval. Until that evidence is
available, classify no HP firmware as required, optional, or intentionally
excluded.