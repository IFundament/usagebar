#!/usr/bin/env python3
"""VibeBar collector: OpenCode + Codex status for the Touch Bar.

Runs on Windows (development) and macOS (MTMR). Standard library only, so
there is nothing to install on the Mac beyond Python itself.

Output modes:
    --mtmr    one compact line for MTMR's shellStream widget
    --json    full status document
    --write   also persist the status document to disk
    --demo    fake data, no keys or logs needed
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

APP = "vibebar"
VERSION = "0.1.0"

DEFAULT_STATUS = "~/.vibebar/status.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "opencode": {
        "base_url": "https://opencode.ai/inference/go",
        "api_key_env": "OPENCODE_API_KEY",
        "timeout": 8,
        "cache_seconds": 12,
        "cache_file": "~/.vibebar/usage-cache.json",
    },
    "codex": {
        "home": "~/.codex",
        "max_sessions": 5,
        "active_seconds": 90,
    },
    "render": {
        "max_width": 240,
        "percent_mode": "remaining",
        "widget_style": "ring",
        "gauge_width": 12,
        "agent_label_width": 16,
    },
}


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #

def expand(value: str | os.PathLike[str]) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value))))


def num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def pct(value: Any) -> str:
    v = num(value)
    if v is None:
        return "—"
    return f"{max(0, min(999, int(round(v))))}%"


def display_value(used: Any, mode: str = "remaining") -> float | None:
    value = num(used)
    if value is None:
        return None
    shown = 100.0 - value if mode == "remaining" else value
    return max(0.0, min(100.0, shown))


def display_percent(used: Any, mode: str = "remaining") -> str:
    """Turn an API 'used' percentage into what the widget shows."""
    shown = display_value(used, mode)
    if shown is None:
        return "—"
    return f"{int(round(shown))}%"


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: Path | None = None) -> dict[str, Any]:
    candidates = []
    if path is not None:
        candidates.append(expand(path))
    env_path = os.environ.get("VIBEBAR_CONFIG")
    if env_path:
        candidates.append(expand(env_path))
    candidates.append(Path.home() / ".vibebar" / "config.json")

    for candidate in candidates:
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                print(f"vibebar: bad config {candidate}: {exc}", file=sys.stderr)
                continue
            if isinstance(data, dict):
                return deep_merge(DEFAULT_CONFIG, data)
    return DEFAULT_CONFIG


def get_json(url: str, token: str | None = None, timeout: float = 8.0) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": f"{APP}/{VERSION}", "Accept": "application/json"}
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def tail_lines(path: Path, max_bytes: int = 1_000_000) -> list[str]:
    """Last lines of a possibly large file, without loading all of it."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size > max_bytes:
            handle.seek(size - max_bytes)
            handle.readline()  # drop the partial first line
        data = handle.read()
    return data.decode("utf-8", errors="replace").splitlines()


def walk_dicts(value: Any):
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            yield current
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


# --------------------------------------------------------------------------- #
# OpenCode Go usage
# --------------------------------------------------------------------------- #

def read_usage_cache(path: Path, ttl: float) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        age = time.time() - float(data.get("cached_at", 0))
    except (TypeError, ValueError):
        return None
    if age < 0 or age > ttl:
        return None
    result = data.get("result")
    return result if isinstance(result, dict) else None


def write_usage_cache(path: Path, result: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps({"cached_at": time.time(), "result": result}),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError:
        pass


def parse_moment(value: Any) -> datetime | None:
    """Epoch seconds or an ISO-8601 string as an aware datetime."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return None


def window_expired(value: Any) -> bool:
    """True when a window's reset moment is already in the past."""
    moment = parse_moment(value)
    return moment is not None and moment <= datetime.now(timezone.utc)


def collect_opencode(cfg: dict[str, Any], demo: bool = False) -> dict[str, Any]:
    if demo:
        return {
            "state": "ok",
            "windows": {
                "rolling": {"percent": 12, "status": "ok", "resets_at": None},
                "weekly": {"percent": 45, "status": "ok", "resets_at": None},
                "monthly": {"percent": 42, "status": "ok", "resets_at": None},
            },
        }

    section = cfg["opencode"]
    cache_ttl = float(section.get("cache_seconds", 12))
    cache_path = expand(section.get("cache_file", "~/.vibebar/usage-cache.json"))
    if cache_ttl > 0:
        cached = read_usage_cache(cache_path, cache_ttl)
        if cached is not None:
            return cached

    token = os.environ.get(str(section.get("api_key_env", ""))) or section.get("api_key")
    if not token:
        return {"state": "no_key"}

    url = str(section["base_url"]).rstrip("/") + "/v1/usage"
    try:
        payload = get_json(url, str(token), float(section.get("timeout", 8)))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
            payload = json.loads(body)
            detail = (payload.get("error") or {}).get("message") or body[:200]
        except (ValueError, AttributeError):
            detail = ""
        return {"state": "http_error", "code": exc.code, "error": detail}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"state": "error", "error": f"{type(exc).__name__}: {exc}"}
    except json.JSONDecodeError:
        return {"state": "error", "error": "invalid json"}

    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return {"state": "error", "error": "no usage in response"}

    windows: dict[str, Any] = {}
    for name in ("rolling", "weekly", "monthly"):
        meter = usage.get(name)
        if isinstance(meter, dict):
            entry = {
                "percent": num(meter.get("percent")),
                "status": meter.get("status") or "ok",
                "resets_at": meter.get("resetsAt"),
            }
            if window_expired(entry["resets_at"]):
                # The API answered from a snapshot older than its own reset:
                # the percentage describes the window that just ended.
                entry["percent"] = 0
                entry["status"] = "ok"
                entry["resets_at"] = None
                entry["stale_reset"] = True
            windows[name] = entry
    result = {"state": "ok", "windows": windows}
    if cache_ttl > 0:
        write_usage_cache(cache_path, result)
    return result


# --------------------------------------------------------------------------- #
# Codex session logs
# --------------------------------------------------------------------------- #

@dataclass
class CodexSnapshot:
    windows: list[dict[str, Any]] = field(default_factory=list)
    plan: str | None = None
    limit_id: str | None = None
    total_tokens: int | None = None
    reached: str | None = None
    credits: dict[str, Any] | None = None
    cwd: str | None = None


def window_label(minutes: Any) -> str | None:
    value = num(minutes)
    if value is None or value <= 0:
        return None
    if value % 1440 == 0:
        return f"{int(value // 1440)}d"
    if value % 60 == 0:
        return f"{int(value // 60)}h"
    return f"{int(value)}m"


def find_rate_limits(obj: Any) -> dict[str, Any] | None:
    for node in walk_dicts(obj):
        candidate = node.get("rate_limits")
        if isinstance(candidate, dict) and (
            "primary" in candidate or "secondary" in candidate
        ):
            return candidate
        if "primary" in node and "secondary" in node:
            return node
    return None


def parse_rollout(path: Path, max_bytes: int = 1_000_000) -> CodexSnapshot:
    snapshot = CodexSnapshot()
    try:
        lines = tail_lines(path, max_bytes)
    except OSError:
        return snapshot

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue

        if not snapshot.cwd and isinstance(obj.get("payload"), dict):
            cwd = obj["payload"].get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                snapshot.cwd = cwd

        limits = find_rate_limits(obj)
        if limits:
            windows: list[dict[str, Any]] = []
            for name in ("primary", "secondary"):
                window = limits.get(name)
                if isinstance(window, dict):
                    resets_at = window.get("resets_at")
                    resets_in = window.get("resets_in_seconds")
                    if resets_in is None and isinstance(resets_at, (int, float)):
                        resets_in = int(resets_at - time.time())
                    entry = {
                        "name": name,
                        "used_percent": num(window.get("used_percent")),
                        "window_minutes": window.get("window_minutes"),
                        "window": window_label(window.get("window_minutes")),
                        "resets_at": resets_at,
                        "resets_in_seconds": resets_in,
                    }
                    if window_expired(resets_at):
                        # Codex only writes a snapshot while it runs, so the
                        # last one can describe a window that has since reset.
                        entry["used_percent"] = 0
                        entry["resets_at"] = None
                        entry["resets_in_seconds"] = None
                        entry["stale_reset"] = True
                    windows.append(entry)
            if windows:
                snapshot.windows = windows
                if limits.get("plan_type"):
                    snapshot.plan = limits.get("plan_type")
                if limits.get("limit_id"):
                    snapshot.limit_id = limits.get("limit_id")
                # An alert recorded before a reset no longer applies.
                reached = limits.get("rate_limit_reached_type")
                stale = {w["name"] for w in windows if w.get("stale_reset")}
                if reached and str(reached) in stale:
                    reached = None
                if reached:
                    snapshot.reached = reached
                if isinstance(limits.get("credits"), dict):
                    snapshot.credits = limits.get("credits")

        for node in walk_dicts(obj):
            info = node.get("info")
            if isinstance(info, dict):
                totals = info.get("total_token_usage")
                if isinstance(totals, dict) and isinstance(totals.get("total_tokens"), int):
                    snapshot.total_tokens = totals["total_tokens"]
    return snapshot


def collect_codex(cfg: dict[str, Any], demo: bool = False) -> dict[str, Any]:
    if demo:
        return {
            "state": "ok",
            "windows": [
                {
                    "name": "primary",
                    "used_percent": 81,
                    "window_minutes": 300,
                    "window": "5h",
                    "resets_at": None,
                    "resets_in_seconds": 4200,
                },
                {
                    "name": "secondary",
                    "used_percent": 23,
                    "window_minutes": 10080,
                    "window": "7d",
                    "resets_at": None,
                    "resets_in_seconds": 300000,
                },
            ],
            "plan": "plus",
            "limit_id": "codex",
            "reached": None,
            "credits": {"has_credits": False, "unlimited": False, "balance": "0"},
            "total_tokens": 1_284_000,
            "last_activity_s": 12,
        }

    section = cfg["codex"]
    sessions = expand(section["home"]) / "sessions"
    if not sessions.is_dir():
        return {"state": "no_data"}

    files = sorted(
        sessions.glob("**/rollout-*.jsonl"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    if not files:
        return {"state": "no_data"}

    newest = parse_rollout(files[0])
    best = newest if newest.windows else None

    if best is None:
        for candidate in files[1: max(int(section.get("max_sessions", 5)), 1)]:
            snapshot = parse_rollout(candidate)
            if snapshot.windows:
                best = snapshot
                break

    try:
        age = int(time.time() - files[0].stat().st_mtime)
    except OSError:
        age = None

    state = "ok" if best else "no_limits"
    return {
        "state": state,
        "windows": best.windows if best else [],
        "plan": (best.plan if best else newest.plan),
        "limit_id": (best.limit_id if best else newest.limit_id),
        "reached": (best.reached if best else None),
        "credits": (best.credits if best else None),
        "total_tokens": newest.total_tokens,
        "last_activity_s": age,
        "cwd": best.cwd if best and best.cwd else newest.cwd,
    }


# --------------------------------------------------------------------------- #
# running agents
# --------------------------------------------------------------------------- #

def running_agents() -> list[str]:
    found: set[str] = set()
    try:
        if os.name == "nt":
            output = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
        else:
            output = subprocess.run(
                ["ps", "-axo", "comm="],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
    except (OSError, subprocess.SubprocessError):
        return []

    for line in output.lower().splitlines():
        for agent in ("codex", "opencode"):
            if agent in line:
                found.add(agent)
    return sorted(found)


def collect_activity(cfg: dict[str, Any], codex: dict[str, Any], demo: bool = False) -> dict[str, Any]:
    if demo:
        return {"running": ["codex"], "codex_active": True, "codex_idle_s": 12}

    threshold = int(cfg["codex"].get("active_seconds", 90))
    age = codex.get("last_activity_s")
    return {
        "running": running_agents(),
        "codex_active": isinstance(age, int) and age <= threshold,
        "codex_idle_s": age,
    }


# --------------------------------------------------------------------------- #
# rendering
# --------------------------------------------------------------------------- #

def tightest_window(windows: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    if not windows:
        return None
    return max(windows.items(), key=lambda item: item[1].get("percent") or -1)


OPENCODE_LABELS = {"rolling": "5h", "weekly": "7d", "monthly": "30d"}


def _opencode_segment(status: dict[str, Any], percent_mode: str) -> tuple[str, bool]:
    opencode = status.get("opencode") or {}
    if opencode.get("state") == "no_key":
        return "OC no key", False
    if opencode.get("state") != "ok":
        return "OC —", False

    windows = opencode.get("windows") or {}
    if not windows:
        return "OC —", False

    chunks = [
        f"{OPENCODE_LABELS.get(name, name)} "
        f"{display_percent(meter.get('percent'), percent_mode)}"
        for name, meter in windows.items()
    ]
    limited = any(
        meter.get("status") == "rate-limited" or (meter.get("percent") or 0) >= 100
        for meter in windows.values()
    )
    return "OC " + " ".join(chunks), limited


def _codex_segment(status: dict[str, Any], percent_mode: str) -> tuple[str, bool]:
    codex = status.get("codex") or {}
    windows = codex.get("windows") or []
    if codex.get("state") != "ok":
        return "CX —", False
    if not windows:
        return "CX —", bool(codex.get("reached"))

    chunks = [
        f"{window.get('window') or window.get('name') or '?'} "
        f"{display_percent(window.get('used_percent'), percent_mode)}"
        for window in windows
    ]
    limited = bool(codex.get("reached")) or any(
        (window.get("used_percent") or 0) >= 100 for window in windows
    )
    return "CX " + " ".join(chunks), limited


def render_mtmr(
    status: dict[str, Any], max_width: int = 240, percent_mode: str = "remaining"
) -> str:
    opencode, oc_limited = _opencode_segment(status, percent_mode)
    codex, cx_limited = _codex_segment(status, percent_mode)

    parts = [opencode, codex]
    line = " · ".join(parts)
    if oc_limited or cx_limited:
        line = "⛔ " + line
    return line[:max_width]


def render_agent_mtmr(
    status: dict[str, Any],
    agent: str,
    percent_mode: str = "remaining",
    max_width: int = 240,
) -> str:
    if agent == "oc":
        segment, limited = _opencode_segment(status, percent_mode)
    elif agent == "cx":
        segment, limited = _codex_segment(status, percent_mode)
    else:
        return render_mtmr(status, max_width, percent_mode)

    line = ("⛔ " if limited else "") + segment
    return line[:max_width]


# The Touch Bar draws a block glyph at the full 15pt width, so eight of them are
# wider than the widget and push the percentage out of view. The scale is drawn
# with background-coloured spaces instead: ANSI SGR background codes give it
# colour, and a space advances ~4pt at 15pt, so seven cells stay compact.
ANSI_RESET = "\x1b[0m"
GAUGE_TRACK = "\x1b[100m"  # bright black (#565656), visible on the black bar


def gauge_colour(remaining: float | None) -> str:
    """Background colour of the filled part: white, amber when low, red when low."""
    if remaining is None:
        return ""
    if remaining < 20:
        return "\x1b[41m"
    if remaining < 50:
        return "\x1b[43m"
    return "\x1b[107m"


def gauge(fill: float | None, remaining: float | None, width: int = 7) -> str:
    """A proportional scale drawn with background-coloured spaces.

    `fill` is what the widget shows (so the scale always matches the number),
    `remaining` picks the colour (so "used" mode still warns by what is left).
    """
    width = max(1, int(width))
    ratio = 0.0 if fill is None else max(0.0, min(100.0, fill)) / 100.0
    # Floor, so the scale never looks fuller than it is: a cell lights up only
    # when the whole cell is available.
    filled = int(ratio * width)
    parts = []
    if filled:
        parts.append(gauge_colour(remaining) + " " * filled)
    if filled < width:
        parts.append(GAUGE_TRACK + " " * (width - filled))
    parts.append(ANSI_RESET)
    return "".join(parts)


def window_values(status: dict[str, Any], spec: str) -> tuple[str | None, Any]:
    """(display label, used percent) for a widget spec, or (None, None)."""
    agent, _, wanted = spec.partition(":")
    wanted = wanted or agent

    if agent == "oc":
        opencode = status.get("opencode") or {}
        if opencode.get("state") != "ok":
            return None, None
        for name, meter in (opencode.get("windows") or {}).items():
            display_label = OPENCODE_LABELS.get(name, name)
            if wanted in (name, display_label):
                return display_label, meter.get("percent")
    elif agent == "cx":
        codex = status.get("codex") or {}
        if codex.get("state") != "ok":
            return None, None
        for window in codex.get("windows") or []:
            display_label = window.get("window") or window.get("name")
            if wanted in (window.get("name"), display_label):
                return display_label, window.get("used_percent")
    return None, None


def pill_style(remaining: float | None) -> tuple[str, str]:
    """(background, foreground) for the status pill.

    Only codes below 40 are foreground ones: MTMR's ANSI helper treats every
    code >= 40 as a background, so 90-97 (bright ink) would paint a second
    white plate behind the text instead of colouring it.
    """
    if remaining is None:
        return "", ""
    if remaining < 20:
        return "\x1b[41m", ""  # red bezel, default white ink
    if remaining < 50:
        return "\x1b[103m", "\x1b[30m"  # soft yellow bezel, black ink
    return "\x1b[100m", ""  # #565656 bezel, default white ink


def render_pill_mtmr(
    status: dict[str, Any],
    spec: str,
    percent_mode: str = "remaining",
    max_width: int = 240,
) -> str:
    label, used = window_values(status, spec)
    if label is None:
        agent, _, wanted = spec.partition(":")
        return f"{wanted or agent} —"
    remaining = display_value(used, "remaining")
    percent = display_percent(used, percent_mode)
    background, ink = pill_style(remaining)
    return f"{background}{ink}{label} {percent}{ANSI_RESET}"


AGENT_DOTS = {
    "working": "\x1b[36m●\x1b[0m",   # cyan: bright enough to read on the black bar
    "ready": "\x1b[32m●\x1b[0m",     # green: alive but waiting
    "waiting": "\x1b[33m●\x1b[0m",   # yellow: needs a human
    "idle": "○",                      # hollow: nothing running
}


def render_agent_status(name: str, info: dict[str, Any], width: int = 16) -> str:
    """One compact agent cell: `OC ● project`."""
    state = str((info or {}).get("state") or "idle")
    label = " ".join(str((info or {}).get("label") or "").split())
    if width > 1 and len(label) > width:
        label = label[: width - 1].rstrip() + "…"
    dot = AGENT_DOTS.get(state, AGENT_DOTS["idle"])
    return f"{name} {dot} {label}".rstrip()


def render_bar_mtmr(
    status: dict[str, Any],
    spec: str,
    percent_mode: str = "remaining",
    gauge_width: int = 0,
    max_width: int = 240,
) -> str:
    label, used = window_values(status, spec)
    if label is None:
        agent, _, wanted = spec.partition(":")
        return f"{wanted or agent} —"[:max_width]

    shown = display_value(used, percent_mode)
    remaining = display_value(used, "remaining")
    percent = display_percent(used, percent_mode)
    if gauge_width > 0:
        line = f"{label} {gauge(shown, remaining, gauge_width)} {percent}"
    else:
        line = f"{label} {percent}"
    return line[:max_width]


def collect_status(cfg: dict[str, Any], demo: bool = False) -> dict[str, Any]:
    opencode = collect_opencode(cfg, demo=demo)
    codex = collect_codex(cfg, demo=demo)
    activity = collect_activity(cfg, codex, demo=demo)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "opencode": opencode,
        "codex": codex,
        "activity": activity,
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=APP, description=__doc__)
    parser.add_argument("--config", type=Path, help="path to config.json")
    parser.add_argument("--demo", action="store_true", help="use fake data")
    parser.add_argument("--json", action="store_true", help="print full status as JSON")
    parser.add_argument(
        "--mtmr",
        nargs="?",
        const="all",
        metavar="SPEC",
        help="MTMR line: all | oc | cx | oc:5h | oc:7d | oc:30d | cx:5h | cx:7d",
    )
    parser.add_argument(
        "--write",
        nargs="?",
        const=DEFAULT_STATUS,
        metavar="PATH",
        help=f"write status JSON (default: {DEFAULT_STATUS})",
    )
    parser.add_argument("--watch", type=float, metavar="SECONDS", help="repeat forever")
    return parser


def emit(cfg: dict[str, Any], args: argparse.Namespace) -> str:
    status = collect_status(cfg, demo=args.demo)

    if args.write:
        path = expand(args.write)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    if args.json:
        return json.dumps(status, ensure_ascii=False, indent=2)

    percent_mode = str(cfg["render"].get("percent_mode", "remaining"))
    max_width = int(cfg["render"].get("max_width", 240))
    gauge_width = int(cfg["render"].get("gauge_width", 7))
    mode = args.mtmr or "all"
    if ":" in mode:
        return render_bar_mtmr(status, mode, percent_mode, gauge_width, max_width)
    if mode in ("oc", "cx"):
        return render_agent_mtmr(status, mode, percent_mode, max_width)
    return render_mtmr(status, max_width, percent_mode)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except OSError:
            pass

    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)

    if not args.watch:
        print(emit(cfg, args), flush=True)
        return 0

    try:
        while True:
            print(emit(cfg, args), flush=True)
            time.sleep(max(args.watch, 1.0))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
