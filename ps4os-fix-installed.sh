#!/usr/bin/env bash
# ps4os-fix-installed: configure/repair HDMI & GPU boot on an OpenOrbis-OS copy installed to disk.
# Supports Intel, AMD, legacy/classic NVIDIA (GT 210 / Tesla, Fermi, Kepler, Maxwell 1st gen MX110/MX130/GTX 750)
# and modern NVIDIA GPUs. Runs automatically after openps4-install-disk on v6+, or manually from Live USB / installed disk:
#   sudo ps4os-fix-installed [--dry-run] [--reinstall-grub] [--safe-graphics|--auto-kms] [/dev/ROOTPART|/dev/DISK]
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
[[ "$(id -u)" -eq 0 ]] || exec sudo bash "$0" "$@"

DRY=0
REINSTALL=0
FROM_INSTALLER=0
FORCE_MODE=""
TARGET_ARGS=()

for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --reinstall-grub) REINSTALL=1 ;;
    --from-installer) FROM_INSTALLER=1 ;;
    --safe-graphics) FORCE_MODE="safe" ;;
    --auto-kms) FORCE_MODE="kms" ;;
    /dev/*) TARGET_ARGS+=("$a") ;;
    --*=/dev/*) TARGET_ARGS+=("${a#*=}") ;;
  esac
done

say() { echo "[fix-installed] $*"; }
run_cmd() {
  if [[ $DRY -eq 1 ]]; then
    echo "  (dry-run) $*"
  else
    "$@"
  fi
}

udevadm settle -t 10 2>/dev/null || true

MNT=/mnt/ps4os-installed
IN_PLACE=0
LIVE_SRC="$(findmnt -no SOURCE /run/live/medium 2>/dev/null || findmnt -no SOURCE /lib/live/mount/medium 2>/dev/null || true)"
OUR_MOUNTS=()

is_openorbis_root() {
  local dir="$1"
  [[ -d "$dir/usr/bin" ]] || return 1
  grep -qs 'ID=openorbis-os' "$dir/usr/lib/os-release" 2>/dev/null && return 0
  grep -qs 'ID=openorbis-os' "$dir/etc/os-release" 2>/dev/null && return 0
  return 1
}

find_root() {
  local scope="${1:-}" d fs existing tmp
  tmp="$(mktemp -d)"
  while read -r d fs; do
    [[ "$fs" =~ ^(ext4|ext3|ext2|btrfs|xfs|f2fs)$ ]] || continue
    [[ "$d" == /dev/loop* ]] && continue
    [[ -n "$LIVE_SRC" && "$d" == "$LIVE_SRC" ]] && continue
    existing="$(findmnt -no TARGET "$d" 2>/dev/null | head -n1)"
    if [[ -n "$existing" ]]; then
      if is_openorbis_root "$existing"; then
        rmdir "$tmp" 2>/dev/null || true
        echo "$d"
        return 0
      fi
      continue
    fi
    if mount -o ro "$d" "$tmp" 2>/dev/null; then
      if is_openorbis_root "$tmp"; then
        umount "$tmp" 2>/dev/null || true
        rmdir "$tmp" 2>/dev/null || true
        echo "$d"
        return 0
      fi
      umount "$tmp" 2>/dev/null || true
    fi
  done < <(lsblk -rpno NAME,FSTYPE ${scope:+"$scope"} 2>/dev/null | awk 'NF==2')
  rmdir "$tmp" 2>/dev/null || true
  return 1
}

DEV=""
for cand in ${TARGET_ARGS[@]+"${TARGET_ARGS[@]}"}; do
  [[ -b "$cand" ]] || continue
  dtype="$(lsblk -ndo TYPE "$cand" 2>/dev/null | head -n1)"
  if [[ "$dtype" == "disk" ]]; then
    DEV="$(find_root "$cand" || true)"
    [[ -n "$DEV" ]] && break
  else
    if [[ $FROM_INSTALLER -eq 1 ]]; then
      DEV="$(find_root "$cand" || true)"
      [[ -n "$DEV" ]] && break
    else
      DEV="$cand"
      break
    fi
  fi
done

if [[ -z "$DEV" ]]; then
  DEV="$(find_root)" || {
    say "Could not find an installed OpenOrbis-OS root partition. Pass it explicitly: ps4os-fix-installed /dev/sdXN"
    exit 1
  }
fi
say "Installed root: $DEV"

cleanup() {
  local i
  for (( i=${#OUR_MOUNTS[@]}-1; i>=0; i-- )); do
    mountpoint -q "${OUR_MOUNTS[$i]}" && umount -l "${OUR_MOUNTS[$i]}" 2>/dev/null || true
  done
}
trap cleanup EXIT

existing_root="$(findmnt -no TARGET "$DEV" 2>/dev/null | head -n1)"
if [[ "$existing_root" == "/" ]]; then
  IN_PLACE=1
  MNT=""
  say "Operating directly on running installed system (/)"
elif [[ -n "$existing_root" ]]; then
  MNT="$existing_root"
  say "Reusing mounted root at $MNT"
else
  mkdir -p "$MNT"
  if ! mountpoint -q "$MNT"; then
    mount "$DEV" "$MNT" || { say "Cannot mount $DEV"; exit 1; }
    OUR_MOUNTS+=("$MNT")
  fi
fi

run_target() {
  if [[ $IN_PLACE -eq 1 ]]; then
    run_cmd "$@"
  else
    run_cmd chroot "$MNT" "$@"
  fi
}

mount_from_fstab() {
  local want="$1" spec src
  [[ -f "$MNT/etc/fstab" ]] || return 1
  spec="$(awk -v m="$want" '$1 !~ /^#/ && $2 == m {print $1; exit}' "$MNT/etc/fstab" 2>/dev/null)"
  [[ -n "$spec" ]] || return 1
  if [[ "$spec" == /dev/* ]]; then
    src="$spec"
  else
    src="$(blkid -t "$spec" -o device 2>/dev/null | head -n1 || true)"
  fi
  [[ -b "${src:-}" ]] || return 1
  mkdir -p "$MNT$want"
  if ! mountpoint -q "$MNT$want"; then
    if mount "$src" "$MNT$want" 2>/dev/null; then
      OUR_MOUNTS+=("$MNT$want")
      say "Mounted $want from fstab: $src"
      return 0
    fi
  else
    return 0
  fi
  return 1
}

ESP=""
if [[ $IN_PLACE -eq 0 ]]; then
  # Mount separate /boot and /boot/efi if listed in target /etc/fstab
  mount_from_fstab "/boot" || true
  if ! mount_from_fstab "/boot/efi"; then
    PK="$(lsblk -no PKNAME "$DEV" 2>/dev/null | head -n1)"
    if [[ -n "$PK" ]]; then
      ESP="$(lsblk -rpno NAME,PARTTYPE "/dev/$PK" 2>/dev/null | awk 'tolower($2)=="c12a7328-f81f-11d2-ba4b-00a0c93ec93b"{print $1; exit}')"
    fi
    if [[ -z "$ESP" ]]; then
      ESP="$(lsblk -rpno NAME,PARTTYPE 2>/dev/null | awk 'tolower($2)=="c12a7328-f81f-11d2-ba4b-00a0c93ec93b"{print $1; exit}')"
    fi
    if [[ -n "$ESP" ]]; then
      mkdir -p "$MNT/boot/efi"
      if ! mountpoint -q "$MNT/boot/efi"; then
        if mount "$ESP" "$MNT/boot/efi" 2>/dev/null; then
          OUR_MOUNTS+=("$MNT/boot/efi")
          say "ESP mounted: $ESP"
        fi
      fi
    fi
  else
    ESP="$(findmnt -no SOURCE "$MNT/boot/efi" 2>/dev/null | head -n1 || true)"
  fi

  for m in dev dev/pts proc sys run; do
    mkdir -p "$MNT/$m"
    if ! mountpoint -q "$MNT/$m"; then
      if mount --bind "/$m" "$MNT/$m" 2>/dev/null; then
        OUR_MOUNTS+=("$MNT/$m")
      fi
    fi
  done
else
  ESP="$(findmnt -no SOURCE /boot/efi 2>/dev/null | head -n1 || true)"
fi

# 1. Inspect GPUs (distinguish zero-firmware legacy/classic NVIDIA like GT 210..MX110 from firmware-required GM20x/GP10x/TU1xx+)
HAS_LEGACY_NV=0
HAS_FW_NV=0
HAS_OTHER_GPU=0
FOUND_PCI_GPU=0

classify_nv_dev() {
  local dev="${1,,}"
  case "$dev" in
    0x13[c-f]*|0x14*|0x15*|0x16*|0x172*|0x17[c-f]*|0x1[b-f]*|0x[2-9a-f]*)
      HAS_FW_NV=1 ;;
    *)
      HAS_LEGACY_NV=1 ;;
  esac
}

for d in /sys/bus/pci/devices/*; do
  [[ -r "$d/class" ]] || continue
  read -r cls < "$d/class" || continue
  case "$cls" in 0x03*) ;; *) continue ;; esac
  FOUND_PCI_GPU=1
  read -r ven < "$d/vendor" || continue
  if [[ "${ven,,}" == "0x10de" ]]; then
    read -r dev < "$d/device" || dev="0x0000"
    classify_nv_dev "$dev"
  else
    HAS_OTHER_GPU=1
  fi
done

if [[ $FOUND_PCI_GPU -eq 0 ]]; then
  while read -r line; do
    [[ -n "$line" ]] || continue
    if [[ "$line" =~ \[10de:([0-9a-fA-F]{4})\] ]]; then
      classify_nv_dev "0x${BASH_REMATCH[1]}"
    else
      HAS_OTHER_GPU=1
    fi
  done < <(lspci -nn 2>/dev/null | grep -Ei 'vga|3d|display')
fi

HAS_NV_PROP=0
if find "$MNT/lib/modules" "$MNT/usr/lib/modules" -name 'nvidia*.ko*' 2>/dev/null | grep -q .; then
  HAS_NV_PROP=1
fi

HAS_NV_FW=0
if find "$MNT/lib/firmware/nvidia" "$MNT/usr/lib/firmware/nvidia" -maxdepth 2 \
    \( -name 'gm20*' -o -name 'gp10*' -o -name 'tu10*' -o -name 'tu11*' -o -name 'ga10*' -o -name 'ad10*' \) \
    2>/dev/null | grep -q .; then
  HAS_NV_FW=1
fi

BLOCK_NOUVEAU=0
if [[ $HAS_FW_NV -eq 1 && $HAS_NV_PROP -eq 0 && $HAS_NV_FW -eq 0 ]]; then
  BLOCK_NOUVEAU=1
fi
say "legacyNVIDIA=$HAS_LEGACY_NV fwNVIDIA=$HAS_FW_NV otherGPU=$HAS_OTHER_GPU proprietaryNVIDIA=$HAS_NV_PROP nvFirmware=$HAS_NV_FW blockNouveau=$BLOCK_NOUVEAU"

LIVE_CMDLINE="$(cat /proc/cmdline 2>/dev/null || true)"
INHERITED=()
for tok in $LIVE_CMDLINE; do
  case "$tok" in
    video=*|intel_iommu=off|amd_iommu=off|i915.enable_psr=*|i915.enable_dc=*|radeon.si_support=*|radeon.cik_support=*|amdgpu.si_support=*|amdgpu.cik_support=*|ps4os.nouveau=*)
      INHERITED+=("$tok")
      ;;
  esac
done

USE_NOMODESET=0
if [[ "$FORCE_MODE" == "safe" ]]; then
  USE_NOMODESET=1
elif [[ "$FORCE_MODE" == "kms" ]]; then
  USE_NOMODESET=0
elif [[ $BLOCK_NOUVEAU -eq 1 && $HAS_OTHER_GPU -eq 0 && $HAS_LEGACY_NV -eq 0 ]]; then
  USE_NOMODESET=1
fi

CMD_WORDS=(loglevel=4 plymouth.enable=0 systemd.show_status=1)
if [[ $USE_NOMODESET -eq 1 ]]; then
  CMD_WORDS+=(nomodeset)
else
  CMD_WORDS+=(i915.enable_psr=0)
fi
if [[ $BLOCK_NOUVEAU -eq 1 ]]; then
  CMD_WORDS+=(module_blacklist=nouveau)
fi
for tok in ${INHERITED[@]+"${INHERITED[@]}"}; do
  [[ "$tok" == "nomodeset" && $USE_NOMODESET -eq 0 ]] && continue
  [[ "$tok" == "module_blacklist=nouveau" && $BLOCK_NOUVEAU -eq 0 ]] && continue
  [[ "$tok" == "ps4os.nouveau=off" && $BLOCK_NOUVEAU -eq 0 ]] && continue
  CMD_WORDS+=("$tok")
done

# Deduplicate kernel cmdline tokens while preserving order
CMDLINE=""
SEEN="|"
for w in "${CMD_WORDS[@]}"; do
  [[ "$SEEN" == *"|$w|"* ]] && continue
  SEEN+="$w|"
  CMDLINE="${CMDLINE:+$CMDLINE }$w"
done
say "Target default kernel cmdline: $CMDLINE"

# 2. Persist modprobe config + universal initramfs GPU guard
if [[ $BLOCK_NOUVEAU -eq 1 ]]; then
  say "Writing /etc/modprobe.d/ps4os-gpu.conf (blocking nouveau for firmware-missing modern NVIDIA)"
  if [[ $DRY -eq 0 ]]; then
    mkdir -p "$MNT/etc/modprobe.d"
    printf 'blacklist nouveau\ninstall nouveau /bin/true\n' > "$MNT/etc/modprobe.d/ps4os-gpu.conf"
    rm -f "$MNT/etc/modprobe.d/ps4os-nouveau.conf"
  fi
else
  say "Allowing native KMS / Nouveau (clearing any stale ps4os-gpu.conf)"
  if [[ $DRY -eq 0 ]]; then
    rm -f "$MNT/etc/modprobe.d/ps4os-gpu.conf"
    if [[ $HAS_NV_PROP -eq 0 ]]; then
      rm -f "$MNT/etc/modprobe.d/blacklist-nouveau.conf"
    fi
    if [[ $HAS_LEGACY_NV -eq 1 && $HAS_NV_PROP -eq 0 ]]; then
      mkdir -p "$MNT/etc/modprobe.d"
      printf 'options nouveau runpm=0\n' > "$MNT/etc/modprobe.d/ps4os-nouveau.conf"
    else
      rm -f "$MNT/etc/modprobe.d/ps4os-nouveau.conf"
    fi
  fi
fi

say "Installing initramfs GPU guard (/etc/initramfs-tools/scripts/init-top/00-openorbis-gpu)"
if [[ $DRY -eq 0 ]]; then
  mkdir -p "$MNT/etc/initramfs-tools/scripts/init-top"
  if [[ -f /usr/local/share/ps4os/00-openorbis-gpu ]]; then
    install -m 0755 /usr/local/share/ps4os/00-openorbis-gpu "$MNT/etc/initramfs-tools/scripts/init-top/00-openorbis-gpu"
  else
    cat > "$MNT/etc/initramfs-tools/scripts/init-top/00-openorbis-gpu" <<'GPU_GUARD_EOF'
#!/bin/sh
PREREQ=""
prereqs() { echo "$PREREQ"; }
case "$1" in prereqs) prereqs; exit 0;; esac

mode=auto
for x in $(cat /proc/cmdline); do
    case "$x" in ps4os.nouveau=*) mode="${x#ps4os.nouveau=}";; esac
done

fw_nv=n
legacy_nv=n
for d in /sys/bus/pci/devices/*; do
    [ -r "$d/class" ] || continue
    read class < "$d/class" || continue
    case "$class" in 0x03*) ;; *) continue;; esac
    read ven < "$d/vendor" || continue
    case "$ven" in 0x10de|0x10DE) ;; *) continue;; esac
    read dev < "$d/device" || continue
    case "$dev" in
        0x13[c-fC-F]*|0x14*|0x15*|0x16*|0x172*|0x17[c-fC-F]*|0x1[b-fB-F]*|0x[2-9a-fA-F]*)
            fw_nv=y ;;
        *)
            legacy_nv=y ;;
    esac
done

block=n
case "$mode" in
    on) ;;
    off) block=y ;;
    *) [ "$fw_nv" = y ] && block=y ;;
esac

if [ "$block" = y ]; then
    mkdir -p /etc/modprobe.d /run/modprobe.d
    printf 'blacklist nouveau\ninstall nouveau /bin/true\n' > /etc/modprobe.d/ps4os-gpu.conf
    cp /etc/modprobe.d/ps4os-gpu.conf /run/modprobe.d/ps4os-gpu.conf 2>/dev/null || true
    rm -f /etc/modprobe.d/ps4os-nouveau.conf /run/modprobe.d/ps4os-nouveau.conf
else
    rm -f /etc/modprobe.d/ps4os-gpu.conf /run/modprobe.d/ps4os-gpu.conf
    if [ "$legacy_nv" = y ]; then
        mkdir -p /etc/modprobe.d /run/modprobe.d
        printf 'options nouveau runpm=0\n' > /etc/modprobe.d/ps4os-nouveau.conf
        cp /etc/modprobe.d/ps4os-nouveau.conf /run/modprobe.d/ps4os-nouveau.conf 2>/dev/null || true
    fi
fi
exit 0
GPU_GUARD_EOF
    chmod 0755 "$MNT/etc/initramfs-tools/scripts/init-top/00-openorbis-gpu"
  fi
fi

# 3. Persist universal display manager, diagnostic tools, and live UI/HDMI/driver fixes
if [[ $IN_PLACE -eq 0 ]]; then
  if [[ -x /usr/local/bin/openorbis-video-mirror && -f /etc/systemd/system/openorbis-video-mirror.service ]]; then
    say "Installing universal display service"
    run_cmd mkdir -p "$MNT/usr/local/bin" "$MNT/etc/systemd/system/multi-user.target.wants"
    run_cmd install -m 0755 /usr/local/bin/openorbis-video-mirror "$MNT/usr/local/bin/openorbis-video-mirror"
    run_cmd install -m 0644 /etc/systemd/system/openorbis-video-mirror.service "$MNT/etc/systemd/system/openorbis-video-mirror.service"
    run_cmd ln -sfn ../openorbis-video-mirror.service "$MNT/etc/systemd/system/multi-user.target.wants/openorbis-video-mirror.service"
  fi

  if [[ -x /usr/local/bin/ps4os-gpu-report ]]; then
    run_cmd mkdir -p "$MNT/usr/local/bin"
    run_cmd install -m 0755 /usr/local/bin/ps4os-gpu-report "$MNT/usr/local/bin/ps4os-gpu-report"
  fi
  if [[ -x /usr/local/sbin/ps4os-fix-installed ]]; then
    run_cmd mkdir -p "$MNT/usr/local/sbin"
    run_cmd install -m 0755 /usr/local/sbin/ps4os-fix-installed "$MNT/usr/local/sbin/ps4os-fix-installed"
  fi
  if [[ -f /usr/local/share/ps4os/00-openorbis-gpu ]]; then
    run_cmd mkdir -p "$MNT/usr/local/share/ps4os"
    run_cmd install -m 0755 /usr/local/share/ps4os/00-openorbis-gpu "$MNT/usr/local/share/ps4os/00-openorbis-gpu"
  fi
  # Restore original installer binary on the installed disk if the live wrapper was copied over
  if [[ -x "$MNT/usr/local/sbin/openps4-install-disk.orig" ]]; then
    say "Restoring clean openps4-install-disk binary on target disk"
    run_cmd mv -f "$MNT/usr/local/sbin/openps4-install-disk.orig" "$MNT/usr/local/sbin/openps4-install-disk"
  fi

  # Carry live UI / network focus / browser regex / DRM wait / legacy NVIDIA driver guard fixes to target disk
  for f in /opt/ps4os/shell/system-apps.css /opt/ps4os/shell/shell.js /etc/python3.13/sitecustomize.py /home/openps4/.bash_profile /usr/local/sbin/openorbis-drivers; do
    if [[ -f "$f" && -f "$MNT$f" ]]; then
      case "$f" in
        *system-apps.css)   marker="openorbis-interface-list-background-fix" ;;
        *shell.js)          marker="openorbis-network-keyboard-focus" ;;
        *sitecustomize.py)  marker="openorbis-browser-proxy-regex-fix" ;;
        *.bash_profile)     marker="openorbis-drm-wait-fix" ;;
        *openorbis-drivers) marker="openorbis-legacy-nv-fix" ;;
      esac
      if grep -q "$marker" "$f" && ! grep -q "$marker" "$MNT$f"; then
        say "Carrying live fix ($marker) to $f"
        run_cmd cp -f "$f" "$MNT$f"
        [[ "$f" == *openorbis-drivers ]] && run_cmd chmod 0755 "$MNT$f"
      fi
    fi
  done
fi

# 4. Configure GRUB via /etc/default/grub.d/99-ps4os-hdmi.cfg + /etc/grub.d/42_ps4os_hdmi
GFXPAYLOAD_MODES="1280x720x32,1280x720,1024x768x32,1024x768,keep"
say "Writing GRUB HDMI override (/etc/default/grub.d/99-ps4os-hdmi.cfg) and fallback entries (/etc/grub.d/42_ps4os_hdmi)"
if [[ $DRY -eq 0 ]]; then
  mkdir -p "$MNT/etc/default/grub.d" "$MNT/etc/grub.d"
  if [[ -f "$MNT/etc/default/grub" ]]; then
    cp -n "$MNT/etc/default/grub" "$MNT/etc/default/grub.ps4os.bak" 2>/dev/null || true
  fi
  cat > "$MNT/etc/default/grub.d/99-ps4os-hdmi.cfg" <<EOF
# ps4os-hdmi-cfg: managed by ps4os-fix-installed (sourced last by grub-mkconfig)
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=8
GRUB_HIDDEN_TIMEOUT=""
GRUB_TERMINAL_OUTPUT=console
GRUB_PRELOAD_MODULES="all_video"
GRUB_GFXMODE=auto
GRUB_GFXPAYLOAD_LINUX="${GFXPAYLOAD_MODES}"
GRUB_CMDLINE_LINUX_DEFAULT="$CMDLINE"
_ps4os_clean=""
for _w in \${GRUB_CMDLINE_LINUX:-}; do
  case "\$_w" in
    quiet|splash|loglevel=0|rd.systemd.show_status=false) continue ;;
    nomodeset) [ "${USE_NOMODESET}" = "0" ] && continue ;;
    module_blacklist=nouveau) [ "${BLOCK_NOUVEAU}" = "0" ] && continue ;;
  esac
  _ps4os_clean="\${_ps4os_clean:+\$_ps4os_clean }\$_w"
done
GRUB_CMDLINE_LINUX="\$_ps4os_clean"
EOF

  ROOT_UUID="$(blkid -s UUID -o value "$DEV" 2>/dev/null || true)"
  ROOT_ARG="${ROOT_UUID:+UUID=$ROOT_UUID}"
  ROOT_ARG="${ROOT_ARG:-$DEV}"
  BOOT_DEV="$DEV"
  BOOT_PREFIX="/boot"
  if mountpoint -q "$MNT/boot" 2>/dev/null; then
    BOOT_DEV="$(findmnt -no SOURCE "$MNT/boot" 2>/dev/null | head -n1 || echo "$DEV")"
    BOOT_PREFIX=""
  fi
  BOOT_UUID="$(blkid -s UUID -o value "$BOOT_DEV" 2>/dev/null || true)"
  SEARCH_LINE=""
  if [[ -n "$BOOT_UUID" ]]; then
    SEARCH_LINE="    search --no-floppy --fs-uuid --set=root ${BOOT_UUID}"
  fi
  KREL="$(ls -1 "$MNT/boot"/vmlinuz-* 2>/dev/null | sort -V | tail -n1 | sed 's|.*/vmlinuz-||')"
  if [[ -n "$KREL" ]]; then
    cat > "$MNT/etc/grub.d/42_ps4os_hdmi" <<EOF
#!/bin/sh
# ps4os-hdmi-cfg: selectable HDMI/GPU fallback entries for OpenOrbis-OS
cat <<'MENU'
# ps4os-hdmi-cfg
menuentry "OpenOrbis-OS (Auto GPU / HDMI KMS - Intel/AMD/MX110/GT210)" {
    insmod all_video
    set gfxpayload=${GFXPAYLOAD_MODES}
${SEARCH_LINE}
    linux ${BOOT_PREFIX}/vmlinuz-${KREL} root=${ROOT_ARG} ro loglevel=4 plymouth.enable=0 systemd.show_status=1 i915.enable_psr=0
    initrd ${BOOT_PREFIX}/initrd.img-${KREL}
}
menuentry "OpenOrbis-OS (Safe HDMI - nomodeset, works on any GPU)" {
    insmod all_video
    set gfxpayload=${GFXPAYLOAD_MODES}
${SEARCH_LINE}
    linux ${BOOT_PREFIX}/vmlinuz-${KREL} root=${ROOT_ARG} ro loglevel=4 plymouth.enable=0 systemd.show_status=1 nomodeset module_blacklist=nouveau ps4os.nouveau=off
    initrd ${BOOT_PREFIX}/initrd.img-${KREL}
}
menuentry "OpenOrbis-OS (Force HDMI on - video=HDMI-A-1/2:e)" {
    insmod all_video
    set gfxpayload=${GFXPAYLOAD_MODES}
${SEARCH_LINE}
    linux ${BOOT_PREFIX}/vmlinuz-${KREL} root=${ROOT_ARG} ro loglevel=4 plymouth.enable=0 systemd.show_status=1 i915.enable_psr=0 video=HDMI-A-1:e video=HDMI-A-2:e
    initrd ${BOOT_PREFIX}/initrd.img-${KREL}
}
menuentry "OpenOrbis-OS (No Nouveau - module_blacklist=nouveau)" {
    insmod all_video
    set gfxpayload=${GFXPAYLOAD_MODES}
${SEARCH_LINE}
    linux ${BOOT_PREFIX}/vmlinuz-${KREL} root=${ROOT_ARG} ro loglevel=4 plymouth.enable=0 systemd.show_status=1 i915.enable_psr=0 module_blacklist=nouveau ps4os.nouveau=off
    initrd ${BOOT_PREFIX}/initrd.img-${KREL}
}
menuentry "OpenOrbis-OS (Compat: IOMMU off, PSR/DC off)" {
    insmod all_video
    set gfxpayload=${GFXPAYLOAD_MODES}
${SEARCH_LINE}
    linux ${BOOT_PREFIX}/vmlinuz-${KREL} root=${ROOT_ARG} ro loglevel=4 plymouth.enable=0 systemd.show_status=1 intel_iommu=off amd_iommu=off i915.enable_psr=0 i915.enable_dc=0
    initrd ${BOOT_PREFIX}/initrd.img-${KREL}
}
menuentry "OpenOrbis-OS (Force Nouveau on - ps4os.nouveau=on)" {
    insmod all_video
    set gfxpayload=${GFXPAYLOAD_MODES}
${SEARCH_LINE}
    linux ${BOOT_PREFIX}/vmlinuz-${KREL} root=${ROOT_ARG} ro loglevel=4 plymouth.enable=0 systemd.show_status=1 i915.enable_psr=0 ps4os.nouveau=on
    initrd ${BOOT_PREFIX}/initrd.img-${KREL}
}
MENU
EOF
  else
    cat > "$MNT/etc/grub.d/42_ps4os_hdmi" <<'GRUB_HDMI_EOF'
#!/bin/sh
echo "# ps4os-hdmi-cfg"
GRUB_HDMI_EOF
  fi
  chmod 0755 "$MNT/etc/grub.d/42_ps4os_hdmi"
fi

# 5. Rebuild initramfs FIRST, then run update-grub
say "Updating initramfs inside installed system"
run_target update-initramfs -u -k all || say "WARNING: update-initramfs returned non-zero"

UPDATED_GRUB=0
if [[ -x "$MNT/usr/sbin/update-grub" || -x "$MNT/sbin/update-grub" ]]; then
  say "Running update-grub"
  if run_target update-grub; then
    UPDATED_GRUB=1
  else
    say "WARNING: update-grub failed; falling back to direct grub.cfg patching"
  fi
fi

# 6. Post-update-grub checks: ensure menu colors are never invisible black/black,
# and patch any hand-written grub.cfg (or EFI standalone grub.cfg) that update-grub didn't generate.
GRUB_CFGS=()
[[ -f "$MNT/boot/grub/grub.cfg" ]] && GRUB_CFGS+=("$MNT/boot/grub/grub.cfg")
if [[ -d "$MNT/boot/efi" ]]; then
  while IFS= read -r efi_cfg; do
    [[ -f "$efi_cfg" ]] && GRUB_CFGS+=("$efi_cfg")
  done < <(find "$MNT/boot/efi" -maxdepth 4 -type f -iname 'grub.cfg' 2>/dev/null)
fi

for cfg in ${GRUB_CFGS[@]+"${GRUB_CFGS[@]}"}; do
  [[ -f "$cfg" ]] || continue
  if [[ $DRY -eq 0 ]] && grep -q 'menu_color_normal=black/black' "$cfg"; then
    sed -i -E \
      -e 's/menu_color_normal=black\/black/menu_color_normal=white\/black/g' \
      -e 's/menu_color_highlight=black\/black/menu_color_highlight=black\/light-gray/g' \
      "$cfg"
  fi
  grep -Eq '^[[:space:]]*linux(efi)?[[:space:]]' "$cfg" || continue
  if grep -q 'ps4os-hdmi-cfg' "$cfg"; then
    continue
  fi
  say "Patching standalone $cfg"
  run_cmd cp -n "$cfg" "$cfg.ps4os.bak"
  if [[ $DRY -eq 0 ]]; then
    sed -i -E \
      -e 's/menu_color_normal=black\/black/menu_color_normal=white\/black/g' \
      -e 's/menu_color_highlight=black\/black/menu_color_highlight=black\/light-gray/g' \
      -e 's/[[:space:]]+(quiet|splash|loglevel=0|rd\.systemd\.show_status=false)([[:space:]]|$)/\2/g' \
      -e 's/[[:space:]]+(quiet|splash|loglevel=0|rd\.systemd\.show_status=false)([[:space:]]|$)/\2/g' \
      -e 's/^set timeout=0/set timeout=8/' \
      -e 's/set timeout_style=hidden/set timeout_style=menu/' \
      "$cfg"
    if [[ $USE_NOMODESET -eq 0 ]]; then
      sed -i -E 's/[[:space:]]+nomodeset([[:space:]]|$)/\1/g' "$cfg"
    fi
    if [[ $BLOCK_NOUVEAU -eq 0 ]]; then
      sed -i -E 's/[[:space:]]+module_blacklist=nouveau([[:space:]]|$)/\1/g' "$cfg"
    fi
    sed -i -E "/^[[:space:]]*linux(efi)?[[:space:]]/ { /ps4os-hdmi-cfg/! s|$| ${CMDLINE}| }" "$cfg"
    if ! grep -q 'insmod all_video' "$cfg"; then
      sed -i "1i insmod all_video\nset gfxmode=auto\nset gfxpayload=${GFXPAYLOAD_MODES}" "$cfg"
    fi
    printf '\n# ps4os-hdmi-cfg\n' >> "$cfg"
  fi
done

if [[ $REINSTALL -eq 1 && -n "$ESP" ]]; then
  say "Reinstalling GRUB to the ESP (also as removable fallback BOOTX64.EFI)"
  run_target grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=OpenOrbis --removable
fi

run_cmd sync
say "Done. HDMI/GPU boot configuration applied to $DEV."
