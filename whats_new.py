"""What's new, once per version (0.7.9). The last version the owner saw is kept in a small file in the data folder; when
the running version is newer (or nothing is kept yet), the CLI's first command prints a short note, the MCP server's
instructions ask the AI to mention the update once, and the Control Panel shows a banner with Dismiss. Nothing is sent
anywhere: the note is built from this install's own files, and Pro is looked up locally (the vault), never asked of
the Pro website.

A "Why Pro" part is added only while Pro isn't connected here, and the whats_new_why_pro setting switches it off.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from paths import data_path

SEEN_FILE = Path(os.environ.get("WHATS_NEW_FILE") or data_path("usage/whats_new.json"))
CHANGELOG = Path(__file__).with_name("CHANGELOG.md")  # used when it ships with the package; else BUILT_IN
BUILT_IN = (
    "Pasting a Pro key in the terminal shows a dot for each character, then the key's length and last 4 characters.",
    "doctor shows whether HomeShed Pro is connected on this machine.",
    "One clear way to connect HomeShed Pro, the same everywhere it's mentioned.",
    "This note: what changed, shown once after each update.",
)
# Fact-checked 14 Nov: each claim matches the Pro page.
# The one place to edit it: the CLI note and the Control Panel banner both read it from here. The connect hint
# (mavis_pro.CONNECT_HINT) follows.
WHY_PRO = (
    "Why HomeShed Pro (£4.99/month)? HomeShed stays free and complete. Pro adds:",
    "Did you know? One Pro membership unlocks every Pro feature across our products: both the Mavis AI assistant "
    "and HomeShed.",
    "- Every signed rule pack: Beginner Mode, Release Ready, Safe Operator, Team Sessions and Token Saver, with their "
    "updates.",
    "- Token Saver keeps your place across a Claude Code compaction.",
    "- The known-bugs feed: fixes other users already found, looked up when your AI hits an error.",
    "- Approve real actions inside the chat, on a card.",
    "- Tool sets and learned ranking for each app, plus a report of what the front door saved you.",
    "- Pro tools: the to-do list and trend signals.",
    "Packs you installed keep working if Pro ends. Cancel any time.",
)


def _key(version: str | None) -> tuple | None:
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", str(version or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def _current() -> str:
    from app_version import version
    return version()


FRESH_S = 86400  # a data folder with nothing older than a day is a new install, not an update


def _read() -> dict:
    try:
        d = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(**changes: str) -> None:
    d = {**_read(), **changes}
    SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SEEN_FILE.with_suffix(".part")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, SEEN_FILE)


def _new_install() -> bool:
    """No seen file and nothing in the data folder older than a day: a first run, which has nothing to announce.
    An install updated from before 0.7.9 has older files (the vault, usage logs) and so still gets the note."""
    import time
    from paths import DATA_DIR
    cutoff = time.time() - FRESH_S
    try:
        for i, p in enumerate(DATA_DIR.rglob("*")):
            if i > 2000:
                return False
            if p.is_file() and p.stat().st_mtime < cutoff:
                return False
    except OSError:
        return False
    return True


def seen(surface: str = "seen") -> str | None:
    v = _read().get(surface)
    return v if isinstance(v, str) else None


def pending(current: str | None = None, surface: str = "seen") -> str | None:
    """The running version when its note is unseen on this surface ("seen": the CLI and the panel, "mcp": the AI
    app's instructions), else None (a "dev" build never has one). A new install records itself as seen and says
    nothing."""
    current = current or _current()
    now = _key(current)
    if not now:
        return None
    if not SEEN_FILE.exists() and _new_install():
        _write(seen=current, mcp=current)
        return None
    before = _key(seen(surface)) or (_key(seen()) if surface == "mcp" else None)
    return current if before is None or now > before else None


def mark_seen(version: str | None = None, surface: str = "seen") -> str:
    version = version or _current()
    _write(**{surface: version})
    return version


def _bullets(section: str) -> list[str]:
    """A section's bullet lines, markup dropped, each cut at its first sentence (the public CHANGELOG's bullets are
    one long line each)."""
    out = []
    for ln in section.splitlines():
        if ln.strip()[:2] in ("- ", "* "):
            line = re.sub(r"\*\*|`", "", ln.strip()[2:]).strip()  # bold and code marks only: a tool name keeps its _
            first = re.match(r"(.+?[.!?])(?:\s|$)", line)
            out.append(first.group(1) if first else line)
    return [b for b in out if b]


def headlines(limit: int = 5, current: str | None = None) -> list[str]:
    """Up to 5 bullets from CHANGELOG.md, when it ships with the package: the running version's section ("## [0.7.9]"),
    else the first section with bullets (an empty "## [Unreleased]" sits on top in the public copy, 2026-11-15);
    BUILT_IN when there's no file or no bullets."""
    try:
        text = CHANGELOG.read_text(encoding="utf-8")
    except OSError:
        return list(BUILT_IN[:limit])
    sections = re.split(r"(?m)^## ", text)[1:]
    version = current or _current()
    heading = re.compile(rf"\[?{re.escape(version)}\]?(?:[\s-]|$)") if version else None
    mine = next((s for s in sections if heading and heading.match(s.lstrip())), None)
    lines = _bullets(mine) if mine else []
    if not lines:
        lines = next((b for b in map(_bullets, sections) if b), [])
    return lines[:limit] or list(BUILT_IN[:limit])


def _pro_connected() -> bool:
    try:
        import mavis_pro
        return bool(mavis_pro.vault.secret(mavis_pro.TOKEN))
    except Exception:  # noqa: BLE001 - an unreadable vault means not connected
        return False


def why_pro() -> list[str]:
    """The Why Pro lines and the connect hint, or [] when Pro is connected here or the setting is off."""
    import runtime_settings
    if _pro_connected() or not runtime_settings.get("whats_new_why_pro"):
        return []
    import mavis_pro
    return [*WHY_PRO, mavis_pro.CONNECT_HINT]


def note(current: str | None = None) -> dict | None:
    """{"version", "headlines", "why_pro"} while the running version's note is unseen, else None."""
    version = pending(current)
    return {"version": version, "headlines": headlines(), "why_pro": why_pro()} if version else None


def instruction_line() -> str:
    """For the MCP server's instructions, built once a start: shown on the first start after an update, then recorded
    for the AI app, so someone who only uses an AI app isn't told again on every start."""
    try:
        version = pending(surface="mcp")
        if version:
            mark_seen(version, surface="mcp")
    except Exception:  # noqa: BLE001 - a hint only; the server must start without it
        return ""
    return f" HomeShed was updated to {version}: mention it once, in one line." if version else ""


def text(n: dict) -> str:
    """The CLI's note."""
    out = [f"HomeShed was updated to {n['version']}. What's new:", *(f"  - {h}" for h in n["headlines"])]
    if n["why_pro"]:
        out += ["", *n["why_pro"]]
    return "\n".join(out) + "\n"
