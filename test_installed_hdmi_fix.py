import pathlib
import re
import unittest

import build_hdmi_mirror_iso as b
import build_universal_hdmi_iso as u

WORK = pathlib.Path(__file__).resolve().parent
FIX_SH = WORK / "ps4os-fix-installed.sh"


class InstalledHdmiFixTests(unittest.TestCase):
    def setUp(self):
        self.fix_text = FIX_SH.read_text(encoding="utf-8")
        self.hook_text = b.INITRAMFS_HOOK
        self.gpu_text = u.GPU_SCRIPT

    def test_fix_script_writes_grub_d_override_that_survives_update_grub(self):
        self.assertIn("/etc/default/grub.d/99-ps4os-hdmi.cfg", self.fix_text)
        self.assertIn('GRUB_PRELOAD_MODULES="all_video"', self.fix_text)
        self.assertIn("GRUB_GFXMODE=auto", self.fix_text)
        self.assertIn("1280x720x32,1280x720,1024x768x32,1024x768,keep", self.fix_text)

    def test_fix_script_installs_fallback_grub_entries(self):
        self.assertIn("/etc/grub.d/42_ps4os_hdmi", self.fix_text)
        self.assertIn("Safe HDMI", self.fix_text)
        self.assertIn("Force HDMI", self.fix_text)

    def test_fix_script_runs_update_grub_before_fallback_grub_cfg_patch(self):
        upd_pos = self.fix_text.find("update-grub")
        patch_pos = self.fix_text.find("menu_color_normal=black/black")
        self.assertNotEqual(upd_pos, -1, "update-grub call missing")
        self.assertNotEqual(patch_pos, -1, "black/black GRUB menu color stripping missing")
        self.assertLess(upd_pos, patch_pos, "standalone grub.cfg fallback patch must run after update-grub")

    def test_fix_script_inherits_live_boot_graphics_parameters(self):
        self.assertIn("/proc/cmdline", self.fix_text)
        self.assertIn("nomodeset", self.fix_text)
        self.assertIn("video=", self.fix_text)
        self.assertIn("intel_iommu=off", self.fix_text)

    def test_fix_script_handles_whole_disk_arg_and_fstab_mounts(self):
        self.assertIn("etc/fstab", self.fix_text)
        self.assertIn("from-installer", self.fix_text)
        self.assertRegex(self.fix_text, r'TYPE.*disk|lsblk.*TYPE')
        self.assertIn("udevadm settle", self.fix_text)

    def test_fix_script_installs_initramfs_gpu_guard_and_tools(self):
        self.assertIn("/etc/initramfs-tools/scripts/init-top/00-openorbis-gpu", self.fix_text)
        self.assertIn("/usr/local/bin/ps4os-gpu-report", self.fix_text)
        self.assertIn("/usr/local/sbin/ps4os-fix-installed", self.fix_text)

    def test_fix_script_restores_original_installer_binary_on_target(self):
        self.assertIn("openps4-install-disk.orig", self.fix_text)

    def test_fix_script_classifies_legacy_nvidia_separately_from_fw_nvidia(self):
        self.assertIn("HAS_LEGACY_NV", self.fix_text)
        self.assertIn("HAS_FW_NV", self.fix_text)
        self.assertIn("ps4os-nouveau.conf", self.fix_text)
        self.assertIn("runpm=0", self.fix_text)
        self.assertIn('rm -f "$MNT/etc/modprobe.d/ps4os-gpu.conf"', self.fix_text)

    def test_fix_script_carries_drm_wait_and_legacy_driver_guard(self):
        self.assertIn("openorbis-drm-wait-fix", self.fix_text)
        self.assertIn("openorbis-legacy-nv-fix", self.fix_text)

    def test_fix_script_searches_efi_grub_cfg_case_insensitively(self):
        self.assertIn("-iname 'grub.cfg'", self.fix_text)

    def test_fix_script_does_not_call_shell_builtin_via_chroot(self):
        self.assertNotIn("chroot \"$MNT\" command", self.fix_text)
        self.assertNotIn("run_target command -v", self.fix_text)
        self.assertIn("$MNT/usr/sbin/update-grub", self.fix_text)

    def test_live_hook_wraps_disk_installer_without_polluting_stdout(self):
        self.assertIn("openps4-install-disk.orig", self.hook_text)
        self.assertIn("ps4os-fix-installed --from-installer", self.hook_text)
        self.assertIn("ps4os-fix-installed.log", self.hook_text)
        self.assertIn(">&2", self.hook_text)

    def test_live_hook_saves_gpu_guard_and_drm_wait_and_legacy_driver_patch(self):
        self.assertIn("00-openorbis-gpu", self.hook_text)
        self.assertIn("openorbis-drm-wait-fix", self.hook_text)
        self.assertIn("openorbis-legacy-nv-fix", self.hook_text)

    def test_gpu_guard_allows_gt210_through_mx110_and_blocks_fw_nvidia(self):
        self.assertIn("rm -f /etc/modprobe.d/ps4os-gpu.conf /run/modprobe.d/ps4os-gpu.conf", self.gpu_text)
        self.assertIn("/run/modprobe.d/ps4os-gpu.conf", self.gpu_text)
        self.assertIn("options nouveau runpm=0", self.gpu_text)
        # Extract case pattern from GPU_SCRIPT and verify exact PCI ID classification
        m = re.search(r'case "\$dev" in\s+([^\n]+)\)\s+fw_nv=y', self.gpu_text)
        self.assertIsNotNone(m, "Expected fw_nv PCI ID pattern in GPU_SCRIPT")
        pats = [p.strip() for p in m.group(1).split("|")]

        import fnmatch

        def needs_fw(dev_id: str) -> bool:
            return any(fnmatch.fnmatchcase(dev_id, pat) for pat in pats)

        # Legacy / classic NVIDIA GPUs (zero external firmware needed -> MUST allow nouveau)
        for dev_id, label in [
            ("0x065f", "GeForce G210 (G96C)"),
            ("0x0a23", "GeForce 210 (GT216)"),
            ("0x0a60", "GeForce G210 (GT218)"),
            ("0x0a65", "GeForce 210 / GT 210 (GT218)"),
            ("0x0a74", "GeForce G210M (GT218M)"),
            ("0x0f00", "GeForce GT 630 (GF108 Fermi)"),
            ("0x128b", "GeForce GT 710 (GK208B Kepler)"),
            ("0x1341", "GeForce 840M (GM108M Maxwell 1)"),
            ("0x134d", "GeForce 940MX (GM108M Maxwell 1)"),
            ("0x1380", "GeForce GTX 750 Ti (GM107 Maxwell 1)"),
            ("0x174d", "GeForce MX130 (GM108M Maxwell 1)"),
            ("0x174e", "GeForce MX110 (GM108M Maxwell 1)"),
            ("0x179c", "GeForce 940MX (GM107 Maxwell 1)"),
        ]:
            self.assertFalse(needs_fw(dev_id), f"{label} ({dev_id}) should allow native nouveau")

        # Newer NVIDIA GPUs needing external firmware not in ISO -> MUST block nouveau in auto mode
        for dev_id, label in [
            ("0x13c2", "GeForce GTX 970 (GM204 Maxwell 2)"),
            ("0x1401", "GeForce GTX 960 (GM206 Maxwell 2)"),
            ("0x17c8", "GeForce GTX 980 Ti (GM200 Maxwell 2)"),
            ("0x1b81", "GeForce GTX 1070 (GP104 Pascal)"),
            ("0x1c03", "GeForce GTX 1060 (GP106 Pascal)"),
            ("0x1c82", "GeForce GTX 1050 Ti (GP107 Pascal)"),
            ("0x1d01", "GeForce GT 1030 (GP108 Pascal)"),
            ("0x1d10", "GeForce MX150 (GP108M Pascal)"),
            ("0x1e84", "GeForce RTX 2070 SUPER (TU104 Turing)"),
            ("0x1f08", "GeForce RTX 2060 (TU106 Turing)"),
            ("0x2504", "GeForce RTX 3060 (GA106 Ampere)"),
            ("0x2786", "GeForce RTX 4070 (AD104 Ada)"),
            ("0x2b85", "GeForce RTX 5090 (GB202 Blackwell)"),
        ]:
            self.assertTrue(needs_fw(dev_id), f"{label} ({dev_id}) should block nouveau when firmware is absent")

    def test_grub_config_fits_one_iso_block_and_defaults_to_auto_kms(self):
        cfg = u.grub_config()
        self.assertLessEqual(len(cfg), 2048)
        self.assertIn(b"1280x720x32,1280x720,1024x768x32,1024x768,keep", cfg)
        self.assertIn(b"nomodeset", cfg)
        self.assertIn(b"module_blacklist=nouveau", cfg)
        self.assertIn(b"intel_iommu=off", cfg)
        # First menuentry (default=0) must NOT use nomodeset so HDMI/MX110/GT210 KMS works out of the box
        first_entry = cfg.decode("utf-8").split("menuentry ", 2)[1]
        self.assertNotIn("nomodeset", first_entry)
        self.assertIn("i915.enable_psr=0", first_entry)

    def test_no_crlf_in_embedded_scripts(self):
        self.assertNotIn("\r\n", self.gpu_text)
        self.assertNotIn("\r\n", self.hook_text)


if __name__ == "__main__":
    unittest.main()
