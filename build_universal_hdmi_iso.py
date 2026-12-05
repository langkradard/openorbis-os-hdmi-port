"""Build OpenOrbis-OS Universal HDMI v7 on top of build_hdmi_mirror_iso.py.

Changes vs v6:
  * Legacy & classic NVIDIA GPU support (GT 210 / Tesla NV50, Fermi, Kepler,
    and Maxwell 1st gen GM107/GM108 including MX110, MX130, 940MX, GTX 750/Ti):
    initramfs GPU guard allows native nouveau (zero external firmware needed)
    with options nouveau runpm=0, while still blocking nouveau on firmware-missing
    modern NVIDIA GPUs (GM20x/GP10x/GV100/TU1xx/GA1xx/AD1xx/GBxxx).
  * Runtime GPU guard persists via /run/modprobe.d (survives switch_root on both
    Live USB and installed disk).
  * GRUB defaults to Auto HDMI/GPU (KMS, no nomodeset) with explicit framebuffer
    gfxpayload modes (1280x720x32,1280x720,1024x768x32,1024x768,keep) so both
    UEFI GOP and Legacy BIOS/CSM VBE always get a valid display framebuffer.
  * Fixes post-install HDMI black screen: fixes update-grub execution in chroot,
    stops inheriting nomodeset/nouveau-blacklist onto KMS/MX110/GT210 disks,
    waits for /dev/dri/card0 before startx on fast SSD boots, caps legacy HDMI
    outputs at 1080p in openorbis_video_mirror, wires PRIME once per X session,
    and protects legacy NVIDIA GPUs in openorbis-drivers.
"""
import gzip
import zlib
from pathlib import Path

import build_hdmi_mirror_iso as b

WORK = b.WORK
b.OUTPUT = WORK / "OpenOrbis-OS-Universal-HDMI-v7.iso"
b.TEMP = WORK / "OpenOrbis-OS-Universal-HDMI-v7.iso.tmp"

NEW_MIRROR = (WORK / "openorbis_video_mirror.py").read_text(encoding="utf-8").replace("\r\n", "\n")
assert "OPENORBIS_MIRROR_SCRIPT" not in NEW_MIRROR

GPU_SCRIPT = r'''#!/bin/sh
# OpenOrbis universal GPU guard (initramfs init-top, runs before udev loads drivers).
# Allows native nouveau on zero-firmware NVIDIA GPUs (Tesla/GT 210, Fermi, Kepler,
# Maxwell 1st gen GM107/GM108 such as MX110/MX130/GTX 750) and blocks nouveau only
# on newer NVIDIA GPUs whose external firmware is not bundled in the ISO.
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
    echo "[OpenOrbis GPU] nouveau disabled for firmware-missing NVIDIA (mode=$mode fwNV=$fw_nv legacyNV=$legacy_nv)" > /dev/console 2>/dev/null || true
else
    rm -f /etc/modprobe.d/ps4os-gpu.conf /run/modprobe.d/ps4os-gpu.conf
    if [ "$legacy_nv" = y ]; then
        mkdir -p /etc/modprobe.d /run/modprobe.d
        printf 'options nouveau runpm=0\n' > /etc/modprobe.d/ps4os-nouveau.conf
        cp /etc/modprobe.d/ps4os-nouveau.conf /run/modprobe.d/ps4os-nouveau.conf 2>/dev/null || true
    fi
    echo "[OpenOrbis GPU] native KMS graphics enabled (mode=$mode fwNV=$fw_nv legacyNV=$legacy_nv)" > /dev/console 2>/dev/null || true
fi
exit 0
'''

GPU_ORDER_LINE = '/scripts/init-top/00-openorbis-gpu "$@"\n[ -e /conf/param.conf ] && . /conf/param.conf\n'


def parse_full(blob):
    entries, pos = [], 0
    while pos + 110 <= len(blob) and blob[pos:pos + 6] == b"070701":
        fields = [int(blob[pos + 6 + i * 8: pos + 14 + i * 8], 16) for i in range(13)]
        ns = pos + 110
        ne = ns + fields[11]
        name = blob[ns:ne - 1].decode("utf-8")
        ds = (ne + 3) & ~3
        de = ds + fields[6]
        entries.append((fields, name, blob[ds:de]))
        pos = (de + 3) & ~3
        if name == "TRAILER!!!":
            return entries, blob[pos:]
    raise ValueError("incomplete newc archive")


def emit(fields, name, data):
    fields = list(fields)
    fields[6] = len(data)
    nb = name.encode("utf-8") + b"\x00"
    fields[11] = len(nb)
    blob = b"070701" + b"".join(f"{v:08x}".encode("ascii") for v in fields) + nb
    blob += b"\x00" * ((-len(blob)) % 4)
    blob += data
    blob += b"\x00" * ((-len(blob)) % 4)
    return blob


def patch_initrd(original, hook_archive):
    _, early_end = b.cpio_entries(original)
    off = (early_end + 511) & ~511
    if original[off:off + 2] != b"\x1f\x8b":
        raise ValueError("main initramfs gzip not found")
    dec = zlib.decompressobj(31)
    main = dec.decompress(original[off:])
    suffix = dec.unused_data
    if not dec.eof or any(suffix):
        raise ValueError("unexpected initramfs layout")
    entries, tail = parse_full(main)
    if any(tail):
        raise ValueError("non-padding data after main archive")
    names = {n for _, n, _ in entries}
    hook_entries, _ = parse_full(hook_archive)
    new_names = {n for _, n, _ in hook_entries} - {"TRAILER!!!"}
    if names & new_names or "scripts/init-top/00-openorbis-gpu" in names:
        raise ValueError("hook paths already exist")

    out, seen_order = bytearray(), False
    trailer = None
    for fields, name, data in entries:
        if name == "TRAILER!!!":
            trailer = (fields, name, data)
            continue
        if name == "scripts/init-top/ORDER":
            data = GPU_ORDER_LINE.encode() + data
            seen_order = True
        out += emit(fields, name, data)
    if not seen_order:
        raise ValueError("init-top/ORDER missing")
    for fields, name, data in hook_entries:
        if name != "TRAILER!!!":
            out += emit(fields, name, data)
    base = [0] * 13
    base[1] = 0o100755
    base[0] = 0x4F4D1001
    base[4] = 1
    out += emit(base, "scripts/init-top/00-openorbis-gpu", GPU_SCRIPT.encode())
    out += emit(*trailer)
    patched = bytes(out) + tail
    gz = gzip.compress(patched, compresslevel=9, mtime=0)
    result = original[:off] + gz + suffix

    v = zlib.decompressobj(31)
    rt = v.decompress(result[off:])
    if not v.eof or rt != patched:
        raise ValueError("gzip round-trip failed")
    check, _ = parse_full(rt)
    cn = {n: d for _, n, d in check}
    if not cn["scripts/init-top/ORDER"].startswith(GPU_ORDER_LINE.encode()):
        raise ValueError("ORDER not patched")
    if cn["scripts/init-top/00-openorbis-gpu"] != GPU_SCRIPT.encode():
        raise ValueError("GPU script not present")
    return result, off, len(patched)


def grub_config():
    return b'''insmod all_video
insmod font
set gfxmode=auto
set gfxpayload=1280x720x32,1280x720,1024x768x32,1024x768,keep
terminal_output console
set timeout=15
set timeout_style=menu
set default=0
set a="boot=live components noprompt noeject loglevel=4 plymouth.enable=0 systemd.show_status=1"

menuentry "OpenOrbis-OS (Auto HDMI/GPU - Intel/AMD/MX110/GT210)" {
    linux /live/vmlinuz $a i915.enable_psr=0
    initrd /live/initrd
}
menuentry "Safe graphics (nomodeset - fallback if black screen)" {
    linux /live/vmlinuz $a nomodeset
    initrd /live/initrd
}
menuentry "No Nouveau (module_blacklist=nouveau)" {
    linux /live/vmlinuz $a i915.enable_psr=0 module_blacklist=nouveau ps4os.nouveau=off
    initrd /live/initrd
}
menuentry "Force HDMI on (video=HDMI-A-1/2:e)" {
    linux /live/vmlinuz $a i915.enable_psr=0 video=HDMI-A-1:e video=HDMI-A-2:e
    initrd /live/initrd
}
menuentry "Compat: IOMMU off, PSR/DC off" {
    linux /live/vmlinuz $a intel_iommu=off amd_iommu=off i915.enable_psr=0 i915.enable_dc=0
    initrd /live/initrd
}
menuentry "Old AMD GPU (SI/CIK via amdgpu)" {
    linux /live/vmlinuz $a radeon.si_support=0 radeon.cik_support=0 amdgpu.si_support=1 amdgpu.cik_support=1
    initrd /live/initrd
}
menuentry "Force Nouveau on (ps4os.nouveau=on)" {
    linux /live/vmlinuz $a i915.enable_psr=0 ps4os.nouveau=on
    initrd /live/initrd
}
'''


# Carry the GPU choice into the live root (so udev in the real system stays consistent).
marker = 'echo "[OpenOrbis mirror] service installed; continuing boot"'
assert marker in b.INITRAMFS_HOOK
hook = b.INITRAMFS_HOOK.replace(b.MIRROR_SCRIPT, NEW_MIRROR)
assert hook != b.INITRAMFS_HOOK
hook = hook.replace(
    marker,
    'if [ -f /etc/modprobe.d/ps4os-gpu.conf ]; then\n'
    '  mkdir -p "$root/etc/modprobe.d" && cp /etc/modprobe.d/ps4os-gpu.conf "$root/etc/modprobe.d/ps4os-gpu.conf" 2>/dev/null || true\n'
    'else\n'
    '  rm -f "$root/etc/modprobe.d/ps4os-gpu.conf" 2>/dev/null || true\n'
    'fi\n'
    'if [ -f /etc/modprobe.d/ps4os-nouveau.conf ]; then\n'
    '  mkdir -p "$root/etc/modprobe.d" && cp /etc/modprobe.d/ps4os-nouveau.conf "$root/etc/modprobe.d/ps4os-nouveau.conf" 2>/dev/null || true\n'
    'fi\n'
    + marker, 1)
REPORT = (WORK / "ps4os-gpu-report.sh").read_text(encoding="utf-8").replace("\r\n", "\n")
assert "OPENORBIS_GPU_REPORT" not in REPORT
report_block = (
    'cat >"$root/usr/local/bin/ps4os-gpu-report" <<\'OPENORBIS_GPU_REPORT\'\n' + REPORT
    + '\nOPENORBIS_GPU_REPORT\nchmod 0755 "$root/usr/local/bin/ps4os-gpu-report" 2>/dev/null || true\n'
)
FIX = (WORK / "ps4os-fix-installed.sh").read_text(encoding="utf-8").replace("\r\n", "\n")
assert "OPENORBIS_FIX_INSTALLED" not in FIX
assert "OPENORBIS_GPU_GUARD" not in GPU_SCRIPT
fix_block = (
    'mkdir -p "$root/usr/local/sbin" "$root/usr/local/share/ps4os" 2>/dev/null || true\n'
    'cat >"$root/usr/local/share/ps4os/00-openorbis-gpu" <<\'OPENORBIS_GPU_GUARD\'\n' + GPU_SCRIPT
    + '\nOPENORBIS_GPU_GUARD\nchmod 0755 "$root/usr/local/share/ps4os/00-openorbis-gpu" 2>/dev/null || true\n'
    'cat >"$root/usr/local/sbin/ps4os-fix-installed" <<\'OPENORBIS_FIX_INSTALLED\'\n' + FIX
    + '\nOPENORBIS_FIX_INSTALLED\nchmod 0755 "$root/usr/local/sbin/ps4os-fix-installed" 2>/dev/null || true\n'
    'if [ -x "$root/usr/local/sbin/openps4-install-disk" ] && [ ! -e "$root/usr/local/sbin/openps4-install-disk.orig" ]; then\n'
    '  mv "$root/usr/local/sbin/openps4-install-disk" "$root/usr/local/sbin/openps4-install-disk.orig"\n'
    '  cat >"$root/usr/local/sbin/openps4-install-disk" <<\'OPENORBIS_INSTALL_WRAPPER\'\n'
    '#!/usr/bin/env bash\n'
    'set -u\n'
    '/usr/local/sbin/openps4-install-disk.orig "$@"\n'
    'rc=$?\n'
    'if [[ $rc -eq 0 && -x /usr/local/sbin/ps4os-fix-installed ]]; then\n'
    '  echo "[OpenOrbis HDMI] Applying post-install HDMI/GPU boot fixes..." >&2\n'
    '  /usr/local/sbin/ps4os-fix-installed --from-installer "$@" >>/tmp/ps4os-fix-installed.log 2>&1 || true\n'
    'fi\n'
    'exit $rc\n'
    'OPENORBIS_INSTALL_WRAPPER\n'
    '  chmod 0755 "$root/usr/local/sbin/openps4-install-disk" 2>/dev/null || true\n'
    'fi\n'
    'bp="$root/home/openps4/.bash_profile"\n'
    'if [ -f "$bp" ] && ! grep -q "openorbis-drm-wait-fix" "$bp"; then\n'
    '  cat >"$bp" <<\'OPENORBIS_BASH_PROFILE\'\n'
    '# openorbis-drm-wait-fix\n'
    'if [[ -z "${DISPLAY:-}" ]] && [[ "$(tty)" == "/dev/tty1" ]]; then\n'
    '  sudo plymouth quit --retain-splash >/dev/null 2>&1 || true\n'
    '  if ! grep -qw nomodeset /proc/cmdline 2>/dev/null; then\n'
    '    _ps4os_i=0\n'
    '    while [[ $_ps4os_i -lt 30 && ! -e /dev/dri/card0 ]]; do\n'
    '      sleep 0.2\n'
    '      _ps4os_i=$((_ps4os_i + 1))\n'
    '    done\n'
    '    udevadm settle -t 3 >/dev/null 2>&1 || true\n'
    '  fi\n'
    '  exec startx /usr/local/bin/openps4-session -- -keeptty >/tmp/ps4os-xorg.log 2>&1\n'
    'fi\n'
    'OPENORBIS_BASH_PROFILE\n'
    '  chmod 0644 "$bp" 2>/dev/null || true\n'
    'fi\n'
    'drv="$root/usr/local/sbin/openorbis-drivers"\n'
    'if [ -f "$drv" ] && ! grep -q "openorbis-legacy-nv-fix" "$drv"; then\n'
    '  awk \'{ print; if ($0 == "    if \\"[10de:\\" in low or \\"nvidia\\" in low:") {\n'
    '    print "        # openorbis-legacy-nv-fix: Tesla (GT 210), Fermi, Kepler (< 0x1340) use open-source Nouveau"\n'
    '    print "        _nv_m = re.search(r\\"10de:([0-9a-f]{4})\\", low)"\n'
    '    print "        if _nv_m and int(_nv_m.group(1), 16) < 0x1340:"\n'
    '    print "            add_installed(\\"NVIDIA Legacy Open-Source Nouveau Driver\\", dev_name)"\n'
    '    print "            continue"\n'
    '  } }\' "$drv" >"$drv.tmp" && mv -f "$drv.tmp" "$drv" && chmod 0755 "$drv" || rm -f "$drv.tmp"\n'
    'fi\n'
)
hook = hook.replace(marker, fix_block + report_block + marker, 1)
hook = hook.replace("Description=Mirror OpenOrbis guest display 2 to display 1",
                    "Description=OpenOrbis universal display manager")
b.INITRAMFS_HOOK = hook
b.patch_initrd = patch_initrd
b.patched_grub_config = grub_config

if __name__ == "__main__":
    try:
        b.main()
    except Exception:
        b.TEMP.unlink(missing_ok=True)
        raise
