#!/usr/bin/env python3
"""Unit tests for the VibeBar collector. Run: python tests/test_vibebar.py"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "collector"))

import vibebar  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "codex_rollout.jsonl"


class CodexParserTests(unittest.TestCase):
    def test_parse_rollout_takes_latest_rate_limits(self) -> None:
        snapshot = vibebar.parse_rollout(FIXTURE)

        self.assertIsNotNone(snapshot.windows)
        primary = snapshot.windows[0]
        secondary = snapshot.windows[1]

        self.assertEqual(primary["used_percent"], 48.0)
        self.assertEqual(primary["window_minutes"], 300)
        self.assertEqual(primary["window"], "5h")
        self.assertEqual(secondary["used_percent"], 23.0)
        self.assertEqual(secondary["window_minutes"], 10080)
        self.assertEqual(secondary["window"], "7d")
        self.assertIsNotNone(primary["resets_in_seconds"])
        self.assertEqual(snapshot.plan, "plus")
        self.assertEqual(snapshot.limit_id, "codex")
        self.assertIsNone(snapshot.reached)
        self.assertEqual(snapshot.total_tokens, 13500)

    def test_parse_rollout_survives_broken_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout-broken.jsonl"
            path.write_text(
                "not json\n"
                '{"type":"event_msg","payload":{"rate_limits":'
                '{"primary":{"used_percent":5,"window_minutes":300}}}}\n',
                encoding="utf-8",
            )
            snapshot = vibebar.parse_rollout(path)

        self.assertEqual(snapshot.windows[0]["used_percent"], 5.0)
        self.assertIsNone(snapshot.total_tokens)

    def test_missing_file_is_empty(self) -> None:
        snapshot = vibebar.parse_rollout(Path("does-not-exist.jsonl"))
        self.assertEqual(snapshot.windows, [])
        self.assertIsNone(snapshot.total_tokens)


class TailTests(unittest.TestCase):
    def test_tail_lines_keeps_the_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.txt"
            path.write_text("a\n" * 10_000 + "last\n", encoding="utf-8")
            lines = vibebar.tail_lines(path, max_bytes=100)
        self.assertEqual(lines[-1], "last")
        self.assertLess(len(lines), 100)


class RenderTests(unittest.TestCase):
    def test_demo_line(self) -> None:
        cfg = vibebar.DEFAULT_CONFIG
        status = vibebar.collect_status(cfg, demo=True)
        line = vibebar.render_mtmr(status)

        self.assertEqual(line, "OC 5h 88% 7d 55% 30d 58% · CX 5h 19% 7d 77%")

    def test_per_agent_lines(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(
            vibebar.render_agent_mtmr(status, "oc"), "OC 5h 88% 7d 55% 30d 58%"
        )
        self.assertEqual(
            vibebar.render_agent_mtmr(status, "cx"), "CX 5h 19% 7d 77%"
        )

    def test_compact_widgets(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        # The Touch Bar widget shows the number only: block glyphs are full
        # width at 15pt and push the percentage out of a narrow widget.
        self.assertEqual(vibebar.render_bar_mtmr(status, "oc:5h"), "5h 88%")
        self.assertEqual(vibebar.render_bar_mtmr(status, "oc:30d"), "30d 58%")
        self.assertEqual(vibebar.render_bar_mtmr(status, "cx:7d"), "7d 77%")

    def test_widgets_can_still_draw_a_bar(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "oc:5h", bar_width=8), "5h ███████░ 88%"
        )

    def test_bar_widgets_respect_used_mode(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "cx:5h", percent_mode="used", bar_width=8),
            "5h ██████░░ 81%",
        )

    def test_bar_ansi_uses_remaining(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "oc:5h", ansi=True),
            "\x1b[32m5h 88%\x1b[0m",
        )
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "cx:5h", ansi=True),
            "\x1b[33m5h 19%\x1b[0m",
        )
        # "used" mode changes the number but not the colour logic.
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "cx:5h", percent_mode="used", ansi=True),
            "\x1b[33m5h 81%\x1b[0m",
        )

    def test_ansi_colour_thresholds(self) -> None:
        self.assertEqual(vibebar.ansi_for_remaining(100), "\x1b[32m")
        self.assertEqual(vibebar.ansi_for_remaining(60), "\x1b[32m")
        self.assertEqual(vibebar.ansi_for_remaining(59), "")
        self.assertEqual(vibebar.ansi_for_remaining(30), "\x1b[33m")
        self.assertEqual(vibebar.ansi_for_remaining(10), "\x1b[31m")
        self.assertEqual(vibebar.ansi_for_remaining(None), "")

    def test_bar_unknown_window(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(vibebar.render_bar_mtmr(status, "oc:99"), "99 —")

    def test_bar_text(self) -> None:
        self.assertEqual(vibebar.bar_text(100, 4), "████")
        self.assertEqual(vibebar.bar_text(0, 4), "░░░░")
        self.assertEqual(vibebar.bar_text(None, 4), "░░░░")
        self.assertEqual(vibebar.bar_text(50, 4), "██░░")

    def test_used_mode_shows_consumption(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        line = vibebar.render_mtmr(status, percent_mode="used")
        self.assertEqual(line, "OC 5h 12% 7d 45% 30d 42% · CX 5h 81% 7d 23%")

    def test_display_percent(self) -> None:
        self.assertEqual(vibebar.display_percent(41, "remaining"), "59%")
        self.assertEqual(vibebar.display_percent(0, "remaining"), "100%")
        self.assertEqual(vibebar.display_percent(100, "remaining"), "0%")
        self.assertEqual(vibebar.display_percent(41, "used"), "41%")
        self.assertEqual(vibebar.display_percent(None, "remaining"), "—")

    def test_missing_everything_is_still_one_line(self) -> None:
        status = {
            "opencode": {"state": "no_key"},
            "codex": {"state": "no_data", "windows": []},
            "activity": {"running": []},
        }
        self.assertEqual(vibebar.render_mtmr(status), "OC no key · CX —")

    def test_rate_limited_gets_alert(self) -> None:
        status = {
            "opencode": {
                "state": "ok",
                "windows": {"monthly": {"percent": 100, "status": "rate-limited"}},
            },
            "codex": {"state": "no_data", "windows": []},
            "activity": {"running": []},
        }
        self.assertTrue(vibebar.render_mtmr(status).startswith("⛔ "))

    def test_tightest_window(self) -> None:
        windows = {
            "rolling": {"percent": 12},
            "weekly": {"percent": 45},
            "monthly": {"percent": 42},
        }
        name, meter = vibebar.tightest_window(windows)
        self.assertEqual(name, "weekly")
        self.assertEqual(meter["percent"], 45)

    def test_max_width(self) -> None:
        cfg = vibebar.DEFAULT_CONFIG
        status = vibebar.collect_status(cfg, demo=True)
        self.assertLessEqual(len(vibebar.render_mtmr(status, max_width=10)), 10)

    def test_window_labels(self) -> None:
        self.assertEqual(vibebar.window_label(300), "5h")
        self.assertEqual(vibebar.window_label(10080), "7d")
        self.assertEqual(vibebar.window_label(90), "90m")
        self.assertIsNone(vibebar.window_label(None))

    def test_codex_reached_triggers_alert(self) -> None:
        status = {
            "opencode": {"state": "no_key"},
            "codex": {"state": "ok", "windows": [], "reached": "primary"},
            "activity": {"running": []},
        }
        self.assertTrue(vibebar.render_mtmr(status).startswith("⛔ "))


class ConfigTests(unittest.TestCase):
    def test_deep_merge_keeps_defaults(self) -> None:
        merged = vibebar.deep_merge(
            {"a": {"x": 1, "y": 2}, "b": 3}, {"a": {"y": 20}}
        )
        self.assertEqual(merged, {"a": {"x": 1, "y": 20}, "b": 3})

    def test_status_document_is_json_serialisable(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        payload = json.loads(json.dumps(status))
        self.assertIn("generated_at", payload)
        self.assertEqual(payload["codex"]["state"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
