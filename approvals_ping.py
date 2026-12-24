"""A phone note when shop requests wait for the owner's tap (added 2026-11-10).

On 10 Nov four relist publishes sat in the Control Panel's approvals bar until they nearly expired: nothing told the
owner they were there. Every CHECK_S this looks at the shop queue (printify_pending: Printify publishes, live-product
updates and Etsy listing edits) and sends ONE note for the requests that are new since the last look (a burst arrives
as one note, after SETTLE_S), saying what each is, its id and when it expires; and one reminder per request when less
than REMIND_S is left. Requests an app's owner_approval already approved (held only by a daily limit) aren't the
owner's to tap, so they're left out. Nothing is sent when nothing waits. Which ids were told is kept in PINGED_FILE so
a restart doesn't repeat a note.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from paths import data_path

PINGED_FILE = Path(os.environ.get("APPROVALS_PING_FILE") or data_path("usage/approvals_pinged.json"))
CHECK_S = 300
SETTLE_S = 120       # a request younger than this waits for the next look, so a batch of 4 is one note
REMIND_S = 4 * 3600  # one reminder when less than this is left
MAX_LINES = 8
_lock = threading.Lock()


def _when(ts: float) -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts, ZoneInfo("Europe/London")).strftime("%a %H:%M")
    except Exception:  # noqa: BLE001 - no tz data: UTC is still right
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%a %H:%M UTC")


def _load() -> dict:
    try:
        d = json.loads(PINGED_FILE.read_text(encoding="utf-8"))
        return {"new": dict(d.get("new") or {}), "remind": dict(d.get("remind") or {})}
    except (OSError, ValueError, AttributeError):
        return {"new": {}, "remind": {}}


def _save(state: dict, live: set[str]) -> None:
    state = {k: {i: t for i, t in v.items() if i in live} for k, v in state.items()}  # forget decided ones
    PINGED_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PINGED_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, PINGED_FILE)


def _line(i: dict, expires: float) -> str:
    kind = i.get("action") or "publish"
    return f"- {kind} {i['id']}: {str(i.get('summary') or '')[:90]} (expires {_when(expires)})"


def check(now: float | None = None, send=None) -> dict:
    """One look: returns {"new": [ids told], "reminded": [ids told]}. send(message, title, priority, tags) for tests."""
    import printify_pending as pp
    now = time.time() if now is None else now
    if send is None:
        from tools.notify.send import send as _send

        def send(message, title, priority, tags):
            _send(message, title=title, priority=priority, tags=tags)
    with _lock:
        state = _load()
        items = [i for i in pp.list_pending() if not i.get("owner_approval") or i.get("last_error")]
        live = {i["id"] for i in items}
        due = [i for i in items if i["id"] not in state["remind"]
               and float(i.get("at") or 0) + pp.TTL_S - now <= REMIND_S]
        new = [i for i in items if i["id"] not in state["new"] and i not in due
               and now - float(i.get("at") or 0) >= SETTLE_S]
        out = {"new": [], "reminded": []}
        if new:
            lines = [_line(i, float(i.get("at") or 0) + pp.TTL_S) for i in new[:MAX_LINES]]
            more = f"\n...and {len(new) - MAX_LINES} more" if len(new) > MAX_LINES else ""
            send(f"{len(new)} shop request(s) wait for your tap in the Control Panel's approvals bar:\n"
                 + "\n".join(lines) + more, f"Waiting for you: {len(new)} shop request(s)", "default", ["bell"])
            for i in new:
                state["new"][i["id"]] = now
            out["new"] = [i["id"] for i in new]
        if due:
            lines = [_line(i, float(i.get("at") or 0) + pp.TTL_S) for i in due[:MAX_LINES]]
            send("These expire soon if not approved or declined:\n" + "\n".join(lines),
                 f"Expiring soon: {len(due)} shop request(s)", "high", ["hourglass"])
            for i in due:
                state["remind"][i["id"]] = now
                state["new"].setdefault(i["id"], now)  # a reminder covers the first note too
            out["reminded"] = [i["id"] for i in due]
        if new or due or any(i not in live for k in state.values() for i in k):
            _save(state, live)
        return out


def start() -> None:
    """Every CHECK_S, from server.py beside printify_pending.start."""
    def loop():
        while True:
            time.sleep(CHECK_S)
            try:
                check()
            except Exception:  # noqa: BLE001 - a bad look never stops the next one
                pass
    threading.Thread(target=loop, name="approvals-ping", daemon=True).start()
