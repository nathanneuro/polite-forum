"""Web demo: one thread, a handle switcher, a reader-language switcher, and the moderator's log.

    uv run polite-forum            # http://127.0.0.1:8000
"""

import argparse
import os
from dataclasses import asdict
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel

from polite_forum.forum import Forum
from polite_forum.moderator import Moderator
from polite_forum.models import Draft

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"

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
    return {"comment_id": forum.accept_rewrite(returned_id).id}


@app.post("/api/returned/{returned_id}/edit")
def edit(returned_id: str, body: EditIn):
    d, notice = forum.resubmit(returned_id, body.text)
    return {"decision": asdict(d), "notice": notice}


@app.post("/api/returned/{returned_id}/react")
def react_instead(returned_id: str):
    forum.react_instead(returned_id)
    return {}


@app.post("/api/returned/{returned_id}/drop")
def drop(returned_id: str):
    forum.returned.pop(returned_id)
    return {}


@app.get("/api/log")
def log():
    users = {u: {**asdict(r), "flagged": r.flagged, "heaven_banned": r.heaven_banned} for u, r in forum.users.items()}
    return {"decisions": forum.log[::-1], "users": users}


def main() -> None:
    global forum
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=os.environ.get("POLITE_FORUM_MODEL", DEFAULT_MODEL))
    ap.add_argument("--escalation-model", default=None, help="stronger model for users flagged for filter evasion")
    ap.add_argument("--seed", type=Path, default=ROOT / "data" / "demo_threads.json")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    forum = Forum.from_seed(Moderator(args.model, args.escalation_model), args.seed)
    uvicorn.run(app, host="127.0.0.1", port=args.port)
