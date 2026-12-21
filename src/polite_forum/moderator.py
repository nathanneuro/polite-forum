"""The moderation pipeline: lexical fast paths first, one small-LLM call for the rest,
a second call only to suggest a rewrite for rude comments."""

import time
from dataclasses import replace

from polite_forum import lexical, prompts
from polite_forum.llm import LLM, Usage
from polite_forum.models import (
    Action, Category, Decision, Draft, Evasion, Severity, Thread, UserRecord, action_for,
)

LEXICAL_SPAM_MIN_HITS = 3  # fewer hits go to the LLM as hints (a human may link their own blog)


class Moderator:
    def __init__(self, model: str, escalation_model: str | None = None):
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

        if record.heaven_banned:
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
        if len(spam_hits) >= LEXICAL_SPAM_MIN_HITS:
            return lex(Category.SPAM, "spam patterns: " + "; ".join(spam_hits), language=language, pivot_text=pivot,
                       evasion=Evasion.CLEAR if deob.watch_hits else Evasion.NONE)

        visible = {cid: c.pivot for cid, c in thread.comments.items() if not c.heaven}
        copy_of = lexical.near_copy(pivot, visible)
        if copy_of and not deob.notes:
            return lex(Category.DUPLICATE, f"near-verbatim copy of {copy_of}", target_id=copy_of,
                       language=language, pivot_text=pivot)

        candidates = [thread.comments[cid] for cid in lexical.similar(pivot, visible)]
        llm = self.escalation if record.flagged else self.llm
        out, u = llm.json(
            prompts.CLASSIFY_SYSTEM,
            prompts.classify_user(thread, draft, pivot, candidates, deob.notes, spam_hits, record),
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

        action = action_for(category, emoji, evasion, severity)
        rewrite = None
        if action is Action.RETURN:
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
                                          [], [], [], UserRecord()),
                    prompts.classify_schema([]), "verdict")
                usage += u
                if check["category"] != Category.RUDE:
                    rewrite = rw["rewrite"]
                    break
                why = f"{reason}\nA previous suggestion, {rw['rewrite']!r}, was still unkind: {check['reason']}"

        return done(Decision(category, action, "llm", reason, language=language, pivot_text=pivot,
                             evasion=evasion, severity=severity, target_id=target, emoji=emoji, rewrite=rewrite))

    def translate(self, text: str, target_language: str) -> tuple[str, Usage]:
        out, u = self.llm.json(prompts.TRANSLATE_SYSTEM, f"Target language: {target_language}\n\n<text>{text}</text>",
                               prompts.TRANSLATE_SCHEMA, "translation")
        return out["translation"], u
