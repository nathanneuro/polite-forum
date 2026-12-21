"""Forum state: applies the moderator's decisions, tells authors what happened, translates for readers."""

import itertools
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from polite_forum.moderator import Moderator
from polite_forum.models import Action, Comment, Decision, Draft, Evasion, Post, Settings, Thread, UserRecord


@dataclass
class Returned:
    """A comment handed back to its author: rude, or with a link that failed its check."""

    id: str
    thread_id: str
    draft: Draft
    rewrite: str | None
    emoji: str | None  # reaction offered instead of posting
    reason: str
    languages: list[str]
    pivot: str
    links: dict[str, str]  # links that passed, url -> snapshot id
    category: str  # "rude" or "bad_link"


@dataclass
class Moderated:
    """A decision that was carried out, with what it would take to reverse it."""

    id: str
    thread_id: str
    draft: Draft
    decision: Decision
    undo: list = field(default_factory=list)
    appealed: bool = False


# Lower is better for the author. A second opinion only takes effect if it is strictly lower.
LENIENCY = {"ok": 0, "duplicate": 1, "contentless": 1, "bad_link": 2, "rude": 2, "spam": 3}


def _reactions(seed_item: dict) -> dict[str, set[str]]:
    return {e: set(users) for e, users in seed_item.get("reactions", {}).items()}


def _react(target, emoji: str, user: str) -> bool:
    """Add one reaction; False if this user already gave this emoji here."""
    users = target.reactions.setdefault(emoji, set())
    if user in users:
        return False
    users.add(user)
    return True


class Forum:
    def __init__(self, moderator: Moderator, second: Moderator | None = None):
        self.moderator = moderator
        self.second = second  # a different model, for second opinions
        self.moderated: dict[str, Moderated] = {}
        self.ui_translations: dict[str, dict[str, str]] = {}  # language -> interface string key -> text
        self.settings = moderator.settings if moderator else Settings()
        self.threads: dict[str, Thread] = {}
        self.users: dict[str, UserRecord] = defaultdict(UserRecord)
        self.notices: dict[str, list[dict]] = defaultdict(list)
        self.returned: dict[str, Returned] = {}
        self.log: list[dict] = []  # every decision, for the moderator / auditor
        self._ids = itertools.count(1)

    @classmethod
    def from_seed(cls, moderator: Moderator, path: Path, second: Moderator | None = None) -> "Forum":
        """Load threads whose comments are taken as already moderated and posted."""
        forum = cls(moderator, second)
        for t in json.loads(path.read_text()):
            thread = Thread(Post(t["id"], t["author"], t["title"], t["text"], _reactions(t),
                                 t.get("languages", ["en"])))
            for c in t["comments"]:
                thread.comments[c["id"]] = Comment(
                    c["id"], c["author"], c["text"], c.get("parent_id"), languages=c.get("languages", ["en"]),
                    pivot=c.get("pivot", c["text"]), cosigners=c.get("cosigners", []),
                    reactions=_reactions(c),
                )
            forum.threads[t["id"]] = thread
        return forum

    def _new_id(self) -> str:
        return f"n{next(self._ids)}"

    def _notify(self, user: str, kind: str, text: str, **extra) -> dict:
        notice = {"kind": kind, "text": text, **extra}
        self.notices[user].append(notice)
        return notice

    def _post(self, thread: Thread, draft: Draft, languages: list[str], pivot: str, heaven: bool = False,
              links: dict[str, str] | None = None, pivot_is_translation: bool = False) -> Comment:
        c = Comment(self._new_id(), draft.author, draft.text, draft.parent_id, languages=languages, pivot=pivot,
                    heaven=heaven, links=links or {})
        thread.comments[c.id] = c
        if not heaven:
            if pivot_is_translation:  # moderation already translated it into the primary language: keep that
                c.translations[self.settings.primary_language] = pivot
            self._translate_into([(c.translations, c.text, c.languages)], self._pretranslate())
        return c

    def submit(self, thread_id: str, draft: Draft) -> tuple[Decision, dict | None]:
        d = self.moderator.moderate(self.threads[thread_id], draft, self.users[draft.author])
        self.log.append({"thread_id": thread_id, "author": draft.author, "text": draft.text, **asdict(d)})
        return d, self._apply(thread_id, draft, d)

    def _apply(self, thread_id: str, draft: Draft, d: Decision, prefix: str = "") -> dict | None:
        """Carry out a decision. Records how to undo it, in case a second opinion overturns it."""
        thread = self.threads[thread_id]
        record = self.users[draft.author]
        m = Moderated(self._new_id(), thread_id, draft, d)
        self.moderated[m.id] = m

        if d.action is Action.POST:
            c = self._post(thread, draft, d.languages, d.pivot_text, links=d.links,
                           pivot_is_translation=d.pivot_is_translation)
            record.clean_streak += 1
            if record.strikes and record.clean_streak >= self.settings.forgive_after_clean:
                record.strikes, record.clean_streak = max(0.0, record.strikes - 1), 0
            fixed = [n for n in d.link_notes if ": FIXED." in n]
            if fixed or prefix:
                self._notify(draft.author, "posted", prefix + (" We repaired a broken link in your comment: "
                             + "; ".join(fixed) if fixed else ""))
            return {"kind": "posted", "comment_id": c.id}

        if d.action is Action.HEAVEN:
            # The spammer sees their comment as if posted. No notice, and no appeal: that is the point.
            record.spam_count += 1
            self._post(thread, draft, d.languages, d.pivot_text, heaven=True)
            return None

        if d.evasion is not Evasion.NONE:
            # Moderator-only information: the author is not told about strikes or flags.
            strike = 1.0 if d.evasion is Evasion.CLEAR else self.settings.suspected_evasion_strike
            record.strikes += strike
            record.clean_streak = 0
            m.undo.append(lambda: setattr(record, "strikes", max(0.0, record.strikes - strike)))

        if d.action is Action.MERGE:
            target = thread.comments[d.target_id]
            if draft.author != target.author and draft.author not in target.cosigners:
                target.cosigners.append(draft.author)
                m.undo.append(lambda: target.cosigners.remove(draft.author))
            text = (f"@{target.author} already made this point, so we added your name to their comment instead of "
                    "posting a copy. If you have something new to add, a new argument, example or question, "
                    "reply with that and it will get its own comment.")
            notice = self._notify(draft.author, "merged", prefix + text, target_id=target.id, target_text=target.text)

        elif d.action is Action.REACT:
            target = thread.post if d.target_id is None else thread.comments[d.target_id]
            where = "the post" if d.target_id is None else f"@{target.author}'s comment"
            if _react(target, d.emoji, draft.author):
                m.undo.append(lambda: target.reactions[d.emoji].discard(draft.author))
                text = f"Your comment said what a {d.emoji} says, so we added a {d.emoji} to {where} instead."
            else:
                text = f"Your comment said what a {d.emoji} says, and you've already reacted {d.emoji} to {where}: one of each per person."
            notice = self._notify(draft.author, "reacted", prefix + text)

        elif d.action is Action.BLOCK:
            text = ("Your comment wasn't posted: it doesn't add anything to the discussion yet."
                    if d.category == "contentless" else
                    "Your comment wasn't posted: it breaks the forum's rule against attacking people.")
            notice = self._notify(draft.author, "blocked", prefix + text)

        else:
            assert d.action is Action.RETURN, d.action
            r = Returned(self._new_id(), thread_id, draft, d.rewrite, d.emoji, d.reason, d.languages, d.pivot_text, d.links,
                         d.category)
            self.returned[r.id] = r
            m.undo.append(lambda: self.returned.pop(r.id, None))
            if d.category == "bad_link":
                broken = [n for n in d.link_notes if ": UNREACHABLE." in n]
                # Assume an honest mistake: the author meant to link something relevant.
                text = (f"Please fix the broken link before this can be posted: {'; '.join(broken)}" if broken else
                        "The link in your comment doesn't seem to go to the page you meant. Did you paste the "
                        f"wrong one? What we found there: {d.reason} Edit in the right link, or remove it, and resubmit.")
            else:
                text = ("Your comment was held back as unkind or inflammatory. "
                        + ("Here is a version that keeps your point. Post it as is, edit your own, or drop it."
                           if r.rewrite else "Without the attack there's nothing left to post, but you can write a new version"
                           + (f" or react with {r.emoji} to say how you feel." if r.emoji else ".")))
            notice = self._notify(draft.author, "returned", prefix + text,
                                  returned_id=r.id, original=draft.text, rewrite=r.rewrite, emoji=r.emoji, reason=d.reason,
                                  category=d.category)
        notice["decision_id"] = m.id
        return notice

    def second_opinion(self, decision_id: str) -> dict | None:
        """A different model judges the comment from scratch. It can only help the author: a more lenient
        verdict replaces the first (whose effects are undone); otherwise the first stands."""
        m = self.moderated[decision_id]
        assert not m.appealed, "one second opinion per comment"
        assert m.decision.action is not Action.HEAVEN
        m.appealed = True
        reviewer = self.second or self.moderator
        d2 = reviewer.moderate(self.threads[m.thread_id], m.draft, UserRecord())
        overturn = LENIENCY[d2.category] < LENIENCY[m.decision.category]
        self.log.append({"thread_id": m.thread_id, "author": m.draft.author, "text": m.draft.text,
                         "second_opinion_of": decision_id, "first": m.decision.category, "overturned": overturn,
                         "reviewer": reviewer.llm.model, **asdict(d2)})
        who = f"A second model ({reviewer.llm.model})"
        if not overturn:
            same = d2.category == m.decision.category
            return self._notify(m.draft.author, "second_opinion",
                                f"{who} {'agreed' if same else 'also stopped this comment'}: {d2.reason} The decision stands.")
        for undo in m.undo:
            undo()
        return self._apply(m.thread_id, m.draft, d2, prefix=f"{who} disagreed with the first decision: {d2.reason} ")

    def accept_rewrite(self, returned_id: str) -> dict | None:
        """Post the suggested version. A rude comment's rewrite is posted as is: the classifier already
        found the comment was not spam, contentless or a duplicate (those take precedence over rude).
        A comment returned for a bad link was never judged, so its link-free version is judged in full."""
        r = self.returned[returned_id]
        assert r.rewrite, "nothing to accept"
        if r.category == "bad_link":
            return self.resubmit(returned_id, r.rewrite)[1]
        del self.returned[returned_id]
        thread = self.threads[r.thread_id]
        self.users[r.draft.author].clean_streak += 1
        # The rewrite is stored in the author's language(s); the English pivot is for moderation only.
        primary = self.settings.primary_language
        english = r.languages != [primary]  # i.e. needs a translation into the primary language
        pivot = self.moderator.translate(r.rewrite, primary, r.languages)[0] if english else r.rewrite
        kept = {u: sid for u, sid in r.links.items() if u in r.rewrite or u.removeprefix("https://") in r.rewrite}
        c = self._post(thread, Draft(r.draft.author, r.rewrite, r.draft.parent_id), r.languages, pivot, links=kept,
                       pivot_is_translation=english)
        return {"kind": "posted", "comment_id": c.id}

    def react_instead(self, returned_id: str) -> None:
        r = self.returned.pop(returned_id)
        assert r.emoji, "no reaction was offered"
        thread = self.threads[r.thread_id]
        target = thread.post if r.draft.parent_id is None else thread.comments[r.draft.parent_id]
        _react(target, r.emoji, r.draft.author)

    def resubmit(self, returned_id: str, text: str) -> tuple[Decision, dict | None]:
        """The author's own edit goes through the full pipeline again."""
        r = self.returned.pop(returned_id)
        return self.submit(r.thread_id, Draft(r.draft.author, text, r.draft.parent_id))

    # ------------------------------------------------------------ reading

    @staticmethod
    def _needs_translation(languages: list[str], reader_language: str) -> bool:
        """Untranslated if the reader's language is the only one used (or it has no words, like emoji)."""
        return bool(languages) and set(languages) != {reader_language}

    def _translate_into(self, units: list[tuple[dict, str, list[str]]], languages: list[str]) -> None:
        """Fill in missing translations, each made in one step from the original text, in parallel.
        A unit is (where its translations are stored, original text, languages it is written in)."""
        jobs = [(store, text, langs, lang) for store, text, langs in units for lang in languages
                if self._needs_translation(langs, lang) and lang not in store]
        with ThreadPoolExecutor(max_workers=8) as pool:
            done = pool.map(lambda j: self.moderator.translate(j[1], j[3], j[2])[0], jobs)
            for (store, _, _, lang), out in zip(jobs, done):
                store[lang] = out

    @staticmethod
    def _units(thread: Thread, comments: list[Comment]) -> list[tuple[dict, str, list[str]]]:
        p = thread.post
        return [(p.translations, p.text, p.languages), (p.title_translations, p.title, p.languages)] + [
            (c.translations, c.text, c.languages) for c in comments]

    def pretranslate_all(self) -> None:
        """Bring every post and comment up to date with the pretranslate setting (on startup or when it changes)."""
        units = [u for t in self.threads.values() for u in self._units(t, [c for c in t.comments.values() if not c.heaven])]
        self._translate_into(units, self._pretranslate())

    def _pretranslate(self) -> list[str]:
        return list(dict.fromkeys([self.settings.primary_language, *self.settings.pretranslate_languages]))

    def set_primary_language(self, lang: str) -> None:
        """Switch the forum's primary language: pre-translate everything into it, and rebuild each
        comment's moderation pivot from that translation so duplicates are still found across old
        and new comments."""
        self.settings.primary_language = lang
        self.pretranslate_all()
        for t in self.threads.values():
            for c in t.comments.values():
                if not c.heaven:
                    c.pivot = c.text if set(c.languages) == {lang} else c.translations[lang]

    def ui_text(self, english: dict[str, str], lang: str) -> dict[str, str]:
        """Interface strings in lang, translated once and cached."""
        store = self.ui_translations.setdefault(lang, {})
        missing = [k for k in english if k not in store]
        if lang != "en" and missing:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for k, out in zip(missing, pool.map(lambda k: self.moderator.translate(english[k], lang, ["en"])[0], missing)):
                    store[k] = out
        return {k: english[k] if lang == "en" else store[k] for k in english}

    def _translated(self, store: dict, languages: list[str], reader_language: str) -> str | None:
        return store[reader_language] if self._needs_translation(languages, reader_language) else None

    def view(self, thread_id: str, viewer: str, reader_language: str) -> dict:
        thread = self.threads[thread_id]
        comments = [c for c in thread.comments.values() if not c.heaven or c.author == viewer]
        self._translate_into(self._units(thread, comments), [reader_language])  # only what wasn't pre-made

        def link_info(url: str, sid: str) -> dict:
            snap = self.moderator.link_cache.get(self.moderator.link_cache.index.get(url, sid))  # current approved copy
            return {"url": url, "snapshot_id": snap.id, "title": snap.title, "fetched_at": snap.fetched_at}

        def item(c: Comment) -> dict:
            return {"id": c.id, "author": c.author, "text": c.text, "parent_id": c.parent_id,
                    "links": [link_info(u, sid) for u, sid in c.links.items()],
                    "languages": c.languages, "translation": self._translated(c.translations, c.languages, reader_language),
                    "cosigners": c.cosigners, "reactions": {e: len(u) for e, u in c.reactions.items()}}

        p = thread.post
        return {
            "post": {"id": p.id, "author": p.author, "title": p.title, "text": p.text, "languages": p.languages,
                     "title_translation": self._translated(p.title_translations, p.languages, reader_language),
                     "translation": self._translated(p.translations, p.languages, reader_language),
                     "reactions": {e: len(u) for e, u in p.reactions.items()}},
            "comments": [item(c) for c in comments],
            "viewer": {"handle": viewer,
                       "notices": [{**n, "pending": n.get("returned_id") in self.returned,
                                    "appealable": n.get("decision_id") in self.moderated
                                    and not self.moderated[n["decision_id"]].appealed} for n in self.notices[viewer]]},
        }
