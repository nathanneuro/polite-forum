"""Forum objects and the moderator's decision type."""

from dataclasses import dataclass, field
from enum import StrEnum

# Reactions a contentless comment can be turned into. Kept small on purpose:
# a reaction is only useful if readers can tell the reactions apart at a glance.
REACTION_PALETTE = ["👍", "👎", "❤️", "😂", "😮", "😢", "😡", "🙏", "🔥", "🎉", "🤔"]


class Category(StrEnum):
    OK = "ok"
    DUPLICATE = "duplicate"
    CONTENTLESS = "contentless"
    SPAM = "spam"
    RUDE = "rude"


class Action(StrEnum):
    POST = "post"  # comment appears in the thread
    MERGE = "merge"  # author is added as a co-signer of an existing comment
    REACT = "react"  # comment becomes an emoji reaction on its parent
    BLOCK = "block"  # comment is dropped, author is told why
    HEAVEN = "heaven"  # spam: silently shown only to its author, who is not told
    RETURN = "return"  # comment goes back to the author with a suggested rewrite


@dataclass
class Comment:
    id: str
    author: str
    text: str
    parent_id: str | None  # None means a top-level reply to the post
    language: str = "en"
    pivot: str = ""  # English, deobfuscated: what moderation compares against
    heaven: bool = False  # visible only to its author
    cosigners: list[str] = field(default_factory=list)
    reactions: dict[str, set[str]] = field(default_factory=dict)  # emoji -> who reacted (one each per person)


@dataclass
class Post:
    id: str
    author: str
    title: str
    text: str
    reactions: dict[str, set[str]] = field(default_factory=dict)  # emoji -> who reacted (one each per person)
    language: str = "en"


@dataclass
class Thread:
    post: Post
    comments: dict[str, Comment] = field(default_factory=dict)

    def parent_text(self, parent_id: str | None) -> str:
        return self.post.text if parent_id is None else self.comments[parent_id].text


@dataclass
class Draft:
    """A comment someone is trying to post, before moderation."""

    author: str
    text: str
    parent_id: str | None


class Evasion(StrEnum):
    NONE = "none"
    SUSPECTED = "suspected"  # looks deliberately disguised, but could be innocent
    CLEAR = "clear"  # unambiguous attempt to sneak rudeness or spam past the filter


class Severity(StrEnum):
    MILD = "mild"  # rewording could fix it
    SEVERE = "severe"  # threats, slurs, harassment: nothing to reword


@dataclass
class Decision:
    category: Category
    action: Action
    stage: str  # "lexical" or "llm"
    reason: str
    language: str = "en"  # language the author wrote in
    pivot_text: str = ""  # deobfuscated English text that moderation actually judged
    evasion: Evasion = Evasion.NONE
    severity: Severity = Severity.MILD
    target_id: str | None = None  # comment merged into, or reacted to (None = the post)
    emoji: str | None = None  # the reaction; for a returned comment, the one offered instead
    rewrite: str | None = None
    cost_usd: float = 0.0
    latency_s: float = 0.0


@dataclass
class UserRecord:
    """Filter-evasion history. Flags are visible to the user and wear off."""

    strikes: float = 0.0  # CLEAR evasion = 1, SUSPECTED = 0.5
    clean_streak: int = 0  # consecutive comments posted without trouble since the last strike
    spam_count: int = 0

    @property
    def flagged(self) -> bool:
        return self.strikes >= 1.0

    @property
    def heaven_banned(self) -> bool:
        # Two spam verdicts, so a single false positive cannot silently ban a human.
        return self.spam_count >= 2


def action_for(category: Category, emoji: str | None, evasion: Evasion, severity: Severity) -> Action:
    # Rude humans get to rephrase, unless they severely offended AND deliberately hid it.
    if category is Category.RUDE and severity is Severity.SEVERE and evasion is Evasion.CLEAR:
        return Action.BLOCK
    if category is Category.OK:
        return Action.POST
    if category is Category.DUPLICATE:
        return Action.MERGE
    if category is Category.CONTENTLESS:
        return Action.REACT if emoji else Action.BLOCK
    if category is Category.SPAM:
        return Action.HEAVEN
    if category is Category.RUDE:
        return Action.RETURN
    raise ValueError(category)
