"""Forum bookkeeping, with a scripted moderator standing in for the LLM."""

from pathlib import Path
from types import SimpleNamespace

from polite_forum.forum import Forum
from polite_forum.models import Action, Category, Decision, Draft, Evasion, Settings, Severity, action_for

SEED = Path(__file__).parents[1] / "data" / "demo_threads.json"


class Scripted:
    def __init__(self, *decisions):
        self.decisions = list(decisions)
        self.settings = Settings()
        self.llm = SimpleNamespace(model="scripted")
        self.translated = []

    def moderate(self, thread, draft, record):
        if record.heaven_banned(self.settings):
            return Decision(Category.SPAM, Action.HEAVEN, "lexical", "account is heaven-banned")
        return self.decisions.pop(0)

    def translate(self, text, lang, source_languages=()):
        self.translated.append(text)
        return f"[{lang}] {text}", None


def D(cat, **kw):
    return Decision(cat, action_for(cat, kw.get("emoji"), kw.get("evasion", Evasion.NONE), kw.get("severity", Severity.MILD)),
                    "llm", "because", pivot_text="x", **kw)


def test_merge_react_and_return():
    f = Forum.from_seed(Scripted(D(Category.DUPLICATE, target_id="s2"), D(Category.CONTENTLESS, emoji="🙏", target_id="s4"),
                                 D(Category.RUDE, rewrite="polite version")), SEED)
    f.submit("t1", Draft("ana", "WAL?", None))
    assert f.threads["t1"].comments["s2"].cosigners == ["ana"]
    f.submit("t1", Draft("dana", "Thanks!", "s4"))
    assert f.threads["t1"].comments["s4"].reactions["🙏"] == {"dana"}
    _, notice = f.submit("t1", Draft("gus", "clown take", None))
    posted = f.accept_rewrite(notice["returned_id"])
    c = f.threads["t1"].comments[posted["comment_id"]]
    assert c.text == "polite version" and c.author == "gus"


def test_spam_is_heaven_banned_silently_after_two_strikes():
    f = Forum.from_seed(Scripted(D(Category.SPAM), D(Category.SPAM)), SEED)
    for _ in range(2):
        _, notice = f.submit("t1", Draft("bot", "buy stuff", None))
        assert notice is None
    assert f.users["bot"].heaven_banned(f.settings)
    _, notice = f.submit("t1", Draft("bot", "a perfectly normal comment", None))  # no moderator call needed
    assert notice is None
    assert all(c["author"] != "bot" for c in f.view("t1", "reader", "en")["comments"])
    assert sum(c["author"] == "bot" for c in f.view("t1", "bot", "en")["comments"]) == 3


def test_evasion_flags_and_forgiveness():
    clean = [D(Category.OK) for _ in range(10)]
    f = Forum.from_seed(Scripted(D(Category.RUDE, evasion=Evasion.CLEAR), *clean), SEED)
    f.submit("t1", Draft("k1ng", "ur an 1d10t", None))
    assert f.users["k1ng"].flagged(f.settings)
    assert all(n["kind"] != "flagged" for n in f.notices["k1ng"])  # mods know, the user isn't told
    assert "flag" not in str(f.view("t1", "k1ng", "en")["viewer"])
    for _ in range(10):
        f.submit("t1", Draft("k1ng", "fine comment", None))
    assert not f.users["k1ng"].flagged(f.settings)


def test_severe_and_deliberately_hidden_is_blocked_otherwise_returned():
    assert action_for(Category.RUDE, None, Evasion.CLEAR, Severity.SEVERE) is Action.BLOCK
    assert action_for(Category.RUDE, None, Evasion.NONE, Severity.SEVERE) is Action.RETURN
    assert action_for(Category.RUDE, None, Evasion.CLEAR, Severity.MILD) is Action.RETURN


def test_reader_sees_translations():
    f = Forum.from_seed(Scripted(), SEED)
    v = f.view("t1", "reader", "es")
    assert v["post"]["translation"].startswith("[es]") and v["comments"][0]["translation"].startswith("[es]")
    assert f.view("t1", "reader", "en")["post"]["translation"] is None


def test_one_reaction_of_each_type_per_person():
    react = lambda e: D(Category.CONTENTLESS, emoji=e, target_id=None)
    f = Forum.from_seed(Scripted(react("😡"), react("😡"), react("😢"), react("😡")), SEED)
    for who in ["vex", "vex", "vex", "fran"]:
        f.submit("t2", Draft(who, "ugh", None))
    assert f.view("t2", "reader", "en")["post"]["reactions"] == {"😡": 2, "😢": 1}
    assert "already reacted" in f.notices["vex"][1]["text"]


def test_second_opinion_only_helps_the_author():
    first = Scripted(D(Category.DUPLICATE, target_id="s2"), D(Category.RUDE, rewrite="nicer"))
    second = Scripted(D(Category.OK), D(Category.SPAM))
    f = Forum.from_seed(first, SEED, second)
    _, n1 = f.submit("t1", Draft("ana", "WAL? with my own benchmark numbers", None))
    assert f.threads["t1"].comments["s2"].cosigners == ["ana"]
    f.second_opinion(n1["decision_id"])  # reviewer says ok: overturned, co-sign undone, comment posted
    assert f.threads["t1"].comments["s2"].cosigners == []
    assert any(c.author == "ana" for c in f.threads["t1"].comments.values())

    _, n2 = f.submit("t1", Draft("gus", "clown take", None))
    f.second_opinion(n2["decision_id"])  # reviewer is harsher: first decision stands
    assert n2["returned_id"] in f.returned
    assert f.notices["gus"][-1]["kind"] == "second_opinion"


def test_link_free_version_of_a_held_comment_is_judged_in_full():
    held = D(Category.BAD_LINK, rewrite="worth reading for context")
    f = Forum.from_seed(Scripted(held, D(Category.CONTENTLESS, emoji="👍", target_id=None)), SEED)
    _, notice = f.submit("t2", Draft("newsy", "worth reading for context: https://x.example/sports", None))
    assert notice["kind"] == "returned"
    result = f.accept_rewrite(notice["returned_id"])  # goes back through the moderator, which says contentless
    assert result["kind"] == "reacted" and notice["returned_id"] not in f.returned


def test_translation_is_from_the_original_and_respects_mixed_languages():
    mixed = D(Category.OK, languages=["es", "en"])
    mixed.pivot_text = "English pivot, used only by moderation"
    mod = Scripted(mixed, D(Category.OK, languages=["es"]))
    f = Forum.from_seed(mod, SEED)
    f.submit("t1", Draft("felipe", "Activé WAL mode, and it fixed the p99.", None))
    f.submit("t1", Draft("sofia", "Lo mismo nos pasó.", None))
    es = {c["author"]: c for c in f.view("t1", "reader", "es")["comments"]}
    assert es["felipe"]["translation"] == "[es] Activé WAL mode, and it fixed the p99."  # mixed: still translated
    assert es["sofia"]["translation"] is None  # all Spanish: shown as written
    assert "English pivot, used only by moderation" not in mod.translated  # never translated from the pivot
    stored = [c for c in f.threads["t1"].comments.values() if c.author == "felipe"][0]
    assert stored.text == "Activé WAL mode, and it fixed the p99." and stored.languages == ["es", "en"]


def test_new_comments_are_pretranslated_and_stored():
    spanish = D(Category.OK, languages=["es"])
    spanish.pivot_text, spanish.pivot_is_translation = "Same thing happened to us.", True
    mod = Scripted(spanish, D(Category.OK))
    f = Forum.from_seed(mod, SEED)
    f.submit("t1", Draft("sofia", "Lo mismo nos pasó.", None))
    sofia = next(c for c in f.threads["t1"].comments.values() if c.author == "sofia")
    assert sofia.translations == {"en": "Same thing happened to us."}  # reused moderation's translation
    assert mod.translated == []  # ...so no extra call

    f.settings.pretranslate_languages = ["fr"]  # also pre-translate into French
    f.pretranslate_all()  # backfill
    assert sofia.translations["fr"] == "[fr] Lo mismo nos pasó." and "fr" in f.threads["t1"].post.translations
    f.submit("t1", Draft("ollie", "Same-box Postgres closes the gap.", None))
    ollie = next(c for c in f.threads["t1"].comments.values() if c.author == "ollie")
    assert ollie.translations == {"fr": "[fr] Same-box Postgres closes the gap."}  # made at posting time
    calls = len(mod.translated)
    f.view("t1", "reader", "fr")
    assert len(mod.translated) == calls  # reading costs nothing: it was all pre-made


def test_primary_language_drives_pretranslation_and_pivots():
    f = Forum.from_seed(Scripted(), SEED)
    f.set_primary_language("fr")  # a primarily French site
    s2 = f.threads["t1"].comments["s2"]
    assert s2.translations["fr"] == "[fr] " + s2.text and s2.pivot == s2.translations["fr"]  # compared in French now
    assert f.threads["t1"].post.title_translations["fr"].startswith("[fr]")
    labels = f.ui_text({"ui_save": "Save"}, "fr")
    assert labels == {"ui_save": "[fr] Save"} and f.ui_text({"ui_save": "Save"}, "fr") == labels  # cached
