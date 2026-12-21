"""Prompts follow the forum's primary language when models are commonly trained in it (en, fr, zh)."""

from pathlib import Path

import pytest

from polite_forum import prompts
from polite_forum.llm import Usage
from polite_forum.forum import Forum
from polite_forum.models import Draft, Settings, UserRecord
from polite_forum.moderator import Moderator
from polite_forum.prompt_text import PROMPT_LANGUAGES, TEXT

SEED = Path(__file__).parents[1] / "data" / "demo_threads.json"


def test_auto_follows_primary_only_for_prompt_languages():
    assert prompts.prompt_language("auto", "fr") == "fr"
    assert prompts.prompt_language("auto", "zh") == "zh"
    assert prompts.prompt_language("auto", "es") == "en"
    assert prompts.prompt_language("zh", "es") == "zh"  # a mod can match the model instead of the site
    with pytest.raises(AssertionError):
        prompts.prompt_language("es", "es")


def test_every_prompt_language_has_every_string_and_language_name():
    for lang in PROMPT_LANGUAGES:
        assert set(TEXT[lang]) == set(TEXT["en"])
        assert set(TEXT[lang]["languages"]) >= set(prompts.LANGUAGE_AUTONYMS)


class Recorder:
    """Stands in for the LLM: records the system prompts, answers 'ok'."""
    model = "recorder"

    def __init__(self):
        self.systems = []

    def json(self, system, user, schema, name):
        self.systems.append((name, system, user))
        if name == "verdict":
            return {"reason": "fine", "languages": [], "category": "ok", "duplicate_of": "none",
                    "emoji": "none", "severity": "mild", "evasion": "none"}, Usage()
        return {"languages": ["de"], "translation": "translated"}, Usage()


@pytest.mark.parametrize("primary, expected", [("fr", "fr"), ("zh", "zh"), ("es", "en"), ("en", "en")])
def test_moderator_prompts_in_the_resolved_language(primary, expected):
    m = Moderator.__new__(Moderator)
    m.settings, m.link_cache, m.link_fixer = Settings(primary_language=primary, check_links=False), None, None
    m.llm = m.escalation = Recorder()
    thread = Forum.from_seed(m, SEED).threads["t1"]
    m.moderate(thread, Draft("ana", "Der WAL-Modus hat bei mir die Sperrfehler behoben.", None), UserRecord())
    names = [n for n, _, _ in m.llm.systems]
    assert names == ["to_pivot", "verdict"], names
    _, pivot_system, _ = m.llm.systems[0]
    _, classify_system, classify_user = m.llm.systems[1]
    assert pivot_system == prompts.to_pivot_system(primary, expected)
    assert classify_system == prompts.classify_system(expected)
    assert TEXT[expected]["as_written"] in classify_user
