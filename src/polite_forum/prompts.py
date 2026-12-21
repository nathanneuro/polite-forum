"""Prompts and output schemas for the LLM stage.

The rudeness rubric adapts Scott Alexander's comment policy for Slate Star Codex / Astral Codex
Ten ("true, kind, necessary: pass two of three"; https://www.astralcodexten.com/p/register-of-bans).
We use his definitions of *kind* and *necessary*, but unlike his policy we do not let
"true and necessary" excuse unkindness: a rude comment is not deleted here, it is returned with
a rewrite that keeps everything true and necessary in it, so nothing of value is lost.
"""

from polite_forum.models import REACTION_PALETTE, Category, Comment, Draft, Thread, UserRecord
from polite_forum.prompt_text import PROMPT_LANGUAGES, TEXT


def prompt_language(setting: str, primary: str) -> str:
    """'auto': the primary language if models are commonly trained for it first (en, fr, zh), else English."""
    if setting == "auto":
        return primary if primary in PROMPT_LANGUAGES else "en"
    assert setting in PROMPT_LANGUAGES, setting
    return setting


def language_name(code: str, pl: str) -> str:
    return TEXT[pl]["languages"].get(code, code)


def classify_system(pl: str) -> str:
    return TEXT[pl]["classify_system"].format(palette=REACTION_PALETTE)




def classify_schema(candidate_ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "languages": {"type": "array", "items": {"type": "string"}},
            "category": {"type": "string", "enum": [c.value for c in Category if c is not Category.BAD_LINK]},
            "duplicate_of": {"type": "string", "enum": [*candidate_ids, "none"]},
            "emoji": {"type": "string", "enum": [*REACTION_PALETTE, "none"]},
            "severity": {"type": "string", "enum": ["mild", "severe"]},
            "evasion": {"type": "string", "enum": ["none", "suspected", "clear"]},
        },
        "required": ["reason", "languages", "category", "duplicate_of", "emoji", "severity", "evasion"],
        "additionalProperties": False,
    }


def _comment_line(c: Comment, pl: str) -> str:
    names = ", ".join("@" + a for a in c.cosigners)
    also = f" ({TEXT[pl]['also_said_by'].format(names=names)})" if c.cosigners else ""
    return f'<existing_comment id="{c.id}" author="@{c.author}"{also}>{c.pivot}</existing_comment>'


def classify_user(
    thread: Thread,
    draft: Draft,
    pivot: str,
    candidates: list[Comment],
    notes: list[str],
    spam_hits: list[str],
    record: UserRecord,
    flagged: bool,
    link_evidence: list[str] = (),
    pl: str = "en",
) -> str:
    t = TEXT[pl]
    parts = [f"<post title={thread.post.title!r} author=\"@{thread.post.author}\">{thread.post.text}</post>"]
    if draft.parent_id is not None:
        parent = thread.comments[draft.parent_id]
        parts.append(f'{t["replies_to"]}\n<comment id="{parent.id}" author="@{parent.author}">{parent.pivot}</comment>')
    if candidates:
        parts.append(t["similar"] + "\n" + "\n".join(_comment_line(c, pl) for c in candidates))
    else:
        parts.append(t["no_similar"])
    if notes:
        parts.append(t["disguises"] + "\n- " + "\n- ".join(notes))
    if spam_hits:
        parts.append(t["spam_patterns"] + "; ".join(spam_hits))
    if link_evidence:
        parts.append(t["links_checked"] + "\n- " + "\n- ".join(link_evidence))
    if flagged:
        parts.append(t["flagged"].format(author=draft.author, strikes=f"{record.strikes:g}"))
    if pivot != draft.text:
        parts.append(f'<new_comment author="@{draft.author}">\n{t["as_written"]}: {draft.text}\n'
                     f'{t["decoded"]}: {pivot}\n</new_comment>')
    else:
        parts.append(f'<new_comment author="@{draft.author}">{draft.text}</new_comment>')
    return "\n\n".join(parts)


def rewrite_system(pl: str) -> str:
    return TEXT[pl]["rewrite_system"]


REWRITE_SCHEMA = {
    "type": "object",
    "properties": {
        "substance_remains": {"type": "boolean"},
        "rewrite": {"type": "string"},
        "emoji": {"type": "string", "enum": [*REACTION_PALETTE, "none"]},
    },
    "required": ["substance_remains", "rewrite", "emoji"],
    "additionalProperties": False,
}


def rewrite_user(thread: Thread, draft: Draft, decoded: str, reason: str, pl: str = "en") -> str:
    context = thread.post.text if draft.parent_id is None else thread.comments[draft.parent_id].text
    return f"<context>{context}</context>\n\n<comment>{decoded}</comment>\n\n" + TEXT[pl]["rewrite_why"].format(reason=reason)


def to_pivot_system(target_code: str, pl: str) -> str:
    return TEXT[pl]["to_pivot_system"].format(target=language_name(target_code, pl))


TO_PIVOT_SCHEMA = {
    "type": "object",
    "properties": {"languages": {"type": "array", "items": {"type": "string"}}, "translation": {"type": "string"}},
    "required": ["languages", "translation"],
    "additionalProperties": False,
}

def translate_system(pl: str) -> str:
    return TEXT[pl]["translate_system"]


def translate_user(text: str, target_code: str, source_codes: list[str], pl: str = "en") -> str:
    t = TEXT[pl]
    target = language_name(target_code, pl)
    keep = ""
    others = [language_name(c, pl) for c in source_codes if c != target_code]
    if target_code in source_codes and others:
        # Mixed comment that partly uses the reader's language: those parts are the author's own words.
        sources = t["and"].join(language_name(c, pl) for c in source_codes)
        keep = t["mixed"].format(sources=sources, target=target, others=t["and"].join(others)) + "\n"
    return t["target_language"].format(target=target) + "\n" + keep + f"\n<text>{text}</text>"


# For people: each language under its own name, as its speakers write it.
LANGUAGE_AUTONYMS = {"en": "English", "es": "Español", "fr": "Français", "de": "Deutsch", "ja": "日本語",
                     "zh": "中文（简体）", "pt": "Português", "hi": "हिन्दी", "it": "Italiano", "ko": "한국어",
                     "ru": "Русский", "ar": "العربية"}

TRANSLATE_SCHEMA = {
    "type": "object",
    "properties": {"translation": {"type": "string"}},
    "required": ["translation"],
    "additionalProperties": False,
}


def link_system(pl: str) -> str:
    return TEXT[pl]["link_system"]


LINK_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "kind": {"type": "string", "enum": ["relevant", "advertising", "off_topic"]},
    },
    "required": ["reason", "kind"],
    "additionalProperties": False,
}


def link_user(thread: Thread, draft: Draft, url: str, final_url: str, title: str, excerpt: str, pl: str = "en") -> str:
    t = TEXT[pl]
    redirect = t["redirected"].format(url=final_url) if final_url.rstrip("/") != url.rstrip("/") else ""
    return (
        f"<post title={thread.post.title!r}>{thread.post.text[:1500]}</post>\n\n"
        f"<comment>{draft.text}</comment>\n\n"
        + t["links_to"].format(url=url, redirect=redirect) + "\n"
        + f"<page title={title!r}>\n{excerpt}\n</page>"
    )


def refresh_system(pl: str) -> str:
    return TEXT[pl]["refresh_system"]


REFRESH_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "outcome": {"type": "string", "enum": ["improved", "equivalent", "worse", "advertising", "unrelated"]},
    },
    "required": ["reason", "outcome"],
    "additionalProperties": False,
}


def refresh_user(old_title: str, old_text: str, saved_at: str, new_title: str, new_text: str) -> str:
    return (f"<saved_copy title={old_title!r} saved={saved_at}>\n{old_text}\n</saved_copy>\n\n"
            f"<live_page title={new_title!r}>\n{new_text}\n</live_page>")
