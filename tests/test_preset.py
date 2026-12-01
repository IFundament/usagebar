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

    def test_five_ring_widgets(self) -> None:
        quota = [i for i in self.shell if "agents-" not in i["source"]["inline"]]
        self.assertEqual(len(quota), 5)
        names = set()
        for item in quota:
            inline = item["source"]["inline"]
            self.assertIn("/.vibebar/widgets/", inline)
            self.assertNotIn("activity.txt", inline)
            self.assertEqual(item["refreshInterval"], 5)
            names.add(inline.split("widgets/")[1].split(".txt")[0])
        self.assertEqual(names, {"oc-5h", "oc-7d", "oc-30d", "cx-5h", "cx-7d"})

    def test_two_agent_cells_in_the_centre(self) -> None:
        agents = [i for i in self.items
                  if i["type"] == "shellScriptTitledButton"
                  and "agents-" in i["source"]["inline"]]
        self.assertEqual(len(agents), 2)
        self.assertEqual({i["align"] for i in agents}, {"center"})
        # Activity changes faster than quotas, so these poll every 2s.
        self.assertEqual({i["refreshInterval"] for i in agents}, {2})
        names = {i["source"]["inline"].split("agents-")[1].split(".txt")[0] for i in agents}
        self.assertEqual(names, {"oc", "cx"})

    def test_every_window_is_label_ring_percentage(self) -> None:
        # MTMR draws an image left of the title, so the label is its own static
        # widget and the ring widget carries only the number.
        for align in ("left", "right"):
            group = [i for i in self.items if i["align"] == align]
            for index, item in enumerate(group):
                if item["type"] != "shellScriptTitledButton":
                    continue
                label = group[index - 1]
                self.assertEqual(label["type"], "staticButton")
                self.assertFalse(label.get("image"))
                self.assertIn(label["title"], {"5h", "7d", "30d"})
        self.assertEqual(sorted(i["title"] for i in self.labels),
                         ["30d", "5h", "5h", "7d", "7d"])

    def test_labels_are_cheap(self) -> None:
        for item in self.labels:
            self.assertNotIn("source", item)
            self.assertLessEqual(item["width"], 32)

    def test_agent_icons_are_real_logos(self) -> None:
        self.assertEqual(len(self.logos), 2)
        for item in self.logos:
            self.assertEqual(item["title"], "")
            encoded = item["image"]["base64"]
            self.assertTrue(encoded.startswith("iVBORw0KGgo"), "not a PNG")
            self.assertGreater(len(encoded), 100, "logo looks empty")
            self.assertLessEqual(item["width"], 32)

    def test_ring_has_room_for_the_percentage(self) -> None:
        # 24pt ring + "100% " next to it.
        for item in self.shell:
            if "agents-" in item["source"]["inline"]:
                continue
            self.assertGreaterEqual(item["width"], 60)
            self.assertLessEqual(item["width"], 80)

    def test_quota_widgets_open_the_status_page(self) -> None:
        for item in self.shell:
            url = item["actions"][0]["url"]
            self.assertEqual(url, "file://__HOME__/.vibebar/status.html")


if __name__ == "__main__":
    unittest.main(verbosity=2)
