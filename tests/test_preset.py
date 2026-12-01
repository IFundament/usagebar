import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRESET = ROOT / "mtmr" / "items.json"


class PresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.items = json.loads(PRESET.read_text(encoding="utf-8"))
        cls.shell = [item for item in cls.items if item["type"] == "shellScriptTitledButton"]
        cls.icons = [item for item in cls.items if item["type"] == "staticButton"]
        cls.escape = [item for item in cls.items if item["type"] == "exitTouchbar"]

    def test_only_types_this_mtmr_understands(self) -> None:
        # Current MTMR has no "shellStream"; unknown types make the whole preset fail.
        allowed = {"shellScriptTitledButton", "staticButton", "exitTouchbar"}
        self.assertEqual({item["type"] for item in self.items}, allowed)

    def test_there_is_a_way_back(self) -> None:
        # exitTouchbar calls dismissTouchBar(): it hides the MTMR bar and brings
        # back the system one with esc, volume and brightness.
        self.assertEqual(len(self.escape), 1)
        self.assertEqual(self.escape[0]["align"], "left")

    def test_five_quota_windows(self) -> None:
        self.assertEqual(len(self.shell), 5)
        names = set()
        for item in self.shell:
            inline = item["source"]["inline"]
            self.assertIn("/.vibebar/widgets/", inline)
            self.assertNotIn("activity.txt", inline)
            self.assertEqual(item["refreshInterval"], 5)
            names.add(inline.split("widgets/")[1].split(".txt")[0])
        self.assertEqual(names, {"oc-5h", "oc-7d", "oc-30d", "cx-5h", "cx-7d"})

    def test_widgets_have_room_for_meter_and_number(self) -> None:
        # The meter image (47pt) sits before the title, so the widget must fit
        # both without clipping the percentage.
        for item in self.shell:
            self.assertGreaterEqual(item["width"], 100)
            self.assertLessEqual(item["width"], 130)

    def test_agent_icons_are_real_logos(self) -> None:
        self.assertEqual(len(self.icons), 2)
        for item in self.icons:
            self.assertEqual(item["title"], "")
            self.assertFalse(item["bordered"])
            encoded = item["image"]["base64"]
            self.assertTrue(encoded.startswith("iVBORw0KGgo"), "not a PNG")
            self.assertGreater(len(encoded), 400, "logo looks empty")
            # 24x24: a 64pt image is centre-cropped by a 30pt button, which is
            # what turned the OpenAI knot into a vertical strip.
            self.assertLessEqual(item["width"], 32)

    def test_icons_sit_at_the_start_of_their_groups(self) -> None:
        order = [(item["align"], item["type"]) for item in self.items]
        left = [kind for align, kind in order if align == "left"]
        right = [kind for align, kind in order if align == "right"]
        self.assertEqual(left[0], "exitTouchbar")
        self.assertEqual(left[1], "staticButton")
        self.assertEqual(right[0], "staticButton")

    def test_quota_widgets_open_the_status_page(self) -> None:
        for item in self.shell:
            url = item["actions"][0]["url"]
            self.assertEqual(url, "file://__HOME__/.vibebar/status.html")


if __name__ == "__main__":
    unittest.main(verbosity=2)
