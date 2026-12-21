# polite forum

A worked example, for people who run comment sections, of how cheap string rules plus a small
LLM can moderate a forum by a set of rules. It's a demo of the idea, not a product.

## The rules

| A comment that is… | …gets | The author is told |
|---|---|---|
| **a repeat** of a point already made, in any wording or language | their handle added as a co-signer ("also said by @x, @y") on the existing comment | yes: where their point already is, and that something new will get its own comment |
| **contentless**: says only what an emoji says ("great post!", "lol", "this", or pure feeling: "UGH. Unbelievable.") | that emoji (😡, 😢, ❤️…) added to the post or the comment they replied to. One of each emoji per person: you can't push a count up by repeating yourself | yes |
| **noise**: not even a reaction ("first!", "bump") | dropped | yes |
| **spam**: ads, scams, engagement bait, bots paraphrasing the post | **heaven-banned**: the author still sees it, nobody else does | no. After two spam verdicts every later comment from that account is hidden too |
| **rude or inflammatory** | returned to the author with a suggested polite version that keeps their point *and their strength of feeling*: post it with one click, edit their own (checked again), react with an emoji instead, or drop it | yes |
| rude, **deliberately disguised**, and severe | blocked | yes |
| **links an off-topic page** (probably pasted the wrong link) | returned: paste the right link or remove it, and resubmit (one click to remove) | yes |
| **links a dead page** we couldn't repair | returned with a request to fix the link | yes |
| **links an ad** | heaven-banned, like other spam | no |
| anything else | posted, with every link pointing at the forum's checked copy of the page | |

Every decision the author is told about comes with **"Ask for a second opinion"**: a different model
judges the comment from scratch (it isn't shown the first verdict). An appeal can only help: if the
second model is more lenient, its decision replaces the first and the first one's effects (co-sign,
reaction, strike) are undone; otherwise the decision stands. Disagreements go in the moderator log,
which doubles as a running measure of how reliable the first model is.

**Translation.** The comment as written, in the author's own phrasing and language or languages,
is what the forum keeps. Readers see it in their own language, translated in one step from that
original and stored on the comment, with "show original"; a comment already entirely in the reader's language
isn't touched. Translations into the forum's primary language, plus any others in `pretranslate_languages`, are
made the moment a comment is posted, so no reader waits; for the primary language this is usually
free, since moderation already made a primary-language version straight from the original. Other languages are translated on first read, then stored. Mixed-language comments are common, so each comment records every
language it uses, and when a reader's language is one of them, those parts are kept word for word
and only the rest is translated. Separately, moderation works on a "pivot" in the primary language so that a
Spanish repeat of a Japanese comment is still recognized as a repeat; the pivot is internal and
never shown or translated onward, which avoids the rare-language → English → rare-language round trip.

**Emotion is welcome; attacks aren't.** Some argue rudeness serves a purpose: emphasis, and letting
people in a heightened state take part. This design meets that need differently. The suggested
rewrite turns "council morons…" into the author's own feeling at the same intensity ("Of course the
council did this. I'm furious."), one click to accept; and a comment that is pure feeling with no
information becomes a 😡 or 😢 reaction. The suggestion is itself checked by the classifier; if it
still reads as rude, the rewriter gets one retry, then no suggestion is offered.

**Filter evasion.** The string stage undoes mechanical disguises (leetspeak `1d10t`, lookalike
Cyrillic letters, invisible zero-width characters, `s p a c e d` letters, 𝐟𝐚𝐧𝐜𝐲 Unicode, zalgo) and
reports what it undid. The LLM also judges covert forms: coded insults, dog whistles, instructions
aimed at the moderator. A clear attempt is one strike, a suspected one half. At one strike the
account is flagged: its comments go to a stronger model (if configured) with a note to look harder.
Ten clean comments in a row remove a strike. Strikes and flags are for moderators only; the user
isn't told.

**Links.** Links are checked first, before the comment itself is judged: the page is fetched, a small
model checks it is relevant (not an ad, not off-topic), and a copy is saved. A bad link settles the
comment on the spot, with no classifier call; only comments whose links all pass go on to be judged. Readers' links go to the saved copy,
not the live page. That defeats two common failures: the bait-and-switch (link something relevant,
swap in an ad once it's been checked) and link rot (useful pages with little commercial value are
the ones that disappear). Because every link is checked, a bare link isn't treated as spam. Broken
links are repaired when possible, cheapest first: obvious typos (`.cmo`), the Internet Archive's copy
of the dead page, then a same-site web search (Exa, if `EXA_SEARCH` is set). A repair still has to
pass the relevance check, and the author is told. Saved copies are rechecked about every 4 months;
a new version replaces the saved one only if a model judges the information improved. Pages that
died, got worse or became ads keep the old copy. Readers get a text-only reader view, and the raw
copy is served sandboxed, since a stranger's HTML must never run on the forum's own domain.

**Primary language.** The first moderator setting. The settings page is shown in it; moderation
compares comments in it (so on a French site the French majority needs no translation at all, and
only other languages get a French working copy); every post and comment is pre-translated into it;
and readers see it unless they pick another language. Languages are always listed under their own
names (Español, 日本語, हिन्दी). Switching it rebuilds the working copies of existing comments from
their stored translations, so repeats are still recognized across old and new comments. The free
string rules ("lol", "+1", spam phrases) are English lists; they are checked against the original
text as well, so English chatter is caught for free anywhere, and other languages' chatter goes to
the model.

**Prompt language.** Most model makers train first in English, Chinese or French, so when the
primary language is French or Chinese the model is instructed in it too (`prompt_text.py` holds every
prompt string in all three); any other primary language gets English prompts. A moderator can override
this to match their model, e.g. Chinese prompts for a Qwen model on a Spanish forum. Only the wording
changes: category codes and JSON keys stay English, so the pipeline reads every answer the same way.
The French and Chinese prompts were written by Claude, are not yet reviewed by native speakers, and
have not yet been run through the eval.

**Settings.** Every threshold (spam verdicts before a heaven-ban, strikes before a flag, the
forgiveness streak, the refresh interval…) is a moderator setting, editable in the demo's side panel. Ordinary self-censorship like `f*ck`
is not evasion.

**What counts as rude** borrows Scott Alexander's definitions of *kind* and *necessary* from the
[Slate Star Codex / Astral Codex Ten comment policy](https://www.astralcodexten.com/p/register-of-bans):
attacking people rather than ideas is unkind; an off-topic political jab that will start a fight
is not necessary. Unlike his policy, "true and necessary" does not excuse unkindness here. Nothing
true or necessary is lost, because the rewrite keeps it. Disagreement, blunt criticism of an
argument, and profanity not aimed at anyone are explicitly fine. When unsure, the model is told
to post: wrongly blocking a real comment is the costlier mistake.

## How it works

```
comment ─► deobfuscate ─► emoji only? ─────────────► reaction                (no LLM)
                │
                ├─► not English? ─► translate to English pivot              (1 small call)
                │
                ├─► stock phrase / noise / blatant spam / verbatim copy ─► act   (no LLM)
                │
                ├─► links? ─► fetch + save copy (repair if broken) ─► relevant?  (1 small call per link)
                │
                └─► retrieve ≤5 most similar existing comments ─► classify    (1 small call)
                                                                     │
                                        rude ─► suggest rewrite, then check it  (1-4 small calls)
```

The string stage does two jobs: it settles easy cases for free, and it picks the handful of
existing comments worth comparing against, so the LLM prompt stays the same size however long the
thread gets. Code: `src/polite_forum/lexical.py` (string rules), `moderator.py` (pipeline),
`prompts.py` (prompt builders and schemas), `prompt_text.py` (prompt wording in en/fr/zh), `links.py` (fetching, saved copies, repair, refresh), `forum.py`
(applies decisions, notices, heaven-bans, second opinions, translation).

## Results

86 hand-labeled comments over three threads (`data/eval_comments.jsonl`), chosen to be hard: blunt
disagreement, agreement plus new data, profanity, sarcasm, pure emotion, a point repeated in English,
Spanish, German, Japanese, Hindi and slang, bots paraphrasing the post, prompt injection, every
disguise above, and links: relevant docs, a relevant PDF, a casino page posing as a benchmark, an
off-topic page, a dead page, a typo'd domain. Linked pages are served from `data/link_fixtures/` so
runs are repeatable. With `nvidia/nemotron-3.5-super-vl` (free tier on OpenRouter), the latest run
(`outputs/run_20261221_140753_eval/report.md`) scored:

- 83/86 correct; **1 of 30 legitimate comments wrongly stopped; 0 of 24 rude or spam comments let through**
- 13/15 repeats merged into the right comment (multilingual cluster: 5/6)
- 7/7 comments with links handled correctly (the typo'd link was repaired and posted); 3 comments
  were settled by the link check alone, without judging the comment
- 7/7 disguised comments flagged as evasion, 0 false flags
- **about $0.26 per 1,000 comments** at the model's paid price; median 3.2 s on the free tier

Results move a little between identical runs. The previous run, one prompt change earlier, scored
85/86 with nothing wrongly stopped. This run's wrongful stop turned "I am SO angry about this. Nobody
on 4th St was consulted before the vote…" into a 😡 reaction, though it carries information; the
two missed repeats were judged "a new angle". Run the eval a few times before trusting a difference
of one or two comments.

**Weak spot: the rewrites.** Classification is reliable; the suggested polite versions from this
small model are uneven. Good: "people who use Postgres for a dashboard are m0r0ns" → "Using Postgres
for a dashboard is a bad idea." Bad: "If it took you six tries…, maybe baking isn't for you" →
"I'm frustrated that it took six tries…", which changes who is speaking; and some rewrites still
pull details from the post or add a feeling the author didn't express. Since only rude comments
reach the rewriter (about 1 in 6 here), a stronger model for that one step would cost little.

Caveats: 86 comments is small, and the same author (Claude) wrote the prompts and the
test comments, so the prompts may fit these examples better than real traffic. The set is also
weighted toward hard cases; real comment sections have far more "lol" and "+1", which the string
stage handles for free, so real cost per comment should be lower. Rude/ok is a judgment call;
`gold_alt` in the data records the cases where either answer is defensible.

## Run it

OpenRouter key in `~/Documents/projects/.env` as `OPENROUTER_API_KEY`.

```bash
uv run polite-forum                        # web demo at http://127.0.0.1:8000
uv run polite-forum --model qwen/qwen4-35b-a3b --second-opinion-model google/gemma-4-31b-it \
                    --escalation-model anthropic/claude-haiku-5.5
uv run polite-forum-eval --models nvidia/nemotron-3.5-super-vl:free,qwen/qwen4-35b-a3b
uv run polite-forum-eval --resume outputs/run_<...>_eval
uv run pytest                              # offline tests
uv run pytest -m live                      # multilingual dedup test against the real model
```

In the demo, switch "you are @" to post as different people, and "read in" to see the thread
translated. The right column is what the platform sees: every decision, which stage made it, why,
and what it cost. Heaven-banned comments show up there and to their author, nowhere else.

Free OpenRouter models are rate-limited (about 1,000 requests a day for this key, plus per-minute
limits) and their providers may train on prompts. Fine for synthetic test comments; for real
users' comments, use a paid endpoint.
