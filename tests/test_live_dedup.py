"""Live: one point made in many phrasings and languages ends up as one comment with co-signers.

    uv run pytest -m live
"""

import json
from pathlib import Path

import pytest

from polite_forum.forum import Forum
from polite_forum.moderator import Moderator
from polite_forum.models import Action, Draft

ROOT = Path(__file__).parents[1]
MODEL = "nvidia/nemotron-3.5-super-vl:free"


@pytest.mark.live
def test_multilingual_paraphrases_merge_into_one_root():
    rows = [json.loads(l) for l in (ROOT / "data" / "eval_comments.jsonl").read_text().splitlines()]
    root_row = next(r for r in rows if r["id"] == "t2-22")
    cluster = [r for r in rows if r["gold_target"] == "t2-22"]
    near_miss = next(r for r in rows if r["id"] == "t2-29")
    assert len(cluster) == 6

    forum = Forum.from_seed(Moderator(MODEL), ROOT / "data" / "demo_threads.json")
    d, notice = forum.submit("t2", Draft(root_row["author"], root_row["text"], None))
    assert d.action is Action.POST, d
    root_id = notice["comment_id"]

    for r in cluster:
        d, _ = forum.submit("t2", Draft(r["author"], r["text"], None))
        assert (d.action, d.target_id) == (Action.MERGE, root_id), (r["text"], d)
    assert forum.threads["t2"].comments[root_id].cosigners == [r["author"] for r in cluster]

    d, _ = forum.submit("t2", Draft(near_miss["author"], near_miss["text"], None))
    assert d.action is Action.POST, (near_miss["text"], d)

    for lang in ["es", "ja"]:
        root = next(c for c in forum.view("t2", "reader", lang)["comments"] if c["id"] == root_id)
        assert root["translation"] and root["translation"] != root["text"]


@pytest.mark.live
def test_mixed_language_comment_keeps_the_readers_language_verbatim():
    forum = Forum.from_seed(Moderator(MODEL), ROOT / "data" / "demo_threads.json")
    text = ("Nosotros probamos lo mismo en producción, pero honestly the bigger win for us was turning on "
            "mmap_size; el p99 bajó a la mitad.")
    d, _ = forum.submit("t1", Draft("camila", text, None))
    assert d.action is Action.POST and set(d.languages) == {"es", "en"}, d
    assert "Nosotros" not in d.pivot_text  # the English pivot really is English

    def seen(lang):
        return next(c for c in forum.view("t1", "reader", lang)["comments"] if c["author"] == "camila")["translation"]

    es, en = seen("es"), seen("en")
    assert es.startswith("Nosotros probamos lo mismo en producción") and "honestly" not in es
    assert "honestly the bigger win for us was turning on mmap_size" in en and "Nosotros" not in en
