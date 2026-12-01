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

    def test_only_types_this_mtmr_understands(self) -> None:
        # Current MTMR has no "shellStream"; unknown types make the whole preset fail.
        allowed = {"shellScriptTitledButton", "staticButton"}
        self.assertEqual({item["type"] for item in self.items}, allowed)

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

    def test_agent_icons_label_the_groups(self) -> None:
        symbols = [item["image"]["systemName"] for item in self.icons]
        self.assertEqual(symbols, ["terminal", "sparkles"])
        self.assertTrue(all(item["title"] == "" for item in self.icons))
        self.assertTrue(all(item["bordered"] is False for item in self.icons))

    def test_everything_taps_through_to_the_status_page(self) -> None:
        for item in self.items:
            url = item["actions"][0]["url"]
            self.assertEqual(url, "file://__HOME__/.vibebar/status.html")


if __name__ == "__main__":
    unittest.main(verbosity=2)
