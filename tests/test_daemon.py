import base64
import importlib.util
import json
import sqlite3
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "vibebar_daemon", ROOT / "daemon" / "vibebar_daemon.py"
)
daemon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daemon)

STATUS = {
    "generated_at": "2026-12-01T20:00:00+00:00",
    "opencode": {
        "state": "ok",
        "windows": {
            "rolling": {"percent": 12, "status": "ok", "resets_at": "2026-12-02T01:00:00.000Z"},
            "weekly": {"percent": 45, "status": "ok", "resets_at": "2026-12-07T00:00:00.000Z"},
            "monthly": {"percent": 42, "status": "ok", "resets_at": "2027-01-01T20:00:00.000Z"},
        },
    },
    "codex": {
        "state": "ok",
        "windows": [
            {
                "name": "primary",
                "used_percent": 81,
                "window_minutes": 300,
                "window": "5h",
                "resets_at": int(time.time()) + 3600,
            },
            {
                "name": "secondary",
                "used_percent": 41,
                "window_minutes": 10080,
                "window": "7d",
                "resets_at": int(time.time()) + 86400,
            },
        ],
        "plan": "plus",
        "total_tokens": 1_284_000,
        "credits": {"has_credits": False, "unlimited": False, "balance": "0"},
    },
    "activity": {
        "running": ["opencode", "codex"],
        "opencode_busy": 1,
        "codex_idle_s": 12,
        "codex_active": True,
    },
}


class ActivityTests(unittest.TestCase):
    def make_db(self) -> Path:
        directory = Path(tempfile.mkdtemp())
        db = directory / "opencode.db"
        connection = sqlite3.connect(db)
        connection.execute(
            "create table session_v2 ("
            "title text, slug text, directory text, "
            "time_archived integer, time_updated integer, "
            "time_busy integer, time_idle integer)"
        )
        now = int(time.time() * 1000)
        rows = [
            ("live session", "live", "C:/work/vibebar", None, now, now, None),
            ("abandoned", "old", "C:/work/old", None, now - 7_200_000, now - 7_200_000, None),
            ("finished", "done", "C:/work/done", None, now, now - 100_000, now - 50_000),
            ("archived", "arch", "C:/work/arch", now, now, now, None),
        ]
        connection.executemany(
            "insert into session_v2 values (?, ?, ?, ?, ?, ?, ?)", rows
        )
        connection.commit()
        connection.close()
        return db

    def test_counts_only_live_sessions(self) -> None:
        self.assertEqual(daemon.opencode_busy(self.make_db()), 1)

    def test_activity_reports_the_newest_session(self) -> None:
        activity = daemon.opencode_activity(self.make_db())
        self.assertEqual(activity["busy"], 1)
        self.assertEqual(activity["state"], "working")
        self.assertEqual(activity["label"], "live session")
        self.assertEqual(len(activity["sessions"]), 3)  # archived row filtered out

    def test_missing_database_is_idle(self) -> None:
        self.assertEqual(daemon.opencode_busy(Path(tempfile.mkdtemp()) / "nope.db"), 0)

    def test_broken_database_is_idle(self) -> None:
        broken = Path(tempfile.mkdtemp()) / "broken.db"
        broken.write_text("not a database", encoding="utf-8")
        self.assertEqual(daemon.opencode_busy(broken), 0)

    def test_codex_activity_follows_mtime(self) -> None:
        home = Path(tempfile.mkdtemp())
        sessions = home / "sessions" / "2026" / "12"
        sessions.mkdir(parents=True)
        rollout = sessions / "rollout-2026-12-01.jsonl"
        rollout.write_text("{}\n", encoding="utf-8")
        cfg = {"codex": {"home": str(home), "active_seconds": 90}}

        age = daemon.codex_age_seconds(cfg)
        self.assertIsNotNone(age)
        self.assertLessEqual(age, 5)
        self.assertTrue(daemon.codex_is_active(cfg, age))

        old = time.time() - 600
        rollout.touch()  # keep the file, move it into the past
        import os

        os.utime(rollout, (old, old))
        self.assertFalse(daemon.codex_is_active(cfg, daemon.codex_age_seconds(cfg)))

    def test_missing_codex_sessions(self) -> None:
        cfg = {"codex": {"home": str(Path(tempfile.mkdtemp())), "active_seconds": 90}}
        self.assertIsNone(daemon.codex_age_seconds(cfg))

    def test_codex_activity_states(self) -> None:
        cfg = {"codex": {"active_seconds": 90}}
        codex = {"cwd": "C:\\work\\usagebar"}
        self.assertEqual(daemon.codex_activity(codex, 5, cfg),
                         {"state": "working", "label": "usagebar"})
        self.assertEqual(daemon.codex_activity(codex, 600, cfg)["state"], "ready")
        self.assertEqual(daemon.codex_activity(codex, 7200, cfg)["state"], "idle")
        self.assertEqual(daemon.codex_activity(None, None, cfg)["label"], "codex")


class StatusTests(unittest.TestCase):
    def test_build_status_marks_activity(self) -> None:
        cfg = {"codex": {"active_seconds": 90}}
        status = daemon.build_status(
            cfg, STATUS["opencode"], STATUS["codex"], busy=2, age=1_000
        )
        self.assertEqual(status["activity"]["running"], ["opencode"])
        self.assertFalse(status["activity"]["codex_active"])
        self.assertEqual(status["activity"]["opencode_busy"], 2)

    def test_build_status_marks_codex_active(self) -> None:
        cfg = {"codex": {"active_seconds": 90}}
        status = daemon.build_status(
            cfg, STATUS["opencode"], STATUS["codex"], busy=0, age=5
        )
        self.assertEqual(status["activity"]["running"], ["codex"])

    def test_last_good_result_survives_a_failed_refresh(self) -> None:
        ok = {"state": "ok", "windows": {}}
        failure = {"state": "http_error", "code": 503}
        self.assertIs(daemon.collect_fresh(ok, lambda: failure), ok)
        self.assertIs(daemon.collect_fresh(None, lambda: failure), failure)
        no_key = {"state": "no_key"}
        self.assertIs(daemon.collect_fresh(no_key, lambda: failure), failure)


class RenderTests(unittest.TestCase):
    def render(self, status):
        directory = Path(tempfile.mkdtemp())
        widgets = directory / "widgets"
        status_file = directory / "status.json"
        page = directory / "status.html"
        cfg = {"render": {"percent_mode": "remaining", "widget_style": "ring", "max_width": 240}}
        daemon.render(status, cfg, widgets, status_file, page)
        return widgets, status_file, page

    def test_widget_files_and_colours(self) -> None:
        widgets, status_file, page = self.render(STATUS)

        payload = json.loads((widgets / "oc-5h.txt").read_text(encoding="utf-8"))
        self.assertEqual(payload["title"], "88%\u00a0")
        png = base64.b64decode(payload["image"]["base64"])
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", png[16:24]), (24, 24))

        low = json.loads((widgets / "cx-5h.txt").read_text(encoding="utf-8"))
        self.assertEqual(low["title"], "19%\u00a0")
        self.assertFalse((widgets / "activity.txt").exists())
        self.assertTrue(json.loads(status_file.read_text(encoding="utf-8"))["opencode"])
        html = page.read_text(encoding="utf-8")
        self.assertIn("VibeBar", html)
        self.assertIn("88%", html)
        self.assertIn("19%", html)
        self.assertIn("working: opencode, codex", html)

    def test_idle_page_shows_idle(self) -> None:
        idle = json.loads(json.dumps(STATUS))
        idle["activity"] = {
            "running": [],
            "opencode_busy": 0,
            "codex_idle_s": 9_000,
            "codex_active": False,
        }
        _, _, page = self.render(idle)
        self.assertIn(">idle<", page.read_text(encoding="utf-8"))

    def test_format_reset_handles_epoch_and_iso(self) -> None:
        self.assertIn("resets in", daemon.format_reset(int(time.time()) + 3600))
        self.assertIn("resets in", daemon.format_reset("2026-12-07T00:00:00.000Z"))
        self.assertIn("resets in", daemon.format_reset("2027-01-01T20:00:00Z"))
        self.assertEqual(daemon.format_reset(None), "no reset time")


class DaemonTests(unittest.TestCase):
    def test_run_once_demo_writes_every_widget(self) -> None:
        import argparse

        directory = Path(tempfile.mkdtemp())
        args = argparse.Namespace(
            demo=True,
            widgets=directory / "widgets",
            status=directory / "status.json",
            page=directory / "status.html",
        )
        daemon.run_once(daemon.vibebar.DEFAULT_CONFIG, args)

        for spec in daemon.WIDGET_SPECS:
            path = args.widgets / f"{spec.replace(':', '-')}.txt"
            self.assertTrue(path.is_file(), path)
            self.assertIn("%", path.read_text(encoding="utf-8"))
        self.assertFalse((args.widgets / "activity.txt").exists())
        self.assertTrue(args.status.is_file())
        self.assertTrue(args.page.is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
