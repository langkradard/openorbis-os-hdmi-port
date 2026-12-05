import ast
import fnmatch
import pathlib
import re
import struct
import zlib

import build_hdmi_mirror_iso as b
import build_universal_hdmi_iso as u

iso = pathlib.Path("OpenOrbis-OS-Universal-HDMI-v7.iso")
assert iso.is_file(), f"Missing {iso}"

with iso.open("rb") as f:
    f.seek(2877 * 2048)
    grub_raw = f.read(2048)
    grub_txt = grub_raw.rstrip(b"\x00").decode("utf-8")
    print(grub_txt[:360], "...\n")
    assert "Auto HDMI/GPU" in grub_txt
    assert "1280x720x32,1280x720,1024x768x32,1024x768,keep" in grub_txt
    assert "nomodeset" in grub_txt
    assert "module_blacklist=nouveau" in grub_txt
    first_entry = grub_txt.split("menuentry ", 2)[1]
    assert "nomodeset" not in first_entry, "Default GRUB entry must use Auto KMS, not nomodeset"

    f.seek(180550 + 10)
    sz = struct.unpack("<I", f.read(4))[0]
    f.seek(691874 * 2048)
    d = f.read(sz)

_, end = b.cpio_entries(d)
off = (end + 511) & ~511
m = zlib.decompressobj(31).decompress(d[off:])
ents, _ = u.parse_full(m)
e = {n: x for _, n, x in ents}

order_top = e["scripts/init-top/ORDER"].decode()
print(order_top)
assert order_top.splitlines()[0].startswith("/scripts/init-top/00-openorbis-gpu")

order_live = e["scripts/live-bottom/ORDER"]
print(order_live)
assert order_live == b'/scripts/live-bottom/99-openorbis-video-mirror "$@"\n'

gpu = e["scripts/init-top/00-openorbis-gpu"].decode()
assert "\r\n" not in gpu
assert "/run/modprobe.d/ps4os-gpu.conf" in gpu
assert "options nouveau runpm=0" in gpu
pat_m = re.search(r'case "\$dev" in\s+([^\n]+)\)\s+fw_nv=y', gpu)
assert pat_m, "PCI ID classifier missing in embedded 00-openorbis-gpu"
pats = [p.strip() for p in pat_m.group(1).split("|")]
for legacy_id in ("0x0a65", "0x0a60", "0x0a23", "0x065f", "0x128b", "0x1380", "0x174d", "0x174e"):
    assert not any(fnmatch.fnmatchcase(legacy_id, p) for p in pats), f"{legacy_id} wrongly blocked"
for fw_id in ("0x13c2", "0x1c03", "0x1f08", "0x2504", "0x2786"):
    assert any(fnmatch.fnmatchcase(fw_id, p) for p in pats), f"{fw_id} should be blocked"

hook = e["scripts/live-bottom/99-openorbis-video-mirror"].decode()
assert "\r\n" not in hook
assert "openorbis-drm-wait-fix" in hook
assert "openorbis-legacy-nv-fix" in hook

mirror_src = hook.split("<<'OPENORBIS_MIRROR_SCRIPT'\n", 1)[1].split("\nOPENORBIS_MIRROR_SCRIPT", 1)[0]
ast.parse(mirror_src)
assert "_wired_providers" in mirror_src
assert "pick_capped" in mirror_src
print("embedded mirror script parses OK, bytes", len(mirror_src))

fix_src = hook.split("<<'OPENORBIS_FIX_INSTALLED'\n", 1)[1].split("\nOPENORBIS_FIX_INSTALLED", 1)[0]
assert "/etc/default/grub.d/99-ps4os-hdmi.cfg" in fix_src
assert "/etc/grub.d/42_ps4os_hdmi" in fix_src
assert "/etc/initramfs-tools/scripts/init-top/00-openorbis-gpu" in fix_src
assert "openps4-install-disk.orig" in fix_src
assert "$MNT/usr/sbin/update-grub" in fix_src
assert 'chroot "$MNT" command' not in fix_src
assert "HAS_LEGACY_NV" in fix_src
assert "1280x720x32,1280x720,1024x768x32,1024x768,keep" in fix_src
print("embedded ps4os-fix-installed OK, bytes", len(fix_src))

wrapper_src = hook.split("<<'OPENORBIS_INSTALL_WRAPPER'\n", 1)[1].split("\nOPENORBIS_INSTALL_WRAPPER", 1)[0]
assert "/usr/local/sbin/openps4-install-disk.orig" in wrapper_src
assert "ps4os-fix-installed --from-installer" in wrapper_src
print("embedded openps4-install-disk wrapper OK, bytes", len(wrapper_src))

print("gpu conf copied to live root:", "ps4os-gpu.conf" in hook)
print("GPU script bytes:", len(gpu))
print("entries:", len(ents), "| hardlink entries:", sum(1 for fl, n, x in ents if fl[4] > 1))
print("ALL V7 ISO CHECKS PASSED")
