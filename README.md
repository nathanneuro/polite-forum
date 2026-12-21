# polite forum

A worked example, for people who run comment sections, of how cheap string rules plus a small
LLM can moderate a forum by a set of rules. It's a demo of the idea, not a product.

## The rules

| A comment that is… | …gets | The author is told |
|---|---|---|
| **a repeat** of a point already made, in any wording or language | their handle added as a co-signer ("also said by @x, @y") on the existing comment | yes: where their point already is, and that something new will get its own comment |
| **contentless**: says only what an emoji says ("great post!", "lol", "this") | that emoji added to the post or the comment they replied to, or the count ticked up | yes |
| **noise**: not even a reaction ("first!", "bump") | dropped | yes |
| **spam**: ads, scams, engagement bait, bots paraphrasing the post | **heaven-banned**: the author still sees it, nobody else does | no. After two spam verdicts every later comment from that account is hidden too |
| **rude or inflammatory** | returned to the author with a suggested polite version: post the suggestion with one click, edit their own (which is checked again), or drop it | yes |
| rude, **deliberately disguised**, and severe | blocked | yes |
| anything else | posted | |

**Translation.** Every comment gets an English "pivot" when it's submitted; moderation compares
pivots, so a Spanish repeat of a Japanese comment is still a repeat. Readers see every post and
comment in their own language (translated on read, cached per text and language), with "show original".

**Filter evasion.** The string stage undoes mechanical disguises (leetspeak `1d10t`, lookalike
Cyrillic letters, invisible zero-width characters, `s p a c e d` letters, 𝐟𝐚𝐧𝐜𝐲 Unicode, zalgo) and
reports what it undid. The LLM also judges covert forms: coded insults, dog whistles, instructions
aimed at the moderator. A clear attempt is one strike, a suspected one half. At one strike the
account is flagged, **and told so**: its comments go to a stronger model (if configured) with a note
to look harder. Ten clean comments in a row remove a strike. Ordinary self-censorship like `f*ck`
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
                └─► retrieve ≤5 most similar existing comments ─► classify    (1 small call)
                                                                     │
                                        rude ─► suggest rewrite, then check it  (1-4 small calls)
```

The string stage does two jobs: it settles easy cases for free, and it picks the handful of
existing comments worth comparing against, so the LLM prompt stays the same size however long the
thread gets. Code: `src/polite_forum/lexical.py` (string rules), `moderator.py` (pipeline),
`prompts.py` (all prompts), `forum.py` (applies decisions, notices, heaven-bans, translation).

## Results

75 hand-labeled comments over three threads (`data/eval_comments.jsonl`), chosen to be hard: blunt
disagreement, agreement plus new data, profanity, sarcasm, a point repeated in English, Spanish,
German, Japanese and Hindi, bots paraphrasing the post, prompt injection, every disguise above.
With `nvidia/nemotron-3.5-super-vl` (free tier on OpenRouter), the first full run
(`outputs/run_20261221_132633_eval/report.md`) scored:

- 73/75 correct; **0 of 25 legitimate comments wrongly stopped; 0 of 23 rude or spam comments let through**
- 13/15 repeats merged into the right comment (the two misses were judged "a new angle")
- 7/7 disguised comments caught, 0 false evasion flags
- **about $0.21 per 1,000 comments** at the model's paid price; median 3.4 s on the free tier

Caveats, honestly: 75 comments is small, and the same author (Claude) wrote the prompts and the
test comments, so the prompts may fit these examples better than real traffic. The set is also
weighted toward hard cases; real comment sections have far more "lol" and "+1", which the string
stage handles for free, so real cost per comment should be lower. Rude/ok is a judgment call;
`gold_alt` in the data records the cases where either answer is defensible.

## Run it

OpenRouter key in `~/Documents/projects/.env` as `OPENROUTER_API_KEY`.

```bash
uv run polite-forum                        # web demo at http://127.0.0.1:8000
uv run polite-forum --model qwen/qwen4-35b-a3b --escalation-model anthropic/claude-haiku-5.5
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
