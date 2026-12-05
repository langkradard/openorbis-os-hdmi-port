from __future__ import annotations

import hashlib
import gzip
import json
import os
import shutil
import struct
import zlib
from pathlib import Path


WORK = Path(__file__).resolve().parent
SOURCE = WORK / "OpenOrbis-OS-HDMI-Fixed.iso"
OUTPUT = WORK / "OpenOrbis-OS-HDMI-Graphics-Boot-Fix-v3.iso"
TEMP = WORK / "OpenOrbis-OS-HDMI-Graphics-Boot-Fix-v3.iso.tmp"
EXPECTED_SOURCE_SHA256 = "f060c9cb0ed844e241f81ed11ec8e45ce977fdf86468c27a4bc3a7e062896e2b"
ISO_BLOCK = 2048
DISK_SECTOR = 512


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def both_endian32(value: int) -> bytes:
    return struct.pack("<I", value) + struct.pack(">I", value)


def iso_dir_records(stream, extent: int, size: int):
    stream.seek(extent * ISO_BLOCK)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f"Directory extent {extent} is truncated")
    rows = []
    pos = 0
    while pos < len(data):
        record_length = data[pos]
        if record_length == 0:
            pos = ((pos // ISO_BLOCK) + 1) * ISO_BLOCK
            continue
        record = data[pos : pos + record_length]
        if record_length < 34 or len(record) != record_length:
            raise ValueError(f"Invalid ISO directory record at {extent}:{pos}")
        name_len = record[32]
        name_raw = record[33 : 33 + name_len]
        name = "CURRENT" if name_raw == b"\x00" else "PARENT" if name_raw == b"\x01" else name_raw.decode("ascii")
        extent_le = struct.unpack_from("<I", record, 2)[0]
        extent_be = struct.unpack_from(">I", record, 6)[0]
        size_le = struct.unpack_from("<I", record, 10)[0]
        size_be = struct.unpack_from(">I", record, 14)[0]
        if extent_le != extent_be or size_le != size_be:
            raise ValueError(f"ISO both-endian field mismatch in {name}")
        rows.append(
            {
                "name": name,
                "extent": extent_le,
                "size": size_le,
                "flags": record[25],
                "record_offset": extent * ISO_BLOCK + pos,
            }
        )
        pos += record_length
    return rows


def newc_entry(name: str, mode: int, data: bytes = b"", ino: int = 1, nlink: int = 1) -> bytes:
    name_bytes = name.encode("utf-8") + b"\x00"
    values = [ino, mode, 0, 0, nlink, 0, len(data), 0, 0, 0, 0, len(name_bytes), 0]
    header = b"070701" + b"".join(f"{value:08x}".encode("ascii") for value in values)
    blob = header + name_bytes
    blob += b"\x00" * ((-len(blob)) % 4)
    blob += data
    blob += b"\x00" * ((-len(blob)) % 4)
    return blob


MIRROR_SCRIPT = r'''#!/bin/bash
set -u
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-${HOME:-/home/openps4}/.Xauthority}"

last_message=""
log_once() {
    if [[ "$1" != "$last_message" ]]; then
        logger -t openorbis-video-mirror -- "$1" 2>/dev/null || true
        last_message="$1"
    fi
}

while true; do
    if ! command -v xrandr >/dev/null 2>&1; then
        log_once "xrandr is unavailable; will retry"
        sleep 5
        continue
    fi

    query="$(xrandr --query 2>/dev/null)" || {
        log_once "X display is not ready; waiting for ${DISPLAY}"
        sleep 5
        continue
    }

    mapfile -t connected < <(awk '$2 == "connected" { print $1 }' <<<"$query")
    if (( ${#connected[@]} < 2 )); then
        log_once "Waiting for two connected VirtualBox display outputs"
        sleep 5
        continue
    fi

    primary="$(awk '
        $2 == "connected" {
            if (first == "") first = $1
            for (i = 3; i <= NF; i++) if ($i == "primary") chosen = $1
        }
        END { if (chosen != "") print chosen; else print first }
    ' <<<"$query")"

    secondary=""
    for output in "${connected[@]}"; do
        if [[ "$output" != "$primary" ]]; then
            secondary="$output"
            break
        fi
    done
    if [[ -z "$primary" || -z "$secondary" ]]; then
        log_once "Could not identify primary and secondary display outputs"
        sleep 5
        continue
    fi

    modes_for() {
        awk -v wanted="$1" '
            $1 == wanted && $2 == "connected" { active = 1; next }
            active && ($2 == "connected" || $2 == "disconnected") { exit }
            active && $1 ~ /^[0-9]+x[0-9]+$/ { print $1 }
        ' <<<"$query"
    }
    current_mode_for() {
        awk -v wanted="$1" '
            $1 == wanted && $2 == "connected" {
                for (i = 3; i <= NF; i++) {
                    if ($i ~ /^[0-9]+x[0-9]+[+-][0-9]+[+-][0-9]+$/) {
                        mode = $i
                        sub(/[+-][0-9]+[+-][0-9]+$/, "", mode)
                        print mode
                        exit
                    }
                }
            }
        ' <<<"$query"
    }
    mode_is_supported() {
        modes_for "$1" | grep -Fxq -- "$2"
    }

    candidates=()
    current="$(current_mode_for "$primary")"
    [[ -n "$current" ]] && candidates+=("$current")
    candidates+=(1920x1080 1600x900 1366x768 1280x720 1280x800 1152x864 1024x768 800x600 640x480)
    while IFS= read -r mode; do
        [[ -n "$mode" ]] && candidates+=("$mode")
    done < <(modes_for "$primary")

    selected=""
    seen="|"
    for mode in "${candidates[@]}"; do
        [[ "$seen" == *"|$mode|"* ]] && continue
        seen+="$mode|"
        if mode_is_supported "$primary" "$mode" && mode_is_supported "$secondary" "$mode"; then
            selected="$mode"
            break
        fi
    done

    if [[ -z "$selected" ]]; then
        log_once "No shared display mode for ${primary} and ${secondary}"
        sleep 5
        continue
    fi

    output_has_geometry() {
        local output="$1" wanted="$2" require_primary="$3"
        awk -v output="$output" -v wanted="$wanted" -v require_primary="$require_primary" '
            $1 == output && $2 == "connected" {
                for (i = 3; i <= NF; i++) {
                    if ($i == wanted) geometry = 1
                    if ($i == "primary") primary = 1
                }
            }
            END { exit !(geometry && (require_primary != "yes" || primary)) }
        ' <<<"$query"
    }

    if output_has_geometry "$primary" "${selected}+0+0" yes &&
       output_has_geometry "$secondary" "${selected}+0+0" no; then
        last_message=""
    else
        if xrandr --output "$primary" --mode "$selected" --primary \
                 --output "$secondary" --mode "$selected" --same-as "$primary" >/dev/null 2>&1; then
            log_once "Mirroring ${secondary} to ${primary} at ${selected}"
        else
            log_once "xrandr could not mirror ${secondary} to ${primary}; will retry"
        fi
    fi
    sleep 5
done
'''


BROWSER_REGEX_PATCH = r'''# openorbis-browser-proxy-regex-fix
import os as _or_os
import re as _or_re
import sys as _or_sys

if _or_os.path.basename(_or_sys.argv[0]) == "openps4d" and not getattr(_or_re.sub, "_openorbis_literal_x_fix", False):
    _or_original_re_sub = _or_re.sub

    def _or_escape_bad_x(value, *, replacement):
        if not isinstance(value, str):
            return value
        out = []
        index = 0
        while index < len(value):
            if value[index] != "\\":
                out.append(value[index])
                index += 1
                continue
            end = index
            while end < len(value) and value[end] == "\\":
                end += 1
            slashes = end - index
            if end < len(value) and value[end] == "x" and slashes % 2:
                valid_hex_escape = end + 2 < len(value) and all(char in "0123456789abcdefABCDEF" for char in value[end + 1:end + 3])
                out.append("\\" * (slashes + 1 if replacement or not valid_hex_escape else slashes))
                out.append("x")
                index = end + 1
            else:
                out.append("\\" * slashes)
                index = end
        return "".join(out)

    def _or_browser_proxy_safe_sub(pattern, repl, string, count=0, flags=0):
        try:
            return _or_original_re_sub(pattern, repl, string, count, flags)
        except _or_re.error as error:
            if "escape \\x" not in str(error):
                raise
            frame = _or_sys._getframe(1)
            in_browser_proxy = False
            while frame is not None:
                if frame.f_code.co_name in {"browser_proxy_handler", "_rewrite_refresh"}:
                    in_browser_proxy = True
                    break
                frame = frame.f_back
            if not in_browser_proxy:
                raise
            safe_pattern = _or_escape_bad_x(pattern, replacement=False)
            safe_repl = _or_escape_bad_x(repl, replacement=True)
            if safe_pattern == pattern and safe_repl == repl:
                raise
            try:
                return _or_original_re_sub(safe_pattern, safe_repl, string, count, flags)
            except _or_re.error:
                raise error

    _or_browser_proxy_safe_sub._openorbis_literal_x_fix = True
    _or_re.sub = _or_browser_proxy_safe_sub
'''


INITRAMFS_HOOK = r'''#!/bin/sh
# Runs from initramfs live-bottom after the live root is mounted at /root.
set -u
echo "[OpenOrbis mirror] live-bottom hook started" >/dev/console 2>/dev/null || true
root="${rootmnt:-/root}"
systemd_dir="$root/etc/systemd/system"
wants_dir="$systemd_dir/multi-user.target.wants"

mkdir -p "$root/usr/local/bin" "$wants_dir" 2>/dev/null || exit 0
cat >"$root/usr/local/bin/openorbis-video-mirror" <<'OPENORBIS_MIRROR_SCRIPT'
'''+MIRROR_SCRIPT+'''OPENORBIS_MIRROR_SCRIPT
chmod 0755 "$root/usr/local/bin/openorbis-video-mirror" 2>/dev/null || exit 0

cat >"$systemd_dir/openorbis-video-mirror.service" <<'OPENORBIS_MIRROR_UNIT'
[Unit]
Description=Mirror OpenOrbis guest display 2 to display 1
After=systemd-user-sessions.service

[Service]
Type=simple
User=openps4
Environment=HOME=/home/openps4
Environment=DISPLAY=:0
Environment=XAUTHORITY=/home/openps4/.Xauthority
ExecStart=/usr/local/bin/openorbis-video-mirror
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
OPENORBIS_MIRROR_UNIT
chmod 0644 "$systemd_dir/openorbis-video-mirror.service" 2>/dev/null || exit 0
ln -sfn ../openorbis-video-mirror.service "$wants_dir/openorbis-video-mirror.service" 2>/dev/null || true
echo "[OpenOrbis mirror] service installed; continuing boot" >/dev/console 2>/dev/null || true
css_file="$root/opt/ps4os/shell/system-apps.css"
if [ -f "$css_file" ] && ! grep -q 'openorbis-interface-list-background-fix' "$css_file"; then
cat >>"$css_file" <<'OPENORBIS_SETTINGS_CSS'

/* openorbis-interface-list-background-fix */
.interfaceListPage:not([hidden]) {
  background: linear-gradient(180deg, rgba(2, 18, 66, .94), rgba(2, 24, 86, .88)) !important;
}
#stage:has(.interfaceListPage:not([hidden])) #clock,
#stage:has(.interfaceListPage:not([hidden])) #profileBadge,
#stage:has(.interfaceListPage:not([hidden])) #functionPreview,
#stage:has(.interfaceListPage:not([hidden])) #functions,
#stage:has(.interfaceListPage:not([hidden])) #functionLabel,
#stage:has(.interfaceListPage:not([hidden])) #games {
  visibility: hidden !important;
}
OPENORBIS_SETTINGS_CSS
fi
echo "[OpenOrbis mirror] settings UI background fix installed" >/dev/console 2>/dev/null || true
shell_file="$root/opt/ps4os/shell/shell.js"
if [ -f "$shell_file" ] && ! grep -q 'openorbis-network-keyboard-focus' "$shell_file"; then
cat >>"$shell_file" <<'OPENORBIS_NETWORK_FOCUS'
;/* openorbis-network-keyboard-focus */
window.addEventListener('ps4os-open-network-settings', function () {
  let framesLeft = 180;
  function focusNetworkSettings() {
    const settings = window.shell?.interfaces?.settings;
    if (settings?.active && settings.page === 'native:Network/data/network_select_connection.xml#id_select_connection_method' && settings.element && !settings.element.hidden) {
      settings.element.tabIndex = -1;
      settings.element.focus({preventScroll: true});
      return;
    }
    if (framesLeft-- > 0) requestAnimationFrame(focusNetworkSettings);
  }
  requestAnimationFrame(focusNetworkSettings);
});
OPENORBIS_NETWORK_FOCUS
fi
echo "[OpenOrbis mirror] network settings keyboard focus fix installed" >/dev/console 2>/dev/null || true
python_patch="$root/etc/python3.13/sitecustomize.py"
if [ -f "$python_patch" ] && ! grep -q 'openorbis-browser-proxy-regex-fix' "$python_patch"; then
cat >>"$python_patch" <<'OPENORBIS_BROWSER_REGEX_PATCH'
'''+BROWSER_REGEX_PATCH+'''OPENORBIS_BROWSER_REGEX_PATCH
fi
echo "[OpenOrbis mirror] browser proxy regex compatibility fix installed" >/dev/console 2>/dev/null || true
exit 0
'''


def make_overlay() -> bytes:
    directory_mode = 0o040755
    file_mode = 0o100755
    archive = bytearray()
    archive += newc_entry("scripts/live-bottom", directory_mode, ino=0x4F4D0001, nlink=2)
    archive += newc_entry(
        "scripts/live-bottom/ORDER",
        0o100644,
        b'/scripts/live-bottom/99-openorbis-video-mirror "$@"\n',
        ino=0x4F4D0002,
    )
    archive += newc_entry(
        "scripts/live-bottom/99-openorbis-video-mirror",
        file_mode,
        INITRAMFS_HOOK.encode("utf-8"),
        ino=0x4F4D0003,
    )
    archive += newc_entry("TRAILER!!!", 0, ino=0, nlink=1)
    return bytes(archive)


def patched_grub_config() -> bytes:
    return b'''insmod all_video
insmod font
insmod gfxterm
set gfxmode=1280x720,1024x768,auto
set gfxpayload=keep
terminal_output gfxterm console
set timeout=12
set timeout_style=menu
set default=0
set liveargs="boot=live components noprompt noeject loglevel=7 systemd.show_status=1 rd.systemd.show_status=true rd.udev.log_level=info plymouth.enable=0"

menuentry "Intel graphics (disable Nouveau)" {
    linux /live/vmlinuz $liveargs i915.enable_psr=0 module_blacklist=nouveau
    initrd /live/initrd
}
menuentry "Safe HDMI framebuffer (disable Nouveau)" {
    linux /live/vmlinuz $liveargs nomodeset module_blacklist=nouveau
    initrd /live/initrd
}
menuentry "HDMI 720p forced (disable Nouveau)" {
    linux /live/vmlinuz $liveargs video=HDMI-A-1:1280x720@60e i915.enable_psr=0 module_blacklist=nouveau
    initrd /live/initrd
}
menuentry "Original NVIDIA/Nouveau graphics (fallback)" {
    linux /live/vmlinuz $liveargs i915.enable_psr=0
    initrd /live/initrd
}
menuentry "NVIDIA diagnostic (disable Intel VT-d)" {
    linux /live/vmlinuz $liveargs i915.enable_psr=0 intel_iommu=off
    initrd /live/initrd
}
'''


def cpio_entries(blob: bytes):
    pos = 0
    found = {}
    while pos + 110 <= len(blob) and blob[pos : pos + 6] == b"070701":
        fields = [int(blob[pos + 6 + i * 8 : pos + 14 + i * 8], 16) for i in range(13)]
        mode, file_size, name_size = fields[1], fields[6], fields[11]
        name_start = pos + 110
        name_end = name_start + name_size
        name = blob[name_start : name_end - 1].decode("utf-8")
        data_start = (name_end + 3) & ~3
        data_end = data_start + file_size
        found[name] = (mode, blob[data_start:data_end])
        pos = (data_end + 3) & ~3
        if name == "TRAILER!!!":
            return found, pos
    raise ValueError("Could not parse the complete newc overlay")


def cpio_trailer_header(blob: bytes) -> int:
    pos = 0
    while pos + 110 <= len(blob) and blob[pos : pos + 6] == b"070701":
        fields = [int(blob[pos + 6 + i * 8 : pos + 14 + i * 8], 16) for i in range(13)]
        file_size, name_size = fields[6], fields[11]
        name_start = pos + 110
        name_end = name_start + name_size
        name = blob[name_start : name_end - 1].decode("utf-8")
        data_end = ((name_end + 3) & ~3) + file_size
        if name == "TRAILER!!!":
            return pos
        pos = (data_end + 3) & ~3
    raise ValueError("Could not find the newc TRAILER!!! record")


def patch_initrd(original: bytes, hook_archive: bytes) -> tuple[bytes, int, int]:
    _, early_archive_end = cpio_entries(original)
    compressed_offset = (early_archive_end + 511) & ~511
    if original[compressed_offset : compressed_offset + 2] != b"\x1f\x8b":
        raise ValueError("Could not locate the gzip-compressed main initramfs archive")

    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    main_archive = decompressor.decompress(original[compressed_offset:])
    if not decompressor.eof:
        raise ValueError("The main initramfs gzip stream is incomplete")
    suffix = decompressor.unused_data
    if any(suffix):
        raise ValueError("Unexpected non-padding data follows the main initramfs gzip stream")

    main_entries, main_archive_end = cpio_entries(main_archive)
    if any(main_archive[main_archive_end:]):
        raise ValueError("Unexpected non-padding data follows the main newc archive")
    hook_entries, _ = cpio_entries(hook_archive)
    duplicate_names = set(main_entries).intersection(hook_entries) - {"TRAILER!!!"}
    if duplicate_names:
        raise ValueError(f"Initramfs hook paths already exist in the base archive: {sorted(duplicate_names)}")

    main_trailer = cpio_trailer_header(main_archive)
    hook_trailer = cpio_trailer_header(hook_archive)
    patched_archive = (
        main_archive[:main_trailer]
        + hook_archive[:hook_trailer]
        + main_archive[main_trailer:]
    )
    compressed_archive = gzip.compress(patched_archive, compresslevel=9, mtime=0)
    patched_initrd = original[:compressed_offset] + compressed_archive + suffix

    verify = zlib.decompressobj(16 + zlib.MAX_WBITS)
    roundtrip = verify.decompress(patched_initrd[compressed_offset:])
    if not verify.eof or verify.unused_data != suffix or roundtrip != patched_archive:
        raise ValueError("Repacked initramfs failed gzip round-trip validation")
    verified_entries, verified_end = cpio_entries(roundtrip)
    if any(roundtrip[verified_end:]) or not set(hook_entries).issubset(verified_entries):
        raise ValueError("Patched files are not present in the repacked main initramfs archive")
    return patched_initrd, compressed_offset, len(patched_archive)


def gpt_header(sector: bytes):
    if sector[:8] != b"EFI PART":
        raise ValueError("Missing GPT header signature")
    fields = struct.unpack_from("<IIIIQQQQ16sQIII", sector, 8)
    return {
        "revision": fields[0],
        "header_size": fields[1],
        "header_crc": fields[2],
        "current_lba": fields[4],
        "backup_lba": fields[5],
        "first_usable": fields[6],
        "last_usable": fields[7],
        "disk_guid": fields[8],
        "array_lba": fields[9],
        "entry_count": fields[10],
        "entry_size": fields[11],
        "array_crc": fields[12],
    }


def validate_gpt_header(sector: bytes):
    header = gpt_header(sector)
    raw = bytearray(sector[: header["header_size"]])
    struct.pack_into("<I", raw, 16, 0)
    if zlib.crc32(raw) & 0xFFFFFFFF != header["header_crc"]:
        raise ValueError("GPT header CRC mismatch")
    return header


def write_gpt_header(stream, lba: int, *, current: int, backup: int, first_usable: int, last_usable: int, array_lba: int, entry_count: int, entry_size: int, array_crc: int, disk_guid: bytes):
    header = bytearray(DISK_SECTOR)
    header[:8] = b"EFI PART"
    struct.pack_into("<IIIIQQQQ16sQIII", header, 8,
        0x00010000, 92, 0, 0, current, backup, first_usable, last_usable,
        disk_guid, array_lba, entry_count, entry_size, array_crc)
    struct.pack_into("<I", header, 16, zlib.crc32(header[:92]) & 0xFFFFFFFF)
    stream.seek(lba * DISK_SECTOR)
    stream.write(header)


def main() -> None:
    if not SOURCE.is_file():
        raise FileNotFoundError(SOURCE)
    if sha256_file(SOURCE) != EXPECTED_SOURCE_SHA256:
        raise ValueError("Source ISO hash does not match the inspected HDMI-Fixed ISO")
    if OUTPUT.exists() or TEMP.exists():
        raise FileExistsError("Output or temporary ISO already exists; refusing to overwrite it")

    source_size = SOURCE.stat().st_size
    if source_size % ISO_BLOCK:
        raise ValueError("Source ISO is not aligned to 2048-byte blocks")
    old_blocks = source_size // ISO_BLOCK

    with SOURCE.open("rb") as source:
        source.seek(16 * ISO_BLOCK)
        pvd = source.read(ISO_BLOCK)
        if pvd[1:6] != b"CD001" or pvd[0] != 1:
            raise ValueError("Primary Volume Descriptor is invalid")
        if struct.unpack_from("<I", pvd, 80)[0] != old_blocks or struct.unpack_from(">I", pvd, 84)[0] != old_blocks:
            raise ValueError("ISO volume-space size is inconsistent")
        root_record = pvd[156:190]
        root_extent = struct.unpack_from("<I", root_record, 2)[0]
        root_size = struct.unpack_from("<I", root_record, 10)[0]
        root_rows = iso_dir_records(source, root_extent, root_size)
        live = next(row for row in root_rows if row["name"] == "LIVE" and row["flags"] & 2)
        live_rows = iso_dir_records(source, live["extent"], live["size"])
        initrd = next(row for row in live_rows if row["name"] == "INITRD.;1")
        kernel = next(row for row in live_rows if row["name"] == "VMLINUZ.;1")
        boot = next(row for row in root_rows if row["name"] == "BOOT" and row["flags"] & 2)
        boot_rows = iso_dir_records(source, boot["extent"], boot["size"])
        grub_dir = next(row for row in boot_rows if row["name"] == "GRUB" and row["flags"] & 2)
        grub_rows = iso_dir_records(source, grub_dir["extent"], grub_dir["size"])
        grub_cfg = next(row for row in grub_rows if row["name"] == "GRUB.CFG;1")
        source.seek(grub_cfg["extent"] * ISO_BLOCK)
        original_grub_config = source.read(grub_cfg["size"])
        source.seek(initrd["extent"] * ISO_BLOCK)
        original_initrd = source.read(initrd["size"])
        source.seek(kernel["extent"] * ISO_BLOCK)
        original_kernel = source.read(kernel["size"])
        if (
            len(original_grub_config) != grub_cfg["size"]
            or len(original_initrd) != initrd["size"]
            or len(original_kernel) != kernel["size"]
        ):
            raise ValueError("GRUB.CFG, INITRD, or VMLINUZ extent is truncated")

        source.seek(17 * ISO_BLOCK)
        boot_record = source.read(ISO_BLOCK)
        if boot_record[0] != 0 or boot_record[1:6] != b"CD001" or boot_record[7:30] != b"EL TORITO SPECIFICATION":
            raise ValueError("El Torito boot record was not found at sector 17")
        catalog_lba = struct.unpack_from("<I", boot_record, 71)[0]
        source.seek(catalog_lba * ISO_BLOCK)
        catalog = source.read(ISO_BLOCK)
        validation = catalog[:32]
        if validation[30:32] != b"\x55\xaa" or sum(struct.unpack("<16H", validation)) & 0xFFFF:
            raise ValueError("El Torito boot catalog validation entry is invalid")

        source.seek(DISK_SECTOR)
        primary_header_bytes = source.read(DISK_SECTOR)
        primary_gpt = validate_gpt_header(primary_header_bytes)
        if primary_gpt["current_lba"] != 1 or primary_gpt["backup_lba"] != old_blocks * 4 - 1:
            raise ValueError("Unexpected hybrid GPT layout")
        source.seek(primary_gpt["array_lba"] * DISK_SECTOR)
        entry_array = bytearray(source.read(primary_gpt["entry_count"] * primary_gpt["entry_size"]))
        if zlib.crc32(entry_array) & 0xFFFFFFFF != primary_gpt["array_crc"]:
            raise ValueError("Primary GPT partition array CRC mismatch")
        source.seek(primary_gpt["backup_lba"] * DISK_SECTOR)
        backup_gpt = validate_gpt_header(source.read(DISK_SECTOR))
        if backup_gpt["current_lba"] != primary_gpt["backup_lba"] or backup_gpt["backup_lba"] != 1:
            raise ValueError("Backup GPT header does not match the primary header")

    overlay = make_overlay()
    parsed_overlay, parsed_bytes = cpio_entries(overlay)
    hook_name = "scripts/live-bottom/99-openorbis-video-mirror"
    order_name = "scripts/live-bottom/ORDER"
    if hook_name not in parsed_overlay or not (parsed_overlay[hook_name][0] & 0o111):
        raise ValueError("Initramfs hook is missing or not executable")
    if parsed_overlay.get(order_name, (0, b""))[1] != b'/scripts/live-bottom/99-openorbis-video-mirror "$@"\n':
        raise ValueError("Initramfs live-bottom ORDER entry is missing or incorrect")
    if b"openorbis-network-keyboard-focus" not in parsed_overlay[hook_name][1]:
        raise ValueError("Network keyboard focus fix is missing from the initramfs hook")
    if b"openorbis-browser-proxy-regex-fix" not in parsed_overlay[hook_name][1]:
        raise ValueError("Browser proxy regex compatibility fix is missing from the initramfs hook")
    new_initrd, initramfs_compressed_offset, main_cpio_bytes = patch_initrd(original_initrd, overlay)
    if not new_initrd.startswith(original_initrd[:initramfs_compressed_offset]):
        raise ValueError("Repacking changed the early microcode CPIO archive")
    if initrd["extent"] * ISO_BLOCK + len(new_initrd) > old_blocks * ISO_BLOCK:
        raise ValueError("Repacked initramfs would overlap the relocated kernel extent")

    new_grub_config = patched_grub_config()
    if len(new_grub_config) > ISO_BLOCK:
        raise ValueError("Patched GRUB configuration exceeds its allocated ISO block")
    if b"module_blacklist=nouveau" not in new_grub_config or b"intel_iommu=off" not in new_grub_config:
        raise ValueError("Graphics recovery entries are missing from the patched GRUB configuration")

    kernel_blocks = (len(original_kernel) + ISO_BLOCK - 1) // ISO_BLOCK
    partition4_old_start = struct.unpack_from("<Q", entry_array, 3 * primary_gpt["entry_size"] + 32)[0]
    partition4_old_end = struct.unpack_from("<Q", entry_array, 3 * primary_gpt["entry_size"] + 40)[0]
    if partition4_old_end - partition4_old_start + 1 != 600:
        raise ValueError("Unexpected trailing EFI partition size in hybrid GPT")
    partition4_iso_blocks = 600 * DISK_SECTOR // ISO_BLOCK
    trailing_gpt_iso_blocks = 48 * DISK_SECTOR // ISO_BLOCK
    new_blocks = old_blocks + kernel_blocks + partition4_iso_blocks + trailing_gpt_iso_blocks
    new_last_lba = new_blocks * ISO_BLOCK // DISK_SECTOR - 1
    partition4_new_start = (old_blocks + kernel_blocks) * ISO_BLOCK // DISK_SECTOR
    partition4_new_end = partition4_new_start + 599
    last_usable = new_last_lba - 45
    if partition4_new_end != new_last_lba - 48:
        raise ValueError("New EFI partition is not aligned with the GPT tail")

    # Grow the large ISO/HFS hybrid partition through the relocated kernel.
    entry_size = primary_gpt["entry_size"]
    if primary_gpt["entry_count"] < 4 or entry_size != 128:
        raise ValueError("Unexpected GPT partition entry format")
    struct.pack_into("<Q", entry_array, 2 * entry_size + 40, partition4_new_start - 1)
    struct.pack_into("<Q", entry_array, 3 * entry_size + 32, partition4_new_start)
    struct.pack_into("<Q", entry_array, 3 * entry_size + 40, partition4_new_end)
    array_crc = zlib.crc32(entry_array) & 0xFFFFFFFF
    new_initrd_size = len(new_initrd)

    # The hybrid image contains a 600-sector trailing EFI partition. Move its
    # bytes behind the relocated kernel so the backup GPT can remain at EOF.
    partition4_old_data = bytearray()
    with SOURCE.open("rb") as source:
        source.seek(partition4_old_start * DISK_SECTOR)
        partition4_old_data = source.read(600 * DISK_SECTOR)
    if len(partition4_old_data) != 600 * DISK_SECTOR:
        raise ValueError("Trailing EFI partition data is truncated")

    shutil.copyfile(SOURCE, TEMP)
    with TEMP.open("r+b") as target:
        # Update ISO9660 primary volume space size, preserving both-endian form.
        target.seek(16 * ISO_BLOCK + 80)
        target.write(both_endian32(new_blocks))

        # Update the live directory records (both-endian ISO9660 fields).
        target.seek(initrd["record_offset"] + 10)
        target.write(both_endian32(new_initrd_size))
        target.seek(kernel["record_offset"] + 2)
        target.write(both_endian32(old_blocks))
        target.seek(grub_cfg["record_offset"] + 10)
        target.write(both_endian32(len(new_grub_config)))

        # Replace GRUB's allocated config block with selectable graphics paths.
        target.seek(grub_cfg["extent"] * ISO_BLOCK)
        target.write(new_grub_config)

        # Append the initramfs hook immediately after the original initramfs.
        target.seek(initrd["extent"] * ISO_BLOCK)
        target.write(new_initrd)

        # The old kernel's directory record now points at this appended copy.
        target.seek(old_blocks * ISO_BLOCK)
        target.write(original_kernel)
        target.write(b"\x00" * (kernel_blocks * ISO_BLOCK - len(original_kernel)))
        target.write(partition4_old_data)
        target.write(b"\x00" * (trailing_gpt_iso_blocks * ISO_BLOCK))

        # Update the protective MBR size so the hybrid image remains whole.
        target.seek(446 + 12)
        target.write(struct.pack("<I", new_last_lba))

        # Relocate the GPT partition array and backup header to the new end.
        old_last_lba = old_blocks * ISO_BLOCK // DISK_SECTOR - 1
        old_backup_array_lba = old_last_lba - 44
        target.seek(old_backup_array_lba * DISK_SECTOR)
        target.write(b"\x00" * (45 * DISK_SECTOR))

        target.seek(primary_gpt["array_lba"] * DISK_SECTOR)
        target.write(entry_array)
        backup_array_lba = new_last_lba - 44
        target.seek(backup_array_lba * DISK_SECTOR)
        target.write(entry_array)
        write_gpt_header(
            target,
            1,
            current=1,
            backup=new_last_lba,
            first_usable=primary_gpt["first_usable"],
            last_usable=last_usable,
            array_lba=primary_gpt["array_lba"],
            entry_count=primary_gpt["entry_count"],
            entry_size=entry_size,
            array_crc=array_crc,
            disk_guid=primary_gpt["disk_guid"],
        )
        write_gpt_header(
            target,
            new_last_lba,
            current=new_last_lba,
            backup=1,
            first_usable=primary_gpt["first_usable"],
            last_usable=last_usable,
            array_lba=backup_array_lba,
            entry_count=primary_gpt["entry_count"],
            entry_size=entry_size,
            array_crc=array_crc,
            disk_guid=primary_gpt["disk_guid"],
        )
        target.truncate(new_blocks * ISO_BLOCK)
        target.flush()
        os.fsync(target.fileno())

    # Validate all modified structures by reading the finished image back.
    with TEMP.open("rb") as result:
        if TEMP.stat().st_size != new_blocks * ISO_BLOCK:
            raise ValueError("Output length does not match the new ISO block count")
        result.seek(16 * ISO_BLOCK)
        new_pvd = result.read(ISO_BLOCK)
        if struct.unpack_from("<I", new_pvd, 80)[0] != new_blocks or struct.unpack_from(">I", new_pvd, 84)[0] != new_blocks:
            raise ValueError("Updated ISO volume-space size failed read-back validation")
        result.seek(initrd["extent"] * ISO_BLOCK)
        readback_initrd = result.read(len(new_initrd))
        if readback_initrd != new_initrd:
            raise ValueError("Updated initramfs failed read-back validation")
        result.seek(grub_cfg["extent"] * ISO_BLOCK)
        if result.read(len(new_grub_config)) != new_grub_config:
            raise ValueError("Updated GRUB configuration failed read-back validation")
        result.seek(grub_cfg["record_offset"] + 10)
        if result.read(8) != both_endian32(len(new_grub_config)):
            raise ValueError("Updated GRUB configuration directory size failed validation")
        readback_main = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(
            readback_initrd[initramfs_compressed_offset:]
        )
        readback_entries, readback_end = cpio_entries(readback_main)
        if any(readback_main[readback_end:]) or not set(parsed_overlay).issubset(readback_entries):
            raise ValueError("Live-bottom hook is not present in the booted main CPIO archive")
        if readback_entries[order_name][1] != b'/scripts/live-bottom/99-openorbis-video-mirror "$@"\n':
            raise ValueError("Live-bottom hook registration failed read-back validation")
        result.seek(old_blocks * ISO_BLOCK)
        if result.read(len(original_kernel)) != original_kernel:
            raise ValueError("Relocated kernel failed exact-byte validation")
        result.seek(partition4_new_start * DISK_SECTOR)
        if result.read(600 * DISK_SECTOR) != partition4_old_data:
            raise ValueError("Relocated EFI partition failed exact-byte validation")
        result.seek(446 + 12)
        if struct.unpack("<I", result.read(4))[0] != new_last_lba:
            raise ValueError("Protective MBR length failed validation")
        result.seek(DISK_SECTOR)
        primary_check = validate_gpt_header(result.read(DISK_SECTOR))
        result.seek(new_last_lba * DISK_SECTOR)
        backup_check = validate_gpt_header(result.read(DISK_SECTOR))
        if primary_check["backup_lba"] != new_last_lba or backup_check["current_lba"] != new_last_lba:
            raise ValueError("Primary/backup GPT header locations do not match")
        if primary_check["last_usable"] != last_usable or backup_check["last_usable"] != last_usable:
            raise ValueError("GPT usable-LBA bounds do not match")
        result.seek(primary_check["array_lba"] * DISK_SECTOR)
        primary_array_check = result.read(primary_check["entry_count"] * primary_check["entry_size"])
        result.seek(backup_check["array_lba"] * DISK_SECTOR)
        backup_array_check = result.read(backup_check["entry_count"] * backup_check["entry_size"])
        if primary_array_check != entry_array or backup_array_check != entry_array:
            raise ValueError("Primary/backup GPT partition arrays differ")
        if zlib.crc32(primary_array_check) & 0xFFFFFFFF != primary_check["array_crc"]:
            raise ValueError("Updated GPT partition array CRC mismatch")
        if zlib.crc32(backup_array_check) & 0xFFFFFFFF != backup_check["array_crc"]:
            raise ValueError("Backup GPT partition array CRC mismatch")
        result.seek(17 * ISO_BLOCK)
        if result.read(ISO_BLOCK) != boot_record:
            raise ValueError("El Torito boot record changed")
        result.seek(catalog_lba * ISO_BLOCK)
        if result.read(ISO_BLOCK) != catalog:
            raise ValueError("El Torito boot catalog changed")

    os.replace(TEMP, OUTPUT)
    report = {
        "output": str(OUTPUT),
        "size_bytes": OUTPUT.stat().st_size,
        "iso_blocks_2048": new_blocks,
        "source_sha256": EXPECTED_SOURCE_SHA256,
        "output_sha256": sha256_file(OUTPUT),
        "initrd_original_bytes": len(original_initrd),
        "initrd_new_bytes": new_initrd_size,
        "grub_config_bytes": len(new_grub_config),
        "grub_boot_entries": [
            "Intel graphics (disable Nouveau)",
            "Safe HDMI framebuffer (disable Nouveau)",
            "HDMI 720p forced (disable Nouveau)",
            "Original NVIDIA/Nouveau graphics (fallback)",
            "NVIDIA diagnostic (disable Intel VT-d)",
        ],
        "initramfs_hook_bytes": len(INITRAMFS_HOOK.encode("utf-8")),
        "kernel_bytes": len(original_kernel),
        "kernel_new_iso_lba": old_blocks,
        "gpt_backup_lba": new_last_lba,
        "el_torito_catalog_lba": catalog_lba,
        "initramfs_hook_entries": sorted(parsed_overlay),
        "hook_archive_bytes": parsed_bytes,
        "main_initramfs_cpio_uncompressed_bytes": main_cpio_bytes,
        "main_initramfs_compressed_offset": initramfs_compressed_offset,
        "verification": "passed ISO9660, GRUB graphics recovery config, El Torito, repacked gzip initramfs CPIO with live-bottom registration, embedded keyboard/UI/browser fixes, relocated kernel, protective MBR, GPT headers/CRCs/arrays, and relocated EFI partition read-back checks",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        TEMP.unlink(missing_ok=True)
        raise
