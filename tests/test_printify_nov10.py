"""2026-11-10, three shop asks: SKUs on printify.product.create, print-file replacement
on update_live (owner tap only, dry run on a draft), and the approvals ping. Printify and the phone are faked."""
import json

import httpx
import pytest

import approvals_ping as ap
import printify_pending as pp
from tools.commerce import _http as h
from tools.printify import _client as pf
from tools.printify import update_live as ul

# ---- 2: SKUs on create ----


@pytest.fixture
def create(monkeypatch, tmp_path):
    from tools.printify import write as w
    monkeypatch.delenv("VAULT_KEY", raising=False)
    monkeypatch.setenv("PRINTIFY_API_TOKEN", "pf-t0ken-123")  # secret-scan: allow (test placeholder)
    monkeypatch.setenv("PRINTIFY_SHOP_ID", "777")
    monkeypatch.setenv("IMAGE_BASE_URL", "http://img.test")
    monkeypatch.setattr(w, "POSTS_FILE", tmp_path / "made.json")
    monkeypatch.setattr(h, "require", lambda key, label: None)
    state = {"keep": True}
    calls = []

    def handler(req):
        calls.append(req)
        if req.url.path == "/v1/uploads/images.json":
            return httpx.Response(200, json={"id": "img-1"})
        if req.url.path == "/v1/shops/777/products.json":
            sent = json.loads(req.content)["variants"]
            back = [{"id": v["id"], "sku": v.get("sku") if state["keep"] else "6af0b868"} for v in sent]
            return httpx.Response(200, json={"id": "prod-9", "variants": back})
        return httpx.Response(404, json={})
    monkeypatch.setattr(h, "_TRANSPORT", httpx.MockTransport(handler))

    class F:
        status_code, content = 200, b"PNG"
    monkeypatch.setattr(w.httpx, "get", lambda url, timeout=None, headers=None: F())
    return w, calls, state


ARGS = dict(title="Oak tee", description="Oak.", blueprint_id=6, print_provider_id=99,
            print_file="20261110-000000-000001.png")


def test_create_sends_the_asked_skus_and_reports_them_kept(create):
    w, calls, _ = create
    out = w.product_create(**ARGS, variants=[{"id": 1, "price_pence": 2199, "sku": "SHOP-001-S"},
                                             {"id": 2, "price_pence": 2199, "sku": "SHOP-001-M"}])
    body = json.loads(calls[-1].content)
    assert [v.get("sku") for v in body["variants"]] == ["SHOP-001-S", "SHOP-001-M"]
    assert out["skus_set"] == 2 and "note" not in out


def test_create_says_when_printify_drops_a_sku(create):
    w, _, state = create
    state["keep"] = False
    out = w.product_create(**ARGS, variants=[{"id": 1, "price_pence": 2199, "sku": "SHOP-001-S"}])
    assert out["skus_set"] == 0 and "variant(s) [1]" in out["note"]


def test_create_without_skus_is_as_before(create):
    w, calls, _ = create
    out = w.product_create(**ARGS, variants=[{"id": 1, "price_pence": 2199}])
    assert "sku" not in json.loads(calls[-1].content)["variants"][0] and "skus_set" not in out


@pytest.mark.parametrize("skus, match", [(["bad sku!"], "a sku is"), (["SHOP-1", "SHOP-1"], "used twice"),
                                         (["x" * 33], "a sku is")])
def test_create_refuses_bad_skus_before_uploading(create, skus, match):
    w, calls, _ = create
    with pytest.raises(h.CommerceError, match=match):
        w.product_create(**ARGS, variants=[{"id": i, "price_pence": 2199, "sku": s} for i, s in enumerate(skus, 1)])
    assert calls == []


# ---- 3: replace a live product's print file ----

AREAS = [{"variant_ids": [1, 2], "placeholders": [
    {"position": "front", "images": [{"id": "old-img", "x": 0.5, "y": 0.4, "scale": 0.8, "angle": 0, "src": "u"}]},
    {"position": "back", "images": []}]}]
LIVE = {"id": "abc123", "title": "Retro Tee", "description": "A tee.", "tags": ["dog"],
        "external": {"id": "4412", "handle": "https://www.etsy.com/listing/4412"},
        "variants": [{"id": 1, "price": 2199, "cost": 1112, "is_enabled": True, "sku": "S1"},
                     {"id": 2, "price": 2199, "cost": 1112, "is_enabled": True, "sku": "S2"}],
        "print_areas": AREAS}


@pytest.fixture
def live(monkeypatch, tmp_path):
    for name in ("PENDING_FILE", "DONE_FILE", "HISTORY_FILE", "STALE_FILE"):
        monkeypatch.setattr(pp, name, tmp_path / f"{name}.json")
    monkeypatch.delenv("PRINTIFY_LIVE_UPDATE_DAILY_MAX", raising=False)
    monkeypatch.setattr(h, "require", lambda key, label: None)
    import copy
    state = {"product": copy.deepcopy(LIVE), "etsy": "active", "uploads": []}
    sent = []
    monkeypatch.setattr(pf, "shop_id", lambda: "29235685")
    monkeypatch.setattr(pf, "get", lambda path, params=None: state["product"])
    monkeypatch.setattr(pf, "put", lambda path, body, **kw: sent.append(("PUT", body)) or {})
    monkeypatch.setattr(pf, "publish_post", lambda path, body, **kw: sent.append(("PUBLISH", body)) or {})
    monkeypatch.setattr(ul, "_etsy_state", lambda p: state["etsy"])
    monkeypatch.setattr(ul, "_recheck_later", lambda p, before: None)
    monkeypatch.setattr(ul, "_etsy_details", lambda p: None)
    from tools.printify import write as w
    monkeypatch.setattr(w, "upload_print_file", lambda n: state["uploads"].append(n) or "new-img")
    return state, sent


SWAP = [{"position": "front", "print_file": "20261110-000000-000002.png"}]


def test_replacement_queues_then_swaps_only_the_image_on_approval(live):
    state, sent = live
    item = ul.product_update_live("abc123", replace_print_files=SWAP)
    assert item["pending"] and state["uploads"] == ["20261110-000000-000002.png"] and sent == []
    assert "new print file on front" in pp.list_pending()[0]["summary"]
    pp.decide(item["id"], True)
    put, publish = sent
    img = put[1]["print_areas"][0]["placeholders"][0]["images"][0]
    assert img == {"id": "new-img", "x": 0.5, "y": 0.4, "scale": 0.8, "angle": 0}  # place, size, angle kept
    assert len(put[1]["print_areas"][0]["placeholders"]) == 1  # the empty back isn't sent (1 Nov HTTP 400)
    assert publish[1]["images"] is True  # the Etsy photos become the new mockups


def test_replacement_never_takes_an_app_approval(live):
    with pytest.raises(h.CommerceError, match="always waits for the owner's own tap"):
        ul.product_update_live("abc123", replace_print_files=SWAP, owner_approval={"id": "a", "by": "b", "at": "c"})


def test_replacement_of_an_inactive_listing_is_held_and_nothing_uploaded(live):
    state, _ = live
    state["etsy"] = "inactive"
    with pytest.raises(h.CommerceError, match="listing is off on Etsy"):
        ul.product_update_live("abc123", replace_print_files=SWAP)
    assert state["uploads"] == [] and pp.list_pending() == []


def test_replacement_on_approval_is_held_if_turned_off_meanwhile(live):
    state, sent = live
    item = ul.product_update_live("abc123", replace_print_files=SWAP)
    state["etsy"] = "inactive"
    with pytest.raises(h.CommerceError, match="listing is off on Etsy"):
        pp.decide(item["id"], True)
    assert sent == []


def test_a_position_without_one_image_is_refused(live):
    with pytest.raises(h.CommerceError, match="back print area has no image"):
        ul.product_update_live("abc123", replace_print_files=[{"position": "back", "print_file": "a.png"}])


def test_dry_run_on_a_draft_says_what_would_happen_and_touches_nothing(live):
    state, sent = live
    state["product"]["external"] = {}
    state["etsy"] = "unreadable"  # a draft has no listing: never read
    out = ul.product_update_live("abc123", replace_print_files=SWAP, dry_run=True)
    assert out["dry_run"] and not out["published"] and out["changed"] == ["print_areas"]
    assert "new print file on front" in out["would_ask"]
    assert state["uploads"] == [] and sent == [] and pp.list_pending() == []


def test_without_dry_run_a_draft_is_still_refused(live):
    state, _ = live
    state["product"]["external"] = {}
    with pytest.raises(h.CommerceError, match="isn't published"):
        ul.product_update_live("abc123", replace_print_files=SWAP)


# ---- 1: the approvals ping ----


@pytest.fixture
def ping(monkeypatch, tmp_path):
    monkeypatch.setattr(ap, "PINGED_FILE", tmp_path / "pinged.json")
    items = []
    monkeypatch.setattr(pp, "list_pending", lambda: items)
    notes = []
    return items, lambda m, t, p, tags: notes.append((t, p, m)), notes


def test_one_note_per_batch_with_ids_and_expiry(ping):
    items, send, notes = ping
    items += [{"id": f"aa00000{n}", "action": "publish", "summary": f"Relist {n}", "at": 1000.0} for n in range(4)]
    assert ap.check(now=1000.0 + 60, send=send) == {"new": [], "reminded": []}  # still settling
    out = ap.check(now=1000.0 + 300, send=send)
    assert len(out["new"]) == 4 and len(notes) == 1
    title, prio, msg = notes[0]
    assert title == "Waiting for you: 4 shop request(s)" and "aa000003" in msg and "expires" in msg
    assert ap.check(now=1000.0 + 600, send=send)["new"] == [] and len(notes) == 1  # never twice


def test_a_reminder_once_before_expiry(ping):
    items, send, notes = ping
    items.append({"id": "bb000001", "action": "update", "summary": "Swap print", "at": 0.0})
    ap.check(now=300.0, send=send)
    out = ap.check(now=pp.TTL_S - 3600, send=send)
    assert out["reminded"] == ["bb000001"] and notes[-1][1] == "high"
    ap.check(now=pp.TTL_S - 1800, send=send)
    assert len(notes) == 2


def test_app_approved_requests_are_not_the_owners_to_tap(ping):
    items, send, notes = ping
    items.append({"id": "cc000001", "summary": "x", "at": 0.0, "owner_approval": {"id": "a"}})
    assert ap.check(now=600.0, send=send) == {"new": [], "reminded": []} and notes == []
    items[0]["last_error"] = "failed"  # approved in the app but it failed: now it is the owner's
    assert ap.check(now=900.0, send=send)["new"] == ["cc000001"]


def test_nothing_waiting_sends_nothing(ping):
    _, send, notes = ping
    ap.check(now=1.0, send=send)
    assert notes == []
