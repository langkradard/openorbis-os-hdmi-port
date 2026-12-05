#!/usr/bin/env bash
# ps4os-gpu-report: collect graphics diagnostics into one file you can send for analysis.
OUT="${1:-$HOME/ps4os-gpu-report.txt}"
{
  echo "=== date/kernel ==="; date; uname -a
  echo; echo "=== cmdline ==="; cat /proc/cmdline
  echo; echo "=== GPUs (lspci -nnk) ==="; lspci -nnk 2>/dev/null | grep -EA4 -i 'vga|3d|display'
  echo; echo "=== DRM / framebuffer devices ==="; ls -l /dev/dri /dev/fb* 2>&1; ls /sys/class/drm 2>&1
  for c in /sys/class/drm/card*-*; do [ -e "$c/status" ] && echo "$(basename "$c"): $(cat "$c/status")  $(head -n1 "$c/modes" 2>/dev/null)"; done
  echo; echo "=== loaded gpu modules ==="; lsmod | grep -Ei 'nouveau|i915|amdgpu|radeon|simpledrm|drm|nvidia|xe '
  echo; echo "=== modprobe overrides ==="; for f in /run/modprobe.d/ps4os-*.conf /etc/modprobe.d/ps4os-*.conf /etc/modprobe.d/blacklist-nouveau.conf; do [ -f "$f" ] && { echo "--- $f"; cat "$f"; }; done
  echo; echo "=== grub / post-install config ==="; [ -f /etc/default/grub.d/99-ps4os-hdmi.cfg ] && cat /etc/default/grub.d/99-ps4os-hdmi.cfg; [ -f /tmp/ps4os-fix-installed.log ] && { echo "--- /tmp/ps4os-fix-installed.log"; tail -n 60 /tmp/ps4os-fix-installed.log; }
  echo; echo "=== dmesg (gpu related) ==="; dmesg 2>/dev/null | grep -Ei 'drm|nouveau|i915|amdgpu|nvidia|simpledrm|efifb|vesafb|firmware|\[fb\]|GSP' | tail -n 150
  echo; echo "=== openorbis boot hooks ==="; dmesg 2>/dev/null | grep -i 'OpenOrbis'
  echo; echo "=== xrandr ==="; DISPLAY=:0 xrandr --listproviders 2>&1; DISPLAY=:0 xrandr --query 2>&1
  echo; echo "=== Xorg log (errors / drivers) ==="
  for f in /tmp/ps4os-xorg.log /var/log/Xorg.0.log "$HOME/.local/share/xorg/Xorg.0.log"; do
    [ -f "$f" ] && { echo "--- $f"; grep -E '\(EE\)|\(WW\)|Loading|driver|modeset|AIGLX|glamor' "$f" | tail -n 80; }
  done
  echo; echo "=== display services ==="; systemctl status openorbis-video-mirror --no-pager 2>&1 | tail -n 15
  journalctl -t openorbis-video-mirror --no-pager 2>/dev/null | tail -n 20
} > "$OUT" 2>&1
echo "Report saved to: $OUT"
