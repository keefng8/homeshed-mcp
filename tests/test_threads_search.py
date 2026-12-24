"""threads.search: read-only keyword search, English and reply filters, the daily cap, and the scope switch.
Meta is faked with httpx.MockTransport through the commerce helper."""
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

TOK = "search-tok-123456"  # secret-scan: allow (test placeholder)
NOW = time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime(time.time() - 7200))


@pytest.fixture
def fake(monkeypatch, tmp_path):
    from tools.commerce import _http as h
    from tools.threads import _client as th
    from tools.threads import search as s
    monkeypatch.setattr(s, "LOG_FILE", tmp_path / "search.json")
    monkeypatch.setattr(th, "token", lambda: (TOK, "42"))
    acct = {"account": "@exampleshop"}
    monkeypatch.setattr(th, "status", lambda: acct)
    calls, data = [], {"rows": [
        {"id": "1", "text": "Just opened my etsy shop, so nervous!", "username": "maker1", "permalink": "https://www.threads.com/@maker1/post/1",
         "timestamp": NOW, "media_type": "TEXT_POST", "is_reply": False, "has_replies": True},
        {"id": "2", "text": "Ich liebe meine französische Bulldogge, sie schläft", "username": "de1", "permalink": "p2",
         "timestamp": NOW, "is_reply": False},
        {"id": "3", "text": "我的法斗太可爱了", "username": "zh1", "permalink": "p3", "timestamp": NOW, "is_reply": False},
        {"id": "4", "text": "love this for my frenchie", "username": "r1", "permalink": "p4", "timestamp": NOW, "is_reply": True},
    ]}

    def handler(req):
        calls.append(req)
        if req.url.path == "/v1.0/keyword_search":
            return httpx.Response(200, json={"data": data["rows"]})
        return httpx.Response(404, json={})
    monkeypatch.setattr(h, "_TRANSPORT", httpx.MockTransport(handler))
    return s, th, calls, data, acct, monkeypatch


def test_search_is_a_get_with_metas_params_and_keeps_english_top_level_posts(fake):
    s, _, calls, _, _, _ = fake
    out = s.search("  etsy   seller ", limit=500, since_hours=10)
    assert [c.method for c in calls] == ["GET"]
    q = parse_qs(urlsplit(str(calls[0].url)).query)
    assert q["q"] == ["etsy seller"] and q["search_type"] == ["RECENT"] and q["search_mode"] == ["KEYWORD"]
    assert q["limit"] == ["100"] and abs(int(q["since"][0]) - (time.time() - 36000)) < 60
    assert out["count"] == 1 and out["dropped"] == 3 and out["searches_today"] == 1
    p = out["posts"][0]
    assert p["author"] == "maker1" and p["link"].endswith("/post/1") and 1.9 < p["age_hours"] < 2.2 and p["has_replies"]
    assert "note" not in out and TOK not in str(out)


def test_filters_switch_off_and_tag_and_top_modes(fake):
    s, _, calls, _, _, _ = fake
    out = s.search("frenchie", recent=False, tag=True, english_only=False, include_replies=True)
    q = parse_qs(urlsplit(str(calls[0].url)).query)
    assert q["search_type"] == ["TOP"] and q["search_mode"] == ["TAG"] and out["count"] == 4


def test_bad_query_and_daily_cap(fake):
    s, _, calls, _, _, mp = fake
    for bad in ("", "   ", "x" * 101):
        with pytest.raises(Exception, match="1-100"):
            s.search(bad)
    mp.setenv("THREADS_SEARCH_DAILY_MAX", "2")
    s.search("a"); s.search("b")
    with pytest.raises(Exception, match="limit 2"):
        s.search("c")
    assert len(calls) == 2


def test_note_when_only_own_posts_come_back(fake):
    s, _, _, data, _, _ = fake
    data["rows"] = [{"id": "9", "text": "New zip hoodie drop today", "username": "exampleshop", "permalink": "p9", "timestamp": NOW}]
    out = s.search("zip hoodie")
    assert out["count"] == 1 and "App Review" in out["note"]


def test_english_check():
    from tools.threads.search import looks_english
    assert looks_english("Anyone else selling on Etsy this week?")
    assert looks_english("frenchie!!") and not looks_english("") and not looks_english("🐶🐶")
    assert not looks_english("Hola, me encanta mi perro pequeño hoy")
    assert not looks_english("Привет как дела")


def test_web_find_keeps_single_english_posts_once(monkeypatch):
    from tools.threads import search as s
    from tools.web import search as web
    asked = {}

    def fake(query, max_results=5, time_range="", language="en"):
        asked.update(q=query, tr=time_range)
        return {"results": [
            {"title": "It was a simple helper for etsy seller", "snippet": "2 days ago ... built on my own setup that helped me",
             "url": "https://www.threads.com/@4arkin.alex/post/DfnmWZnj881/it-was-a-simple-helper/"},
            {"title": "dup", "snippet": "", "url": "https://www.threads.com/@4arkin.alex/post/DfnmWZnj881/"},
            {"title": "etsy sellers · 10M threads", "snippet": "tag page", "url": "https://www.threads.com/tag/etsy-sellers"},
            {"title": "Emily (@ecommemily) - Threads", "snippet": "profile", "url": "https://www.threads.com/@ecommemily"},
            {"title": "無，收甘平", "snippet": "6 days ago ... 啱啱係Etsy賣咗我第一單生意", "url": "https://www.threads.com/@lisa/post/DfcoGQQjSXj/x/"},
            {"title": "Stuck on what to say to an Etsy buyer?", "snippet": "5 hours ago one free prompt writes all three replies",
             "url": "https://www.threads.com/@sellerai.flow/video/Dfr6gXBpGrA/video-stuck"},
            {"title": "phish", "snippet": "the etsy shop", "url": "https://evil.example/@x/post/DfcoGQQjSXX/"}]}
    monkeypatch.setattr(web, "search", fake)
    out = s.web_find("  etsy seller ")
    assert asked == {"q": "site:threads.com etsy seller", "tr": "week"}
    assert [p["author"] for p in out["posts"]] == ["4arkin.alex", "sellerai.flow"] and out["dropped"] == 5
    assert out["posts"][0]["age_hours"] == 48 and out["posts"][1]["age_hours"] == 5
    assert out["posts"][0]["link"] == "https://www.threads.com/@4arkin.alex/post/DfnmWZnj881"


def test_scope_switch_adds_keyword_search_only_when_on(monkeypatch):
    from tools.commerce import _http as h
    from tools.threads import _client as th
    monkeypatch.setattr(h, "enabled", lambda name: False)
    assert "threads_keyword_search" not in th.scopes()
    monkeypatch.setattr(h, "enabled", lambda name: name == th.SEARCH_SETTING)
    assert th.scopes().endswith(",threads_keyword_search")
