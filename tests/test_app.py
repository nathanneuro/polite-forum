"""The cached-page routes: text-only reader view, sandboxed raw copy."""

import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=DeprecationWarning)
from fastapi.testclient import TestClient

import polite_forum.app as app_module
from polite_forum.evaluate import FixtureFetcher
from polite_forum.forum import Forum
from polite_forum.links import LinkCache
from tests.test_forum import SEED, Scripted

FIXTURES = Path(__file__).parents[1] / "data" / "link_fixtures"


def test_cached_page_routes(tmp_path):
    mod = Scripted()
    mod.link_cache = LinkCache(tmp_path, FixtureFetcher(FIXTURES))
    snap = mod.link_cache.snapshot("https://dbperf-digest.example/sqlite-vs-postgres-2026")
    app_module.forum = Forum.from_seed(mod, SEED)
    client = TestClient(app_module.app)

    reader = client.get(f"/cache/{snap.id}")
    assert reader.status_code == 200 and "Copy saved by the forum" in reader.text
    assert "<a href=\"#\">" not in reader.text  # page markup is escaped, not rendered
    raw = client.get(f"/cache/{snap.id}/raw")
    assert raw.headers["content-security-policy"].startswith("sandbox") and b"LuckyStar" in raw.content


def test_settings_api_returns_every_label_and_switches_primary_language():
    from polite_forum.models import SETTING_LABELS

    app_module.forum = Forum.from_seed(Scripted(), SEED)
    client = TestClient(app_module.app)
    r = client.get("/api/settings").json()
    assert set(r["labels"]) == set(SETTING_LABELS) and next(iter(r["values"])) == "primary_language"
    assert r["languages"]["ja"] == "日本語"  # languages listed under their own names
    r = client.post("/api/settings", json={"primary_language": "fr", "pretranslate_languages": "en, es"}).json()
    assert r["values"]["primary_language"] == "fr" and r["labels"]["ui_save"] == "[fr] Save"
    assert {"fr", "es"} <= set(app_module.forum.threads["t1"].comments["s1"].translations)
