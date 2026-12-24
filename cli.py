"""homeshed-mcp: the command a person runs (release v1, 2026-09-29).

    homeshed-mcp [serve]           run the server for one AI app, over stdio (what `uvx homeshed-mcp` does)
    homeshed-mcp serve --http      run it over HTTP instead (Docker, or a shared server); needs MCP_AUTH_TOKEN
    homeshed-mcp init              for HTTP/Docker: write generated secrets into .env (never overwrites a key)
    homeshed-mcp setup             find a local model, show how to connect each AI app, and offer to add it to
                                   Claude Code ([Y/n]; --yes / --no for scripts)
    homeshed-mcp doctor [--json]   what works, what doesn't and the fix for each; exit code 1 if something is broken
    homeshed-mcp panel             the optional web panel on this machine (install with the panel extra)
    homeshed-mcp pro connect|status|disconnect      HomeShed Pro with a key made on the Pro website (never a password)
    homeshed-mcp packs [list]|install|add|check|remove|on|off     rule packs, and their hook in Claude Code

Everything the server keeps lives under DATA_DIR (paths.py): /data in Docker, and on someone's own machine a
per-user folder (Windows %LOCALAPPDATA%\\homeshed-mcp, macOS ~/Library/Application Support/homeshed-mcp, Linux
$XDG_DATA_HOME/homeshed-mcp). The server's modules sit flat next to this file, and the package build puts them all
inside one private package, so this puts its own folder on sys.path before importing them.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "homeshed-mcp"
PROBES = (("Ollama", "http://localhost:11434/v1"), ("LM Studio", "http://localhost:1234/v1"),
          ("llama.cpp", "http://localhost:8080/v1"))
# Where a service's own setting falls back to another (image/generate.py, knowledge/search.py, summarize_file.py).
FALLBACK = {"IMAGE_BASE_URL": ["LOCAL_AI_DECIDE_BASE_URL"], "KNOWLEDGE_BASE_URL": ["LOCAL_AI_DECIDE_BASE_URL"],
            "SUMMARIZE_BASE_URL": ["LOCAL_AI_DECIDE_BASE_URL"], "LOCAL_AI_BASE_URL": ["LOCAL_AI_GATEWAY_URL"]}
HINTS = {  # a copy-paste next step for the common groups; anything else gets "set VAR=..."
    "model server": f"install Ollama from https://ollama.com, then run  uvx {NAME} setup  again",
    "ntfy": "NTFY_BASE_URL=https://ntfy.sh",
    "Docker socket": "see docs/configuration.md#docker (the socket gives root on this machine)",
    "graphify": "pip install graphifyy, then build a graph for your project",
}
LABELS = {  # the manifests' requirement names, as a person would say them
    "a YouTube app and connection": "YouTube", "embedding service": "Docs search", "GPU image service": "Images",
    "summarise service": "File summaries", "Uptime Kuma's database": "Uptime Kuma", "model server": "Local model",
    "memory-core": "Memory", "voice service": "Voice", "Docker socket": "Docker",
    "ntfy": "Notifications", "graphify": "Code graph", "internet access": "Web pages",
}
VAR = re.compile(r"\b([A-Z][A-Z0-9]*_[A-Z0-9_]+)\b")
MARKS = {"ready": "✅", "broken": "❌", "optional": "➖", "off": "🔒"}
PLAIN = {"ready": "[ok]", "broken": "[!!]", "optional": "[--]", "off": "[off]"}


def default_data_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / NAME
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / NAME


def default_env_file() -> Path:
    """Where init writes the settings, and serve --http and the panel read them (2026-10-30): the data folder's .env,
    so every command finds it from any folder. A .env in this folder still wins when the data folder has none: installs
    made before, and Docker's, next to docker-compose.yml."""
    own = Path(os.environ.get("DATA_DIR") or default_data_dir()) / ".env"
    if not own.exists() and (Path(".env").exists() or Path("docker-compose.yml").exists()):
        return Path(".env")
    return own


def _prepare() -> Path:
    """Before importing the server's modules: their folder on sys.path, and DATA_DIR set (paths.py reads it once)."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    data = Path(os.environ.setdefault("DATA_DIR", str(default_data_dir())))
    data.mkdir(parents=True, exist_ok=True)
    return data


# --- serve ---------------------------------------------------------------------------------------------------------------
def cmd_serve(args) -> int:
    if args.http:
        # Over HTTP, the settings init wrote (./.env by default) apply, with anything already in the environment winning
        # (the prepper's clean-VM test, 2026-10-01: the README's `serve --http` stopped at "MCP_AUTH_TOKEN must be
        # set"). Over stdio a folder's .env is never read: an AI app starts the server in the user's own project.
        for key, value in _env_values(Path(args.env_file)).items():
            os.environ.setdefault(key, value)
    _prepare()
    import logging
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)  # stdout carries the protocol over stdio
    import server
    if args.http:
        server.serve_http(args.port)
    else:
        server.mcp.run(transport="stdio")
    return 0


# --- init ------------------------------------------------------------------------------------------------------------------
def cmd_init(args) -> int:
    """What HTTP/Docker needs in .env: generated secrets and the host allow-list. A key with a value is never replaced;
    an empty one (as copied from .env.example) is filled in where it stands, and a missing one is added."""
    env = Path(args.env_file)
    text = env.read_text(encoding="utf-8") if env.exists() else ""
    lines = text.splitlines()
    value = {ln.split("=", 1)[0].strip(): ln.split("=", 1)[1].strip() for ln in lines if "=" in ln and not ln.startswith("#")}
    port = os.environ.get("MCP_PORT") or "8765"
    # The data folder's .env is this machine's own install, which the AI app also runs over stdio (where no .env is
    # read). There the vault key is the data folder's key file, which both read; a VAULT_KEY here would make the panel
    # and the AI each unable to read the other's credentials (the prepper, 2026-10-30).
    local = env.resolve() == (_prepare() / ".env").resolve()
    if local:
        import vault
        vault.ensure_local_key()
    wanted = {  # the server refuses to start over HTTP without the first and the last (server.http_checks)
        "MCP_AUTH_TOKEN": lambda: secrets.token_urlsafe(32),
        **({} if local else {"VAULT_KEY": lambda: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}),  # Fernet
        # This machine only, as docker-compose.yml publishes it; the container's healthcheck uses localhost too.
        "MCP_ALLOWED_HOSTS": lambda: f"localhost:{port},127.0.0.1:{port}",
    }
    new = {k: make() for k, make in wanted.items() if not value.get(k)}
    if not new:
        print(f"{env} already has {', '.join(wanted)}; nothing changed.")
        return 0
    for i, ln in enumerate(lines):  # an empty KEY= line is filled where it stands
        key = ln.split("=", 1)[0].strip() if "=" in ln and not ln.startswith("#") else None
        if key in new and key in value:
            lines[i] = f"{key}={new[key]}"
    lines += [f"{k}={v}" for k, v in new.items() if k not in value]
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if os.name != "nt":
        env.chmod(0o600)
    print(f"Wrote {', '.join(new)} to {env}.")
    if "MCP_AUTH_TOKEN" in new:
        print(f"Your AI app connects with this token (shown once; it's also in {env}):")
        print(f"    {new['MCP_AUTH_TOKEN']}")
    return 0


# --- setup -----------------------------------------------------------------------------------------------------------------
def _get(url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """(answered, body). Any HTTP answer, even an error status, means something is listening."""
    try:
        with urllib.request.urlopen(_public_request(url), timeout=timeout) as r:
            return True, r.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError:
        return True, ""
    except Exception:
        return False, ""


def probe_models() -> list[dict]:
    """Local OpenAI-compatible model servers that answer, with the models they offer."""
    found = []
    for name, base in PROBES:
        ok, body = _get(base + "/models")
        if not ok:
            continue
        try:
            models = [m.get("id") for m in json.loads(body).get("data", []) if m.get("id")]
        except (ValueError, AttributeError):
            models = []
        found.append({"name": name, "base_url": base, "models": models})
    return found


def _claude() -> str | None:
    """Claude Code's command, when it's installed for this user."""
    return shutil.which("claude")


def _ask(question: str, default: bool = True) -> bool:
    """A yes/no question (Yes by default unless default=False). With no one at the keyboard (a script, a pipe) it's
    never asked: No."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return False
        answer = input(question).strip().lower()
        return answer in ("y", "yes") or (default and answer == "")
    except (EOFError, OSError):
        return False


def _add_to_claude_code(claude: str, env: list[str]) -> bool:
    """`claude mcp add` for this server, user scope: Claude Code's own command edits its own settings. Setup never
    writes an app's config file itself."""
    cmd = [claude, "mcp", "add", NAME, "-s", "user", *[part for e in env for part in ("-e", e)], "--", "uvx", NAME]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Couldn't run Claude Code ({exc}). Run the line above yourself.")
        return False
    said = " ".join(f"{r.stdout or ''} {r.stderr or ''}".split())
    if r.returncode == 0:
        print(f"Done: Claude Code has {NAME} now. Start a new Claude Code session to use it.")
        return True
    if "already exists" in said.lower():
        print(f"Claude Code already has {NAME}. To set it up again: claude mcp remove {NAME} -s user, then run setup.")
        return True
    print(f"Claude Code didn't add it: {said[:300] or 'it gave no reason'}. Run the line above yourself.")
    return False


def cmd_setup(args) -> int:
    data = _prepare()
    print(f"Data folder: {data}")
    found = probe_models()
    env = []
    if found:
        pick = found[0]
        model = (pick["models"] or [""])[0]
        print(f"Local model: {pick['name']} at {pick['base_url']}" + (f", model {model}" if model else ""))
        env = [f"LOCAL_AI_BASE_URL={pick['base_url']}"] + ([f"LOCAL_AI_MODEL={model}"] if model else [])
    else:
        print("Local model: none found (Ollama :11434, LM Studio :1234, llama.cpp :8080). Optional: install Ollama "
              f"from https://ollama.com, then run  uvx {NAME} setup  again")
    if args.model:
        return 0
    pick_groups(args, model_found=bool(found))
    import install_choice  # memory, where it runs, a helper PC (the owner, 2026-10-30)
    choice = install_choice.choose(args, init=lambda env_file: cmd_init(argparse.Namespace(env_file=str(env_file))),
                                   env_values=_env_values)
    if choice["where"] == "stop":
        return 1
    if choice["where"] == "http":
        code = _connect_http(args, choice)
        install_choice.helper(args, data)
        return code
    flags = "".join(f" -e {e}" for e in env)
    print("\nConnect Claude Code (one command):")
    print(f"    claude mcp add {NAME} -s user{flags} -- uvx {NAME}")  # the same name as the README and buttons
    code = 0
    claude = _claude()
    if claude and not args.no and (args.yes or _ask(f"Add {NAME} to Claude Code now? [Y/n] ")):
        code = 0 if _add_to_claude_code(claude, env) else 1
    print("\nOther apps (Cursor, VS Code, Claude Desktop): add this server to their MCP settings:")
    print(json.dumps({NAME: {"command": "uvx", "args": [NAME],
                             "env": dict(e.split("=", 1) for e in env)}}, indent=2))
    print(f"\nThen check it:  uvx {NAME} doctor")
    print(f'Optional web panel, one command (add --at-sign-in to start it with Windows):\n    uvx --from "{NAME}[panel]" '
          f"{NAME} panel --start")
    install_choice.helper(args, data)
    return code


def _connect_http(args, choice: dict) -> int:
    """HomeShed elsewhere (another PC, or Docker here): the AI apps connect over HTTP with the owner token. The token
    goes only to Claude Code's own command; for other apps the line says where to put it."""
    import install_choice
    print(f"\nConnect your AI apps to {choice['url']} (HTTP), with the header  Authorization: Bearer <the owner token>.")
    claude = _claude()
    if claude and not args.no and (args.yes or _ask("Add it to Claude Code now? [Y/n] ")):
        if not install_choice.add_http_to_claude_code(claude, choice["url"], choice["token"]):
            return 1
    print("Other apps (Cursor, VS Code, Claude Desktop): add this to their MCP settings, with the token in place of "
          "<token>:")
    print(json.dumps({NAME: {"type": "http", "url": choice["url"], "headers": {"Authorization": "Bearer <token>"}}},
                     indent=2))
    print("\nThen check it: start a new Claude Code session and ask it to call memory.recall_facts.")
    return 0


GROUPS_QUESTION = "Numbers to switch on or off (e.g. 2 5), or Enter to keep these: "


def pick_groups(args, model_found: bool, answer=None) -> set[str]:
    """Which optional tool groups the AI sees (toolgroups.py). Detected ones start ticked; at a keyboard the person can
    switch any on or off by number. With no keyboard, or --yes / --no, nothing is asked and the detected ones stay.
    Saves the hidden groups and returns them."""
    import toolgroups
    answer = answer or input
    on = toolgroups.detected(_is_set, docker_ok=_check("Docker socket")[0] == "ready", model_found=model_found,
                             graphify_ok=bool(shutil.which("graphify")),
                             dev_on=any(t.strip().startswith("dev.") for t in os.environ.get("ENABLE_TOOLS", "").split(",")))
    names = list(toolgroups.GROUPS)
    print("\nTool groups: the AI only sees the groups you use (fewer tools = fewer tokens in every conversation and "
          "fewer wrong picks). The core (memory, reasoning, git, web, files, network, repo and more) always loads.")
    keyboard = not (args.yes or args.no) and bool(sys.stdin) and sys.stdin.isatty()
    while True:
        for i, name in enumerate(names, 1):
            print(f"  {i:>2}. [{'x' if name in on else ' '}] {name:<9} {toolgroups.GROUPS[name][0]}")
        if not keyboard:
            break
        try:
            raw = answer(GROUPS_QUESTION).strip()
        except (EOFError, OSError):
            break
        picks = [int(t) for t in re.split(r"[\s,]+", raw) if t.isdigit() and 1 <= int(t) <= len(names)]
        if not picks:  # Enter, or anything that isn't a number on the list: keep these
            break
        for n in picks:
            on ^= {names[n - 1]}
    hidden = set(names) - on
    path = toolgroups.save(hidden)
    shown = ", ".join(n for n in names if n in on) or "none"
    print(f"Saved in {path}. Optional groups in use: {shown}. Change it any time: uvx {NAME} setup "
          "(the AI app picks it up when it next starts the server).")
    return hidden


# --- doctor ----------------------------------------------------------------------------------------------------------------
def _is_set(var: str) -> bool:
    return any((os.environ.get(v) or "").strip() for v in [var, *FALLBACK.get(var, [])])


def _check(req: str) -> tuple[str, str]:
    """(state, detail) for one requirement string from a manifest's `requires`."""
    low = req.lower()
    if low.startswith("docker socket"):
        sock = os.environ.get("DOCKER_HOST") or (r"\\.\pipe\docker_engine" if os.name == "nt" else "/var/run/docker.sock")
        return ("ready", "Docker reachable") if os.environ.get("DOCKER_HOST") or os.path.exists(sock) \
            else ("optional", "no Docker socket (optional)")
    if low.startswith("graphify"):
        return (("ready", "installed; each project needs its graph first (graphify <folder>)") if shutil.which("graphify")
                else ("optional", "graphify not installed"))
    if low.endswith(" on path"):  # a program the tool runs, e.g. "node on PATH" (dev.node)
        program = req.split()[0]
        return ("ready", f"{program} found") if shutil.which(program) else ("optional", f"{program} not on PATH")
    if "internet access" in low:
        return "ready", "uses the internet"
    if "(vault)" in low:
        return "optional", "set it in your .env"
    names = VAR.findall(req)
    if not names:
        return "optional", "not set up"
    first = names[0]
    if first.endswith("_PATH"):  # a file the server reads (the Uptime Kuma database)
        import paths
        path = os.environ.get(first) or paths.data_path("kuma/kuma.db")
        return ("ready", "found") if Path(path).exists() else ("optional", f"not found ({first})")
    alternatives = [n for n in names if n.endswith("_URL")] or [first]
    live = [n for n in alternatives if _is_set(n)]
    if " or a cloud key" in low and not live and _is_set("LOCAL_AI_GATEWAY_URL"):
        live = ["LOCAL_AI_GATEWAY_URL"]
    if not live and not _is_set(first):
        return "optional", f"{first} not set"
    for n in (n for n in live if n.endswith("_URL")):  # only addresses are probed, never a token
        url = next(os.environ.get(v) for v in [n, *FALLBACK.get(n, [])] if os.environ.get(v))
        if not _get(url)[0]:
            return "broken", f"{n}={url} didn't answer"
    return "ready", f"{live[0]} answers" if live and live[0].endswith("_URL") else "set"


def diagnose(env_file: str = ".env") -> dict:
    data = _prepare()
    import manifest
    import toolswitch
    groups: dict[str, dict] = {}
    tools = manifest.load_manifests()
    ready = 0
    for m in tools:
        states = []
        for req in m.get("requires") or []:
            key = re.split(r"\s*[(,;]", req, 1)[0].strip()
            name = LABELS.get(key, key)
            g = groups.setdefault(name, {"name": name, "tools": 0, "requirement": req, "key": key})
            g["tools"] += 1
            if "state" not in g:
                g["state"], g["detail"] = _check(req)
            states.append(g["state"])
        if all(s == "ready" for s in states) and not toolswitch.is_disabled(m["id"]):
            ready += 1
    off = sorted(t for t in toolswitch.DEFAULT_OFF if toolswitch.is_disabled(t) and any(m["id"] == t for m in tools))
    for g in groups.values():
        if g["state"] != "ready":
            var = next(iter(VAR.findall(g["requirement"])), "")
            g["next"] = HINTS.get(g["key"]) or (f"set {var}=..." if var else "see docs/configuration.md")
    memory = memory_state()
    import rule_packs
    hook = rule_packs.hook_state()  # reads Claude Code's settings; never changes them
    packs = {"installed": len(rule_packs.installed()), **hook,
             "state": "ready" if hook["current"] else "broken" if hook["on"] else "optional"}
    oauth = oauth_state(env_file)
    broken = [g for g in groups.values() if g["state"] == "broken"] + ([memory] if memory["state"] == "broken" else []) \
        + ([packs] if packs["state"] == "broken" else []) + ([oauth] if oauth["state"] == "broken" else [])
    core = [m for m in tools if not m.get("requires") and not toolswitch.is_disabled(m["id"])]
    import toolgroups
    hidden = sorted(toolgroups.hidden())
    hidden_tools = sum(1 for m in tools if toolgroups.is_hidden(m["id"].split(".", 1)[0]))
    return {"version": _version(), "transport": "stdio", "python": sys.version.split()[0], "data_dir": str(data),
            "core_ready": len(core), "tools_total": len(tools), "hidden_groups": hidden, "hidden_tools": hidden_tools,
            "tools_ready": ready, "groups": sorted(groups.values(), key=lambda g: g["name"].lower()),
            "memory": memory, "packs": packs, "oauth": oauth, "write_tools_off": off, "broken": len(broken)}


def memory_state() -> dict:
    """Which store the memory tools use: the built-in one (memory_local.py) unless MEMORY_CORE_BASE_URL is set."""
    url = (os.environ.get("MEMORY_CORE_BASE_URL") or "").strip()
    if url:
        if _get(url)[0]:
            return {"state": "ready", "detail": f"memory-core at {url} answers"}
        return {"state": "broken", "detail": f"memory-core at {url} didn't answer", "next": "check MEMORY_CORE_BASE_URL, "
                "or remove it to use the built-in store"}
    import memory_local
    try:
        saved = memory_local.count()
    except Exception as exc:  # noqa: BLE001 - a store that can't open is the thing to report
        return {"state": "broken", "detail": f"built-in store at {memory_local.db_path()} won't open ({exc})",
                "next": "check the folder is writable, or set MEMORY_DB_PATH"}
    return {"state": "ready", "detail": f"built-in, {saved} saved ({memory_local.db_path()})"}


CONNECTOR_STEPS = ("To connect a chat app with sign-in instead of a token: 1) put this server on an https address "
                   "(e.g. a Cloudflare tunnel), 2) set MCP_PUBLIC_URL=https://<that address> in .env and restart, "
                   "3) on claude.ai: Settings > Connectors > Add custom connector, URL https://<that address>/mcp, "
                   "4) sign in when asked and approve it on your Control Panel (the page shows a 6-digit code).")


def _get_json(url: str, timeout: float = 5.0) -> dict | None:
    """The JSON object at url, or None (no answer, an error status, or not JSON). Nothing is sent but the GET."""
    try:
        with urllib.request.urlopen(_public_request(url), timeout=timeout) as r:
            data = json.loads(r.read(200_000).decode("utf-8", "replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _public_request(url: str) -> urllib.request.Request:
    """A GET with HomeShed's own User-Agent: a Cloudflare front refuses Python's default one with 403 (2026-10-27)."""
    return urllib.request.Request(url, headers={"User-Agent": f"{NAME}-doctor"})


def oauth_state(env_file: str = ".env") -> dict:
    """Sign-in with OAuth (oauth_server.py): on when MCP_PUBLIC_URL is set (the environment, else the .env serve --http
    reads); whether the public address answers and serves the sign-in metadata; the apps signed in that way (names
    only) and sign-ins waiting for the owner. Tokens are never read out of the store, only who they belong to."""
    raw = (os.environ.get("MCP_PUBLIC_URL") or _env_value(Path(env_file), "MCP_PUBLIC_URL")).strip()
    url = raw.rstrip("/")
    base = {"public_url": url or None, "apps": [], "pending": 0}
    if not url:
        return {**base, "state": "optional", "on": False, "detail": "off (MCP_PUBLIC_URL not set)",
                "next": CONNECTOR_STEPS}
    if not (url.startswith("https://") or url.startswith("http://localhost")):
        return {**base, "state": "broken", "on": False, "detail": f"MCP_PUBLIC_URL={url} isn't an https address",
                "next": "set MCP_PUBLIC_URL to the https address chat apps reach this server at"}
    out = {**base, "on": True, "answers": _get(url + "/healthz")[0]}
    meta = _get_json(url + "/.well-known/oauth-authorization-server") or {}
    resource = _get_json(url + "/.well-known/oauth-protected-resource/mcp") \
        or _get_json(url + "/.well-known/oauth-protected-resource") or {}
    out["metadata"] = {"issuer": meta.get("issuer"), "authorization_endpoint": meta.get("authorization_endpoint"),
                       "token_endpoint": meta.get("token_endpoint"),
                       "registration_endpoint": meta.get("registration_endpoint"),
                       "client_id_metadata_document_supported": bool(meta.get("client_id_metadata_document_supported")),
                       "resource": resource.get("resource")}
    try:
        _prepare()
        import oauth_server
        store, now = oauth_server._load(), time.time()
        out["apps"] = sorted({str(v.get("app")) for v in store["refresh"].values()
                              if v.get("app") and float(v.get("expires_at") or 0) > now})
        out["pending"] = len(oauth_server.pending())
        out["store_unreadable"] = bool(store.get("unreadable"))
    except Exception:  # noqa: BLE001 - this install keeps no sign-ins (a Docker server keeps its own)
        pass
    if not out["answers"]:
        return {**out, "state": "broken", "detail": f"on, but {url} didn't answer",
                "next": "check the tunnel or proxy in front of the server, and that the server is running"}
    if not (meta.get("authorization_endpoint") and meta.get("token_endpoint")):
        return {**out, "state": "broken", "detail": f"on, but {url} serves no sign-in metadata",
                "next": "restart the server after setting MCP_PUBLIC_URL, and check the proxy passes /.well-known/"}
    return {**out, "state": "ready", "detail": f"on at {url}/mcp, answers, sign-in metadata served"}


def _version() -> str:
    if str(HERE) not in sys.path:  # app_version sits next to this file (inside the package once installed)
        sys.path.insert(0, str(HERE))
    from app_version import version

    return version()


def _marks() -> dict:
    try:
        "✅❌➖🔒".encode(sys.stdout.encoding or "ascii")
        return MARKS
    except (UnicodeEncodeError, LookupError):
        return PLAIN  # a console that can't show them (a legacy Windows code page, a pipe)


def cmd_doctor(args) -> int:
    env_file = getattr(args, "env_file", ".env")
    report = diagnose(env_file) if env_file != ".env" else diagnose()
    if args.json:
        print(json.dumps(report, indent=1))
        return 1 if report["broken"] else 0
    mark = _marks()
    dot = " · " if mark is MARKS else " - "
    print(f"HomeShed doctor{dot}{report['version']}{dot}Python {report['python']}{dot}data in {report['data_dir']}\n")
    print(f"{mark['ready']} Core tools      {report['core_ready']} ready (they need nothing else)")
    mem = report["memory"]
    print(f"{mark[mem['state']]} Memory          {mem['detail']}")
    if mem["state"] != "ready":
        print(f"{'':19}Fix: {mem['next']}")
    for g in report["groups"]:
        print(f"{mark[g['state']]} {g['name']:<16} {g['tools']} tool(s): {g['detail']}")
        if g["state"] != "ready":
            print(f"{'':19}{'Fix' if g['state'] == 'broken' else 'Add'}: {g['next']}")
    pk = report["packs"]
    print(f"{mark[pk['state']]} {'Rule packs':<16}" + (f"on, {pk['installed']} installed" if pk["current"] else
          f"the hook needs refreshing: {pk['why']}" if pk["on"] else f"off ({pk['installed']} installed)"))
    if not pk["current"]:
        print(f"{'':19}{'Fix' if pk['on'] else 'Add'}: {NAME} packs on   (it shows the change and asks first)")
    pro_line = _pro_line()
    print(f"{mark['ready' if pro_line.startswith('Pro: connected') else 'optional']} {pro_line}")
    oa = report.get("oauth") or {"state": "ready", "detail": "", "skip": True}
    if not oa.get("skip"):
        print(f"{mark[oa['state']]} {'Sign-in (OAuth)':<16}{oa['detail']}")
    if oa.get("on"):
        md = oa.get("metadata") or {}
        print(f"{'':19}metadata: issuer {md.get('issuer') or '-'}, authorize {md.get('authorization_endpoint') or '-'}, "
              f"token {md.get('token_endpoint') or '-'}, resource {md.get('resource') or '-'}")
        apps = oa.get("apps") or []
        print(f"{'':19}{len(apps)} app(s) signed in this way{': ' + ', '.join(apps) if apps else ''}; "
              f"{oa.get('pending', 0)} sign-in(s) waiting for approval on the Control Panel")
        if oa.get("store_unreadable"):
            print(f"{'':19}Fix: the sign-in store is unreadable; no OAuth sign-in works until it's fixed")
    if oa["state"] != "ready":
        print(f"{'':19}{'Fix' if oa['state'] == 'broken' else 'Add'}: {oa['next']}")
    if report["write_tools_off"]:
        print(f"{mark['off']} Write tools    off: {', '.join(report['write_tools_off'])}")
        print(f"{'':19}Turn on only what you need: ENABLE_TOOLS=git.commit   (dev.* runs code)")
    if report["hidden_groups"]:
        print(f"{mark['optional']} {'Hidden groups':<16}{report['hidden_tools']} tool(s) the AI doesn't see: "
              f"{', '.join(report['hidden_groups'])}")
        print(f"{'':19}Show one: uvx {NAME} setup   (tick it, then restart your AI app)")
    status = "Nothing is broken." if not report["broken"] else f"{report['broken']} problem(s): fix them above, " \
                                                               f"then run  uvx {NAME} doctor  again."
    print(f"\n{report['tools_ready']} of {report['tools_total']} tools ready. {status}")
    return 1 if report["broken"] else 0


# --- command line ----------------------------------------------------------------------------------------------------------
# --- panel -----------------------------------------------------------------------------------------------------------------
PANEL_DIR = HERE / "panel"  # the optional web panel: in the repo and, with the panel extra, in the installed package


def _env_values(path: Path) -> dict:
    """KEY=value lines of an env file; comments and blank lines skipped."""
    if not path.is_file():
        return {}
    pairs = (ln.split("=", 1) for ln in path.read_text(encoding="utf-8").splitlines()
             if "=" in ln and not ln.lstrip().startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


def _env_value(path: Path, key: str) -> str:
    """One key's value from an env file, or "": nothing else in the file is read into the caller (the doctor report
    prints what oauth_state returns, so it must never hold the rest of .env)."""
    if not path.is_file():
        return ""
    for ln in path.read_text(encoding="utf-8").splitlines():
        k, sep, v = ln.partition("=")
        if sep and not ln.lstrip().startswith("#") and k.strip() == key:
            return v.strip()
    return ""


def cmd_panel(args) -> int:
    """The optional web panel, on this machine only (127.0.0.1). It talks to a HomeShed already running over HTTP
    (`serve --http`, or Docker) with the owner token `init` wrote. Its own files live under DATA_DIR/panel.
    --start does it all in the background (panel_start.py)."""
    data = _prepare()

    def answers(url: str) -> bool:
        return _get(url, timeout=2.0)[0]

    if args.second_step_off:
        # the way back in when a phone and the recovery codes are lost: the same data folder the panel itself uses
        script = PANEL_DIR / "second_step.py"
        if not script.is_file():
            print("This install has no web panel, so there is no second sign-in step to switch off.")
            return 1
        panel_data = data / "panel"
        panel_data.mkdir(parents=True, exist_ok=True)
        os.environ["PANEL_DATA_DIR"] = str(panel_data)
        if str(PANEL_DIR) not in sys.path:
            sys.path.insert(0, str(PANEL_DIR))
        import importlib
        return importlib.import_module("second_step")._cli(["second_step.py", "off"])
    if args.stop or args.not_at_sign_in:
        import panel_start
        if args.not_at_sign_in:
            panel_start.at_sign_in(None)
        return panel_start.stop(args, data, answers) if args.stop else 0
    if not (PANEL_DIR / "main.py").is_file():
        print(f'This install has no web panel. Install it with the panel extra:\n    uvx --from "{NAME}[panel]" {NAME} panel')
        return 1
    try:
        import fastapi  # noqa: F401  (the panel extra)
    except ImportError:
        print(f'The web panel needs the panel extra:\n    uvx --from "{NAME}[panel]" {NAME} panel')
        return 1
    if args.start:
        import panel_start
        return panel_start.start(
            args, data, Path(args.env_file).resolve(), panel_start.self_command(__name__, __file__),
            panel_start.sign_in_command(__name__, __file__), answers,
            has_token=lambda env: bool(os.environ.get("MCP_AUTH_TOKEN") or _env_values(env).get("MCP_AUTH_TOKEN")),
            init=lambda env: cmd_init(argparse.Namespace(env_file=str(env))))
    # The rest of the settings file too (memory-core, the helper PC, the panel's own): before, only the token was read,
    # so a GPU_SERVICE_URL or MEMORY_CORE_* there never reached the panel (the audit, 2026-10-30). The environment wins;
    # the vault key stays with the tool server, which is the only one that needs it.
    for key, value in _env_values(Path(args.env_file)).items():
        if key != "VAULT_KEY":
            os.environ.setdefault(key, value)
    token = os.environ.get("MCP_AUTH_TOKEN", "")
    if not token:
        print(f"There's no MCP_AUTH_TOKEN in {args.env_file} or the environment. Run  {NAME} init  first, then start "
              f"HomeShed with  {NAME} serve --http.")
        return 1
    server = args.server.rstrip("/")
    if not _get(server + "/healthz")[0]:
        print(f"HomeShed isn't answering at {server} yet. Start it with  {NAME} serve --http  (or Docker); the panel "
              "starts anyway and shows it as down until it answers.")
    from urllib.parse import urlsplit
    panel_data = data / "panel"
    panel_data.mkdir(parents=True, exist_ok=True)
    os.environ.update(MCP_BASE_URL=server, MCP_AUTH_TOKEN=token, MCP_HOST_HEADER=urlsplit(server).netloc,
                      PANEL_DATA_DIR=str(panel_data))
    if str(PANEL_DIR) not in sys.path:
        sys.path.insert(0, str(PANEL_DIR))
    import importlib

    import uvicorn
    panel = importlib.import_module("main")
    print(f"Web panel: http://127.0.0.1:{args.port}  (this machine only). Its first start prints a sign-in password "
          "below, once; change it in Settings.", flush=True)
    uvicorn.run(panel.app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


# --- pro and packs ---------------------------------------------------------------------------------------------------------
def _remote(args) -> tuple[str | None, str]:
    """A HomeShed server to go through (a Docker or HTTP install: --server or HOMESHED_URL) and its owner token; on
    this machine's own install, (None, "")."""
    server = (getattr(args, "server", None) or os.environ.get("HOMESHED_URL") or "").rstrip("/") or None
    if not server:
        return None, ""
    import rule_packs
    try:  # the owner token, or a Pro key, goes only to an address that's safe to send it to (R&D's security review)
        server = rule_packs.server_url(server)
    except rule_packs.PackError as exc:
        raise SystemExit(str(exc)) from None
    token = os.environ.get("MCP_AUTH_TOKEN") or _env_values(Path(args.env_file)).get("MCP_AUTH_TOKEN", "")
    return server, token


def _say_pro(st: dict) -> None:
    if not st.get("connected"):
        print(st.get("reason") or "Not connected to HomeShed Pro. " + _hint())
        return
    name = f' with the key "{st["client_name"]}"' if st.get("client_name") else ""
    print(f"Connected{name}. " + ("Pro is active." if st.get("pro") else st.get("reason") or "Pro isn't active."))


def cmd_pro(args) -> int:
    """HomeShed Pro: paste a key made on the Pro website. A dot shows per character (read_masked); it's checked with
    the site, and kept in the vault; no password is ever asked for (anyone can fork HomeShed, so a copy asking for one could be phishing)."""
    _prepare()
    server, token = _remote(args)
    import httpx

    def remote(method: str, path: str, body: dict | None = None) -> dict:
        try:
            r = httpx.request(method, server + path, json=body, timeout=30, headers={"Authorization": f"Bearer {token}"})
            data = r.json()
        except (httpx.HTTPError, ValueError):
            raise SystemExit(f"HomeShed isn't answering at {server}.") from None
        if r.status_code != 200:
            raise SystemExit(data.get("error") or f"HomeShed answered HTTP {r.status_code}.")
        return data

    import mavis_pro
    try:
        if args.action == "connect":
            try:
                key = sys.stdin.readline().strip() if args.key_stdin else read_masked(
                    "Paste your Pro key (a dot shows for each character): ")
            except KeyboardInterrupt:
                print("\nCancelled: nothing was changed.")
                return 1
            if not key:
                print("No key was entered, so nothing was changed. " + _hint())
                return 1
            ending = f" ending ...{key[-4:]}" if len(key) > 8 else ""
            print(f"Got it: a {len(key)}-character key{ending}. Checking it with mavis-ai.co.uk...", flush=True)
            if server:
                st = remote("POST", "/pro/connect", {"key": key})
            else:
                import vault
                if not vault.ensure_local_key():
                    print("This install's vault can't be switched on (its key file is unreadable). See docs/configuration.md.")
                    return 1
                st = mavis_pro.connect_key(key)
        elif args.action == "update":  # the Pro tools package (pro_plugin.py): download, check, unpack
            import pro_plugin
            try:
                out = remote("POST", "/pro/tools") if server else pro_plugin.update()
            except pro_plugin.ProPluginError as exc:
                print(exc)
                return 1
            print(f"Pro tools {out['version']}: {out['note']}")
            return 0
        elif args.action == "disconnect":
            out = remote("DELETE", "/pro") if server else mavis_pro.disconnect()
            print("Disconnected." + (f" {out['note']}" if out.get("note") else ""))
            if not server:
                import vault
                if vault.forget_local_key_if_unused():  # nothing else needs this machine's vault key now
                    print("This machine's vault key is deleted too: the vault was empty.")
            return 0
        else:
            st = remote("GET", "/pro?fresh=true") if server else mavis_pro.status(fresh=True)
    except mavis_pro.MavisProError as exc:
        print(exc)
        return 1
    _say_pro(st)
    return 0 if st.get("connected") else 1


def cmd_packs(args) -> int:
    """Rule packs: list what's installed and what Pro offers, install a Pro pack, add your own, check a file, remove one,
    and switch the hook in Claude Code on or off (that last one changes Claude Code's settings, so it asks first)."""
    _prepare()
    import rule_packs as rp
    server, token = _remote(args)
    action = args.action or "list"
    try:
        if action == "list":
            return _packs_list(rp, server, token)
        if action == "check":
            problems = rp.check(args.name)
            print("Good: this pack would install." if not problems else
                  "Not yet:\n" + "\n".join(f"  - {p}" for p in problems))
            return 1 if problems else 0
        if action == "remove":
            rp.remove(args.name)
            print(f"Removed {args.name}. Claude stops following it from its next action.")
            return 0
        if action == "on":
            return _packs_on(rp, args.yes)
        if action == "compact-at":
            return _compact_at(rp, args.name, args.yes)
        if action == "off":
            res = rp.turn_off()
            print({"off": f"The hook is off: Claude Code no longer runs rule packs ({res['path']}).",
                   "already off": "The hook was already off.",
                   "changed meanwhile": "Claude Code's settings changed while this ran, so nothing was written. Run it "
                                        "again.",
                   "unreadable": f"Your Claude Code settings ({res['path']}) couldn't be read, so nothing was changed. "
                                 f"Remove the hook entries with {rp.MARKER} in their command yourself (under "
                                 f"{', '.join(rp.EVENTS)})."}[res["reason"]])
            return 0 if res["reason"] in ("off", "already off") else 1
        if action == "install" and not server and not _pro_connected():
            print("HomeShed Pro isn't connected on this machine yet. " + _hint())
            return 1
        confirm = lambda notes: _confirm_notes(notes, args.yes)  # noqa: E731
        out = rp.install(args.name, server, token, confirm_notes=confirm) if action == "install" else \
            rp.add(args.name, confirm_notes=confirm)
    except rp.PackError as exc:
        print(exc)
        return 1
    p = out["installed"]
    print(f"Installed {p['title']} {p['version']}.")
    if out.get("unsigned"):
        print("It doesn't carry a valid HomeShed Pro signature, so it's marked unverified: its checks run, but it can't "
              "ask you anything or add a session note. If you didn't expect that, check your Pro website address.")
    if out["notes"] and not out["notes_on"]:
        print("Its session note stays off: Claude isn't told it. Add the pack again to read and accept it.")
    print("Claude follows it from its next action." if out["hook_on"] else
          f"Its checks start once the hook is on in Claude Code:  {NAME} packs on")
    return 0


def _confirm_notes(notes: list[str], yes: bool) -> bool:
    """A pack from a file, or fetched through a HomeShed server, that adds a session note: show exactly what Claude
    would be told at the start of every session, and ask (R&D's reviews). Without a keyboard to answer, the note stays
    off; the rest of the pack works."""
    print("This pack tells Claude the following at the start of every session:")
    for note in notes:
        print(f"  \"{note}\"")
    return yes or _ask("Let Claude read this each session? [y/N] ", default=False)


def _pro_connected() -> bool:
    """A Pro key is saved on this machine (looked up locally: nothing is asked of the website)."""
    import mavis_pro
    import vault
    try:
        return bool(vault.secret(mavis_pro.TOKEN))
    except Exception:  # noqa: BLE001 - an unreadable vault means not connected, and the message says how to fix it
        return False


def _hint() -> str:
    import mavis_pro
    return mavis_pro.CONNECT_HINT


def _pro_line() -> str:
    """doctor's Pro line, looked up locally like _pro_connected (nothing is asked of the website): active while a
    membership the Pro site signed is within its grace (pro.py)."""
    if not _pro_connected():
        return "Pro: not connected. " + _hint()
    try:
        import mavis_pro
        import pro
        age = time.time() - pro._last_confirmed(mavis_pro.vault.secret(mavis_pro.TOKEN) or "")
        active = 0 <= age < pro.GRACE_S
    except Exception:  # noqa: BLE001 - no signed statement kept: connected is all that's known
        active = False
    return "Pro: connected, active" if active else "Pro: connected"


def read_masked(prompt: str, getch=None, out=None) -> str:
    """A key typed or pasted with a dot shown for each character (the owner pasted into a hidden prompt, saw nothing
    and thought it was broken). Backspace removes a dot; Ctrl+C raises KeyboardInterrupt; Enter ends it. getch returns
    one character a call (msvcrt.getwch on Windows, a raw-mode read elsewhere; a fake one in the tests). Without a
    terminal it reads one line, showing nothing. The key itself is never written out."""
    out = out or sys.stdout
    if getch is None:
        if not (sys.stdin and sys.stdin.isatty()):
            out.write(prompt)
            out.flush()
            return (sys.stdin.readline() if sys.stdin else "").strip()
        if sys.platform == "win32":
            import msvcrt
            return read_masked(prompt, msvcrt.getwch, out)
        import termios
        import tty
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            return read_masked(prompt, lambda: sys.stdin.read(1), out)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
    try:
        "\u2022".encode(getattr(out, "encoding", None) or "utf-8")
        dot = "\u2022"
    except (UnicodeEncodeError, LookupError):
        dot = "*"  # a console that can't show the dot
    out.write(prompt)
    out.flush()
    chars: list[str] = []
    while True:
        ch = getch()
        if ch in ("\r", "\n", "", "\x04"):
            break
        if ch == "\x03":
            out.write("\r\n")
            raise KeyboardInterrupt
        if ch in ("\x08", "\x7f"):
            if chars:
                chars.pop()
                out.write("\b \b")
        elif ch in ("\x00", "\xe0"):  # Windows: an arrow or function key; its second code follows
            getch()
        elif ch.isprintable():
            chars.append(ch)
            out.write(dot)
        out.flush()
    out.write("\r\n")
    out.flush()
    return "".join(chars).strip()


def _whats_new() -> None:
    """The first command after an update prints what changed, once (whats_new.py). Never breaks the command."""
    try:
        _prepare()
        import whats_new
        n = whats_new.note()
        if n:
            print(whats_new.text(n))
            whats_new.mark_seen(n["version"])
    except Exception:  # noqa: BLE001 - a note, nothing more
        pass


def _packs_list(rp, server, token) -> int:
    packs = rp.installed()
    print(f"Installed rule packs ({len(packs)}):" if packs else "No rule packs installed yet.")
    for p in packs:
        print(f"  {p['slug']:<20} {p['title']} {p['version']} ({p['source']})")
        for note in p["notes"]:  # what Claude is told every session, in full (R&D's review)
            print(f"  {'':<20} Tells Claude each session{'' if p['notes_on'] else ' (off: not confirmed)'}: \"{note}\"")
    state = rp.hook_state()
    print("The hook is on in Claude Code." if state["current"] else
          f"The hook is off: turn it on with  {NAME} packs on" if not state["on"] else
          f"The hook needs refreshing ({state['why']}):  {NAME} packs on")
    offer = rp.offered(server, token)
    if not offer.get("configured"):
        print("HomeShed Pro's curated packs need Pro. " + _hint() + (
            f" ({offer['error']})" if offer.get("error") else ""))
    elif offer.get("error"):
        print(offer["error"])
    else:
        have = {p["slug"] for p in packs}
        rows = [a for a in offer.get("available") or [] if a.get("slug") not in have]
        print("HomeShed Pro offers:" if rows else "You have every pack HomeShed Pro offers.")
        for a in rows:
            print(f"  {a['slug']:<20} {a.get('title') or ''}: {a.get('description') or ''}")
        if rows:
            print(f"Install one with  {NAME} packs install <name>")
    return 0


def _packs_on(rp, yes: bool) -> int:
    def confirm(entries, path) -> bool:
        print(f"This adds HomeShed's rule-pack hook to Claude Code's settings ({path}). It's one small program, run "
              "before each command, file write or message (PreToolUse), and, for the built-in checks, when a prompt "
              "arrives, when a session starts, when a turn ends and just before Claude Code compacts a session:")
        print(json.dumps({"hooks": {event: [entry] for event, entry in entries.items()}}, indent=2))
        print(f"A copy of that file is kept first ({path.name}.homeshed-backup). Undo it any time:  {NAME} packs off")
        return yes or _ask("Add it? [y/N] ", default=False)

    res = rp.turn_on(confirm=confirm)
    if res["reason"] == "unreadable":
        print(f"Your Claude Code settings ({res['path']}) couldn't be read as JSON, so nothing was changed. Add these "
              "under \"hooks\" yourself:")
        print(json.dumps({event: [entry] for event, entry in res["entries"].items()}, indent=2))
        return 1
    print({"on": "The hook is on: Claude follows your rule packs from its next action.",
           "already on": "The hook was already on, and it's up to date.",
           "declined": "Nothing was changed.",
           "changed meanwhile": "Claude Code's settings changed while this ran, so nothing was written. Run it again."
           }[res["reason"]])
    return 0 if res["reason"] != "changed meanwhile" else 1


def _compact_at(rp, value: str, yes: bool) -> int:
    """`packs compact-at 80` or `packs compact-at off`: when Claude Code compacts (Token Saver keeps the session's place
    across it). One line in Claude Code's settings, so it shows the change and asks first."""
    pct = None if value.lower() in ("off", "default") else int(value) if value.isdigit() else -1

    def confirm(before, path) -> bool:
        now = "Claude Code's own point" if pct is None else f"{pct}% of Claude Code's usual point"
        print(f"This sets when Claude Code compacts a session to {now}, with one line under \"env\" in its settings "
              f"({path}): {rp.COMPACT_ENV}" + ("" if pct is None else f"={pct}") + (" (removed)" if pct is None else ""))
        if before is not None:
            print(f"It's {before}% now.")
        return yes or _ask("Change it? [y/N] ", default=False)

    res = rp.compact_at(pct, confirm=confirm)
    print({"set": "Done. Sessions started from now compact " + (
               "at Claude Code's own point." if pct is None else f"at {pct}% of Claude Code's usual point."),
           "already": "That's already the setting.",
           "declined": "Nothing was changed.",
           "changed meanwhile": "Claude Code's settings changed while this ran, so nothing was written. Run it again.",
           "unreadable": f"Your Claude Code settings ({res['path']}) couldn't be read, so nothing was changed. Set "
                         f"{rp.COMPACT_ENV} under \"env\" there yourself."}[res["reason"]])
    return 0 if res["reason"] in ("set", "already", "declined") else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=NAME, description="Every tool your AI needs, in one install.")
    sub = p.add_subparsers(dest="command")
    s = sub.add_parser("serve", help="run the server (stdio by default)")
    s.add_argument("--http", action="store_true", help="serve over HTTP instead (Docker, a shared server)")
    s.add_argument("--port", type=int, default=None)
    env_help = "default: the data folder's .env (a .env in this folder, when the data folder has none)"
    s.add_argument("--env-file", help="with --http: the settings init wrote (the environment wins); " + env_help)
    i = sub.add_parser("init", help="write generated secrets into .env for HTTP/Docker")
    i.add_argument("--env-file", help=env_help)
    st = sub.add_parser("setup", help="find a local model and show how to connect an AI app")
    st.add_argument("--model", action="store_true", help="only look for a local model")
    answer = st.add_mutually_exclusive_group()
    answer.add_argument("--yes", action="store_true", help="add it to Claude Code without asking")
    answer.add_argument("--no", action="store_true", help="only print how to connect; never ask or change anything")
    d = sub.add_parser("doctor", help="what works, what doesn't, and the fix")
    d.add_argument("--json", action="store_true")
    d.add_argument("--env-file", help="where serve --http reads MCP_PUBLIC_URL (the environment wins); " + env_help)
    pn = sub.add_parser("panel", help="run the optional web panel on this machine (needs the panel extra)")
    pn.add_argument("--port", type=int, default=9090)
    pn.add_argument("--server", default=f"http://127.0.0.1:{os.environ.get('MCP_PORT') or '8765'}",
                    help="where HomeShed answers over HTTP")
    pn.add_argument("--env-file", help="where init wrote MCP_AUTH_TOKEN; " + env_help)
    how = pn.add_mutually_exclusive_group()
    how.add_argument("--start", action="store_true",
                     help="all in one: init if needed, HomeShed and the panel in the background, then the browser")
    how.add_argument("--stop", action="store_true", help="stop what --start started")
    pn.add_argument("--second-step-off", action="store_true",
                    help="switch the panel's second sign-in step off (locked out: then sign in with your password)")
    pn.add_argument("--no-browser", action="store_true", help="with --start: don't open the browser")
    pn.add_argument("--at-sign-in", action="store_true", help="with --start: start again when you sign in (Windows)")
    pn.add_argument("--not-at-sign-in", action="store_true", help="stop starting at sign-in")
    remote = argparse.ArgumentParser(add_help=False)  # for a Docker or HTTP install: go through its server
    remote.add_argument("--server", help="a HomeShed running over HTTP (Docker); default: this machine's own install")
    remote.add_argument("--env-file", help="with --server: where init wrote MCP_AUTH_TOKEN; " + env_help)
    pr = sub.add_parser("pro", parents=[remote], help="HomeShed Pro: connect with a key from the Pro website")
    pr.add_argument("action", nargs="?", default="status", choices=["connect", "status", "update", "disconnect"],
                    help="update: download the Pro tools package (it loads when HomeShed next starts)")
    pr.add_argument("--key-stdin", action="store_true", help="connect: read the key from stdin (for scripts)")
    pk = sub.add_parser("packs", parents=[remote], help="rule packs, and their hook in Claude Code")
    pk.add_argument("action", nargs="?", default="list",
                    choices=["list", "install", "add", "check", "remove", "on", "off", "compact-at"])
    pk.add_argument("name", nargs="?", help="install/remove: a pack's name; add/check: a pack file; compact-at: a "
                                            "percentage (1-99) or off")
    pk.add_argument("--yes", action="store_true",
                    help="on: change Claude Code's settings without asking; add: accept the pack's session notes")
    args = p.parse_args(argv)
    if not args.command:
        args = p.parse_args(["serve", *(argv or [])])
    if args.command == "packs" and args.action in ("install", "add", "check", "remove") and not args.name:
        p.error(f"packs {args.action} needs a {'pack name' if args.action in ('install', 'remove') else 'pack file'}")
    if args.command == "packs" and args.action == "compact-at" and not args.name:
        p.error("packs compact-at needs a percentage (1-99) or off")
    if args.command == "panel" and (args.at_sign_in or args.no_browser) and not args.start:
        p.error("--at-sign-in and --no-browser go with panel --start")
    if getattr(args, "env_file", "") is None:
        args.env_file = str(default_env_file())
    if args.command != "serve" and not getattr(args, "json", False) and sys.stdout.isatty():
        _whats_new()  # over stdio, stdout carries the protocol; --json and pipes get only what they asked for
    return {"serve": cmd_serve, "init": cmd_init, "setup": cmd_setup, "doctor": cmd_doctor,
            "panel": cmd_panel, "pro": cmd_pro, "packs": cmd_packs}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
