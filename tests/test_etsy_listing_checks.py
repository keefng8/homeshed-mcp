"""Etsy reads for a post-publish listing check (2026-10-07): full description, photos, production partners, and a
delivery profile's destinations with an EU flag. Etsy is faked."""
import pytest

from tools.etsy import read as er


def test_listing_get_full_description_photos_and_partners(monkeypatch):
    calls = []
    long = "A retro dog design. " * 120 + "AI-assisted design."
    listing = {"listing_id": 1, "title": "Tee", "description": long, "images": [{"rank": 2}, {"rank": 1}, {"rank": 3}],
               "production_partners": [{"production_partner_id": 555, "partner_name": "Print Co", "location": "UK"}],
               "price": {"amount": 1999, "divisor": 100, "currency_code": "GBP"}}
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: calls.append((path, params, oauth)) or listing)
    short = er.listing_get("1")
    assert calls[-1] == ("/v3/application/listings/1", {"includes": "Images"}, False)
    assert len(short["description"]) <= 1500 and short["description_chars"] == len(long)
    assert (short["images"]["count"], short["images"]["ranks"]) == (3, [1, 2, 3]) and short["production_partner_ids"] == [555]
    assert [p["rank"] for p in short["images"]["photos"]] == [1, 2, 3]  # each photo, for remove_images / images_alt
    assert short["production_partners"] == [{"id": 555, "name": "Print Co"}]
    full = er.listing_get("1", full=True)
    assert full["description"].endswith("AI-assisted design.")  # the disclosure at the end is visible
    listing["production_partners"] = []  # none linked (the four live tees, 2026-10-09)
    assert er.listing_get("1")["production_partner_ids"] == []
    listing.pop("production_partners")
    assert er.listing_get("1")["production_partner_ids"] is None


def test_partner_ids_reads_etsys_listing_field():
    """Etsy's listing says "production_partners"; "production_partner_ids" is only what a write sends."""
    rows = [{"production_partner_id": 9}, {"production_partner_id": 3}, "x", {"production_partner_id": "7"}, {}]
    assert er.et.partner_ids({"production_partners": rows}) == [3, 9]
    assert er.et.partner_ids({"production_partners": []}) == []
    assert er.et.partner_ids({"production_partner_ids": [3]}) is None  # not Etsy's read field
    assert er.et.partner_ids({"production_partners": "3"}) is None


def test_shop_get_lists_the_shops_partners_and_survives_without_them(monkeypatch):
    calls = []

    def get(path, params=None, oauth=True):
        calls.append((path, oauth))
        if path.endswith("/production-partners"):
            return {"count": 1, "results": [{"production_partner_id": 5, "partner_name": "Print Co", "location": "UK"}]}
        return {"shop_id": 29235685, "shop_name": "Shop"}
    monkeypatch.setattr(er.et, "shop_id", lambda: "29235685")
    monkeypatch.setattr(er.et, "get", get)
    out = er.shop_get()
    assert out["shop_name"] == "Shop" and out["production_partners"] == [{"id": 5, "name": "Print Co", "location": "UK"}]
    assert ("/v3/application/shops/29235685/production-partners", True) in calls  # the shop's connection

    def no_oauth(path, params=None, oauth=True):
        if path.endswith("/production-partners"):
            raise er.h.CommerceError("Etsy isn't connected")
        return {"shop_id": 29235685, "shop_name": "Shop"}
    monkeypatch.setattr(er.et, "get", no_oauth)
    out = er.shop_get()
    assert out["shop_name"] == "Shop" and out["production_partners"] is None


def test_shop_get_lists_return_policies_and_listing_get_names_its_policy(monkeypatch):
    """2026-10-10: the PM checks every live listing carries the shop's 14-day returns policy."""
    def get(path, params=None, oauth=True):
        if path.endswith("/policies/return"):
            return {"results": [{"return_policy_id": 77, "accepts_returns": True, "accepts_exchanges": True,
                                 "return_deadline": 14}]}
        if "/listings/" in path:
            return {"listing_id": 4412, "return_policy_id": 77, "shop_section_id": 5}
        return {"shop_id": 29235685, "shop_name": "Shop"}
    monkeypatch.setattr(er.et, "shop_id", lambda: "29235685")
    monkeypatch.setattr(er.et, "get", get)
    assert er.shop_get()["return_policies"] == [{"id": 77, "accepts_returns": True, "accepts_exchanges": True,
                                                  "return_deadline_days": 14}]
    got = er.listing_get("4412")
    assert got["return_policy_id"] == 77 and got["shop_section_id"] == 5


def test_shop_get_lists_sections_with_their_ids(monkeypatch):
    """2026-10-14: the station puts each new listing in its section (shop_section_id), so it needs the ids."""
    def get(path, params=None, oauth=True):
        if path.endswith("/sections"):
            return {"results": [{"shop_section_id": 51, "title": "Dog Lovers", "rank": 1, "user_id": 9,
                                 "active_listing_count": 12}, "x"]}
        return {"shop_id": 29235685, "shop_name": "Shop"}
    monkeypatch.setattr(er.et, "shop_id", lambda: "29235685")
    monkeypatch.setattr(er.et, "get", get)
    assert er.shop_get()["sections"] == [{"shop_section_id": 51, "title": "Dog Lovers", "active_listing_count": 12}]

    def no_sections(path, params=None, oauth=True):
        if path.endswith("/sections"):
            raise er.h.CommerceError("Etsy isn't connected")
        return {"shop_id": 29235685, "shop_name": "Shop"}
    monkeypatch.setattr(er.et, "get", no_sections)
    out = er.shop_get()
    assert out["shop_name"] == "Shop" and out["sections"] is None


def test_shipping_destinations_flags_the_eu(monkeypatch):
    calls = []
    d = {"count": 3, "results": [
        {"destination_country_iso": "GB", "destination_region": "none", "primary_cost": {"amount": 399, "divisor": 100,
                                                                                         "currency_code": "GBP"},
         "min_delivery_days": 2, "max_delivery_days": 5},
        {"destination_country_iso": "US", "destination_region": "none"},
        {"destination_country_iso": None, "destination_region": "eu"}]}
    monkeypatch.setattr(er.et, "shop_id", lambda: "29235685")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: calls.append((path, oauth)) or d)
    out = er.shipping_destinations("777")
    assert calls[-1] == ("/v3/application/shops/29235685/shipping-profiles/777/destinations", True)  # OAuth (shops_r)
    assert out["includes_eu"] is True and out["count"] == 3 and out["destinations"][0]["country"] == "GB"
    assert out["destinations"][0]["min_days"] == 2
    d["results"] = d["results"][:2]
    assert er.shipping_destinations("777")["includes_eu"] is False
    d["results"].append({"destination_country_iso": "IE", "destination_region": "none"})
    assert er.shipping_destinations("777")["includes_eu"] is True  # an EU country by itself


def test_bad_ids_are_refused_before_any_call(monkeypatch):
    monkeypatch.setattr(er.et, "get", lambda *a, **k: pytest.fail("called Etsy"))
    for fn, arg in ((er.listing_get, "../x"), (er.shipping_destinations, "abc")):
        with pytest.raises(Exception):
            fn(arg)


def test_shop_get_tells_an_app_how_many_listing_edits_are_left(monkeypatch):
    """2026-10-14: 30 publishes needed 60 edits against a limit of 50; an app paces its publishes from this."""
    import printify_pending as pp
    monkeypatch.setattr(er.et, "shop_id", lambda: "1")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: {"shop_id": 1, "shop_name": "Shop"})
    monkeypatch.setattr(pp, "done_today", lambda action: [{}] * 7 if action == "etsy" else [])
    monkeypatch.setattr(pp, "list_pending", lambda: [
        {"action": "etsy", "owner_approval": {"id": "a"}}, {"action": "etsy", "owner_approval": {"id": "b"}},
        {"action": "etsy", "owner_approval": {"id": "c"}, "last_error": "boom"}, {"action": "etsy"},
        {"action": "publish", "owner_approval": {"id": "d"}}])
    monkeypatch.setenv("ETSY_EDIT_DAILY_MAX", "50")
    assert er.shop_get()["listing_edits"] == {"last_24h": 7, "daily_max": 50, "queued": 2, "waiting_for_owner": 2}

    def unreadable():
        raise pp.PendingError("unreadable")
    monkeypatch.setattr(pp, "list_pending", unreadable)
    assert er.shop_get()["listing_edits"] is None


def test_listings_list_can_bring_each_first_photo_in_the_same_call(monkeypatch):
    """2026-10-21: a site refresh did one listing.get per listing; with photos=True one call returns 100 with photos."""
    calls = []
    page = {"count": 2, "results": [
        {"listing_id": 1, "title": "Tee", "images": [{"rank": 2, "url_570xN": "https://i.etsystatic.com/b.jpg"},
                                                     {"rank": 1, "url_570xN": "https://i.etsystatic.com/a.jpg",
                                                      "alt_text": "front"}]},
        {"listing_id": 2, "title": "Hoodie"}]}
    monkeypatch.setattr(er.et, "shop_id", lambda: "1")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: calls.append(params) or page)
    out = er.listings_list(limit=100, photos=True)
    assert calls[-1]["includes"] == "Images" and calls[-1]["limit"] == 100
    assert out["listings"][0]["photo"] == {"url": "https://i.etsystatic.com/a.jpg", "alt": "front"}
    assert out["listings"][1]["photo"] is None
    plain = er.listings_list()
    assert "includes" not in calls[-1] and "photo" not in plain["listings"][0]
    er.listings_list(limit=100)  # KB-0128: a full Etsy page without photos too (plain rows are the smallest)
    assert calls[-1]["limit"] == 100 and "includes" not in calls[-1]
    with pytest.raises(er.h.CommerceError):
        er.listings_list(limit=101)


def test_listings_list_detail_carries_what_a_listing_check_reads(monkeypatch):
    """2026-10-21 (a shop app): the live check read 3 calls per listing; detail=True brings its fields in the page call."""
    calls = []
    page = {"count": 1, "results": [
        {"listing_id": 1, "title": "T" * 140, "tags": ["a", "b"], "taxonomy_id": 482, "who_made": "i_did",
         "when_made": "made_to_order", "shipping_profile_id": 9, "description": "hello",
         "production_partners": [{"production_partner_id": 77}],
         "images": [{"listing_image_id": 5, "rank": 2, "alt_text": "back"},
                    {"listing_image_id": 4, "rank": 1, "alt_text": "front", "url_570xN": "https://i.etsystatic.com/a.jpg"}]}]}
    monkeypatch.setattr(er.et, "shop_id", lambda: "1")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: calls.append(params) or page)
    row = er.listings_list(limit=100, detail=True)["listings"][0]
    assert calls[-1]["includes"] == "Images" and len(calls) == 1
    assert row["title"] == "T" * 140  # the full title (a promo headline), not the compact 60
    assert row["photo"]["alt"] == "front" and row["description_chars"] == 5 and row["shipping_profile_id"] == 9
    assert row["tags"] == ["a", "b"] and row["taxonomy_id"] == 482 and row["production_partner_ids"] == [77]
    assert row["images"] == {"count": 2, "photos": [
        {"listing_image_id": 4, "rank": 1, "alt_text": "front", "url": "https://i.etsystatic.com/a.jpg"},
        {"listing_image_id": 5, "rank": 2, "alt_text": "back", "url": None}]}  # every photo's url: a site shows them all
    assert "tags" not in er.listings_list(photos=True)["listings"][0]


def test_shop_get_shows_etsys_own_quota_headers_including_from_a_429(monkeypatch):
    """2026-10-21: Etsy answered 429 "Exceeded daily rate limit"; its headers say what's left, so an app can throttle."""
    import httpx
    from tools.commerce import _http as h
    monkeypatch.setattr(h, "ETSY_QUOTA", {})
    heads = {"x-limit-per-day": "10000", "x-remaining-today": "137", "x-limit-per-second": "10",
             "x-remaining-this-second": "9"}
    monkeypatch.setattr(h, "_TRANSPORT", httpx.MockTransport(
        lambda req: httpx.Response(429, headers={**heads, "x-remaining-today": "0"}, json={"error": "daily"})
        if req.url.path.endswith("/refused") else httpx.Response(200, headers=heads, json={})))
    h.request("etsy", "GET", "/v3/application/ok", headers={}, secrets=())
    assert h.etsy_quota()["remaining_today"] == 137 and h.etsy_quota()["limit_per_day"] == 10000
    with pytest.raises(h.CommerceError, match="429"):
        h.request("etsy", "GET", "/v3/application/refused", headers={}, secrets=())
    assert h.etsy_quota()["remaining_today"] == 0 and h.etsy_quota()["last_status"] == 429  # read from the refusal too
    monkeypatch.setattr(er.et, "shop_id", lambda: "1")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: {"shop_id": 1, "shop_name": "Shop"})
    assert er.shop_get()["api_quota"]["remaining_today"] == 0


def test_every_real_etsy_request_is_counted_per_day_client_and_tool_429s_included(monkeypatch, tmp_path):
    """2026-10-23: 3,600 of the day's 5,000 requests were gone with no way to say who made them."""
    import httpx
    import clients
    from tools.commerce import _http as h
    monkeypatch.setenv("ETSY_REQUESTS_FILE", str(tmp_path / "req.json"))
    monkeypatch.setattr(h, "_TRANSPORT", httpx.MockTransport(
        lambda req: httpx.Response(429 if req.url.path.endswith("/refused") else 200, json={})))
    tc, tt = clients.current_client.set("app-1"), clients.current_tool.set("etsy.listing.get")
    try:
        h.request("etsy", "GET", "/v3/application/ok", headers={}, secrets=())
        with pytest.raises(h.CommerceError):
            h.request("etsy", "GET", "/v3/application/refused", headers={}, secrets=())
    finally:
        clients.current_client.reset(tc)
        clients.current_tool.reset(tt)
    h.request("etsy", "GET", "/v3/application/ok", headers={}, secrets=())  # the owner, no tool
    h.request("printify", "GET", "/v1/ok", headers={}, secrets=())          # not Etsy: not counted
    assert h.etsy_requests() == {"app-1": {"etsy.listing.get": {"requests": 2, "refused_429": 1}},
                                 "owner": {"?": {"requests": 1, "refused_429": 0}}}
    with h.counted_as("approvals:etsy"):  # background work names itself; a running tool still wins
        h.request("etsy", "GET", "/v3/application/ok", headers={}, secrets=())
        tt = clients.current_tool.set("etsy.listing.update")
        h.request("etsy", "GET", "/v3/application/ok", headers={}, secrets=())
        with h.counted_as("etsy.token_refresh", force=True):  # forced: wins over the tool
            h.request("etsy", "GET", "/v3/application/ok", headers={}, secrets=())
        clients.current_tool.reset(tt)
    owner = h.etsy_requests()["owner"]
    assert {k: v["requests"] for k, v in owner.items()} == {"?": 1, "approvals:etsy": 1, "etsy.listing.update": 1,
                                                           "etsy.token_refresh": 1}
    monkeypatch.setattr(er.et, "shop_id", lambda: "1")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: {"shop_id": 1})
    assert er.shop_get()["api_requests_today"]["app-1"]["etsy.listing.get"]["requests"] == 2


def test_ledger_shows_what_etsy_charged_in_pounds_with_a_sum_per_type(monkeypatch):
    """2026-10-14: an app's spend tile estimated Etsy fees (20c a listing + VAT); the ledger has the real ones."""
    calls = []
    page = {"count": 3, "results": [
        {"amount": -16, "currency": "GBP", "ledger_type": "listing", "description": "listing fee",
         "reference_type": "listing", "reference_id": 11, "created_timestamp": 1791900000},
        {"amount": -16, "currency": "GBP", "ledger_type": "listing", "description": "listing fee",
         "reference_type": "listing", "reference_id": 12, "created_timestamp": 1791900100},
        {"amount": 1999, "currency": "GBP", "ledger_type": "sale", "description": "payment",
         "reference_type": "receipt", "reference_id": 99, "create_date": 1791900200}, "x"]}
    monkeypatch.setattr(er.et, "shop_id", lambda: "29235685")
    monkeypatch.setattr(er.et, "get", lambda path, params=None, oauth=True: calls.append((path, params)) or page)
    monkeypatch.setattr("time.time", lambda: 1792000000)
    out = er.ledger(days=7, limit=2)
    path, params = calls[-1]
    assert path == "/v3/application/shops/29235685/payment-account/ledger-entries"
    assert params == {"min_created": 1792000000 - 7 * 86400, "max_created": 1792000000, "limit": 2, "offset": 0}
    assert out["currency"] == "GBP" and out["by_type"] == {"listing": -0.32} and out["next_offset"] == 2
    assert [e["amount"] for e in out["entries"]] == [-0.16, -0.16] and out["entries"][0]["reference_id"] == 11
    assert er.ledger(since=100, until=200, limit=30)["by_type"] == {"listing": -0.32, "sale": 19.99}
    with pytest.raises(er.h.CommerceError):
        er.ledger(limit=31)


def test_listing_get_reads_an_inactive_listing_through_the_shop_connection(monkeypatch):
    """The public read 404s for an inactive, draft or expired listing; the shop's own OAuth read sees it (2026-11-15)."""
    calls = []

    def fake(path, params=None, oauth=True):
        calls.append(oauth)
        if not oauth:
            raise er.h.CommerceError("Etsy answered HTTP 404 (not found): Could not find a Listing with listing_id = 7")
        return {"listing_id": 7, "state": "inactive", "title": "Robin Tee"}

    monkeypatch.setattr(er.et, "get", fake)
    got = er.listing_get("7")
    assert calls == [False, True] and got["state"] == "inactive" and got["listing_id"] == 7


def test_listing_get_still_fails_for_a_gone_listing_or_another_error(monkeypatch):
    def gone(path, params=None, oauth=True):
        raise er.h.CommerceError("Etsy answered HTTP 404 (not found)")

    monkeypatch.setattr(er.et, "get", gone)
    with pytest.raises(er.h.CommerceError):
        er.listing_get("8")
    calls = []

    def throttled(path, params=None, oauth=True):
        calls.append(oauth)
        raise er.h.CommerceError("Etsy answered HTTP 429 (too many requests)")

    monkeypatch.setattr(er.et, "get", throttled)
    with pytest.raises(er.h.CommerceError):
        er.listing_get("9")
    assert calls == [False]  # only a 404 tries the shop connection
