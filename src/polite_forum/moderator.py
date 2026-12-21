"""The moderation pipeline: lexical fast paths first, then linked pages are fetched, cached and
judged, then one small-LLM call classifies the comment; rude comments get a checked rewrite."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from polite_forum import lexical, links, prompts
from polite_forum.llm import LLM, Usage
from polite_forum.models import (
    Action, Category, Decision, Draft, Evasion, Settings, Severity, Thread, UserRecord, action_for,
)


class Moderator:
    def __init__(self, model: str, escalation_model: str | None = None, settings: Settings | None = None,
                 link_cache: links.LinkCache | None = None, link_fixer: links.LinkFixer | None = None):
        self.settings = settings or Settings()
        self.link_cache = link_cache
        self.link_fixer = link_fixer
        self.llm = LLM(model)
        # Users flagged for filter evasion are judged by a stronger model, told to look harder.
        self.escalation = LLM(escalation_model) if escalation_model else self.llm

    def moderate(self, thread: Thread, draft: Draft, record: UserRecord) -> Decision:
        t0 = time.time()
        usage = Usage()

        def done(d: Decision) -> Decision:
            return replace(d, cost_usd=usage.est_paid_cost_usd, latency_s=time.time() - t0)

        def lex(category: Category, reason: str, **kw) -> Decision:
            emoji = kw.get("emoji")
            act = action_for(category, emoji, kw.get("evasion", Evasion.NONE), Severity.MILD)
            return done(Decision(category, act, "lexical", reason, **kw))

        if record.heaven_banned(self.settings):
            return lex(Category.SPAM, "account is heaven-banned", pivot_text=draft.text)

        deob = lexical.deobfuscate(draft.text)
        found = lexical.emoji_only(deob.text)
        if found is not None:
            emoji = lexical.reaction_for(found)
            return lex(Category.CONTENTLESS, f"emoji only: {''.join(found)}", target_id=draft.parent_id,
                       emoji=emoji, language="und", pivot_text=deob.text)

        language, pivot = "en", deob.text
        if not lexical.looks_english(deob.text):
            out, u = self.llm.json(prompts.TO_ENGLISH_SYSTEM, deob.text, prompts.TO_ENGLISH_SCHEMA, "to_english")
            usage += u
            language, pivot = out["language"], out["english"]

        norm = lexical.normalize(pivot)
        if not deob.notes:
            if norm in lexical.STOCK_PHRASES:
                return lex(Category.CONTENTLESS, f"stock phrase '{norm}'", target_id=draft.parent_id,
                           emoji=lexical.STOCK_PHRASES[norm], language=language, pivot_text=pivot)
            if norm in lexical.NOISE_PHRASES:
                return lex(Category.CONTENTLESS, f"noise phrase '{norm}'", language=language, pivot_text=pivot)

        spam_hits = lexical.spam_signals(pivot)
        if self.settings.check_links:
            # Every link gets checked, so a link by itself is no evidence of anything.
            spam_hits = [h for h in spam_hits if not h.startswith("link: ")]
        if len(spam_hits) >= self.settings.lexical_spam_min_hits:
            return lex(Category.SPAM, "spam patterns: " + "; ".join(spam_hits), language=language, pivot_text=pivot,
                       evasion=Evasion.CLEAR if deob.watch_hits else Evasion.NONE)

        visible = {cid: c.pivot for cid, c in thread.comments.items() if not c.heaven}
        copy_of = lexical.near_copy(pivot, visible)
        if copy_of and not deob.notes:
            return lex(Category.DUPLICATE, f"near-verbatim copy of {copy_of}", target_id=copy_of,
                       language=language, pivot_text=pivot)

        verdicts: list[links.LinkVerdict] = []
        urls = links.extract_urls(draft.text)
        if urls and self.settings.check_links:
            assert self.link_cache is not None, "check_links is on but the moderator has no link cache"
            with ThreadPoolExecutor(max_workers=4) as pool:
                for v, u in pool.map(lambda url: self.check_link(thread, draft, url), urls):
                    verdicts.append(v)
                    usage += u

        # Dead or off-topic links are handled after classification (returned to the author); the
        # classifier judges the words alone, so a human's dead link is never mistaken for spam.
        hidden = [v.url for v in verdicts if v.kind in ("unreachable", "off_topic")]
        judged_draft, judged_pivot = draft, pivot
        if hidden:
            judged_draft = replace(draft, text=mask_urls(draft.text, hidden))
            judged_pivot = mask_urls(pivot, hidden)
        evidence = [v.evidence() for v in verdicts if v.kind in ("relevant", "fixed", "advertising")]

        candidates = [thread.comments[cid] for cid in lexical.similar(pivot, visible)]
        flagged = record.flagged(self.settings)
        llm = self.escalation if flagged else self.llm
        out, u = llm.json(
            prompts.CLASSIFY_SYSTEM,
            prompts.classify_user(thread, judged_draft, judged_pivot, candidates, deob.notes, spam_hits, record,
                                  flagged, evidence),
            prompts.classify_schema([c.id for c in candidates]),
            "verdict",
        )
        usage += u

        category = Category(out["category"])
        evasion = Evasion(out["evasion"]) if category in (Category.RUDE, Category.SPAM) else Evasion.NONE
        severity = Severity(out["severity"])
        reason = out["reason"]
        if language == "en":
            language = out["language"]
        emoji = None if out["emoji"] == "none" else out["emoji"]
        target = None
        if category is Category.DUPLICATE:
            if out["duplicate_of"] == "none":
                # Inconsistent model output; posting is the safe side. Visible in the reason and log.
                category, reason = Category.OK, f"[model said duplicate but named no comment; posted] {reason}"
            else:
                target = out["duplicate_of"]
        if category in (Category.CONTENTLESS, Category.RUDE):
            target = draft.parent_id  # where the reaction goes (for rude: if the author picks the emoji instead)
        if deob.notes and evasion is Evasion.NONE and category in (Category.RUDE, Category.SPAM):
            evasion = Evasion.SUSPECTED

        bad = [v for v in verdicts if not v.ok]
        rewrite = None
        if category is Category.OK and bad:
            # A fine comment with a link that failed its check. Off-topic links: offer it back without
            # them. Broken links that couldn't be repaired: the author has to fix them.
            category = Category.BAD_LINK
            reason = "; ".join(v.evidence() for v in bad)
            if all(v.kind != "unreachable" for v in bad):
                rewrite = strip_urls(draft.text, [v.url for v in bad]) or None

        action = action_for(category, emoji, evasion, severity)
        if action is Action.RETURN and category is Category.RUDE:
            # The suggestion is itself checked by the classifier; one retry with feedback, else no suggestion.
            why = reason
            for _ in range(2):
                rw, u = self.llm.json(prompts.REWRITE_SYSTEM, prompts.rewrite_user(thread, draft, deob.text, why),
                                      prompts.REWRITE_SCHEMA, "rewrite")
                usage += u
                emoji = None if rw["emoji"] == "none" else rw["emoji"]
                if not (rw["substance_remains"] and rw["rewrite"].strip()):
                    break
                check, u = self.llm.json(
                    prompts.CLASSIFY_SYSTEM,
                    prompts.classify_user(thread, Draft(draft.author, rw["rewrite"], draft.parent_id), rw["rewrite"],
                                          [], [], [], UserRecord(), False),
                    prompts.classify_schema([]), "verdict")
                usage += u
                if check["category"] != Category.RUDE:
                    rewrite = strip_urls(rw["rewrite"], [v.url for v in bad])
                    break
                why = f"{reason}\nA previous suggestion, {rw['rewrite']!r}, was still unkind: {check['reason']}"

        return done(Decision(category, action, "llm", reason, language=language, pivot_text=pivot,
                             evasion=evasion, severity=severity, target_id=target, emoji=emoji, rewrite=rewrite,
                             links={v.url: v.snapshot_id for v in verdicts if v.ok},
                             link_notes=[v.evidence() for v in verdicts]))

    def _judge_link(self, thread: Thread, draft: Draft, url: str, snap: links.Snapshot) -> tuple[dict, Usage]:
        return self.llm.json(
            prompts.LINK_SYSTEM,
            prompts.link_user(thread, draft, url, snap.final_url, snap.title, snap.text[: links.EXCERPT_CHARS]),
            prompts.LINK_SCHEMA, "link")

    def check_link(self, thread: Thread, draft: Draft, url: str) -> tuple[links.LinkVerdict, Usage]:
        try:
            snap = self.link_cache.snapshot(url)
        except links.LinkError as e:
            return self.repair_link(thread, draft, url, e)
        out, u = self._judge_link(thread, draft, url, snap)
        return links.LinkVerdict(url, out["kind"] == "relevant", out["kind"], out["reason"], snap.id, snap.title), u

    def repair_link(self, thread: Thread, draft: Draft, url: str, error: links.LinkError,
                    max_judged: int = 2) -> tuple[links.LinkVerdict, Usage]:
        """Try to find the page a broken link meant. A repair counts only if it passes the relevance check."""
        usage, judged = Usage(), 0
        for candidate, how in (self.link_fixer.candidates(url) if self.link_fixer else []):
            try:
                snap = self.link_cache.snapshot(candidate)
            except links.LinkError:
                continue
            out, u = self._judge_link(thread, draft, candidate, snap)
            usage += u
            if out["kind"] == "relevant":
                self.link_cache.alias(url, snap.id)
                return links.LinkVerdict(url, True, "fixed", f"the link was broken ({error}); we {how}: {candidate}",
                                         snap.id, snap.title), usage
            judged += 1
            if judged >= max_judged:
                break
        return links.LinkVerdict(url, False, "unreachable", str(error)), usage

    def refresh_links(self, now=None) -> dict[str, str]:
        """Recheck every cached page that is due. Returns url -> outcome."""
        due = self.link_cache.due(self.settings.refresh_links_every_days, now)

        def judge(old, title, text):
            n = links.EXCERPT_CHARS
            out, _ = self.llm.json(prompts.REFRESH_SYSTEM, prompts.refresh_user(old.title, old.text[:n], old.fetched_at, title, text[:n]),
                                   prompts.REFRESH_SCHEMA, "refresh")
            return out["outcome"], out["reason"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(zip(due, pool.map(lambda u: self.link_cache.refresh(u, judge, now), due)))

    def translate(self, text: str, target_language: str) -> tuple[str, Usage]:
        out, u = self.llm.json(prompts.TRANSLATE_SYSTEM, f"Target language: {target_language}\n\n<text>{text}</text>",
                               prompts.TRANSLATE_SCHEMA, "translation")
        return out["translation"], u


def strip_urls(text: str, urls: list[str]) -> str:
    for url in urls:
        text = text.replace(url, "").replace(url.removeprefix("https://"), "")
    text = re.sub(r"[ \t]+", " ", text).strip()
    return re.sub(r"(\s*[:\-]|\s+(?:at|here|see|via))+\s*$", "", text, flags=re.I).strip()


def mask_urls(text: str, urls: list[str]) -> str:
    for url in urls:
        text = text.replace(url, "[link]").replace(url.removeprefix("https://"), "[link]")
    return text
