# OpenOrbis-OS Universal HDMI & Legacy GPU Port

A non-destructive ISO patcher, universal HDMI/PRIME display manager, and post-install boot repair toolkit for **OpenOrbis-OS**. It adds native support for legacy and classic NVIDIA GPUs (from **GeForce MX110** down to **GT 210**) and resolves **HDMI no-signal / black screen** issues on both Live USB and installed disks.

---

## Original Project Credit

This repository is an independent patcher and hardware-compatibility toolkit built on top of the upstream project:

- **Upstream Project**: [OpenOrbis-OS](https://github.com/stormwiwormPI/OpenOrbis-OS)
- **Original Author / Copyright**: **stormiewormie (`s.edits.storm`)** — [stormwiwormPI/OpenOrbis-OS](https://github.com/stormwiwormPI/OpenOrbis-OS)
- **License & Redistribution Notice**:
  - This repository does **not** contain or redistribute any OpenOrbis-OS `.iso` images, compiled binaries, or proprietary assets. It contains only the patcher scripts, display/boot repair scripts, and unit/verification tests.
  - Download the base ISO directly from [stormwiwormPI/OpenOrbis-OS](https://github.com/stormwiwormPI/OpenOrbis-OS) before running the patcher.
  - NOT AFFILIATED WITH SONY INTERACTIVE ENTERTAINMENT.

---

## What Changed

### 1. Legacy & Classic NVIDIA GPU Support — GeForce MX110 down to GT 210 (`build_universal_hdmi_iso.py`, `ps4os-fix-installed.sh`)
- **PCI Device ID classification in initramfs (`00-openorbis-gpu`)**:
  - Enables native `nouveau` KMS and Mesa (`nouveau_dri.so`) automatically for NVIDIA generations that do **not** require external `/lib/firmware/nvidia` files on Debian 13 kernel `6.12.118`:
    - **Tesla (NV50 / G8x / G9x / GT2xx)**: **GeForce GT 210 / G210** (`0x0a65`, `0x0a60`, `0x0a23`, `0x065f`, `0x0a74`), GeForce 8000 / 9000 / 200 / 300 series.
    - **Fermi (GF1xx)**: GT 4xx / 5xx / 610 / 710 / 820M.
    - **Kepler (GK1xx / GK208)**: GT 710 / 720 / 730 / 740, GTX 650–780 Ti.
    - **Maxwell 1st Gen (GM107 / GM108)**: **GeForce MX110 (`0x174e`)**, **MX130 (`0x174d`)**, 840M–960M, 920MX–940MX, GTX 745 / 750 / 750 Ti.
  - Sets `options nouveau runpm=0` for legacy/classic NVIDIA GPUs to prevent Optimus laptops (such as Intel + MX110) from hanging or dropping HDMI hotplug during runtime power suspend.
  - Continues blocking `nouveau` automatically only on newer NVIDIA GPUs whose signed/GSP firmware is not bundled in the ISO (Maxwell 2 `GM20x`, Pascal `GP10x`, Volta `GV100`, Turing `TU1xx`, Ampere `GA1xx`, Ada `AD1xx`, Blackwell `GBxxx`) when neither proprietary drivers nor firmware are installed.
- **Persistence across `switch_root`**: Writes modprobe overrides to both `/etc/modprobe.d/` and `/run/modprobe.d/` so runtime decisions (including `ps4os.nouveau=on|off|auto`) persist cleanly into the real root on both Live USB and installed disks.
- **Legacy driver protection in `openorbis-drivers` (`openorbis-legacy-nv-fix`)**: Prevents `/usr/local/sbin/openorbis-drivers` from offering Debian 13 `nvidia-driver` (550+) on pre-Maxwell NVIDIA cards (`< 0x1340`, including GT 210, Fermi, and Kepler), where installing it blacklists `nouveau` and breaks video output.

### 2. Post-Install HDMI No-Signal Fixes (`ps4os-fix-installed.sh`, `build_universal_hdmi_iso.py`)
- **Automatic post-install hook**: Wraps `/usr/local/sbin/openps4-install-disk` on Live USB to invoke `/usr/local/sbin/ps4os-fix-installed --from-installer` immediately after installation completes, then restores the clean original `openps4-install-disk` binary on the target disk.
- **Fixed `update-grub` inside chroot**: Replaced `chroot "$MNT" command -v update-grub` (which silently failed because `command` is a shell builtin, not a binary) with an explicit executable check (`-x "$MNT/usr/sbin/update-grub"`), ensuring `/etc/default/grub.d/99-ps4os-hdmi.cfg` and `/etc/grub.d/42_ps4os_hdmi` are actually compiled into `grub.cfg`.
- **Stopped forcing `nomodeset` onto KMS-capable installs**:
  - Changed the Live USB default GRUB entry to `OpenOrbis-OS (Auto HDMI/GPU - Intel/AMD/MX110/GT210)` (KMS enabled; the bundled Debian 13 kernel disables `CONFIG_DRM_SIMPLEDRM`, so `nomodeset` falls back to single-output `efifb`/`vesafb` and leaves HDMI dark).
  - Updated `ps4os-fix-installed.sh` so Intel, AMD, GT 210–MX110, and Optimus laptops do not inherit `nomodeset` or `module_blacklist=nouveau`, and stale `/etc/modprobe.d/ps4os-gpu.conf` files are removed.
- **Fixed Legacy BIOS / CSM black screens (common on GT 210 desktops)**: Set `gfxpayload=1280x720x32,1280x720,1024x768x32,1024x768,keep` across Live USB GRUB, `/etc/default/grub.d/99-ps4os-hdmi.cfg`, and `/etc/grub.d/42_ps4os_hdmi` so GRUB initializes a real linear framebuffer even with `terminal_output console`.
- **Fixed fast-SSD race before Xorg startup (`openorbis-drm-wait-fix`)**: Added a bounded wait (up to 6 seconds, 0 ms if already ready) for `/dev/dri/card0` plus `udevadm settle -t 3` in `/home/openps4/.bash_profile` before `startx`, carried over to installed disks.
- **Hardened disk detection & standalone GRUB patching**: Added `udevadm settle` before partition scanning, case-insensitive `find` (`-iname 'grub.cfg'`) under `/boot/efi`, `black/black` GRUB menu color repair, and in-place execution support when running `sudo ps4os-fix-installed` directly from an installed system.

### 3. Universal Display & HDMI Mirroring Service (`openorbis_video_mirror.py`)
- Installed and enabled as `openorbis-video-mirror.service` on both Live USB and installed disks.
- **One-shot PRIME wiring**: Wires `xrandr --setprovideroutputsource` once per X session for secondary GPUs with `Sink Output` (such as MX110 Optimus HDMI outputs) instead of re-running every 3 seconds.
- **1080p/1200p cap for single inactive outputs**: Prefers a mode `<= 1920x1200` / `1920x1080` before falling back to `1280x720` and `--auto`, preventing legacy HDMI 1.3a cards (like GT 210, 165 MHz TMDS limit) from failing to light up on 4K TVs.
- **Safer multi-output mirroring**: Tries largest shared mode `<= 1080p` -> `1280x720`/`1024x768` shared fallback -> `--scale-from` -> `--auto --pos 0x0` (preventing HDMI from being stranded off-screen at `+1920+0`).

### 4. GRUB Recovery Menu, UI/Browser Fixes & Diagnostics
- **Multi-mode GRUB entries (Live USB & Installed Disk)**: `Auto HDMI/GPU`, `Safe graphics (nomodeset)`, `No Nouveau`, `Force HDMI on (video=HDMI-A-1/2:e)`, `Compat (IOMMU/PSR/DC off)`, `Old AMD (SI/CIK via amdgpu)`, and `Force Nouveau on`.
- **Bundled Live & Installed System Fixes**:
  - `openorbis-interface-list-background-fix` (`/opt/ps4os/shell/system-apps.css`): fixes Settings list page background visibility.
  - `openorbis-network-keyboard-focus` (`/opt/ps4os/shell/shell.js`): fixes keyboard focus on Network settings connection method selection.
  - `openorbis-browser-proxy-regex-fix` (`/etc/python3.13/sitecustomize.py`): fixes Python 3.13 `\x` regex escape errors in the `openps4d` browser proxy.
- **GPU/HDMI Diagnostic Collector (`ps4os-gpu-report.sh`)**: Captures `lspci -nnk`, `/dev/dri`, `lsmod`, `modprobe.d`, `dmesg`, `xrandr --listproviders/--query`, Xorg logs, `99-ps4os-hdmi.cfg`, and `/tmp/ps4os-fix-installed.log` into a single report file.

---

## Repository Layout

| File | Description |
|---|---|
| `build_hdmi_mirror_iso.py` | Base ISO9660, El Torito, GPT/MBR, and gzip initramfs CPIO repacker |
| `build_universal_hdmi_iso.py` | Builds `OpenOrbis-OS-Universal-HDMI-v7.iso` (init-top GPU guard, GRUB config, live-bottom hooks) |
| `openorbis_video_mirror.py` | Universal display / PRIME / HDMI mirroring daemon (`openorbis-video-mirror`) |
| `ps4os-fix-installed.sh` | Post-install & repair script for HDMI, GPU, initramfs, and GRUB on installed disks |
| `ps4os-gpu-report.sh` | Graphics and HDMI diagnostic report generator |
| `test_video_mirror.py` | Unit tests for `openorbis_video_mirror.py` |
| `test_installed_hdmi_fix.py` | Unit tests for PCI ID classification, GRUB config, live-bottom hooks, and `ps4os-fix-installed.sh` |
| `verify_v7.py` (and `verify_v4.py`–`verify_v6.py`) | Read-back verification scripts for built ISO images |

---

## Usage

### 1. Build the Patched ISO (v7)
Place the upstream `OpenOrbis-OS-HDMI-Fixed.iso` (SHA-256: `f060c9cb0ed844e241f81ed11ec8e45ce977fdf86468c27a4bc3a7e062896e2b`) in the repository directory, then run:

```bash
python build_universal_hdmi_iso.py
python verify_v7.py
```

This generates `OpenOrbis-OS-Universal-HDMI-v7.iso` and verifies ISO9660, GRUB, initramfs CPIO/gzip, MBR, and GPT CRCs.

### 2. Repair HDMI on an Already-Installed Disk
Boot from Live USB v7 (or press `Ctrl+Alt+F2` on the installed system) and run:

```bash
sudo ps4os-fix-installed
sudo reboot
```

To collect a full GPU/HDMI diagnostic log:

```bash
ps4os-gpu-report
```

### 3. Run Unit Tests

```bash
python -m unittest -v test_video_mirror.py test_installed_hdmi_fix.py
```
