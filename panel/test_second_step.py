"""The optional second sign-in step (second_step.py): app codes, passkeys (through a small software authenticator, so the
real WebAuthn checks run), recovery codes, the ticket, and the promises made to the owner: off until switched on, the
password login unchanged, no lock-out (it can't switch on unproved, the last method can't go while it's on, the server
command switches it off), view-only logins and scripts unaffected unless chosen."""
import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import second_step as ss

PW = "hunter2-test"  # secret-scan: allow (fake test password)
ORIGIN = "https://panel.test"


@pytest.fixture
def panel(monkeypatch, tmp_path):
    import main
    for name, value in {"VIEWERS_FILE": tmp_path / "viewers.json", "_viewers_cache": {"sig": None, "data": None},
                        "REVOKED_FILE": tmp_path / "revoked.json", "_revoked_cache": {"key": None, "data": {}},
                        "SESSION_SECRET_FILE": tmp_path / "session-secret", "_server_secret_cache": {"value": None},
                        "PANEL_SETTINGS_FILE": tmp_path / "panel-settings.json", "_panel_cache": {"sig": None, "data": {}},
                        "_failures": {}, "_all_failures": []}.items():
        monkeypatch.setattr(main, name, value)
    monkeypatch.setattr(main, "DASHBOARD_PASSWORD", PW)
    monkeypatch.setattr(main, "DASHBOARD_VIEWER_PASSWORD", "")
    ss._used_tickets.clear()
    ss._challenges.clear()
    c = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert c.post("/login", json={"password": PW}).json()["role"] == "owner"
    return c, main


def _now_code(secret, offset=0):
    return ss.code_at(secret, int(time.time() // ss.STEP_S) + offset)


def _add_code(c):
    r = c.post("/api/security/code/start", json={"password": PW}).json()
    secret = r["secret"].replace(" ", "")
    assert r["uri"].startswith("otpauth://totp/") and "<svg" in r["qr"]
    assert c.post("/api/security/code/confirm", json={"setup": r["setup"], "code": "000000" if _now_code(secret) != "000000" else "111111"}).status_code == 400
    s = c.post("/api/security/code/confirm", json={"setup": r["setup"], "code": _now_code(secret)}).json()
    assert s["methods"] == ["code"]
    return secret


def _turn_on(c):
    codes = c.post("/api/security/recovery", json={"password": PW}).json()["codes"]
    s = c.post("/api/security/switch", json={"password": PW, "on": True}).json()
    assert s["on"] is True
    return codes


# ------------------------------------------------------------------ the pieces
def test_app_codes_match_the_rfc_and_refuse_a_replay():
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert ss.code_at(secret, 59 // 30) == "287082"            # RFC 6238 appendix B, SHA-1, last six digits
    assert ss.code_at(secret, 1111111109 // 30) == "081804"
    step = ss.check_code(secret, "287082", now=59)
    assert step == 1
    assert ss.check_code(secret, "287082", last_step=step, now=59) is None   # used once already
    assert ss.check_code(secret, "28 70 82", now=59 + 30) == 1               # one step of drift, spaces ignored
    assert ss.check_code(secret, "287082", now=59 + 90) is None              # too old


def test_recovery_codes_work_once_and_are_kept_only_as_hashes():
    d = ss.empty()
    codes = ss.new_recovery(d)
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(c not in json.dumps(d) for c in codes)
    assert ss.use_recovery(d, codes[3].upper()) and not ss.use_recovery(d, codes[3])
    assert ss.recovery_left(d) == 9


def test_a_ticket_is_signed_short_lived_and_single_use():
    key = b"k" * 32
    t = ss.make_ticket(key, True)
    got = ss.read_ticket(key, t)
    assert got and got["remember"] is True
    assert ss.read_ticket(b"x" * 32, t) is None
    ss.spend_ticket(got)
    assert ss.read_ticket(key, t) is None
    assert ss.read_ticket(key, "1.r.ab.cd") is None


def test_passkeys_need_a_secure_address():
    assert ss.site("https://panel.test") == ("panel.test", "https://panel.test")
    assert ss.site("http://localhost:9090") == ("localhost", "http://localhost:9090")
    assert ss.site("http://192.168.1.20:9090") is None


# ------------------------------------------------------------------ the promises
def test_off_by_default_the_password_alone_signs_in(panel):
    c, main = panel
    s = c.get("/api/security").json()
    assert s["on"] is False and s["methods"] == [] and s["can_turn_on"] is False
    fresh = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert fresh.post("/login", json={"password": PW}).json() == {"ok": True, "role": "owner"}


def test_it_cannot_switch_on_unproved_or_without_recovery_codes(panel):
    c, _ = panel
    assert c.post("/api/security/switch", json={"password": PW, "on": True}).status_code == 409   # no method
    _add_code(c)
    r = c.post("/api/security/switch", json={"password": PW, "on": True})
    assert r.status_code == 409 and "recovery" in r.json()["error"]
    assert c.post("/api/security/switch", json={"password": "wrong", "on": False}).status_code == 403


def test_with_it_on_the_password_gives_a_ticket_and_the_code_gives_the_session(panel):
    c, main = panel
    secret = _add_code(c)
    _turn_on(c)
    b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    r = b.post("/login", json={"password": PW})
    assert r.json()["next"] == "second-step" and "cp_session" not in b.cookies and b.cookies.get("cp_step")
    assert b.get("/api/me").status_code == 401                            # no session yet
    assert b.post("/login/step/code", json={"code": "12345"}).status_code == 401
    ok = b.post("/login/step/code", json={"code": _now_code(secret, 1)})  # the next step: not yet used
    assert ok.status_code == 200 and b.cookies.get("cp_session")
    assert b.get("/api/me").json()["role"] == "owner"


def test_a_recovery_code_finishes_a_sign_in_once(panel):
    c, main = panel
    _add_code(c)
    codes = _turn_on(c)
    for expect in (200, 401):
        b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        b.post("/login", json={"password": PW})
        assert b.post("/login/step/code", json={"code": codes[0]}).status_code == expect
    assert c.get("/api/security").json()["recovery"]["left"] == 9


def test_a_wrong_password_never_reaches_the_second_step(panel):
    c, main = panel
    _add_code(c)
    _turn_on(c)
    b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert b.post("/login", json={"password": "nope"}).status_code == 401 and not b.cookies.get("cp_step")
    assert b.post("/login/step/code", json={"code": "123456"}).status_code == 401


def test_the_last_method_cannot_be_removed_while_on(panel):
    c, _ = panel
    _add_code(c)
    _turn_on(c)
    assert c.post("/api/security/code/remove", json={"password": PW}).status_code == 409
    c.post("/api/security/switch", json={"password": PW, "on": False})
    assert c.post("/api/security/code/remove", json={"password": PW}).json()["methods"] == []


def test_viewers_and_scripts_are_unaffected_unless_chosen(panel):
    c, main = panel
    _add_code(c)
    _turn_on(c)
    made = c.post("/api/viewers", json={"name": "dave"}).json()
    viewer_pw = made.get("password") or pytest.fail(str(made))
    friend = TestClient(main.app, base_url=ORIGIN)
    assert friend.post("/login", json={"password": viewer_pw}).json()["role"] == "viewer"
    script = TestClient(main.app, base_url=ORIGIN)
    assert script.get("/api/me", headers=BASIC).status_code == 401        # on, and nobody chose to allow scripts
    c.post("/api/security/switch", json={"password": PW, "basic_ok": True})   # the owner's deliberate choice
    assert script.get("/api/me", headers=BASIC).json()["role"] == "owner"
    c.post("/api/security/switch", json={"password": PW, "basic_ok": False})
    assert script.get("/api/me", headers=BASIC).status_code == 401
    assert c.get("/api/me").json()["role"] == "owner"                     # this browser's session carries on


# ------------------------------------------------------------------ review of 24 Dec 2026 (points 1-3)
BASIC = {"Authorization": "Basic " + base64.b64encode(f"dashboard:{PW}".encode()).decode()}


def test_with_it_on_the_password_alone_does_not_open_the_panel_by_default(panel):
    c, main = panel
    _add_code(c)
    _turn_on(c)                                                           # no word about scripts: they stay out
    assert c.get("/api/security").json()["basic_ok"] is False
    script = TestClient(main.app, base_url=ORIGIN)                        # no cookie, only the password
    for method, path in (("get", "/api/me"), ("get", "/api/security")):
        assert getattr(script, method)(path, headers=BASIC).status_code == 401
    off = script.post("/api/security/switch", json={"password": PW, "on": False}, headers=BASIC)
    assert off.status_code == 401
    assert c.get("/api/security").json()["on"] is True                    # still on


def test_a_state_file_without_a_deliberate_choice_counts_as_scripts_off(panel):
    c, main = panel
    _add_code(c)
    _turn_on(c)
    d = ss.load()
    d.pop("basic_choice", None)
    d["basic_ok"] = True                                                  # what the first draft stored by default
    ss.save(d)
    assert ss.basic_allowed() is False
    assert TestClient(main.app, base_url=ORIGIN).get("/api/me", headers=BASIC).status_code == 401


def test_a_basic_sign_in_never_changes_the_security_settings(panel):
    c, main = panel
    _add_code(c)
    _turn_on(c)
    c.post("/api/security/switch", json={"password": PW, "basic_ok": True})
    script = TestClient(main.app, base_url=ORIGIN)
    assert script.get("/api/me", headers=BASIC).json()["role"] == "owner"  # scripts were allowed on purpose
    for path, body in (("/api/security/switch", {"password": PW, "on": False}),
                       ("/api/security/recovery", {"password": PW}),
                       ("/api/security/code/remove", {"password": PW})):
        assert script.post(path, json=body, headers=BASIC).status_code == 403
    assert c.get("/api/security").json()["on"] is True


def test_wrong_codes_stay_counted_when_the_password_is_typed_again(panel):
    c, main = panel
    _add_code(c)
    _turn_on(c)
    b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    checked = 0
    for _ in range(12):                                                   # password, 4 wrong codes, password, ...
        b.post("/login", json={"password": PW})
        for _ in range(4):
            r = b.post("/login/step/code", json={"code": "000000"})
            checked += r.status_code == 401
    assert checked <= main.MAX_FAILURES                                   # the limit of 5, not 50


def test_the_state_file_is_created_owner_only_from_the_start(monkeypatch):
    seen = []
    real = os.open
    monkeypatch.setattr(ss.os, "open", lambda p, flags, mode=0o777, **kw: (seen.append((str(p), mode)), real(p, flags, mode, **kw))[1])
    ss.save(ss.empty())
    assert seen and seen[0][0].endswith(".tmp") and seen[0][1] == 0o600     # not written open and locked down after


def test_a_finished_sign_in_clears_the_count(panel):
    c, main = panel
    secret = _add_code(c)
    _turn_on(c)
    b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    b.post("/login", json={"password": PW})
    for _ in range(3):
        b.post("/login/step/code", json={"code": "000000"})
    assert main._failures
    assert b.post("/login/step/code", json={"code": _now_code(secret, 1)}).status_code == 200
    assert not main._failures


def test_the_way_back_in_fits_how_the_panel_runs(panel, monkeypatch):
    c, _ = panel
    monkeypatch.setattr(ss, "in_docker", lambda: True)
    docker = c.get("/api/security").json()["off_command"]
    assert docker == "docker compose exec panel python second_step.py off"
    monkeypatch.setattr(ss, "in_docker", lambda: False)
    uvx = c.get("/api/security").json()["off_command"]
    assert uvx == 'uvx --from "homeshed-mcp[panel]" homeshed-mcp panel --second-step-off'
    assert "dashboard-dashboard-1" not in docker + uvx


def test_the_shown_docker_command_really_gets_the_owner_back_in(panel, tmp_path):
    """Locked out: the command as run inside the container (the data folder comes from PANEL_DATA_DIR) works."""
    c, main = panel
    _add_code(c)
    _turn_on(c)
    data = tmp_path / "data"
    data.mkdir()
    ss.store_file().replace(data / "second-step.json")                    # the state where the container keeps it
    env = {k: v for k, v in os.environ.items() if k != "SECOND_STEP_FILE"} | {"PANEL_DATA_DIR": str(data)}
    r = subprocess.run([sys.executable, str(Path(ss.__file__)), "off"], capture_output=True, text=True, timeout=60,
                       env=env)
    assert r.returncode == 0 and json.loads((data / "second-step.json").read_text())["on"] is False
    os.environ["SECOND_STEP_FILE"] = str(data / "second-step.json")
    try:
        b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        assert b.post("/login", json={"password": PW}).json() == {"ok": True, "role": "owner"}
    finally:
        os.environ["SECOND_STEP_FILE"] = str(tmp_path / "second-step.json")


def test_viewers_cannot_open_the_security_settings(panel):
    c, main = panel
    viewer_pw = c.post("/api/viewers", json={"name": "erin"}).json()["password"]
    friend = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    friend.post("/login", json={"password": viewer_pw})
    assert friend.get("/api/security").status_code == 403
    assert friend.post("/api/security/recovery", json={"password": PW}).status_code == 403


def test_the_server_command_switches_it_off(panel, tmp_path):
    c, _ = panel
    _add_code(c)
    _turn_on(c)
    f = ss.store_file()
    r = subprocess.run([sys.executable, str(Path(ss.__file__)), "off"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "SECOND_STEP_FILE": str(f)})
    assert r.returncode == 0 and "off" in r.stdout
    assert c.get("/api/security").json()["on"] is False


def test_an_unreadable_file_fails_closed_for_the_owner_only(panel):
    c, main = panel
    ss.store_file().write_text("{not json", encoding="utf-8")
    assert ss.required() is True and ss.basic_allowed() is False
    b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert b.post("/login", json={"password": PW}).json()["next"] == "second-step"
    r = b.post("/login/step/code", json={"code": "123456"})
    assert r.status_code == 409 and "second_step.py off" in r.json()["error"]


# ------------------------------------------------------------------ passkeys, with a software authenticator
class SoftKey:
    """A passkey in a test: an ECDSA P-256 key, a "none" attestation and real signatures."""
    def __init__(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cid = os.urandom(16)
        self.count = 0

    @staticmethod
    def _b64(b):
        return base64.urlsafe_b64encode(b).decode().rstrip("=")

    def _cdj(self, typ, challenge):
        return json.dumps({"type": typ, "challenge": challenge, "origin": ORIGIN, "crossOrigin": False}).encode()

    def create(self, options):
        import cbor2
        n = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})
        auth = (hashlib.sha256(options["rp"]["id"].encode()).digest() + bytes([0x45]) + struct.pack(">I", 0)
                + b"\0" * 16 + struct.pack(">H", len(self.cid)) + self.cid + cose)
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        return {"id": self._b64(self.cid), "rawId": self._b64(self.cid), "type": "public-key",
                "response": {"clientDataJSON": self._b64(self._cdj("webauthn.create", options["challenge"])),
                             "attestationObject": self._b64(att)}, "clientExtensionResults": {}}

    def get(self, options):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        self.count += 1
        auth = hashlib.sha256(options["rpId"].encode()).digest() + bytes([0x05]) + struct.pack(">I", self.count)
        cdj = self._cdj("webauthn.get", options["challenge"])
        sig = self.key.sign(auth + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": self._b64(self.cid), "rawId": self._b64(self.cid), "type": "public-key",
                "response": {"clientDataJSON": self._b64(cdj), "authenticatorData": self._b64(auth),
                             "signature": self._b64(sig), "userHandle": None}, "clientExtensionResults": {}}


def _add_passkey(c, kind="phone", name="My phone"):
    k = SoftKey()
    start = c.post("/api/security/passkey/start", json={"password": PW, "kind": kind}).json()
    s = c.post("/api/security/passkey/finish", json={"setup": start["setup"], "name": name,
                                                      "credential": k.create(start["options"])}).json()
    assert any(p["name"] == name and p["here"] for p in s["passkeys"]), s
    return k


def test_phone_and_pc_passkeys_each_finish_a_sign_in(panel):
    c, main = panel
    phone, pc = _add_passkey(c, "phone", "My phone"), _add_passkey(c, "pc", "Desk PC")
    _turn_on(c)
    for k in (phone, pc):
        b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        assert b.post("/login", json={"password": PW}).json()["passkey_here"] is True
        opts = b.post("/login/step/passkey-options").json()["options"]
        r = b.post("/login/step/passkey", json={"credential": k.get(opts)})
        assert r.status_code == 200 and b.get("/api/me").json()["role"] == "owner"


def test_a_passkey_from_elsewhere_or_a_replayed_answer_is_refused(panel):
    c, main = panel
    good = _add_passkey(c)
    _turn_on(c)
    b = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    b.post("/login", json={"password": PW})
    opts = b.post("/login/step/passkey-options").json()["options"]
    assert b.post("/login/step/passkey", json={"credential": SoftKey().get(opts)}).status_code == 401   # not added here
    opts = b.post("/login/step/passkey-options").json()["options"]
    answer = good.get(opts)
    assert b.post("/login/step/passkey", json={"credential": answer}).status_code == 200
    again = TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    again.post("/login", json={"password": PW})
    again.post("/login/step/passkey-options")
    assert again.post("/login/step/passkey", json={"credential": answer}).status_code == 401           # old challenge


def test_passkeys_are_refused_on_a_plain_http_address(panel):
    c, main = panel
    plain = TestClient(main.app, base_url="http://192.168.1.20:9090", headers={"Origin": "http://192.168.1.20:9090"})
    plain.post("/login", json={"password": PW})
    r = plain.post("/api/security/passkey/start", json={"password": PW, "kind": "pc"})
    assert r.status_code == 409 and "https" in r.json()["error"]
