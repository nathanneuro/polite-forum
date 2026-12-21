"""Links in comments: fetch once, judge relevance, and serve readers the cached snapshot.

Two failure modes this prevents:
1. Bait and switch: a link points at relevant content until it has been checked, then the page is
   swapped for an ad. A URL is fetched once; every later reader gets the snapshot that was checked.
2. Link rot: useful pages with little commercial value are the ones that go stale. The snapshot
   outlives the original.
Snapshots are rechecked on a schedule (Settings.refresh_links_every_days). A new version replaces
the saved one only if a model judges it an informational improvement; a page that has died,
degraded, or turned into an ad keeps its old copy.

Snapshots are served as a text-only reader view; the raw copy is served sandboxed (no scripts, no
external loads), since a stranger's HTML must never run on the forum's own origin.
"""

import hashlib
import ipaddress
import json
import re
import socket
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from datetime import timedelta
import os
from typing import Callable, Iterator, Protocol
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import httpx
import pymupdf

URL = re.compile(r"\bhttps?://[^\s<>\"'\]]+|\bwww\.[^\s<>\"'\]]+", re.I)
TEXT_TYPES = ("text/html", "text/plain", "application/xhtml+xml", "application/pdf")
MAX_REDIRECTS = 5
EXCERPT_CHARS = 6000  # what the relevance judge reads


def extract_urls(text: str) -> list[str]:
    urls = [u.rstrip(".,;:!?)") for u in URL.findall(text)]
    return list(dict.fromkeys(u if u.lower().startswith("http") else "https://" + u for u in urls))


class LinkError(Exception):
    """The page could not be fetched or read; the message is shown to the comment's author."""


@dataclass
class Fetched:
    final_url: str
    content_type: str
    body: bytes


class Fetcher(Protocol):
    def fetch(self, url: str) -> Fetched: ...


def _public_host(host: str) -> None:
    """Refuse hosts that resolve to private, loopback or link-local addresses (SSRF guard)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise LinkError(f"the address {host} doesn't exist") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise LinkError(f"{host} is not a public address")


class HttpFetcher:
    def __init__(self, max_bytes: int, timeout_s: float = 10):
        self.max_bytes = max_bytes
        self.client = httpx.Client(timeout=timeout_s, headers={"User-Agent": "polite-forum-link-check/0.1"})

    def fetch(self, url: str) -> Fetched:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise LinkError("only http and https links are allowed")
            _public_host(parts.hostname)
            try:
                with self.client.stream("GET", url) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code >= 400:
                        raise LinkError(f"the page returned error {r.status_code}")
                    body = b""
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > self.max_bytes:
                            raise LinkError("the page is too large to check")
                    return Fetched(str(r.url), r.headers.get("content-type", "").split(";")[0].strip().lower(), body)
            except httpx.HTTPError as e:
                raise LinkError(f"the page couldn't be reached ({type(e).__name__})") from e
        raise LinkError("too many redirects")


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "iframe"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.parts, self._skip, self._in_title = "", [], 0, False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def readable(f: Fetched) -> tuple[str, str]:
    """(title, text) of a fetched page."""
    if f.content_type not in TEXT_TYPES:
        raise LinkError(f"can't check {f.content_type or 'unknown'} content yet, only web pages, text and PDFs")
    if f.content_type == "application/pdf":
        doc = pymupdf.open(stream=f.body, filetype="pdf")
        return (doc.metadata or {}).get("title") or "", "\n".join(page.get_text() for page in doc)
    html = f.body.decode("utf-8", errors="replace")
    if f.content_type == "text/plain":
        return "", html
    p = _TextExtractor()
    p.feed(html)
    text = re.sub(r"[ \t]+", " ", "".join(p.parts))
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    return " ".join(p.title.split()), text


@dataclass
class Snapshot:
    id: str
    url: str
    final_url: str
    fetched_at: str
    content_type: str
    title: str
    text: str
    checked_at: str = ""  # last time the live page was rechecked against this copy
    replaces: str | None = None  # snapshot id of the version this one improved on
    refresh_log: list[dict] | None = None  # one entry per recheck: when, outcome, why


REFRESH_OUTCOMES = ["improved", "equivalent", "worse", "advertising", "unrelated"]
# (old snapshot, new title, new text) -> (outcome, reason)
RefreshJudge = Callable[[Snapshot, str, str], tuple[str, str]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class LinkCache:
    """URL -> snapshot, on disk. A URL is fetched at most once; after that the snapshot is the truth."""

    def __init__(self, root: Path, fetcher: Fetcher):
        self.root = root
        self.fetcher = fetcher
        root.mkdir(parents=True, exist_ok=True)
        self.index_path = root / "index.json"
        self.index: dict[str, str] = json.loads(self.index_path.read_text()) if self.index_path.exists() else {}

    def get(self, snapshot_id: str) -> Snapshot:
        return Snapshot(**json.loads((self.root / f"{snapshot_id}.json").read_text()))

    def raw(self, snapshot_id: str) -> bytes:
        return (self.root / f"{snapshot_id}.raw").read_bytes()

    def _save(self, snap: Snapshot, body: bytes | None = None) -> None:
        if body is not None:
            (self.root / f"{snap.id}.raw").write_bytes(body)
        (self.root / f"{snap.id}.json").write_text(json.dumps(asdict(snap), ensure_ascii=False))

    def _point(self, url: str, sid: str) -> None:
        self.index[url] = sid
        self.index_path.write_text(json.dumps(self.index, indent=1))

    def _fetch_readable(self, url: str) -> tuple[Fetched, str, str]:
        f = self.fetcher.fetch(url)
        title, text = readable(f)
        if not text.strip():
            raise LinkError("the page has no readable text")
        return f, title, text

    def snapshot(self, url: str) -> Snapshot:
        """The approved copy of url, fetching it only the first time anyone links it."""
        if url in self.index:
            return self.get(self.index[url])
        f, title, text = self._fetch_readable(url)
        now = _now().isoformat(timespec="seconds")
        snap = Snapshot(hashlib.sha256(f.body).hexdigest()[:16], url, f.final_url, now, f.content_type, title, text,
                        checked_at=now, refresh_log=[])
        self._save(snap, f.body)
        self._point(url, snap.id)
        return snap

    def due(self, every_days: int, now: datetime | None = None) -> list[str]:
        cutoff = (now or _now()) - timedelta(days=every_days)
        return [u for u, sid in self.index.items() if datetime.fromisoformat(self.get(sid).checked_at) <= cutoff]

    def alias(self, url: str, snapshot_id: str) -> None:
        """Point a broken URL at the snapshot of its repaired version."""
        self._point(url, snapshot_id)

    def refresh(self, url: str, judge: RefreshJudge, now: datetime | None = None) -> str:
        """Recheck one link. Returns the outcome; only 'improved' changes what readers see."""
        old = self.get(self.index[url])
        stamp = (now or _now()).isoformat(timespec="seconds")
        try:
            f, title, text = self._fetch_readable(old.url)  # for a repaired link, the repaired address
        except LinkError as e:
            outcome, reason = "unreachable", str(e)
        else:
            if hashlib.sha256(f.body).hexdigest()[:16] == old.id or (title, text) == (old.title, old.text):
                outcome, reason = "equivalent", "unchanged"
            else:
                outcome, reason = judge(old, title, text)
                assert outcome in REFRESH_OUTCOMES, outcome
        entry = {"at": stamp, "outcome": outcome, "reason": reason}
        if outcome == "improved":
            new = Snapshot(hashlib.sha256(f.body).hexdigest()[:16], url, f.final_url, stamp, f.content_type, title, text,
                           checked_at=stamp, replaces=old.id, refresh_log=[*(old.refresh_log or []), entry])
            self._save(new, f.body)
            self._point(url, new.id)
        else:
            old.checked_at = stamp
            old.refresh_log = [*(old.refresh_log or []), entry]
            self._save(old)
        return outcome


@dataclass
class LinkVerdict:
    url: str
    ok: bool  # relevant and readable: the comment may show it, pointing at the snapshot
    kind: str  # relevant | advertising | off_topic | unreachable
    reason: str
    snapshot_id: str | None = None
    title: str = ""

    def evidence(self) -> str:
        return f"{self.url}: {self.kind.upper()}. {self.reason}"


# ---------------------------------------------------------------- repairing broken links

TLD_TYPOS = {"cmo": "com", "con": "com", "ocm": "com", "comm": "com", "coom": "com", "cm": "com", "om": "com",
             "nte": "net", "ent": "net", "ogr": "org", "rog": "org", "orgg": "org", "ioo": "io", "eud": "edu"}


def typo_variants(url: str) -> list[str]:
    """Cheap guesses at what a broken URL was meant to be."""
    p = urlsplit(url)
    host = p.hostname or ""
    out = []
    labels = host.split(".")
    if labels[-1] in TLD_TYPOS:
        out.append(urlunsplit((p.scheme, ".".join([*labels[:-1], TLD_TYPOS[labels[-1]]]), p.path, p.query, "")))
    out.append(urlunsplit(("https" if p.scheme == "http" else "http", host, p.path, p.query, "")))
    out.append(urlunsplit((p.scheme, host[4:] if host.startswith("www.") else "www." + host, p.path, p.query, "")))
    if p.path.endswith("/") and len(p.path) > 1:
        out.append(urlunsplit((p.scheme, host, p.path.rstrip("/"), p.query, "")))
    return [u for u in dict.fromkeys(out) if u != url]


def wayback_lookup(url: str) -> str | None:
    """The Internet Archive's closest saved copy of url, as the raw page (no archive toolbar)."""
    r = httpx.get("https://archive.org/wayback/available", params={"url": url}, timeout=10)
    r.raise_for_status()
    closest = r.json().get("archived_snapshots", {}).get("closest")
    if not closest or not closest.get("available"):
        return None
    return f"https://web.archive.org/web/{closest['timestamp']}id_/{url}"


def exa_search(query: str) -> list[str]:
    """Web search via Exa (https://exa.ai); needs EXA_SEARCH in the environment."""
    r = httpx.post("https://api.exa.ai/search", headers={"x-api-key": os.environ["EXA_SEARCH"]},
                   json={"query": query, "numResults": 5}, timeout=15)
    r.raise_for_status()
    return [x["url"] for x in r.json()["results"]]


def site(url: str) -> str:
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return ".".join(host.split(".")[-2:])


def search_query(url: str) -> str:
    p = urlsplit(url)
    words = re.findall(r"[A-Za-z][A-Za-z0-9]+", p.path.replace("-", " ").replace("_", " "))
    words = [w for w in words if w.lower() not in {"html", "htm", "php", "aspx", "index", "www"}]
    return f"{site(url)} {' '.join(words)}".strip()


class LinkFixer:
    """Candidate replacements for a broken link, cheapest first. Each still has to pass the usual
    relevance check before it is used."""

    def __init__(self, archive: Callable[[str], str | None] | None = wayback_lookup,
                 search: Callable[[str], list[str]] | None = exa_search if os.environ.get("EXA_SEARCH") else None):
        self.archive = archive
        self.search = search

    def candidates(self, url: str) -> Iterator[tuple[str, str]]:
        for u in typo_variants(url):
            yield u, "corrected a likely typo"
        if self.archive:
            archived = self.archive(url)
            if archived:
                yield archived, "used the Internet Archive's saved copy of the dead page"
        if self.search:
            for u in self.search(search_query(url)):
                if site(u) == site(url) and u != url:  # only pages on the site the author meant
                    yield u, "found the page on the same site by search"
