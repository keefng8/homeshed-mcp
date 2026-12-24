"""0.7.9 Pro onboarding and what's new: the masked key reader, one connect hint everywhere, doctor's Pro line, and the
what's-new note (once per version; Why Pro only without Pro and with the setting on). Fake keys only."""
import io
import json
import sys
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

import cli
import mavis_pro
import runtime_settings
import vault
import whats_new

FAKE = "mav_" + "t3stK3y" * 5 + "zz7f3a"  # 4 + 35 + 6 = 45 characters: the shape of a key, nothing real
HINT = mavis_pro.CONNECT_HINT
REAL_READ = cli.read_masked
REAL_NEW_INSTALL = whats_new._new_install


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(vault, "VAULT_FILE", tmp_path / "vault.json")
    monkeypatch.setattr(vault, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(vault, "_cache", (None, None))
    monkeypatch.delenv("MAVIS_PRO_TOKEN", raising=False)
    monkeypatch.setattr(whats_new, "SEEN_FILE", tmp_path / "whats_new.json")
    monkeypatch.setattr(whats_new, "CHANGELOG", tmp_path / "no-changelog.md")
    monkeypatch.setattr(whats_new, "_new_install", lambda: False)  # an update, unless a test says otherwise
    monkeypatch.setattr(runtime_settings, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(runtime_settings, "_cache", (None, {}))
    return tmp_path


def keys(text):
    it = iter(text)
    return lambda: next(it)


class Out(io.StringIO):
    encoding = "utf-8"


# --- the masked reader ------------------------------------------------------------------------------------------
def test_a_dot_per_character_and_backspace_removes_one():
    out = Out()
    assert cli.read_masked("Key: ", keys("mav_ab\x08c\r"), out) == "mav_ac"
    shown = out.getvalue()
    assert shown.startswith("Key: ") and shown.count("•") == 7 and "\b \b" in shown
    assert "mav_" not in shown and "ab" not in shown


def test_a_console_without_the_dot_gets_a_star():
    out = Out()
    out.encoding = "ascii"
    cli.read_masked("", keys("ab\n"), out)
    assert out.getvalue().count("*") == 2


def test_ctrl_c_aborts():
    with pytest.raises(KeyboardInterrupt):
        cli.read_masked("", keys("ma\x03"), Out())


def test_without_a_terminal_it_reads_one_line_and_shows_nothing(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(FAKE + "\n"))
    out = Out()
    assert cli.read_masked("Key: ", out=out) == FAKE and FAKE not in out.getvalue()


def connect(monkeypatch, capsys, typed, result=None):
    monkeypatch.setattr(cli, "read_masked", lambda prompt: REAL_READ(prompt, keys(typed), Out()))
    monkeypatch.setattr(vault, "ensure_local_key", lambda: True)
    seen = []
    monkeypatch.setattr(mavis_pro, "connect_key", lambda k: seen.append(k) or result or {"connected": True, "pro": True})
    code = cli.main(["pro", "connect"])
    return code, capsys.readouterr().out, seen


def test_connect_confirms_length_and_last_four_and_never_shows_the_key(monkeypatch, capsys):
    code, out, seen = connect(monkeypatch, capsys, FAKE + "\r")
    assert code == 0 and seen == [FAKE]
    assert f"Got it: a {len(FAKE)}-character key ending ...7f3a. Checking it with mavis-ai.co.uk..." in out
    assert FAKE not in out and FAKE[:-4] not in out


def test_empty_enter_cancels_with_the_hint(monkeypatch, capsys):
    code, out, seen = connect(monkeypatch, capsys, "\r")
    assert code == 1 and seen == [] and "nothing was changed" in out and HINT in out


def test_ctrl_c_in_connect_cancels_cleanly(monkeypatch, capsys):
    code, out, seen = connect(monkeypatch, capsys, "mav_\x03")
    assert code == 1 and seen == [] and "Cancelled" in out


# --- one hint everywhere ----------------------------------------------------------------------------------------
def test_the_hint_names_the_real_places_and_no_sign_in():
    assert "Control Room > Access keys" in HINT and "Settings > Pro membership" in HINT
    assert "homeshed-mcp pro connect" in HINT and "sign in" not in HINT.lower() and "account page" not in HINT


def test_the_panel_mirrors_the_same_hint():
    from pathlib import Path
    js = (Path(cli.HERE).parent / "dashboard" / "static" / "panel.js")
    if not js.exists():
        pytest.skip("the panel isn't next to this checkout")
    assert f"const PRO_CONNECT_HINT = '{HINT}';" in js.read_text(encoding="utf-8")


def test_the_hint_in_each_not_connected_message(monkeypatch, capsys):
    cli._say_pro({"connected": False})
    assert HINT in capsys.readouterr().out
    with pytest.raises(mavis_pro.MavisProError) as e:
        mavis_pro.connect_key("not-a-key")
    assert HINT in str(e.value)
    with pytest.raises(mavis_pro.MavisProError) as e:
        mavis_pro.pack("safe-operator")
    assert HINT in str(e.value) and "isn't connected" in str(e.value)  # pro_routes maps it to 400
    import pro_plugin
    with pytest.raises(pro_plugin.ProPluginError, match="pro connect") as e:
        pro_plugin.update(have="0.7.9")
    assert HINT in str(e.value)
    from tools.bugs import known, pro_sync
    with pytest.raises(known.BugsError) as e:
        pro_sync.sync()
    assert HINT in str(e.value)
    assert cli.main(["packs", "install", "safe-operator"]) == 1
    assert HINT in capsys.readouterr().out


# --- doctor's Pro line ------------------------------------------------------------------------------------------
def test_doctor_pro_line_is_local(monkeypatch):
    import pro
    assert cli._pro_line() == "Pro: not connected. " + HINT
    vault.set_credential(mavis_pro.TOKEN, FAKE, kind="api-key")
    monkeypatch.setattr(pro, "_last_confirmed", lambda token: 0.0)
    assert cli._pro_line() == "Pro: connected"
    monkeypatch.setattr(pro, "_last_confirmed", lambda token: __import__("time").time() - 60)
    assert cli._pro_line() == "Pro: connected, active"


def test_doctor_prints_the_pro_line(monkeypatch, capsys):
    import manifest
    monkeypatch.setattr(manifest, "load_manifests", lambda: [{"id": "system.info", "requires": []}])
    monkeypatch.setattr(mavis_pro.httpx, "get", lambda *a, **k: pytest.fail("doctor asked the Pro website"))
    cli.main(["doctor"])
    assert "Pro: not connected. " + HINT in capsys.readouterr().out


# --- what's new -------------------------------------------------------------------------------------------------
def test_shown_once_then_not_again_and_a_newer_version_shows_again():
    n = whats_new.note("0.7.9")
    assert n["version"] == "0.7.9" and 3 <= len(n["headlines"]) <= 5 and n["why_pro"][-1] == HINT
    assert any(line.startswith("Did you know? One Pro membership") for line in n["why_pro"][:2])
    whats_new.mark_seen("0.7.9")
    assert whats_new.note("0.7.9") is None and whats_new.note("0.7.8") is None
    assert whats_new.note("0.8.0")["version"] == "0.8.0"
    assert whats_new.note("dev") is None


def test_headlines_come_from_the_changelog_when_it_ships(isolated, monkeypatch):
    log = isolated / "CHANGELOG.md"
    log.write_text("# Changes\n\n## 0.7.9\n- **One** thing\n- Two\n* Three\n\n## 0.7.8\n- Old\n", encoding="utf-8")
    monkeypatch.setattr(whats_new, "CHANGELOG", log)
    assert whats_new.headlines() == ["One thing", "Two", "Three"]


def test_headlines_pick_the_running_versions_section_under_an_empty_unreleased(isolated, monkeypatch):
    """The public CHANGELOG starts with an empty "## [Unreleased]" (the prepper, 2026-11-15): it used to fall back."""
    log = isolated / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## [Unreleased]\n\n## [0.7.9] - 2026-11-16\n### Added\n"
                   "- Pro onboarding: one connect hint. The doctor shows a Pro line too.\n- Two\n\n"
                   "## [0.7.8] - 2026-11-07\n- Old\n", encoding="utf-8")
    monkeypatch.setattr(whats_new, "CHANGELOG", log)
    assert whats_new.headlines(current="0.7.9") == ["Pro onboarding: one connect hint.", "Two"]
    assert whats_new.headlines(current="0.7.8") == ["Old"]
    assert whats_new.headlines(current="9.9.9") == ["Pro onboarding: one connect hint.", "Two"]  # first with bullets


def test_headlines_keep_underscores_in_tool_names(isolated, monkeypatch):
    log = isolated / "CHANGELOG.md"
    log.write_text("## [0.7.9]\n- **New:** `threads.web_find` finds public posts. More words.\n", encoding="utf-8")
    monkeypatch.setattr(whats_new, "CHANGELOG", log)
    assert whats_new.headlines(current="0.7.9") == ["New: threads.web_find finds public posts."]


def test_no_why_pro_when_connected_or_switched_off():
    vault.set_credential(mavis_pro.TOKEN, FAKE, kind="api-key")
    assert whats_new.note("0.7.9")["why_pro"] == []
    vault.delete_credential(mavis_pro.TOKEN)
    runtime_settings.update({"whats_new_why_pro": False})
    assert whats_new.note("0.7.9")["why_pro"] == []


def test_the_cli_prints_it_once_on_a_terminal_only(monkeypatch, capsys):
    monkeypatch.setattr(whats_new, "_current", lambda: "0.7.9")
    monkeypatch.setattr(cli, "cmd_pro", lambda args: 0)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    cli.main(["pro", "status"])
    out = capsys.readouterr().out
    assert "HomeShed was updated to 0.7.9" in out and whats_new.seen() == "0.7.9"
    cli.main(["pro", "status"])
    assert "updated to" not in capsys.readouterr().out


def test_the_cli_skips_json_and_pipes(monkeypatch, capsys):
    monkeypatch.setattr(whats_new, "_current", lambda: "0.7.9")
    monkeypatch.setattr(cli, "cmd_doctor", lambda args: 0)
    monkeypatch.setattr(cli, "cmd_pro", lambda args: 0)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    cli.main(["doctor", "--json"])
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    cli.main(["pro", "status"])
    assert "updated to" not in capsys.readouterr().out and whats_new.seen() is None


def test_the_mcp_instructions_mention_it_on_one_start_only(monkeypatch):
    import server  # builds its instructions once at import, like a start
    whats_new.SEEN_FILE.unlink(missing_ok=True)  # that first build may have recorded the running version
    monkeypatch.setattr(whats_new, "_current", lambda: "0.7.9")
    assert "HomeShed was updated to 0.7.9: mention it once, in one line." in server._instructions()
    assert "updated to" not in server._instructions()  # the next start: an AI-app-only user isn't told again
    assert whats_new.note("0.7.9")["version"] == "0.7.9"  # the CLI and the panel still show theirs once


def test_mcp_says_nothing_when_the_cli_or_panel_already_showed_it(monkeypatch):
    monkeypatch.setattr(whats_new, "_current", lambda: "0.7.9")
    whats_new.mark_seen("0.7.9")
    import server
    assert "updated to" not in server._instructions()


def test_a_new_install_has_nothing_to_announce(isolated, monkeypatch):
    import os
    import paths
    data = isolated / "data"
    data.mkdir()
    monkeypatch.setattr(paths, "DATA_DIR", data)
    monkeypatch.setattr(whats_new, "_new_install", REAL_NEW_INSTALL)
    (data / "vault.json").write_text("{}", encoding="utf-8")  # made today: a first run
    assert whats_new.note("0.7.9") is None and whats_new.pending("0.7.9", surface="mcp") is None
    assert whats_new.seen() == "0.7.9"
    whats_new.SEEN_FILE.unlink()
    old = data / "usage.json"
    old.write_text("{}", encoding="utf-8")
    os.utime(old, (1, 1))  # a file from long ago: an install updated from before 0.7.9
    assert whats_new.note("0.7.9")["version"] == "0.7.9"


def test_the_wheel_ships_the_changelog():
    import tomllib
    from pathlib import Path
    conf = tomllib.loads((Path(cli.__file__).with_name("pyproject.toml")).read_text(encoding="utf-8"))
    assert "/CHANGELOG.md" in conf["tool"]["hatch"]["build"]["targets"]["wheel"]["include"]


def test_the_whats_new_route_shows_then_records_it(monkeypatch):
    import asyncio
    import pro_routes
    monkeypatch.setattr(whats_new, "_current", lambda: "0.7.9")

    def call(method):
        r = asyncio.run(pro_routes.whats_new_route(SimpleNamespace(method=method)))
        return r.status_code, json.loads(r.body)
    status, body = call("GET")
    assert status == 200 and body["note"]["version"] == "0.7.9"
    assert call("POST") == (200, {"seen": "0.7.9"}) and call("GET") == (200, {"note": None})
    assert ("/pro/whats-new", ["GET", "POST"], pro_routes.whats_new_route) in pro_routes.ROUTES
