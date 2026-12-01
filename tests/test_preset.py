import base64
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRESET = ROOT / "mtmr" / "items.json"


class PresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.items = json.loads(PRESET.read_text(encoding="utf-8"))
        cls.shell = [i for i in cls.items if i["type"] == "shellScriptTitledButton"]
        cls.static = [i for i in cls.items if i["type"] == "staticButton"]
        cls.logos = [i for i in cls.static if i.get("image")]
        cls.labels = [i for i in cls.static if not i.get("image")]
        cls.exit = [i for i in cls.items if i["type"] == "exitTouchbar"]

    def test_only_types_this_mtmr_understands(self) -> None:
        # Current MTMR has no "shellStream"; unknown types make the whole preset fail.
        allowed = {"shellScriptTitledButton", "staticButton", "exitTouchbar"}
        self.assertEqual({i["type"] for i in self.items}, allowed)

    def test_there_is_a_way_back(self) -> None:
        # exitTouchbar calls dismissTouchBar(): it hides the MTMR bar and brings
        # back the system one with esc, volume and brightness.
        self.assertEqual(len(self.exit), 1)
        self.assertEqual(self.exit[0]["align"], "left")

    def test_five_meter_widgets(self) -> None:
        self.assertEqual(len(self.shell), 5)
        names = set()
        for item in self.shell:
            inline = item["source"]["inline"]
            self.assertIn("/.vibebar/widgets/", inline)
            self.assertNotIn("activity.txt", inline)
            self.assertEqual(item["refreshInterval"], 5)
            names.add(inline.split("widgets/")[1].split(".txt")[0])
        self.assertEqual(names, {"oc-5h", "oc-7d", "oc-30d", "cx-5h", "cx-7d"})

    def test_every_window_is_labelled_before_its_meter(self) -> None:
        # 5h | meter | 100% — the label is a static widget, the meter carries
        # only the percentage, because MTMR draws an image to the left of text.
        for align in ("left", "right"):
            group = [i for i in self.items if i["align"] == align]
            for index, item in enumerate(group):
                if item["type"] != "shellScriptTitledButton":
                    continue
                previous = group[index - 1]
                self.assertEqual(previous["type"], "staticButton")
                self.assertFalse(previous.get("image"))
                self.assertIn(previous["title"], {"5h", "7d", "30d"})
        self.assertEqual(sorted(i["title"] for i in self.labels),
                         ["30d", "5h", "5h", "7d", "7d"])

    def test_labels_are_cheap(self) -> None:
        # A static label never runs a shell command.
        for item in self.labels:
            self.assertNotIn("source", item)
            self.assertLessEqual(item["width"], 34)

    def test_agent_icons_are_real_logos(self) -> None:
        self.assertEqual(len(self.logos), 2)
        for item in self.logos:
            self.assertEqual(item["title"], "")
            encoded = item["image"]["base64"]
            self.assertTrue(encoded.startswith("iVBORw0KGgo"), "not a PNG")
            # A flat app icon compresses to ~140 bytes, so this only catches
            # an accidentally empty asset.
            self.assertGreater(len(encoded), 100, "logo looks empty")
            # 24x24: MTMR does not scale, so a 64pt image is centre-cropped.
            self.assertLessEqual(item["width"], 32)

    def test_meters_have_room_for_the_percentage(self) -> None:
        for item in self.shell:
            self.assertGreaterEqual(item["width"], 80)
            self.assertLessEqual(item["width"], 100)

    def test_quota_widgets_open_the_status_page(self) -> None:
        for item in self.shell:
            url = item["actions"][0]["url"]
            self.assertEqual(url, "file://__HOME__/.vibebar/status.html")


if __name__ == "__main__":
    unittest.main(verbosity=2)
