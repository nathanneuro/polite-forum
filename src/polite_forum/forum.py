"""Forum state: applies the moderator's decisions, tells authors what happened, translates for readers."""

import itertools
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from polite_forum.moderator import Moderator
from polite_forum.models import Action, Comment, Decision, Draft, Evasion, Post, Thread, UserRecord

CLEAN_STREAK_TO_FORGIVE = 10  # posted comments in a row that remove one evasion strike


@dataclass
class Returned:
    """A rude comment handed back to its author."""

    id: str
    thread_id: str
    draft: Draft
    rewrite: str | None
    emoji: str | None  # reaction offered instead of posting
    reason: str
    language: str
    pivot: str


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
    def __init__(self, moderator: Moderator):
        self.moderator = moderator
        self.threads: dict[str, Thread] = {}
        self.users: dict[str, UserRecord] = defaultdict(UserRecord)
        self.notices: dict[str, list[dict]] = defaultdict(list)
        self.returned: dict[str, Returned] = {}
        self.log: list[dict] = []  # every decision, for the moderator / auditor
        self.translations: dict[tuple[str, str], str] = {}  # (text, language) -> translation
        self._ids = itertools.count(1)

    @classmethod
    def from_seed(cls, moderator: Moderator, path: Path) -> "Forum":
        """Load threads whose comments are taken as already moderated and posted."""
        forum = cls(moderator)
        for t in json.loads(path.read_text()):
            thread = Thread(Post(t["id"], t["author"], t["title"], t["text"], _reactions(t),
                                 t.get("language", "en")))
            for c in t["comments"]:
                thread.comments[c["id"]] = Comment(
                    c["id"], c["author"], c["text"], c.get("parent_id"), language=c.get("language", "en"),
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

    def _post(self, thread: Thread, draft: Draft, language: str, pivot: str, heaven: bool = False) -> Comment:
        c = Comment(self._new_id(), draft.author, draft.text, draft.parent_id, language=language, pivot=pivot, heaven=heaven)
        thread.comments[c.id] = c
        return c

    def submit(self, thread_id: str, draft: Draft) -> tuple[Decision, dict | None]:
        thread = self.threads[thread_id]
        record = self.users[draft.author]
        d = self.moderator.moderate(thread, draft, record)
        self.log.append({"thread_id": thread_id, "author": draft.author, "text": draft.text, **asdict(d)})
        notice = None

        if d.action is Action.POST:
            c = self._post(thread, draft, d.language, d.pivot_text)
            record.clean_streak += 1
            if record.strikes and record.clean_streak >= CLEAN_STREAK_TO_FORGIVE:
                record.strikes, record.clean_streak = max(0.0, record.strikes - 1), 0
            return d, {"kind": "posted", "comment_id": c.id}

        if d.action is Action.HEAVEN:
            # The spammer sees their comment as if posted. No notice: that is the point.
            record.spam_count += 1
            self._post(thread, draft, d.language, d.pivot_text, heaven=True)
            return d, None

        if d.evasion is not Evasion.NONE:
            was_flagged = record.flagged
            record.strikes += 1.0 if d.evasion is Evasion.CLEAR else 0.5
            record.clean_streak = 0
            if record.flagged and not was_flagged:
                self._notify(draft.author, "flagged",
                             "Your comment looked like an attempt to disguise rudeness from the filter. Your account "
                             "is flagged: your comments will get a closer look until you've posted "
                             f"{CLEAN_STREAK_TO_FORGIVE} without trouble.")

        if d.action is Action.MERGE:
            target = thread.comments[d.target_id]
            if draft.author != target.author and draft.author not in target.cosigners:
                target.cosigners.append(draft.author)
            notice = self._notify(
                draft.author, "merged",
                f"@{target.author} already made this point, so we added your name to their comment instead of "
                "posting a copy. If you have something new to add, a new argument, example or question, "
                "reply with that and it will get its own comment.",
                target_id=target.id, target_text=target.text)

        elif d.action is Action.REACT:
            target = thread.post if d.target_id is None else thread.comments[d.target_id]
            where = "the post" if d.target_id is None else f"@{target.author}'s comment"
            if _react(target, d.emoji, draft.author):
                text = f"Your comment said what a {d.emoji} says, so we added a {d.emoji} to {where} instead."
            else:
                text = f"Your comment said what a {d.emoji} says, and you've already reacted {d.emoji} to {where}: one of each per person."
            notice = self._notify(draft.author, "reacted", text)

        elif d.action is Action.BLOCK:
            text = ("Your comment wasn't posted: it doesn't add anything to the discussion yet."
                    if d.category == "contentless" else
                    f"Your comment wasn't posted: {d.reason} Deliberately disguising content like this is not allowed.")
            notice = self._notify(draft.author, "blocked", text)

        elif d.action is Action.RETURN:
            r = Returned(self._new_id(), thread_id, draft, d.rewrite, d.emoji, d.reason, d.language, d.pivot_text)
            self.returned[r.id] = r
            notice = self._notify(
                draft.author, "returned",
                "Your comment was held back as unkind or inflammatory. "
                + ("Here is a version that keeps your point. Post it as is, edit your own, or drop it."
                   if r.rewrite else "Without the attack there's nothing left to post, but you can write a new version"
                   + (f" or react with {r.emoji} to say how you feel." if r.emoji else ".")),
                returned_id=r.id, original=draft.text, rewrite=r.rewrite, emoji=r.emoji, reason=d.reason)
        return d, notice

    def accept_rewrite(self, returned_id: str) -> Comment:
        """Post the suggested rewrite. It is not re-moderated: the classifier already found the
        comment was not spam, contentless or a duplicate (those take precedence over rude)."""
        r = self.returned.pop(returned_id)
        assert r.rewrite, "nothing to accept"
        thread = self.threads[r.thread_id]
        record = self.users[r.draft.author]
        record.clean_streak += 1
        pivot = r.rewrite if r.language == "en" else self.moderator.translate(r.rewrite, "en")[0]
        return self._post(thread, Draft(r.draft.author, r.rewrite, r.draft.parent_id), r.language, pivot)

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

    def _translated(self, text: str, source_language: str, reader_language: str) -> str | None:
        if source_language in (reader_language, "und"):
            return None
        return self.translations.get((text, reader_language))

    def view(self, thread_id: str, viewer: str, reader_language: str) -> dict:
        thread = self.threads[thread_id]
        comments = [c for c in thread.comments.values() if not c.heaven or c.author == viewer]
        post_language = thread.post.language
        todo = {(t, l) for t, l in [(thread.post.text, post_language), (thread.post.title, post_language)]
                + [(c.text, c.language) for c in comments]
                if l not in (reader_language, "und") and (t, reader_language) not in self.translations}
        with ThreadPoolExecutor(max_workers=8) as pool:
            for (text, _), (out, _u) in zip(todo, pool.map(lambda tl: self.moderator.translate(tl[0], reader_language), todo)):
                self.translations[(text, reader_language)] = out

        def item(c: Comment) -> dict:
            return {"id": c.id, "author": c.author, "text": c.text, "parent_id": c.parent_id,
                    "language": c.language, "translation": self._translated(c.text, c.language, reader_language),
                    "cosigners": c.cosigners, "reactions": {e: len(u) for e, u in c.reactions.items()}}

        p = thread.post
        return {
            "post": {"id": p.id, "author": p.author, "title": p.title, "text": p.text, "language": post_language,
                     "title_translation": self._translated(p.title, post_language, reader_language),
                     "translation": self._translated(p.text, post_language, reader_language),
                     "reactions": {e: len(u) for e, u in p.reactions.items()}},
            "comments": [item(c) for c in comments],
            "viewer": {"handle": viewer, "flagged": self.users[viewer].flagged,
                       "strikes": self.users[viewer].strikes,
                       "notices": [{**n, "pending": n.get("returned_id") in self.returned} for n in self.notices[viewer]]},
        }
