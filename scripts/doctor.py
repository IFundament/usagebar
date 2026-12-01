#!/usr/bin/env python3
"""Doctor for a VibeBar install: checks every moving part, says what to fix.

    python3 scripts/doctor.py

Runs fine on any OS, but the MTMR and launchd checks only make sense on macOS.
Standard library only, no side effects: it reads state and runs the collector
once, nothing else.
"""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import struct
import subprocess
import sys
from pathlib import Path

# Windows terminals default to a legacy code page and choke on ✓/✗.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".vibebar"
WIDGETS = STATE / "widgets"
ITEMS = Path.home() / "Library" / "Application Support" / "MTMR" / "items.json"
CODEX_HOME = Path.home() / ".codex"
LABEL = "local.vibebar.daemon"
SPECS = ["oc-5h", "oc-7d", "oc-30d", "cx-5h", "cx-7d"]
PID_FILE_HINT = "reinstall: ./scripts/install-mac.sh"

TTY = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
G = "\033[32m" if TTY else ""
Y = "\033[33m" if TTY else ""
R = "\033[31m" if TTY else ""
B = "\033[1m" if TTY else ""
N = "\033[0m" if TTY else ""


class Report:
    def __init__(self) -> None:
        self.failures = 0
        self.warnings = 0

    def section(self, title: str) -> None:
        print(f"\n{B}{title}{N}")

    def ok(self, message: str) -> None:
        print(f"  {G}✓{N} {message}")

    def warn(self, message: str, fix: str = "") -> None:
        self.warnings += 1
        print(f"  {Y}!{N} {message}")
        if fix:
            print(f"     {fix}")

    def bad(self, message: str, fix: str = "") -> None:
        self.failures += 1
        print(f"  {R}✗{N} {message}")
        if fix:
            print(f"     {fix}")


def run(*command: str, timeout: float = 8) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def age_text(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


def check_system(report: Report) -> None:
    report.section("System")
    if sys.platform == "darwin":
        version = platform.mac_ver()[0] or "?"
        report.ok(f"macOS {version}")
    else:
        report.warn(
            f"not macOS ({sys.platform}) — MTMR and launchd checks are skipped",
            "run this on the Mac that has the Touch Bar",
        )

    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info >= (3, 9):
        report.ok(f"python {version} ({sys.executable})")
    else:
        report.bad(
            f"python {version} is too old",
            "brew install python@3.12, then rerun ./scripts/install-mac.sh",
        )


def check_mtmr(report: Report) -> None:
    report.section("MTMR")
    if sys.platform != "darwin":
        report.warn("MTMR checks need macOS")
        return

    app = Path("/Applications/MTMR.app")
    if app.is_dir():
        report.ok("MTMR.app is installed")
    else:
        report.bad("MTMR.app is missing", "brew install --cask mtmr")

    process = run("pgrep", "-x", "MTMR")
    if process and process.returncode == 0:
        report.ok(f"MTMR is running (pid {process.stdout.strip().splitlines()[0]})")
    else:
        report.warn("MTMR is not running", "open -a MTMR")

    version = run("defaults", "read",
                  str(app / "Contents" / "Info.plist"), "CFBundleShortVersionString")
    if version and version.returncode == 0:
        text = version.stdout.strip()
        numbers = re.findall(r"\d+", text)[:2]
        major, minor = (int(n) for n in (numbers + ["0", "0"])[:2])
        # The meter is a PNG handed over as script JSON; that arrived in 2026's
        # 0.28, so anything older would print the raw JSON on the bar.
        if (major, minor) >= (0, 28):
            report.ok(f"MTMR {text} understands the script JSON output")
        else:
            report.bad(
                f"MTMR {text} predates the script JSON output (needs 0.28+)",
                "brew upgrade --cask mtmr",
            )

    if not ITEMS.is_file():
        report.bad(f"preset is missing: {ITEMS}", PID_FILE_HINT)
        return

    try:
        items = json.loads(ITEMS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.bad(f"preset is not valid JSON: {exc}", PID_FILE_HINT)
        return

    shell = [item for item in items if item.get("type") == "shellScriptTitledButton"]
    icons = [item for item in items if item.get("type") == "staticButton"]
    names = set()
    for item in shell:
        inline = (item.get("source") or {}).get("inline", "")
        if "widgets/" in inline:
            names.add(inline.split("widgets/")[1].split(".txt")[0])

    expected = set(SPECS)
    if names == expected and len(shell) == len(SPECS):
        report.ok(f"preset has all {len(SPECS)} quota widgets")
    else:
        report.bad(
            f"preset widgets {sorted(names) or 'none'}, expected {sorted(expected)}",
            PID_FILE_HINT,
        )

    if len(icons) == 2 and all(
        (item.get("image") or {}).get("base64") for item in icons
    ):
        report.ok("preset has both agent logos")
    elif len(icons) == 2:
        report.warn("preset icons are not embedded PNGs", PID_FILE_HINT)
    else:
        report.warn(f"preset has {len(icons)} icon widget(s), expected 2")

    escapes = [item for item in items if item.get("type") == "exitTouchbar"]
    if escapes:
        report.ok("preset has an exit button that restores the system bar")
    else:
        report.warn("no exitTouchbar widget — there is no way back to the system bar")

    raw = json.dumps(items)
    if "__HOME__" in raw or "__VIBEBAR__" in raw:
        report.bad(
            "preset still contains __HOME__/__VIBEBAR__ placeholders",
            PID_FILE_HINT,
        )
    else:
        report.ok("preset paths are resolved")


def check_config(report: Report) -> None:
    report.section("Config")
    config = STATE / "config.json"

    if not config.is_file():
        if os.environ.get("OPENCODE_API_KEY"):
            report.ok("no config.json, using OPENCODE_API_KEY from the environment")
        else:
            report.bad(
                f"no {config} and no OPENCODE_API_KEY — Go quotas cannot load",
                'mkdir -p ~/.vibebar && echo \'{ "opencode": { "api_key": "oc_sk_..." } }\' '
                "> ~/.vibebar/config.json",
            )
    else:
        mode = config.stat().st_mode & 0o777
        if mode == 0o600:
            report.ok("config.json permissions are 600")
        else:
            report.warn(
                f"config.json permissions are {mode:o}, expected 600",
                f"chmod 600 {config}",
            )
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            report.bad(f"config.json does not parse: {exc}")
            data = {}

        key = (data.get("opencode") or {}).get("api_key") or os.environ.get(
            "OPENCODE_API_KEY", ""
        )
        if not key:
            report.warn(
                "no opencode.api_key — OpenCode bars will show as unavailable",
                "add the key to ~/.vibebar/config.json",
            )
        elif "..." in key or len(key) < 16:
            report.bad(
                "opencode.api_key still looks like the oc_sk_... placeholder",
                "put the real key in ~/.vibebar/config.json",
            )
        else:
            report.ok(f"OpenCode key is set ({key[:7]}…, {len(key)} chars)")

        mode = (data.get("render") or {}).get("percent_mode", "remaining")
        meaning = "shows what is left" if mode == "remaining" else "shows what was spent"
        report.ok(f"percent_mode = {mode} ({meaning})")

    if CODEX_HOME.is_dir():
        report.ok(f"Codex home found: {CODEX_HOME}")
    else:
        report.warn(
            f"no {CODEX_HOME} — Codex bars stay empty until Codex runs once",
        )


def check_collector(report: Report) -> None:
    report.section("Collector (one-shot)")
    script = ROOT / "collector" / "vibebar.py"
    if not script.is_file():
        report.bad(f"collector not found: {script}")
        return

    process = run(sys.executable, str(script), "--mtmr", timeout=30)
    if process is None:
        report.bad("collector could not be started")
        return
    if process.returncode != 0:
        error = (process.stderr or process.stdout).strip().splitlines()
        report.bad(
            "collector failed: " + (error[-1] if error else f"exit {process.returncode}")
        )
        return

    line = process.stdout.strip()
    if not line:
        report.warn("collector printed nothing")
    elif "%" not in line:
        report.warn(f"collector output has no percentages: {line!r}")
    else:
        report.ok(f"collector output: {line}")

    if "error" in line.lower() or "unavailable" in line.lower():
        report.warn(
            "collector reports an error in its output",
            "rerun it with --json to see the full message",
        )


def check_daemon(report: Report) -> None:
    report.section("Daemon (launchd)")
    if sys.platform != "darwin":
        report.warn("launchd checks need macOS")
        return

    uid = current_uid()
    domain = f"gui/{uid}/{LABEL}"
    printed = run("launchctl", "print", domain)
    if not printed or printed.returncode != 0:
        report.bad(
            f"agent {LABEL} is not loaded",
            PID_FILE_HINT,
        )
        return

    text = printed.stdout
    state = re.search(r"^\s*state = (\S+)", text, re.M)
    pid = re.search(r"^\s*pid = (\d+)", text, re.M)
    last = re.search(r"^\s*last exit code = (\d+)", text, re.M)

    if state and state.group(1) == "running":
        report.ok(f"agent is running (pid {pid.group(1) if pid else '?'})")
    else:
        report.bad(
            f"agent state is {state.group(1) if state else 'unknown'}",
            f"launchctl kickstart -k {domain}",
        )

    if last and last.group(1) != "0":
        report.warn(
            f"previous run exited with code {last.group(1)}",
            "check ~/.vibebar/daemon.err",
        )


def check_widgets(report: Report) -> None:
    report.section("Widget files")
    if not WIDGETS.is_dir():
        report.bad(f"{WIDGETS} is missing", PID_FILE_HINT)
        return

    now = time_now()
    for spec in SPECS:
        path = WIDGETS / f"{spec}.txt"
        if not path.is_file():
            report.bad(f"{path.name} is missing", PID_FILE_HINT)
            continue

        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            report.bad(f"{path.name} is unreadable: {exc}")
            continue

        if not content.strip():
            report.warn(f"{path.name} is empty — the window may be unavailable")
            continue

        title, note = content.strip(), ""
        if title.startswith("{"):
            try:
                payload = json.loads(title)
                title = str(payload.get("title") or "")
                encoded = (payload.get("image") or {}).get("base64")
                if encoded:
                    png = base64.b64decode(encoded)
                    if png[:8] == b"\x89PNG\r\n\x1a\n":
                        width, height = struct.unpack(">II", png[16:24])
                        note = f", meter {width}x{height}"
                    else:
                        report.warn(f"{path.name} image is not a PNG")
            except (ValueError, KeyError) as exc:
                report.bad(f"{path.name} payload does not parse: {exc}")
                continue

        if "%" not in title:
            report.warn(f"{path.name} has no percentage: {title!r}")
            continue

        age = age_text(now - path.stat().st_mtime)
        if now - path.stat().st_mtime > 600:
            report.warn(
                f"{path.name} is stale ({age} old): {title}{note}",
                "the daemon may be stuck: launchctl kickstart -k "
                f"gui/{current_uid()}/{LABEL}",
            )
        else:
            report.ok(f"{path.name} (updated {age} ago): {title}{note}")

    legacy = WIDGETS / "activity.txt"
    if legacy.exists():
        report.warn(
            "legacy activity.txt is still there",
            "rm ~/.vibebar/widgets/activity.txt",
        )


def check_page(report: Report) -> None:
    report.section("Status page")
    page = STATE / "status.html"
    if not page.is_file():
        report.bad(f"{page} is missing", PID_FILE_HINT)
        return

    age = age_text(time_now() - page.stat().st_mtime)
    html = page.read_text(encoding="utf-8", errors="ignore")
    if "<main>" not in html:
        report.warn("status.html does not look like the generated page")
    elif time_now() - page.stat().st_mtime > 900:
        report.warn(f"status.html is stale ({age} old)", "the daemon is not refreshing")
    else:
        report.ok(f"status.html is fresh (updated {age} ago)")


def check_logs(report: Report) -> None:
    report.section("Logs")
    err = STATE / "daemon.err"
    if not err.is_file() or err.stat().st_size == 0:
        report.ok("daemon.err is empty")
    else:
        tail = err.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-3:]
        report.warn("daemon.err has content:")
        for line in tail:
            print(f"     {line}")

    log = STATE / "daemon.log"
    if log.is_file() and log.stat().st_size:
        tail = log.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-1:]
        if tail:
            report.ok(f"last daemon.log line: {tail[0]}")


def time_now() -> float:
    import time

    return time.time()


def current_uid() -> int:
    return os.getuid() if hasattr(os, "getuid") else 0


def main() -> int:
    report = Report()
    print(f"{B}VibeBar doctor{N}  root={ROOT}")

    check_system(report)
    check_config(report)
    check_collector(report)
    check_daemon(report)
    check_widgets(report)
    check_page(report)
    check_mtmr(report)
    check_logs(report)

    print()
    if report.failures:
        print(f"{R}{report.failures} problem(s) to fix{N}")
        return 1
    if report.warnings:
        print(f"{Y}works, {report.warnings} warning(s){N}")
    else:
        print(f"{G}everything looks good{N}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
