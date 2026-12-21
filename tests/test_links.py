import pytest

from polite_forum import links
from polite_forum.links import Fetched, LinkCache, LinkError

GOOD = b"<html><head><title>WAL mode</title><script>alert(1)</script></head><body><p>WAL lets readers and a writer run concurrently.</p></body></html>"
AD = b"<html><head><title>CASINO</title></head><body><p>Win big! Deposit now.</p></body></html>"


class Scripted:
    """Serves whatever the 'site' currently has, and counts fetches."""

    def __init__(self, pages):
        self.pages, self.calls = pages, 0

    def fetch(self, url):
        self.calls += 1
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return Fetched(url, "text/html", page)


def test_extract_urls():
    text = "See https://sqlite.org/wal.html, and www.example.com/x). Not a link: boostgram dot com"
    assert links.extract_urls(text) == ["https://sqlite.org/wal.html", "https://www.example.com/x"]


def test_readable_drops_scripts():
    title, text = links.readable(Fetched("u", "text/html", GOOD))
    assert title == "WAL mode" and "alert" not in text and "concurrently" in text
    with pytest.raises(LinkError):
        links.readable(Fetched("u", "image/png", b"\x89PNG"))


def test_bait_and_switch_is_defeated(tmp_path):
    site = Scripted({"https://x.example/a": GOOD})
    cache = LinkCache(tmp_path, site)
    first = cache.snapshot("https://x.example/a")
    site.pages["https://x.example/a"] = AD  # the advertiser swaps the page after the check
    again = LinkCache(tmp_path, site).snapshot("https://x.example/a")  # even after a restart
    assert again == first and "concurrently" in again.text and site.calls == 1


def test_dead_link_still_served_from_cache(tmp_path):
    site = Scripted({"https://x.example/a": GOOD})
    cache = LinkCache(tmp_path, site)
    sid = cache.snapshot("https://x.example/a").id
    site.pages["https://x.example/a"] = LinkError("the page returned error 404")
    assert cache.snapshot("https://x.example/a").id == sid
    assert b"concurrently" in cache.raw(sid)


def test_fetcher_refuses_private_addresses_and_odd_schemes():
    f = links.HttpFetcher(max_bytes=1000)
    for url in ["http://127.0.0.1:8000/api/log", "http://localhost/", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"]:
        with pytest.raises(LinkError):
            f.fetch(url)


def test_refresh_keeps_old_copy_unless_improved(tmp_path):
    from datetime import datetime, timedelta, timezone

    url = "https://x.example/a"
    site = Scripted({url: GOOD})
    cache = LinkCache(tmp_path, site)
    original = cache.snapshot(url)
    later = datetime.now(timezone.utc) + timedelta(days=130)
    assert cache.due(122) == [] and cache.due(122, later) == [url]

    verdicts = iter([("advertising", "now a casino"), ("improved", "adds a checkpointing section")])
    judge = lambda old, title, text: next(verdicts)

    site.pages[url] = AD
    assert cache.refresh(url, judge, later) == "advertising"
    assert cache.snapshot(url).id == original.id  # readers still get the checked copy

    site.pages[url] = LinkError("the page returned error 404")
    assert cache.refresh(url, judge, later) == "unreachable"
    assert cache.snapshot(url).id == original.id

    site.pages[url] = GOOD.replace(b"</p>", b" Checkpoints move WAL content into the database.</p>")
    assert cache.refresh(url, judge, later) == "improved"
    new = cache.snapshot(url)
    assert new.id != original.id and new.replaces == original.id and "Checkpoints" in new.text
    assert [e["outcome"] for e in new.refresh_log] == ["advertising", "unreachable", "improved"]
    assert cache.due(122, later) == []


def test_typo_variants():
    v = links.typo_variants("https://www.sourdoughschool.cmo/cold-proofing")
    assert v[0] == "https://www.sourdoughschool.com/cold-proofing"
    assert "https://sourdoughschool.cmo/cold-proofing" in v
    assert links.search_query("https://blog.example.com/2019/sqlite-zero-downtime-migrations.html") == "example.com sqlite zero downtime migrations"


def test_fixer_tries_typos_then_archive_then_same_site_search():
    fixer = links.LinkFixer(archive=lambda u: "https://web.archive.org/web/2020id_/" + u,
                            search=lambda q: ["https://other.example/x", "https://dead.example/new-home"])
    got = [c for c, _ in fixer.candidates("https://dead.example/page")]
    assert got[-2:] == ["https://web.archive.org/web/2020id_/https://dead.example/page", "https://dead.example/new-home"]
    assert "https://other.example/x" not in got  # search results on other sites are never used
