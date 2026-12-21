"""Web demo: one thread, a handle switcher, a reader-language switcher, and the moderator's log.

    uv run polite-forum            # http://127.0.0.1:8000
"""

import argparse
import os
from dataclasses import asdict
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from html import escape

from polite_forum.forum import Forum
from polite_forum.links import HttpFetcher, LinkCache, LinkFixer
from polite_forum.moderator import Moderator
from polite_forum.models import SETTING_LABELS
from polite_forum import prompts
from polite_forum.prompt_text import PROMPT_LANGUAGES
from polite_forum.prompts import LANGUAGE_AUTONYMS
from polite_forum.models import Draft

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
DEFAULT_SECOND_OPINION_MODEL = "nvidia/nemotron-3.5-lightning:free"

app = FastAPI()
forum: Forum


class CommentIn(BaseModel):
    author: str
    text: str
    parent_id: str | None = None


class EditIn(BaseModel):
    text: str


@app.get("/")
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/threads")
def threads():
    return [{"id": t.post.id, "title": t.post.title} for t in forum.threads.values()]


@app.get("/api/thread/{thread_id}")
def thread(thread_id: str, viewer: str, lang: str = "en"):
    return forum.view(thread_id, viewer, lang)


@app.post("/api/thread/{thread_id}/comment")
def comment(thread_id: str, body: CommentIn):
    d, notice = forum.submit(thread_id, Draft(body.author.lstrip("@"), body.text, body.parent_id))
    return {"decision": asdict(d), "notice": notice}


@app.post("/api/returned/{returned_id}/accept")
def accept(returned_id: str):
    return {"notice": forum.accept_rewrite(returned_id)}


@app.post("/api/returned/{returned_id}/edit")
def edit(returned_id: str, body: EditIn):
    d, notice = forum.resubmit(returned_id, body.text)
    return {"decision": asdict(d), "notice": notice}


@app.post("/api/decisions/{decision_id}/second-opinion")
def second_opinion(decision_id: str):
    return {"notice": forum.second_opinion(decision_id)}


@app.post("/api/returned/{returned_id}/react")
def react_instead(returned_id: str):
    forum.react_instead(returned_id)
    return {}


@app.post("/api/returned/{returned_id}/drop")
def drop(returned_id: str):
    forum.returned.pop(returned_id)
    return {}


# Cached copies of linked pages. Never serve a stranger's HTML live on this origin: the reader view is
# plain text we render ourselves; the raw copy is sandboxed (no scripts, no external loads).
SANDBOX = {"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:",
           "X-Content-Type-Options": "nosniff"}


@app.get("/cache/{snapshot_id}", response_class=HTMLResponse)
def cached(snapshot_id: str):
    s = forum.moderator.link_cache.get(snapshot_id)
    paras = "".join(f"<p>{escape(p)}</p>" for p in s.text.split("\n") if p.strip())
    return HTMLResponse(
        f"""<!doctype html><meta charset="utf-8"><title>{escape(s.title or s.url)}</title>
        <body style="max-width:42rem;margin:2rem auto;font:16px/1.6 Georgia,serif;padding:0 1rem">
        <p style="font:13px system-ui;color:#6e6e73;border-bottom:1px solid #ddd;padding-bottom:.6rem">
        Copy saved by the forum on {escape(s.fetched_at)}, when this link was checked. The original page may have
        changed or disappeared since. Original address (not linked): {escape(s.url)}
        · <a href="/cache/{snapshot_id}/raw">saved page as fetched</a></p>
        <h1 style="font-size:1.6rem">{escape(s.title)}</h1>{paras}</body>""", headers=SANDBOX)


@app.get("/cache/{snapshot_id}/raw")
def cached_raw(snapshot_id: str):
    s = forum.moderator.link_cache.get(snapshot_id)
    return Response(forum.moderator.link_cache.raw(snapshot_id), media_type=s.content_type, headers=SANDBOX)


@app.post("/api/links/refresh")
def refresh_links():
    """What a scheduled job would call: recheck cached pages older than the refresh interval."""
    return forum.moderator.refresh_links()


@app.get("/api/settings")
def get_settings():
    s = forum.settings
    return {"values": asdict(s), "labels": forum.ui_text(SETTING_LABELS, s.primary_language),
            "languages": LANGUAGE_AUTONYMS, "prompt_languages": list(PROMPT_LANGUAGES),
            "prompt_language_now": prompts.prompt_language(s.prompt_language, s.primary_language)}


@app.post("/api/settings")
def set_settings(body: dict):
    before = list(forum.settings.pretranslate_languages)
    if body.get("primary_language", forum.settings.primary_language) != forum.settings.primary_language:
        forum.set_primary_language(body.pop("primary_language"))
    if "prompt_language" in body:
        prompts.prompt_language(body["prompt_language"], forum.settings.primary_language)  # rejects unknown ones
    for k, v in body.items():
        assert hasattr(forum.settings, k), f"unknown setting {k}"
        current = getattr(forum.settings, k)
        if isinstance(current, list):
            v = [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else list(v)
        setattr(forum.settings, k, type(current)(v))
    if forum.settings.pretranslate_languages != before:
        forum.pretranslate_all()  # backfill existing posts and comments
    return get_settings()


@app.get("/api/log")
def log():
    s = forum.settings
    users = {u: {**asdict(r), "flagged": r.flagged(s), "heaven_banned": r.heaven_banned(s)} for u, r in forum.users.items()}
    return {"decisions": forum.log[::-1], "users": users}


def main() -> None:
    global forum
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=os.environ.get("POLITE_FORUM_MODEL", DEFAULT_MODEL))
    ap.add_argument("--escalation-model", default=None, help="stronger model for users flagged for filter evasion")
    ap.add_argument("--seed", type=Path, default=ROOT / "data" / "demo_threads.json")
    ap.add_argument("--second-opinion-model", default=DEFAULT_SECOND_OPINION_MODEL,
                    help="a different model that re-judges a comment when its author asks")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--link-cache", type=Path, default=ROOT / "outputs" / "link_cache")
    args = ap.parse_args()
    moderator = Moderator(args.model, args.escalation_model)
    moderator.link_cache = LinkCache(args.link_cache, HttpFetcher(moderator.settings.max_link_bytes))
    moderator.link_fixer = LinkFixer()  # Internet Archive always; web search too if EXA_SEARCH is set
    second = Moderator(args.second_opinion_model, settings=moderator.settings, link_cache=moderator.link_cache,
                       link_fixer=moderator.link_fixer)
    forum = Forum.from_seed(moderator, args.seed, second)
    forum.pretranslate_all()
    uvicorn.run(app, host="127.0.0.1", port=args.port)
