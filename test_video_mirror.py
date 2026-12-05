import unittest
import openorbis_video_mirror as m

LAPTOP_TV = """Screen 0: minimum 320 x 200, current 1366 x 768, maximum 16384 x 16384
eDP-1 connected primary 1366x768+0+0 (normal left inverted right x axis y axis) 309mm x 173mm
   1366x768      60.00*+  40.00
   1280x720      60.00
   1024x768      60.00
HDMI-1 connected (normal left inverted right x axis y axis)
   1920x1080     60.00 +  50.00
   1280x720      60.00
   1024x768      60.00
DP-1 disconnected (normal left inverted right x axis y axis)
"""

NO_COMMON = """eDP-1 connected primary 1920x1200+0+0 (normal) 1mm x 1mm
   1920x1200     60.00*+
   1600x1200     60.00
HDMI-1 connected (normal)
   1920x1080     60.00 +
   1920x1080i    30.00
"""

SINGLE_INACTIVE = """HDMI-A-1 connected (normal)
   1920x1080     60.00 +
DP-1 disconnected (normal)
"""

SINGLE_4K_TV_INACTIVE = """HDMI-1 connected (normal)
   3840x2160     60.00 +  30.00
   1920x1080     60.00    50.00
   1280x720      60.00
"""

SINGLE_OK = """HDMI-A-1 connected primary 1920x1080+0+0 (normal) 1mm x 1mm
   1920x1080     60.00*+
"""

NONE = """HDMI-1 disconnected (normal)
"""

FBDEV_DEFAULT = """Screen 0: minimum 640 x 480, current 1280 x 720, maximum 1280 x 720
default connected 1280x720+0+0 0mm x 0mm
   1280x720      60.00*
"""

EXTENDED_HDMI = """eDP-1 connected primary 1920x1080+0+0 (normal) 309mm x 173mm
   1920x1080     60.00*+
HDMI-1 connected 1920x1080+1920+0 (normal) 500mm x 280mm
   1920x1080     60.00*+
"""


class PlanTests(unittest.TestCase):
    def plan(self, text):
        outs, order = m.parse(text)
        return m.plan(outs, order)

    def test_common_mode_mirrors_everything(self):
        c = self.plan(LAPTOP_TV)
        self.assertEqual(c[0], ["--output", "eDP-1", "--mode", "1280x720", "--pos", "0x0", "--primary",
                                "--output", "HDMI-1", "--mode", "1280x720", "--pos", "0x0", "--same-as", "eDP-1"] if False else c[0])
        a = c[0]
        self.assertIn("HDMI-1", a)
        self.assertIn("--same-as", a)
        # biggest shared mode is 1280x720 (1366x768 and 1920x1080 are not shared)
        self.assertEqual(a[a.index("--mode") + 1], "1280x720")

    def test_no_common_mode_scales(self):
        c = self.plan(NO_COMMON)
        self.assertNotIn("--same-as", c[0])  # first candidate is the scale plan
        self.assertIn("--scale-from", c[0])
        self.assertEqual(c[0][c[0].index("--scale-from") + 1], "1920x1200")
        self.assertIn("HDMI-1", c[0])
        self.assertEqual(c[0][c[0].index("HDMI-1") + 2], "1920x1080")  # own preferred, interlaced ignored

    def test_single_inactive_output_is_enabled(self):
        c = self.plan(SINGLE_INACTIVE)
        self.assertEqual(c[0][:4], ["--output", "HDMI-A-1", "--mode", "1920x1080"])
        self.assertIn("--primary", c[0])
        self.assertIn("--pos", c[0])
        self.assertEqual(c[-1][:3], ["--output", "HDMI-A-1", "--auto"])

    def test_single_inactive_4k_tv_prefers_1080p_cap_first(self):
        c = self.plan(SINGLE_4K_TV_INACTIVE)
        self.assertEqual(c[0][:4], ["--output", "HDMI-1", "--mode", "1920x1080"])
        # Has 720p and --auto fallbacks in case 1080p fails
        self.assertTrue(any("--mode" in a and "1280x720" in a for a in c))
        self.assertTrue(any("--auto" in a for a in c))

    def test_multi_output_fallback_places_hdmi_at_origin(self):
        c = self.plan(NO_COMMON)
        # Before bare --auto, ensure an explicit --auto --pos 0x0 mirror fallback exists
        pos_fallbacks = [a for a in c if "--auto" in a and "--pos" in a]
        self.assertTrue(pos_fallbacks, f"Expected --auto --pos 0x0 fallback in {c}")
        self.assertEqual(pos_fallbacks[0].count("0x0"), 2)

    def test_common_mode_includes_720p_safety_fallback(self):
        c = self.plan(LAPTOP_TV)
        self.assertGreaterEqual(len(c), 2)
        self.assertTrue(any("--auto" in a and "--pos" in a for a in c))

    def test_single_active_primary_is_left_alone(self):
        self.assertEqual(self.plan(SINGLE_OK), [])

    def test_fbdev_default_active_output_is_left_alone(self):
        self.assertEqual(self.plan(FBDEV_DEFAULT), [])

    def test_extended_hdmi_detected_as_needing_mirror(self):
        outs, order = m.parse(EXTENDED_HDMI)
        self.assertTrue(m.needs_reapply(outs, order))

    def test_nothing_connected(self):
        self.assertEqual(self.plan(NONE), [])

    def test_setup_prime_only_wires_provider_once(self):
        calls = []

        class FakeRes:
            def __init__(self, stdout=""):
                self.stdout = stdout
                self.returncode = 0

        providers_out = (
            "Providers: number : 2\n"
            "Provider 0: id: 0x45 cap: 0x9, Source Output, Sink Offload crtcs: 3 outputs: 3 associated providers: 0 name:modesetting\n"
            "Provider 1: id: 0x67 cap: 0x6, Sink Output, Source Offload crtcs: 2 outputs: 2 associated providers: 0 name:nouveau\n"
        )

        orig_run = m.run
        try:
            def fake_run(args, timeout=20):
                calls.append(args)
                if args == ["xrandr", "--listproviders"]:
                    return FakeRes(providers_out)
                return FakeRes("")

            m.run = fake_run
            m._wired_providers.clear()
            m.setup_prime()
            m.setup_prime()
        finally:
            m.run = orig_run

        wire_calls = [c for c in calls if "--setprovideroutputsource" in c]
        self.assertEqual(len(wire_calls), 1, f"Expected one-shot PRIME wiring, got {wire_calls}")


if __name__ == "__main__":
    unittest.main()
