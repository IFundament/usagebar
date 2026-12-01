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

    def test_widget_line_has_a_gauge(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        # Seven cells of background-coloured spaces: six filled, one track.
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "oc:5h", gauge_width=7),
            "5h \x1b[107m      \x1b[100m \x1b[0m 88%",
        )
        self.assertEqual(
            vibebar.render_bar_mtmr(status, "cx:7d", gauge_width=7),
            "7d \x1b[107m     \x1b[100m  \x1b[0m 77%",
        )

    def test_gauge_colour_follows_remaining(self) -> None:
        self.assertEqual(vibebar.gauge_colour(88), "\x1b[107m")
        self.assertEqual(vibebar.gauge_colour(50), "\x1b[107m")
        self.assertEqual(vibebar.gauge_colour(49), "\x1b[43m")
        self.assertEqual(vibebar.gauge_colour(20), "\x1b[43m")
        self.assertEqual(vibebar.gauge_colour(19), "\x1b[41m")
        self.assertEqual(vibebar.gauge_colour(0), "\x1b[41m")
        self.assertEqual(vibebar.gauge_colour(None), "")

    def test_gauge_is_proportional(self) -> None:
        self.assertEqual(
            vibebar.gauge(50, 50, 4), "\x1b[107m  \x1b[100m  \x1b[0m"
        )
        self.assertEqual(vibebar.gauge(100, 100, 4), "\x1b[107m    \x1b[0m")
        self.assertEqual(vibebar.gauge(0, 0, 4), "\x1b[100m    \x1b[0m")
        self.assertEqual(vibebar.gauge(None, None, 4), "\x1b[100m    \x1b[0m")

    def test_gauge_turns_red_even_in_used_mode(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        line = vibebar.render_bar_mtmr(status, "cx:5h", percent_mode="used", gauge_width=7)
        # The number is 81% used, but only 19% is left, so the scale is red.
        self.assertEqual(line, "5h \x1b[41m     \x1b[100m  \x1b[0m 81%")

    def test_unknown_window(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(vibebar.render_bar_mtmr(status, "oc:99"), "99 —")

    def test_agent_status_dots(self) -> None:
        working = vibebar.render_agent_status("OC", {"state": "working", "label": "vibebar"})
        self.assertIn("\x1b[36m●", working)
        self.assertTrue(working.endswith("vibebar"))

        ready = vibebar.render_agent_status("CX", {"state": "ready", "label": "usagebar"})
        self.assertIn("\x1b[32m●", ready)

        idle = vibebar.render_agent_status("CX", {"state": "idle", "label": "usagebar"})
        self.assertIn("○", idle)
        self.assertNotIn("\x1b[", idle)

    def test_agent_status_truncates_long_titles(self) -> None:
        line = vibebar.render_agent_status(
            "OC", {"state": "working", "label": "a very long session title"}, width=10
        )
        self.assertIn("a very lo…", line)

    def test_agent_status_without_label(self) -> None:
        self.assertEqual(
            vibebar.render_agent_status("OC", {"state": "idle"}), "OC ○"
        )

    def test_pill_colours(self) -> None:
        # Only codes below 40 are ink; MTMR treats 90-97 as backgrounds, which
        # is what painted a white plate over the digits.
        self.assertEqual(vibebar.pill_style(100), ("\x1b[100m", ""))
        self.assertEqual(vibebar.pill_style(50), ("\x1b[100m", ""))
        self.assertEqual(vibebar.pill_style(49), ("\x1b[103m", "\x1b[30m"))
        self.assertEqual(vibebar.pill_style(20), ("\x1b[103m", "\x1b[30m"))
        self.assertEqual(vibebar.pill_style(19), ("\x1b[41m", ""))
        self.assertEqual(vibebar.pill_style(0), ("\x1b[41m", ""))
        self.assertEqual(vibebar.pill_style(None), ("", ""))

    def test_pill_line(self) -> None:
        status = vibebar.collect_status(vibebar.DEFAULT_CONFIG, demo=True)
        self.assertEqual(
            vibebar.render_pill_mtmr(status, "oc:5h"), "\x1b[100m5h 88%\x1b[0m"
        )
        # In "used" mode the number flips but the colour still follows what is left.
        self.assertEqual(
            vibebar.render_pill_mtmr(status, "cx:5h", percent_mode="used"),
            "\x1b[41m5h 81%\x1b[0m",
        )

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


class ResetTests(unittest.TestCase):
    def test_window_expiry(self) -> None:
        self.assertTrue(vibebar.window_expired("2020-01-01T00:00:00Z"))
        self.assertTrue(vibebar.window_expired(1))
        self.assertFalse(vibebar.window_expired("2099-01-01T00:00:00Z"))
        self.assertFalse(vibebar.window_expired(4102444800))
        self.assertFalse(vibebar.window_expired(None))
        self.assertFalse(vibebar.window_expired("nonsense"))

    def test_codex_snapshot_older_than_its_reset_reads_as_unused(self) -> None:
        # Codex writes a snapshot only while it runs, so after a reset the last
        # one still says 100% used; that described the previous window.
        line = {
            "timestamp": "2026-01-01T00:00:00Z",
            "type": "event_msg",
            "payload": {
                "rate_limits": {
                    "primary": {"used_percent": 100, "window_minutes": 300, "resets_at": 1},
                    "secondary": {
                        "used_percent": 50,
                        "window_minutes": 10080,
                        "resets_at": 4102444800,
                    },
                    "rate_limit_reached_type": "primary",
                }
            },
        }
        path = Path(tempfile.mkdtemp()) / "rollout-test.jsonl"
        path.write_text(json.dumps(line) + "\n", encoding="utf-8")

        snapshot = vibebar.parse_rollout(path)
        primary, secondary = snapshot.windows
        self.assertEqual(primary["used_percent"], 0)
        self.assertTrue(primary["stale_reset"])
        self.assertIsNone(primary["resets_at"])
        self.assertEqual(secondary["used_percent"], 50)
        self.assertNotIn("stale_reset", secondary)
        # An alert recorded before the reset no longer applies.
        self.assertIsNone(snapshot.reached)

    def test_live_snapshot_is_untouched(self) -> None:
        line = {
            "type": "event_msg",
            "payload": {
                "rate_limits": {
                    "primary": {"used_percent": 40, "window_minutes": 300, "resets_at": 4102444800},
                    "secondary": {"used_percent": 10, "window_minutes": 10080, "resets_at": 4102444800},
                }
            },
        }
        path = Path(tempfile.mkdtemp()) / "rollout-test.jsonl"
        path.write_text(json.dumps(line) + "\n", encoding="utf-8")

        snapshot = vibebar.parse_rollout(path)
        self.assertEqual([w["used_percent"] for w in snapshot.windows], [40, 10])
        self.assertFalse(any(w.get("stale_reset") for w in snapshot.windows))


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
