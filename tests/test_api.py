"""API and export tests (FastAPI TestClient against the deterministic demo)."""
import json

from fastapi.testclient import TestClient

from socmint.api import app
from socmint.config import settings

client = TestClient(app)


def test_status_never_exposes_secrets():
    r = client.get("/api/system/status")
    assert r.status_code == 200
    body = r.text
    for secret in (settings.youtube_api_key, settings.telegram_api_hash, settings.factcheck_api_key,
                   settings.session_encryption_key, settings.nvidia_api_key):
        if secret and len(secret) > 6:
            assert secret not in body


def test_all_views(demo_investigation):
    i = demo_investigation
    for path in ["", "/overview", "/items", "/items?q=contaminated", "/items?q=سالتمير", "/narratives", "/claims",
                 "/coordination", "/propagation", "/accounts", "/evaluation"]:
        r = client.get(f"/api/investigations/{i}{path}")
        assert r.status_code == 200, (path, r.text[:300])
    assert client.get(f"/api/investigations/{i}/items?q=contaminated").json()["total"] > 0
    assert client.get(f"/api/investigations/{i}/items?q=سالتمير").json()["total"] > 0
    assert client.get("/api/investigations/99999").status_code == 404


def test_detail_views(demo_investigation):
    i = demo_investigation
    n = client.get(f"/api/investigations/{i}/narratives").json()[0]
    assert client.get(f"/api/investigations/{i}/narratives/{n['id']}").json()["origin"]["earliest_observed"]
    assert client.get(f"/api/investigations/{i}/propagation?narrative_id={n['id']}").status_code == 200
    c = client.get(f"/api/investigations/{i}/claims").json()[0]
    assert client.get(f"/api/investigations/{i}/claims/{c['id']}").json()["items"]
    co = client.get(f"/api/investigations/{i}/coordination").json()
    p = co["pairs"][0]
    pr = client.get(f"/api/investigations/{i}/coordination/pair?a={p['account_a']}&b={p['account_b']}").json()
    assert pr["indicators"]["scores"]
    item = client.get(f"/api/investigations/{i}/items/{c['item_ids'][0]}").json()
    assert item["url"] and item["published_at"]


def test_exports(demo_investigation):
    i = demo_investigation
    full = client.get(f"/api/investigations/{i}/export.json")
    assert full.status_code == 200 and "SYNTHETIC" in full.headers["content-disposition"]
    data = full.json()
    assert data["provenance"]["is_synthetic"] is True
    assert data["items"] and all(x["url"] and x["published_at"] for x in data["items"])
    assert data["claims"] and all("evidence" in c and "confidence" in c for c in data["claims"])
    n = data["narratives"][0]["id"]
    c = data["claims"][0]["id"]
    k = data["coordination"]["clusters"][0]["id"]
    for scope in (f"narrative:{n}", f"claim:{c}", f"cluster:{k}"):
        assert client.get(f"/api/investigations/{i}/export.json?scope={scope}").status_code == 200
        r = client.get(f"/api/investigations/{i}/report.html?scope={scope}")
        assert r.status_code == 200 and "SYNTHETIC" in r.text
    assert client.get(f"/api/investigations/{i}/export.json?scope=bogus").status_code == 400
    for t in ("items", "accounts", "narratives", "claims", "coordination_pairs", "coordination_clusters", "propagation"):
        r = client.get(f"/api/investigations/{i}/export.csv?table={t}")
        assert r.status_code == 200 and r.text.startswith("﻿# SYNTHETIC"), t
    rep = client.get(f"/api/investigations/{i}/report.html")
    assert rep.status_code == 200 and "Executive summary" in rep.text and "Claim assessment" in rep.text
    blob = json.dumps(data) + rep.text
    for secret in (settings.youtube_api_key, settings.telegram_api_hash, settings.session_encryption_key):
        if secret and len(secret) > 6:
            assert secret not in blob


def test_ids_are_scoped_to_their_investigation(demo_investigation):
    from socmint import investigations
    other = investigations.create(name="other", topic={"keywords": ["x"]}, start_date="2026-01-01",
                                  end_date="2026-01-02", platforms=["youtube"], mode="live")
    nid = client.get(f"/api/investigations/{demo_investigation}/narratives").json()[0]["id"]
    cid = client.get(f"/api/investigations/{demo_investigation}/claims").json()[0]["id"]
    assert client.get(f"/api/investigations/{other}/propagation?narrative_id={nid}").status_code == 404
    assert client.get(f"/api/investigations/{other}/narratives/{nid}").status_code == 404
    assert client.get(f"/api/investigations/{other}/claims/{cid}").status_code == 404
    assert client.get(f"/api/investigations/{other}/export.json?scope=narrative:{nid}").status_code == 400


def test_create_validation():
    r = client.post("/api/investigations", json={"name": "x", "topic": {"keywords": []}, "start_date": "2026-01-01",
                                                 "end_date": "2026-01-02", "platforms": ["youtube"]})
    assert r.status_code == 422
