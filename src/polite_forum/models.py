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
    BAD_LINK = "bad_link"  # otherwise fine, but a link failed its check (never output by the classifier)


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
    # Every language the comment uses, main one first. The original text is what is stored and
    # shown; readers' translations are made from it directly, never via the English pivot.
    languages: list[str] = field(default_factory=lambda: ["en"])
    pivot: str = ""  # in the primary language, deobfuscated: used only inside moderation, never shown
    translations: dict[str, str] = field(default_factory=dict)  # language -> translation of the original text
    heaven: bool = False  # visible only to its author
    links: dict[str, str] = field(default_factory=dict)  # url -> snapshot id readers are sent to
    cosigners: list[str] = field(default_factory=list)
    reactions: dict[str, set[str]] = field(default_factory=dict)  # emoji -> who reacted (one each per person)


@dataclass
class Post:
    id: str
    author: str
    title: str
    text: str
    reactions: dict[str, set[str]] = field(default_factory=dict)  # emoji -> who reacted (one each per person)
    languages: list[str] = field(default_factory=lambda: ["en"])
    translations: dict[str, str] = field(default_factory=dict)  # language -> translation of the text
    title_translations: dict[str, str] = field(default_factory=dict)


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
    languages: list[str] = field(default_factory=lambda: ["en"])  # every language the author wrote in
    pivot_text: str = ""  # deobfuscated text, in the primary language, that moderation actually judged
    pivot_is_translation: bool = False  # pivot is a primary-language translation of the original as written
    evasion: Evasion = Evasion.NONE
    severity: Severity = Severity.MILD
    target_id: str | None = None  # comment merged into, or reacted to (None = the post)
    emoji: str | None = None  # the reaction; for a returned comment, the one offered instead
    rewrite: str | None = None
    links: dict[str, str] = field(default_factory=dict)  # checked links: url -> snapshot id
    link_notes: list[str] = field(default_factory=list)  # every link verdict, for the log
    cost_usd: float = 0.0
    latency_s: float = 0.0


@dataclass
class Settings:
    """Thresholds a forum's moderators set on their settings page. These are the defaults."""

    # The forum's main language: the settings page is shown in it, moderation compares comments in it,
    # every post and comment is pre-translated into it, and readers see it unless they pick another.
    primary_language: str = "en"
    # The language the model is prompted in. Model makers mostly train for English, Chinese or French
    # first, so "auto" uses the primary language if it is one of those, else English. Set it to match
    # your model if it was trained mainly in one of them.
    prompt_language: str = "auto"
    heaven_ban_after_spam: int = 2  # spam verdicts before every later comment is hidden too
    flag_at_strikes: float = 1.0  # evasion strikes before an account is flagged (mods see it, users don't)
    suspected_evasion_strike: float = 0.5  # a CLEAR evasion is 1 strike
    forgive_after_clean: int = 10  # comments posted cleanly in a row that remove one strike
    lexical_spam_min_hits: int = 3  # spam patterns needed to skip the LLM (fewer go to it as hints)
    check_links: bool = True  # fetch, judge and cache linked pages before a comment is shown
    max_link_bytes: int = 5_000_000
    # Languages, besides the primary one, that every new comment is translated into as soon as it is
    # posted, so no reader waits. Other languages are translated on first read, then stored.
    pretranslate_languages: list[str] = field(default_factory=list)
    refresh_links_every_days: int = 122  # recheck cached pages about every 4 months; keep a new version only if better


@dataclass
class UserRecord:
    """What moderators know about an account. Never shown to the account's owner."""

    strikes: float = 0.0
    clean_streak: int = 0  # consecutive comments posted without trouble since the last strike
    spam_count: int = 0

    def flagged(self, s: Settings) -> bool:
        return self.strikes >= s.flag_at_strikes

    def heaven_banned(self, s: Settings) -> bool:
        return self.spam_count >= s.heaven_ban_after_spam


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
    if category in (Category.RUDE, Category.BAD_LINK):
        return Action.RETURN
    raise ValueError(category)


# What each setting means, in English; the settings page shows these in the primary language.
SETTING_LABELS = {
    "primary_language": "Primary language of the forum",
    "prompt_language": "Language the moderation model is instructed in",
    "ui_auto": "automatic",
    "heaven_ban_after_spam": "Spam verdicts before an account is silently hidden (heaven-banned)",
    "flag_at_strikes": "Filter-evasion strikes before an account is flagged for closer review",
    "suspected_evasion_strike": "Strikes for a suspected (not certain) evasion attempt",
    "forgive_after_clean": "Comments posted cleanly in a row that remove one strike",
    "lexical_spam_min_hits": "Spam phrases needed to block without asking the model",
    "check_links": "Check, and save a copy of, every linked page before showing a comment",
    "max_link_bytes": "Largest linked page to fetch, in bytes",
    "pretranslate_languages": "Also translate every new comment into these languages right away",
    "refresh_links_every_days": "Days between rechecks of saved pages",
    "ui_title": "Moderator settings",
    "ui_save": "Save",
    "ui_recheck": "Recheck due links now",
}
