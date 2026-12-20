# Aero Kernel Licensing Scope

The repository `LICENSE` contains the GNU General Public License version 2
text. It does not, by itself, establish that every repository file has an Aero
copyright owner or that all Aero-authored files have the same copyright holder.

This repository separates licensing scope as follows:

- **Aero-authored build integration, scripts, tests, configuration and
  documentation:** apply the repository license unless an individual file or
  directory provides a more specific notice. Where a copyright holder is not
  established by repository history or an explicit notice, no owner should be
  invented.
- **Linux submodule:** upstream Linux remains upstream third-party software.
  Its license headers and `COPYING`/`LICENSES` in the pinned source govern
  upstream content; Aero does not claim ownership of the Linux source.
- **BusyBox:** upstream BusyBox and its patch/configuration inputs remain
  separately attributed and licensed. The repository patch is not a claim of
  ownership of BusyBox upstream source.
- **GRUB:** upstream GRUB and installed package components remain separately
  attributed and licensed. GRUB is not governed by Aero's repository license
  merely because an Aero script invokes or packages it.
- **Wireless-regdb:** the vendored database and signature are upstream
  wireless-regdb data accompanied by the upstream license notice. They are not
  Aero-authored and are not covered by a claim of Aero ownership.
- **Other third-party test sources, toolchain packages, firmware and fixtures:
  their own source revisions, license texts, copyright notices and
  redistribution terms apply.

The repository root license should not be used to imply ownership or
redistribution permission for upstream or third-party components. Before public
distribution, verify copyright holders and notices for Aero-authored files,
preserve upstream attribution, and obtain legal review for components with
unresolved source or redistribution status.
