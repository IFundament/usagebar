#!/usr/bin/env python3
"""VibeBar daemon: adaptive status collector for the Touch Bar.

MTMR can only poll a command, so this process does the thinking:

* watches local activity every couple of seconds (OpenCode DB, Codex logs);
* renders the pre-formatted widget lines often while an agent works;
* drops to a lazy cadence when everything is idle;
* refreshes the OpenCode usage API at most once a minute while busy,
  once every five minutes when idle.

MTMR widgets then just `cat` a tiny file, which is effectively free, and the
daemon stops paying for API calls and log parsing as soon as work stops.

Usage:
    python3 daemon/vibebar_daemon.py --once     # render once and exit
    python3 daemon/vibebar_daemon.py            # run forever
"""

from __future__ import annotations

import argparse
import html
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "collector"))

import vibebar  # noqa: E402
import ring  # noqa: E402

WIDGET_SPECS = ["oc:5h", "oc:7d", "oc:30d", "cx:5h", "cx:7d"]
DEFAULT_WIDGETS = Path.home() / ".vibebar" / "widgets"
DEFAULT_STATUS = Path.home() / ".vibebar" / "status.json"
DEFAULT_STATUS_HTML = Path.home() / ".vibebar" / "status.html"

STALE_SESSION_MINUTES = 30


# --------------------------------------------------------------------------- #
# activity detection
# --------------------------------------------------------------------------- #

def opencode_db() -> Path:
    return Path.home() / ".local" / "share" / "opencode" / "opencode.db"


def opencode_busy(db: Path | None = None, stale_minutes: int = STALE_SESSION_MINUTES) -> int:
    """Count OpenCode sessions currently working (read-only, cheap)."""
    path = db or opencode_db()
    if not path.is_file():
        return 0

    cutoff = int(time.time() * 1000) - stale_minutes * 60_000
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        return 0

    try:
        row = connection.execute(
            "select count(*) from session_v2 "
            "where time_archived is null and time_updated > ? "
            "and time_busy is not null "
            "and (time_idle is null or time_busy > time_idle)",
            (cutoff,),
        ).fetchone()
    except sqlite3.Error:
        return 0
    finally:
        connection.close()

    return int(row[0]) if row else 0


def opencode_activity(db: Path | None = None, stale_minutes: int = STALE_SESSION_MINUTES,
                      limit: int = 3) -> dict:
    """Newest OpenCode sessions with a working / ready / idle state each."""
    result: dict = {"state": "idle", "label": "", "busy": 0, "sessions": []}
    path = db or opencode_db()
    if not path.is_file():
        return result

    cutoff = int(time.time() * 1000) - stale_minutes * 60_000
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
    except sqlite3.Error:
        return result

    try:
        rows = connection.execute(
            "select title, slug, directory, time_busy, time_idle, time_updated "
            "from session_v2 where time_archived is null "
            "order by time_updated desc limit ?",
            (limit,),
        ).fetchall()
    except sqlite3.Error:
        return result
    finally:
        connection.close()

    for title, slug, directory, busy_at, idle_at, updated in rows:
        updated = updated or 0
        busy = (
            busy_at is not None
            and (idle_at is None or busy_at > idle_at)
            and updated > cutoff
        )
        if busy:
            state = "working"
        elif updated > cutoff:
            state = "ready"
        else:
            state = "idle"
        label = (title or "").strip() or (slug or "").strip()
        if not label and directory:
            label = Path(str(directory).replace("\\", "/")).name
        result["sessions"].append({"state": state, "label": label})

    if result["sessions"]:
        result["busy"] = sum(1 for s in result["sessions"] if s["state"] == "working")
        newest = result["sessions"][0]
        result["state"] = newest["state"]
        result["label"] = newest["label"]
    return result


def codex_activity(codex: dict | None, age: int | None, cfg: dict) -> dict:
    """Newest Codex session: working while the log is being written."""
    threshold = int(cfg["codex"].get("active_seconds", 90))
    label = "codex"
    cwd = (codex or {}).get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        name = Path(cwd.replace("\\", "/")).name
        if name:
            label = name
    if age is None:
        state = "idle"
    elif age <= threshold:
        state = "working"
    elif age <= 1800:
        state = "ready"
    else:
        state = "idle"
    return {"state": state, "label": label}


def activity_snapshot(cfg: dict, codex: dict | None = None) -> tuple[bool, int, int | None, dict, dict]:
    """One read of everything the bar shows about agent activity."""
    oc = opencode_activity()
    age = codex_age_seconds(cfg)
    busy = oc["busy"] > 0 or codex_is_active(cfg, age)
    return busy, oc["busy"], age, oc, codex_activity(codex, age, cfg)


def codex_newest_rollout(cfg: dict) -> Path | None:
    sessions = vibebar.expand(cfg["codex"]["home"]) / "sessions"
    if not sessions.is_dir():
        return None

    newest = None
    newest_mtime = 0.0
    for candidate in sessions.glob("**/rollout-*.jsonl"):
        try:
            mtime = candidate.stat().st_mtime
        except OSError:
            continue
        if mtime > newest_mtime:
            newest, newest_mtime = candidate, mtime
    return newest


def codex_age_seconds(cfg: dict) -> int | None:
    newest = codex_newest_rollout(cfg)
    if newest is None:
        return None
    try:
        return int(time.time() - newest.stat().st_mtime)
    except OSError:
        return None


def codex_is_active(cfg: dict, age: int | None) -> bool:
    threshold = int(cfg["codex"].get("active_seconds", 90))
    return age is not None and age <= threshold


def is_busy(cfg: dict) -> tuple[bool, int, int | None]:
    """Kept for callers that only need the coarse flag."""
    busy, sessions, age, _oc, _cx = activity_snapshot(cfg)
    return busy, sessions, age


# --------------------------------------------------------------------------- #
# status document
# --------------------------------------------------------------------------- #

def build_status(
    cfg: dict, limits: dict, codex: dict, busy: int, age: int | None,
    oc: dict | None = None, cx: dict | None = None,
) -> dict:
    threshold = int(cfg["codex"].get("active_seconds", 90))
    codex_active = age is not None and age <= threshold
    running = []
    if busy:
        running.append("opencode")
    if codex_active:
        running.append("codex")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "opencode": limits,
        "codex": codex,
        "activity": {
            "running": running,
            "opencode_busy": busy,
            "codex_idle_s": age,
            "codex_active": codex_active,
            "opencode": oc or {"state": "working" if busy else "idle", "label": ""},
            "codex": cx or {"state": "working" if codex_active else "idle", "label": ""},
        },
    }


# --------------------------------------------------------------------------- #
# rendering
# --------------------------------------------------------------------------- #

def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _parse_reset(value) -> datetime | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str) and value:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


def format_reset(value) -> str:
    reset = _parse_reset(value)
    if reset is None:
        return "no reset time"
    local = reset.astimezone()
    seconds = int((reset - datetime.now(timezone.utc)).total_seconds())
    if seconds <= 0:
        return f"resetting now · {local:%d %b %H:%M}"
    if seconds >= 3 * 86400:
        days, rest = divmod(seconds, 86400)
        relative = f"{days}d {rest // 3600}h"
    else:
        hours, rest = divmod(seconds, 3600)
        minutes = rest // 60
        relative = f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"
    return f"resets in {relative} · {local:%d %b %H:%M}"


def _window_card(label: str, used, resets, status_text: str = "") -> str:
    remaining = vibebar.display_value(used, "remaining")
    value = 0.0 if remaining is None else remaining
    value = max(0.0, min(100.0, value))
    tone = "good" if value >= 60 else "warn" if value >= 30 else "bad"
    shown = "—" if remaining is None else f"{int(round(remaining))}%"
    note = f'<span class="note">{html.escape(status_text)}</span>' if status_text and status_text != "ok" else ""
    return (
        f'<div class="window {tone}">'
        f'<div class="row"><span class="label">{html.escape(label)}</span>'
        f'<span class="value">{shown}</span></div>'
        f'<div class="track"><div class="fill" style="width:{value:.1f}%"></div></div>'
        f'<div class="reset">{html.escape(format_reset(resets))} {note}</div>'
        f"</div>"
    )


def _agent_section(title: str, subtitle: str, cards: list[str]) -> str:
    body = "".join(cards) if cards else '<div class="empty">waiting for data</div>'
    return (
        f'<section><div class="head"><h2>{html.escape(title)}</h2>'
        f'<span class="sub">{html.escape(subtitle)}</span></div>{body}</section>'
    )


PAGE_CSS = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 32px;
  font: 15px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  background: radial-gradient(1200px 600px at 10% -10%, #1f2a44 0%, #0d1117 55%, #090b10 100%);
  color: #e6edf3; min-height: 100vh;
}
header { display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap; margin-bottom: 28px; }
h1 { font-size: 22px; font-weight: 650; margin: 0; letter-spacing: .2px; }
.chips { display: flex; gap: 8px; flex-wrap: wrap; }
.chip {
  padding: 4px 10px; border-radius: 999px; font-size: 12px;
  background: rgba(255,255,255,.06); border: 1px solid rgba(255,255,255,.08);
  color: #9fb0c3;
}
.chip.live { color: #7ee787; border-color: rgba(126,231,135,.3); background: rgba(126,231,135,.08); }
main { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 22px; }
section {
  background: rgba(255,255,255,.03); border: 1px solid rgba(255,255,255,.07);
  border-radius: 18px; padding: 20px 22px 8px;
}
.head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 14px; }
h2 { font-size: 16px; margin: 0; letter-spacing: .3px; }
.sub { font-size: 12px; color: #7d8ea3; }
.window { margin-bottom: 18px; }
.row { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 7px; }
.label { font-size: 13px; color: #b6c4d4; text-transform: uppercase; letter-spacing: .8px; }
.value { font-size: 20px; font-weight: 600; font-variant-numeric: tabular-nums; }
.track { height: 10px; border-radius: 999px; background: rgba(255,255,255,.07); overflow: hidden; }
.fill { height: 100%; border-radius: 999px; transition: width .4s ease; }
.good .fill { background: linear-gradient(90deg, #2ea043, #7ee787); }
.good .value { color: #7ee787; }
.warn .fill { background: linear-gradient(90deg, #bb8009, #e3b341); }
.warn .value { color: #e3b341; }
.bad .fill { background: linear-gradient(90deg, #b62324, #ff7b72); }
.bad .value { color: #ff7b72; }
.reset { margin-top: 6px; font-size: 12px; color: #7d8ea3; }
.note { color: #ff7b72; margin-left: 6px; }
.empty { color: #7d8ea3; font-size: 13px; padding-bottom: 18px; }
footer { margin-top: 26px; color: #566577; font-size: 12px; }
"""


def status_page(status: dict) -> str:
    opencode = status.get("opencode") or {}
    oc_cards: list[str] = []
    if opencode.get("state") == "ok":
        for name, meter in (opencode.get("windows") or {}).items():
            oc_cards.append(
                _window_card(
                    vibebar.OPENCODE_LABELS.get(name, name),
                    meter.get("percent"),
                    meter.get("resets_at"),
                    str(meter.get("status") or ""),
                )
            )
    else:
        detail = opencode.get("error") or opencode.get("state") or "no data"
        oc_cards.append(f'<div class="empty">{html.escape(str(detail))}</div>')

    codex = status.get("codex") or {}
    cx_cards: list[str] = []
    if codex.get("state") == "ok":
        for window in codex.get("windows") or []:
            cx_cards.append(
                _window_card(
                    window.get("window") or window.get("name") or "?",
                    window.get("used_percent"),
                    window.get("resets_at"),
                )
            )
    else:
        cx_cards.append(f'<div class="empty">{html.escape(str(codex.get("state") or "no data"))}</div>')

    activity = status.get("activity") or {}
    running = activity.get("running") or []
    chips = []
    chips.append(
        '<span class="chip live">working: ' + html.escape(", ".join(running)) + "</span>"
        if running
        else '<span class="chip">idle</span>'
    )
    if codex.get("plan"):
        chips.append(f'<span class="chip">Codex {html.escape(str(codex["plan"]))}</span>')
    if codex.get("total_tokens") is not None:
        chips.append(f'<span class="chip">{codex["total_tokens"]:,} tokens</span>')
    credits = codex.get("credits") or {}
    if credits.get("has_credits"):
        chips.append(f'<span class="chip">credits {html.escape(str(credits.get("balance") or "?"))}</span>')

    generated = _parse_reset(status.get("generated_at")) or datetime.now(timezone.utc)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="15">
<title>VibeBar</title>
<style>{PAGE_CSS}</style>
</head>
<body>
<header>
  <h1>VibeBar</h1>
  <div class="chips">{''.join(chips)}</div>
</header>
<main>
  {_agent_section("OpenCode", "5 hours · week · month", oc_cards)}
  {_agent_section("Codex", "5 hours · week", cx_cards)}
</main>
<footer>updated {generated.astimezone():%d %b %H:%M:%S} · remaining quota, refreshes every 15 s</footer>
</body>
</html>
"""


def render(status: dict, cfg: dict, widgets: Path, status_file: Path, page: Path) -> None:
    percent_mode = str(cfg["render"].get("percent_mode", "remaining"))
    widget_style = str(cfg["render"].get("widget_style", "ring"))
    gauge_width = int(cfg["render"].get("gauge_width", 12))
    max_width = int(cfg["render"].get("max_width", 240))
    agent_width = int(cfg["render"].get("agent_label_width", 16))

    for spec in WIDGET_SPECS:
        if widget_style == "ring":
            label, used = vibebar.window_values(status, spec)
            if label is None:
                title, remaining = "—", None
            else:
                # The ring sits between the label and the percentage, so the
                # title is only the number; the nbsp separates window groups.
                title = vibebar.display_percent(used, percent_mode) + "\u00a0"
                remaining = vibebar.display_value(used, "remaining")
            line = ring.widget_payload(title, remaining)
        elif widget_style == "pill":
            line = vibebar.render_pill_mtmr(status, spec, percent_mode, max_width)
        else:
            line = vibebar.render_bar_mtmr(
                status, spec, percent_mode, gauge_width, max_width
            )
        write_atomic(widgets / f"{spec.replace(':', '-')}.txt", line + "\n")

    activity = status.get("activity") or {}
    write_atomic(
        widgets / "agents-oc.txt",
        vibebar.render_agent_status("OC", activity.get("opencode") or {}, agent_width) + "\n",
    )
    write_atomic(
        widgets / "agents-cx.txt",
        vibebar.render_agent_status("CX", activity.get("codex") or {}, agent_width) + "\n",
    )

    combined = vibebar.render_mtmr(status, max_width, percent_mode)
    write_atomic(widgets / "all.txt", combined + "\n")
    write_atomic(status_file, json.dumps(status, ensure_ascii=False, indent=2) + "\n")
    write_atomic(page, status_page(status))


# --------------------------------------------------------------------------- #
# main loop
# --------------------------------------------------------------------------- #

def collect_fresh(current: dict | None, produce) -> dict:
    """Keep the last good result when a refresh fails transiently."""
    fresh = produce()
    if current is None or fresh.get("state") == "ok" or current.get("state") != "ok":
        return fresh
    return current


def run_once(cfg: dict, args: argparse.Namespace) -> None:
    if args.demo:
        busy_sessions, age = 1, 12
        oc = {"state": "working", "label": "vibebar", "busy": 1}
        cx = {"state": "ready", "label": "usagebar"}
    else:
        _, busy_sessions, age, oc, cx = activity_snapshot(cfg)
    limits = vibebar.collect_opencode(cfg, demo=args.demo)
    codex = vibebar.collect_codex(cfg, demo=args.demo)
    status = build_status(cfg, limits, codex, busy_sessions, age, oc, cx)
    render(status, cfg, args.widgets, args.status, args.page)


def run_forever(cfg: dict, args: argparse.Namespace) -> None:
    limits: dict | None = None
    codex: dict | None = None
    last_limits = last_codex = last_render = float("-inf")
    previous_busy: bool | None = None

    while True:
        try:
            _, busy_sessions, age, oc, cx = activity_snapshot(cfg, codex)
            codex_active = codex_is_active(cfg, age)
            busy = busy_sessions > 0 or codex_active
            now = time.monotonic()

            limits_interval = args.limits_interval if busy else args.limits_idle_interval
            limits_due = limits is None or now - last_limits >= limits_interval
            codex_interval = args.codex_interval if busy else args.codex_idle_interval
            codex_due = codex is None or now - last_codex >= codex_interval
            render_due = (
                limits_due
                or codex_due
                or busy != previous_busy
                or now - last_render >= (args.busy_interval if busy else args.idle_interval)
            )

            if limits_due:
                limits = collect_fresh(limits, lambda: vibebar.collect_opencode(cfg))
                last_limits = now

            if codex_due:
                codex = collect_fresh(codex, lambda: vibebar.collect_codex(cfg))
                last_codex = now

            if render_due and limits is not None and codex is not None:
                status = build_status(cfg, limits, codex, busy_sessions, age, oc, cx)
                render(status, cfg, args.widgets, args.status, args.page)
                last_render = now

            previous_busy = busy
        except Exception as exc:  # keep the daemon alive on a bad log or DB lock
            print(f"vibebar-daemon: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        time.sleep(max(args.poll, 0.5))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vibebar-daemon", description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--widgets", type=Path, default=DEFAULT_WIDGETS)
    parser.add_argument("--status", type=Path, default=DEFAULT_STATUS)
    parser.add_argument("--page", type=Path, default=DEFAULT_STATUS_HTML)
    parser.add_argument("--once", action="store_true", help="render once and exit")
    parser.add_argument("--demo", action="store_true", help="fake data")
    parser.add_argument("--poll", type=float, default=2.0, help="activity poll seconds")
    parser.add_argument("--busy-interval", type=float, default=3.0)
    parser.add_argument("--idle-interval", type=float, default=30.0)
    parser.add_argument("--limits-interval", type=float, default=60.0)
    parser.add_argument("--limits-idle-interval", type=float, default=300.0)
    parser.add_argument("--codex-interval", type=float, default=30.0)
    parser.add_argument("--codex-idle-interval", type=float, default=120.0)
    args = parser.parse_args(argv)

    cfg = vibebar.load_config(args.config)
    cfg["opencode"]["cache_seconds"] = 0  # the daemon owns the cadence

    try:
        if args.once:
            run_once(cfg, args)
        else:
            run_forever(cfg, args)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
