"""An optional second sign-in step for the Control Panel's owner, off until it's switched on in Settings. It adds to the
password login and never replaces it: an authenticator app code, a phone or PC passkey, or a recovery code, any one of
which is enough. It guards Control Panel access only; the tool server and its keys are separate.

- The password stays the first step, unchanged. With the second step on, a right password gives a short-lived ticket
  (5 minutes, single use, a cookie only /login sees) instead of a session; the session comes after ONE of: a code from
  an authenticator app (RFC 6238, 6 digits, 30 s), a passkey (phone, PC or security key), or a recovery code. Any one
  of them is enough, so the methods can't clash.
- It can't lock the owner out: it switches on only when at least one method has been proved here (a code typed back, a
  passkey signed with) AND recovery codes exist; the last method can't be removed while it's on; and on the server,
  `python second_step.py off` switches it off (the panel shows the command).
- View-only logins are unaffected. Scripts that sign in with the password (Basic auth) keep working unless the owner
  turns "scripts with the password alone" off.
- Stored in second-step.json beside owner.json, readable by the owner only: the app secret (the server must have it to
  check codes), the passkeys' public keys (never a private key: it stays on the device), recovery codes as salted
  hashes. An unreadable file fails closed for the owner (the command above repairs it); viewers are unaffected.
- Passkeys need a secure page (https, or localhost): a browser offers none on a plain http address. Each passkey belongs
  to the address it was made on, and is offered there only.

Routes: /login/step/* finish a sign-in (no session yet: they need the ticket); /api/security/* manage it (owner only:
none are in VIEWER_ROUTES). Changing anything asks for the password again.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

TICKET_COOKIE = "cp_step"
TICKET_S = 300
STEP_S, DIGITS, DRIFT = 30, 6, 1
RECOVERY_COUNT = 10
_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"  # no 0/o, 1/l/i: easy to read off paper
KINDS = {"phone": "Phone", "pc": "This PC", "key": "Security key"}
MAX_PASSKEYS = 10
_used_tickets: dict[str, float] = {}
_challenges: dict[str, tuple[bytes, float, dict]] = {}  # ticket or setup id -> (challenge, expiry, extra)


# ------------------------------------------------------------------------------------------------ the stored state
def store_file() -> Path:
    env = os.environ.get("SECOND_STEP_FILE")
    if env:
        return Path(env)
    m = sys.modules.get("main")
    if m is not None and hasattr(m, "PANEL_DATA_DIR"):
        return Path(m.PANEL_DATA_DIR) / "second-step.json"
    # the command on the server: the same rule as main.PANEL_DATA_DIR, without starting the panel
    return Path(os.environ.get("PANEL_DATA_DIR") or "/data") / "second-step.json"


def empty() -> dict:
    return {"on": False, "basic_ok": False, "basic_choice": False, "totp": None, "passkeys": [], "recovery": [], "recovery_salt": "",
            "recovery_made": None, "events": []}


def load() -> dict:
    """The state; {"unreadable": True} when the file is there but can't be read (then the owner can't finish signing
    in until `python second_step.py off` repairs it: failing open would make the second step pointless)."""
    f = store_file()
    try:
        raw = f.read_text(encoding="utf-8")
    except FileNotFoundError:
        return empty()
    except OSError:
        return {"unreadable": True}
    try:
        d = json.loads(raw)
        if not isinstance(d, dict) or not isinstance(d.get("passkeys", []), list):
            raise ValueError
    except ValueError:
        return {"unreadable": True}
    return {**empty(), **d}


def save(d: dict) -> None:
    f = store_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    # owner-only from the moment the file exists (a chmod afterwards leaves a window where others can read it)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(d, indent=1))
    tmp.replace(f)


def note(d: dict, what: str, ip: str = "") -> None:
    """The last 30 security events, for the panel's timeline (never a code or secret)."""
    d["events"] = ([{"t": time.time(), "what": what, "ip": ip}] + list(d.get("events") or []))[:30]


def methods(d: dict) -> list[str]:
    out = []
    if d.get("totp") and d["totp"].get("secret"):
        out.append("code")
    if d.get("passkeys"):
        out.append("passkey")
    return out


def recovery_left(d: dict) -> int:
    return sum(1 for r in d.get("recovery") or [] if not r.get("used"))


def required() -> bool:
    """Does the owner's sign-in need the second step? An unreadable file: yes (fail closed)."""
    d = load()
    return bool(d.get("unreadable") or (d.get("on") and methods(d)))


def _scripts_allowed(d: dict) -> bool:
    """Scripts with the password alone, while the second step is on: only after the owner chose it (basic_choice).
    A file without that mark counts as off, whatever basic_ok says."""
    return bool(d.get("basic_ok") and d.get("basic_choice"))


def basic_allowed() -> bool:
    d = load()
    if d.get("unreadable"):
        return False
    return not (d.get("on") and methods(d)) or _scripts_allowed(d)


def in_docker() -> bool:
    return os.environ.get("HOMESHED_IN_DOCKER") == "1" or Path("/.dockerenv").exists()


def off_command() -> str:
    """The way back in, as the owner types it where the panel runs (SECOND_STEP_OFF_COMMAND: a server's own wording)."""
    if env := os.environ.get("SECOND_STEP_OFF_COMMAND"):
        return env
    if in_docker():
        return "docker compose exec panel python second_step.py off"
    return 'uvx --from "homeshed-mcp[panel]" homeshed-mcp panel --second-step-off'


# ------------------------------------------------------------------------------------------------ app codes (TOTP)
def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.upper().replace(" ", "")
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret: str, step: int) -> str:
    """RFC 4226 HOTP over the time step (RFC 6238), HMAC-SHA1 and 6 digits: what every authenticator app shows."""
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(n).zfill(DIGITS)


def check_code(secret: str, code: str, last_step: int = -1, now: float | None = None) -> int | None:
    """The time step the code belongs to (one step either side for clock drift), or None. A step at or before
    last_step is refused, so a code seen over a shoulder can't be used twice."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != DIGITS:
        return None
    t = int((time.time() if now is None else now) // STEP_S)
    for step in range(t - DRIFT, t + DRIFT + 1):
        if step > last_step and hmac.compare_digest(code_at(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, label: str, issuer: str = "HomeShed") -> str:
    return (f"otpauth://totp/{quote(issuer)}:{quote(label)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_S}")


def qr_svg(text: str) -> str:
    """The QR code as an SVG (segno), drawn with currentColor so it takes the panel's ink; '' if segno is missing."""
    try:
        import segno
    except ImportError:
        return ""
    import io
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=5, border=2, dark="#000", light=None,
                                    xmldecl=False, svgns=True, nl=False)
    return buf.getvalue().decode().replace('"#000"', '"currentColor"')


# ------------------------------------------------------------------------------------------------ recovery codes
def new_recovery(d: dict) -> list[str]:
    """Ten fresh codes, shown once; only salted hashes are kept. Any old ones stop working."""
    salt = secrets.token_hex(16)
    codes = ["".join(secrets.choice(_ALPHABET) for _ in range(10)) for _ in range(RECOVERY_COUNT)]
    codes = [f"{c[:5]}-{c[5:]}" for c in codes]
    d["recovery_salt"] = salt
    d["recovery"] = [{"h": _rhash(salt, c), "used": None} for c in codes]
    d["recovery_made"] = time.time()
    return codes


def _rhash(salt: str, code: str) -> str:
    plain = "".join(ch for ch in code.lower() if ch in _ALPHABET)
    return hashlib.pbkdf2_hmac("sha256", plain.encode(), bytes.fromhex(salt), 50_000).hex()


def use_recovery(d: dict, code: str) -> bool:
    plain = "".join(ch for ch in str(code).lower() if ch in _ALPHABET)
    if len(plain) != 10 or not d.get("recovery_salt"):
        return False
    h = _rhash(d["recovery_salt"], plain)
    for r in d.get("recovery") or []:
        if not r.get("used") and hmac.compare_digest(r["h"], h):
            r["used"] = time.time()
            return True
    return False


# ------------------------------------------------------------------------------------------------ the sign-in ticket
def make_ticket(key: bytes, remember: bool) -> str:
    expiry = str(int(time.time()) + TICKET_S)
    flag = "r" if remember else "s"
    nonce = secrets.token_hex(8)
    sig = hmac.new(key, f"step2.{expiry}.{flag}.{nonce}".encode(), hashlib.sha256).hexdigest()
    return f"{expiry}.{flag}.{nonce}.{sig}"


def read_ticket(key: bytes, token: str | None) -> dict | None:
    """{"remember", "id"} for a good, unexpired, unused ticket; else None."""
    parts = (token or "").split(".")
    if len(parts) != 4:
        return None
    expiry, flag, nonce, sig = parts
    good = hmac.new(key, f"step2.{expiry}.{flag}.{nonce}".encode(), hashlib.sha256).hexdigest()
    now = time.time()
    tid = hashlib.sha256(token.encode()).hexdigest()
    for k in [k for k, v in _used_tickets.items() if v < now]:
        _used_tickets.pop(k, None)
    if (not hmac.compare_digest(sig, good) or not expiry.isdigit() or int(expiry) < now or tid in _used_tickets
            or flag not in ("r", "s")):
        return None
    return {"remember": flag == "r", "id": tid, "expiry": int(expiry)}


def spend_ticket(t: dict) -> None:
    _used_tickets[t["id"]] = t["expiry"] + 1
    _challenges.pop(t["id"], None)


# ------------------------------------------------------------------------------------------------ passkeys
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def site(origin: str) -> tuple[str, str] | None:
    """(rp_id, origin) for a page that can use passkeys: https, or http on localhost; else None."""
    u = urlsplit(origin or "")
    host = (u.hostname or "").lower()
    if not host:
        return None
    if u.scheme == "https" or (u.scheme == "http" and (host == "localhost" or host.endswith(".localhost"))):
        return host, f"{u.scheme}://{u.netloc}"
    return None


def _stash(cid: str, challenge: bytes, extra: dict) -> None:
    now = time.time()
    for k in [k for k, v in _challenges.items() if v[1] < now]:
        _challenges.pop(k, None)
    _challenges[cid] = (challenge, now + TICKET_S, extra)


def _take(cid: str) -> tuple[bytes, dict] | None:
    v = _challenges.pop(cid, None)
    if not v or v[1] < time.time():
        return None
    return v[0], v[2]


def registration_options(d: dict, rp_id: str, setup_id: str, kind: str) -> str:
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.structs import (AuthenticatorAttachment, AuthenticatorSelectionCriteria,
                                          PublicKeyCredentialDescriptor, ResidentKeyRequirement,
                                          UserVerificationRequirement)
    attach = {"pc": AuthenticatorAttachment.PLATFORM, "phone": AuthenticatorAttachment.CROSS_PLATFORM,
              "key": AuthenticatorAttachment.CROSS_PLATFORM}[kind]
    opts = generate_registration_options(
        rp_id=rp_id, rp_name="HomeShed Control Panel", user_name="owner", user_display_name="Control Panel owner",
        user_id=hashlib.sha256(b"homeshed-panel-owner").digest()[:16],
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=attach, resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=_unb64(p["id"])) for p in d.get("passkeys") or []
                             if p.get("rp") == rp_id])
    _stash(setup_id, opts.challenge, {"kind": kind, "rp": rp_id})
    return options_to_json(opts)


def finish_registration(d: dict, setup_id: str, origin: str, credential: dict, name: str) -> dict:
    from webauthn import verify_registration_response
    got = _take(setup_id)
    if not got:
        raise ValueError("That took too long. Start adding the passkey again.")
    challenge, extra = got
    v = verify_registration_response(credential=credential, expected_challenge=challenge, expected_rp_id=extra["rp"],
                                     expected_origin=origin, require_user_verification=True)
    pid = _b64(v.credential_id)
    if any(p["id"] == pid for p in d.get("passkeys") or []):
        raise ValueError("That passkey is already added.")
    row = {"id": pid, "key": _b64(v.credential_public_key), "count": v.sign_count, "kind": extra["kind"],
           "name": (name or KINDS[extra["kind"]]).strip()[:40], "rp": extra["rp"], "added": time.time(),
           "last_used": None, "synced": bool(v.credential_backed_up)}
    d.setdefault("passkeys", []).append(row)
    return row


def authentication_options(d: dict, rp_id: str, cid: str) -> str | None:
    from webauthn import generate_authentication_options, options_to_json
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement
    mine = [p for p in d.get("passkeys") or [] if p.get("rp") == rp_id]
    if not mine:
        return None
    opts = generate_authentication_options(
        rp_id=rp_id, allow_credentials=[PublicKeyCredentialDescriptor(id=_unb64(p["id"])) for p in mine],
        user_verification=UserVerificationRequirement.REQUIRED)
    _stash(cid, opts.challenge, {"rp": rp_id})
    return options_to_json(opts)


def finish_authentication(d: dict, cid: str, origin: str, credential: dict) -> dict:
    from webauthn import verify_authentication_response
    got = _take(cid)
    if not got:
        raise ValueError("That took too long. Try the passkey again.")
    challenge, extra = got
    pid = str(credential.get("id") or "")
    row = next((p for p in d.get("passkeys") or [] if p["id"] == pid and p.get("rp") == extra["rp"]), None)
    if not row:
        raise ValueError("That passkey isn't one added here.")
    v = verify_authentication_response(credential=credential, expected_challenge=challenge, expected_rp_id=extra["rp"],
                                       expected_origin=origin, credential_public_key=_unb64(row["key"]),
                                       credential_current_sign_count=int(row.get("count") or 0),
                                       require_user_verification=True)
    row["count"], row["last_used"] = v.new_sign_count, time.time()
    return row


# ------------------------------------------------------------------------------------------------ what the panel shows
def status(d: dict, origin: str = "") -> dict:
    here = site(origin)
    return {
        "unreadable": bool(d.get("unreadable")),
        "on": bool(d.get("on") and methods(d)),
        "basic_ok": _scripts_allowed(d),
        "code": {"added": (d.get("totp") or {}).get("added")} if d.get("totp") else None,
        "passkeys": [{k: p.get(k) for k in ("id", "name", "kind", "rp", "added", "last_used", "synced")}
                     | {"here": bool(here and p.get("rp") == here[0])} for p in d.get("passkeys") or []],
        "recovery": {"left": recovery_left(d), "total": len(d.get("recovery") or []), "made": d.get("recovery_made")},
        "methods": methods(d),
        "can_turn_on": bool(methods(d)) and recovery_left(d) > 0,
        "passkeys_here": bool(here), "address": here[0] if here else urlsplit(origin or "").hostname or "",
        "events": (d.get("events") or [])[:12],
        "off_command": off_command(),
    }


# ------------------------------------------------------------------------------------------------ routes
try:
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse
    router = APIRouter()
except ImportError:  # the command on the server needs none of this
    router = None


def _err(msg: str, status_code: int = 400):
    return JSONResponse({"error": msg}, status_code=status_code)


if router is not None:
    async def _body(request: Request) -> dict:
        try:
            b = await request.json()
        except Exception:  # noqa: BLE001
            return {}
        return b if isinstance(b, dict) else {}

    def _origin(request: Request) -> str:
        return request.headers.get("origin") or ""

    async def _finish_sign_in(request: Request, t: dict, d: dict, how: str):
        import main as m
        spend_ticket(t)
        note(d, f"Signed in with {how}", m._client_ip(request))
        save(d)
        m._failures.pop(m._client_ip(request), None)
        days = m.REMEMBER_DAYS if t["remember"] else m.panel_value("session_days")
        https = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
        resp = m._with_session(JSONResponse({"ok": True, "role": "owner"}), m._make_session(days, "owner"), days, https)
        resp.delete_cookie(TICKET_COOKIE, path="/login")
        return resp

    def _ticket(request: Request) -> dict | None:
        import main as m
        return read_ticket(m._session_key(), request.cookies.get(TICKET_COOKIE))

    @router.post("/login/step/code")
    async def step_code(request: Request):
        """{code}: an authenticator app's 6 digits, or a recovery code."""
        import main as m
        if not m._same_origin(request):
            return _err("Sign in from the Control Panel's own page.", 403)
        t = _ticket(request)
        if not t:
            return _err("The sign-in took too long. Enter your password again.", 401)
        ip, now = m._client_ip(request), time.time()
        if (blocked := m._login_blocked(ip, now)) is not None:
            return blocked
        code = str((await _body(request)).get("code") or "")
        d = load()
        if d.get("unreadable"):
            return _err("The second-step file can't be read. On the server, run: python second_step.py off", 409)
        tot = d.get("totp") or {}
        if tot.get("secret") and (step := check_code(tot["secret"], code, int(tot.get("last_step") or -1))) is not None:
            tot["last_step"] = step
            return await _finish_sign_in(request, t, d, "an app code")
        if use_recovery(d, code):
            left = recovery_left(d)
            r = await _finish_sign_in(request, t, d, f"a recovery code ({left} left)")
            return r
        left = m._login_failed(ip, now, "second-step code")
        return _err("That code didn't match" + (f" · {left} tries left" if left > 0 else " · locked for 5 minutes"), 401)

    @router.post("/login/step/passkey-options")
    async def step_passkey_options(request: Request):
        import main as m
        if not m._same_origin(request):
            return _err("Sign in from the Control Panel's own page.", 403)
        t = _ticket(request)
        if not t:
            return _err("The sign-in took too long. Enter your password again.", 401)
        here = site(_origin(request))
        if not here:
            return _err("Passkeys need a secure address (https). Use your code instead.", 409)
        opts = authentication_options(load(), here[0], t["id"])
        if not opts:
            return _err("No passkey was added on this address. Use your code instead.", 409)
        return JSONResponse({"options": json.loads(opts)})

    @router.post("/login/step/passkey")
    async def step_passkey(request: Request):
        import main as m
        if not m._same_origin(request):
            return _err("Sign in from the Control Panel's own page.", 403)
        t = _ticket(request)
        if not t:
            return _err("The sign-in took too long. Enter your password again.", 401)
        ip, now = m._client_ip(request), time.time()
        if (blocked := m._login_blocked(ip, now)) is not None:
            return blocked
        here = site(_origin(request))
        d = load()
        try:
            row = finish_authentication(d, t["id"], here[1] if here else "", (await _body(request)).get("credential") or {})
        except Exception as e:  # noqa: BLE001 - any failure is a failed sign-in, counted
            m._login_failed(ip, now, "passkey")
            msg = str(e) if isinstance(e, ValueError) else "The passkey didn't check out."
            return _err(msg, 401)
        return await _finish_sign_in(request, t, d, f"the passkey \"{row['name']}\"")

    def _step_up(request: Request, body: dict):
        """Changes ask for the password again, counted by the same lockout. None when it's right, else the reply."""
        import main as m
        ip, now = m._client_ip(request), time.time()
        if (blocked := m._login_blocked(ip, now)) is not None:
            return blocked
        if not m._owner_ok(str(body.get("password") or "")):
            m._login_failed(ip, now, "password (security settings)")
            return _err("That isn't your password.", 403)
        return None

    def _guard(d: dict):
        if d.get("unreadable"):
            return _err("The second-step file can't be read, so nothing was changed. On the server, run: "
                        "python second_step.py off", 409)
        return None

    @router.get("/api/security")
    async def sec_status(request: Request):
        return status(load(), _origin(request) or f"{request.url.scheme}://{request.headers.get('host', '')}")

    @router.post("/api/security/code/start")
    async def sec_code_start(request: Request):
        """{password}: a new app secret to scan. Nothing changes until a code from it is typed back."""
        body = await _body(request)
        if (r := _step_up(request, body)) is not None:
            return r
        d = load()
        if (r := _guard(d)) is not None:
            return r
        secret = new_secret()
        sid = secrets.token_hex(12)
        _stash("code:" + sid, secret.encode(), {})
        uri = otpauth_uri(secret, "Control Panel")
        return {"setup": sid, "secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": uri,
                "qr": qr_svg(uri)}

    @router.post("/api/security/code/confirm")
    async def sec_code_confirm(request: Request):
        """{setup, code}: proves the app shows the right codes; only then is it kept."""
        import main as m
        body = await _body(request)
        got = _take("code:" + str(body.get("setup") or ""))
        if not got:
            return _err("That took too long. Start again.", 409)
        secret = got[0].decode()
        step = check_code(secret, str(body.get("code") or ""))
        if step is None:
            _stash("code:" + str(body.get("setup")), secret.encode(), {})  # let them try again
            return _err("That code didn't match. Check the app shows HomeShed, and the time on your phone is right.")
        d = load()
        if (r := _guard(d)) is not None:
            return r
        d["totp"] = {"secret": secret, "added": time.time(), "last_step": step}
        note(d, "Auth code app added", m._client_ip(request))
        save(d)
        return status(d, _origin(request))

    @router.post("/api/security/code/remove")
    async def sec_code_remove(request: Request):
        import main as m
        body = await _body(request)
        if (r := _step_up(request, body)) is not None:
            return r
        d = load()
        if (r := _guard(d)) is not None:
            return r
        if d.get("on") and methods(d) == ["code"]:
            return _err("It's your only second step. Add a passkey first, or switch the second step off.", 409)
        d["totp"] = None
        note(d, "Auth code app removed", m._client_ip(request))
        save(d)
        return status(d, _origin(request))

    @router.post("/api/security/passkey/start")
    async def sec_passkey_start(request: Request):
        """{password, kind}: the browser's passkey prompt, for a phone, this PC or a security key."""
        body = await _body(request)
        if (r := _step_up(request, body)) is not None:
            return r
        d = load()
        if (r := _guard(d)) is not None:
            return r
        kind = str(body.get("kind") or "")
        if kind not in KINDS:
            return _err("Pick a phone, this PC or a security key.")
        here = site(_origin(request))
        if not here:
            return _err("Passkeys need a secure address: open the panel on its https address (or localhost) to add one.",
                        409)
        if len(d.get("passkeys") or []) >= MAX_PASSKEYS:
            return _err(f"There are already {MAX_PASSKEYS} passkeys. Remove one first.", 409)
        sid = secrets.token_hex(12)
        return {"setup": sid, "options": json.loads(registration_options(d, here[0], "pk:" + sid, kind))}

    @router.post("/api/security/passkey/finish")
    async def sec_passkey_finish(request: Request):
        import main as m
        body = await _body(request)
        here = site(_origin(request))
        d = load()
        if (r := _guard(d)) is not None:
            return r
        try:
            row = finish_registration(d, "pk:" + str(body.get("setup") or ""), here[1] if here else "",
                                      body.get("credential") or {}, str(body.get("name") or ""))
        except Exception as e:  # noqa: BLE001
            return _err(str(e) if isinstance(e, ValueError) else "The passkey couldn't be checked. Try again.")
        note(d, f"Passkey added: {row['name']}", m._client_ip(request))
        save(d)
        return status(d, _origin(request))

    @router.post("/api/security/passkey/remove")
    async def sec_passkey_remove(request: Request):
        import main as m
        body = await _body(request)
        if (r := _step_up(request, body)) is not None:
            return r
        d = load()
        if (r := _guard(d)) is not None:
            return r
        pid = str(body.get("id") or "")
        row = next((p for p in d.get("passkeys") or [] if p["id"] == pid), None)
        if not row:
            return _err("That passkey isn't here.", 404)
        rest = [p for p in d["passkeys"] if p["id"] != pid]
        if d.get("on") and not rest and not d.get("totp"):
            return _err("It's your only second step. Add another first, or switch the second step off.", 409)
        d["passkeys"] = rest
        note(d, f"Passkey removed: {row['name']}", m._client_ip(request))
        save(d)
        return status(d, _origin(request))

    @router.post("/api/security/recovery")
    async def sec_recovery(request: Request):
        """{password}: ten new recovery codes, shown this once; the old ones stop working."""
        import main as m
        body = await _body(request)
        if (r := _step_up(request, body)) is not None:
            return r
        d = load()
        if (r := _guard(d)) is not None:
            return r
        codes = new_recovery(d)
        note(d, "New recovery codes made", m._client_ip(request))
        save(d)
        return {**status(d, _origin(request)), "codes": codes}

    @router.post("/api/security/switch")
    async def sec_switch(request: Request):
        """{password, on, basic_ok?}: switch the second step on or off, and whether scripts may use the password."""
        import main as m
        body = await _body(request)
        if (r := _step_up(request, body)) is not None:
            return r
        d = load()
        if (r := _guard(d)) is not None:
            return r
        if "basic_ok" in body:
            d["basic_ok"], d["basic_choice"] = bool(body["basic_ok"]), True   # a deliberate choice, now on record
            note(d, "Scripts may sign in with the password" if d["basic_ok"] else "Scripts need a session now",
                 m._client_ip(request))
        if "on" in body:
            want = bool(body["on"])
            if want and not methods(d):
                return _err("Add an auth code app or a passkey first.", 409)
            if want and recovery_left(d) == 0:
                return _err("Make your recovery codes first, so a lost phone can't lock you out.", 409)
            if want != bool(d.get("on")):
                d["on"] = want
                note(d, "Second step switched on" if want else "Second step switched off", m._client_ip(request))
        save(d)
        return status(d, _origin(request))


# ------------------------------------------------------------------------------------------------ the server command
def _cli(argv: list[str]) -> int:
    """python second_step.py off|status: the way back in if a phone and the recovery codes are both lost."""
    cmd = argv[1] if len(argv) > 1 else "status"
    f = store_file()
    if cmd == "off":
        d = load()
        if d.get("unreadable"):
            f.replace(f.with_suffix(f".unreadable-{int(time.time())}"))
            d = empty()
        d["on"] = False
        note(d, "Second step switched off on the server")
        save(d)
        print(f"The second step is off: sign in with your password alone. ({f})")
        return 0
    d = load()
    print("unreadable" if d.get("unreadable") else
          f"second step: {'on' if d.get('on') and methods(d) else 'off'}; methods: {', '.join(methods(d)) or 'none'}; "
          f"recovery codes left: {recovery_left(d)}  ({f})")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
