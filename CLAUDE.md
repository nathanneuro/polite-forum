# CLAUDE.md

Demo for platform people: lexical filters + small cheap LLMs moderating a comment section. Read
README.md first; it states the rules and the results.

## Layout
- `src/polite_forum/lexical.py`: deobfuscation, stock phrases, spam regexes, similarity retrieval. No network.
- `src/polite_forum/prompt_text.py`: every prompt string in English, French and Chinese (same keys; machine
  values like category codes stay English). `prompts.py` builds prompts from it, plus the JSON schemas.
- `src/polite_forum/prompts.py`: prompt builders and JSON schemas. The rubric adapts Scott Alexander's SSC/ACX
  definitions of kind/necessary; Nathan said to take his definitions as inspiration but NOT his consequences.
- `src/polite_forum/links.py`: link fetching (SSRF-guarded), saved copies, repair, scheduled refresh.
- `src/polite_forum/moderator.py`: the pipeline. `forum.py`: state, notices, heaven-bans, strikes, translation.
- `src/polite_forum/app.py` + `static/index.html`: FastAPI demo. `evaluate.py`: eval runner.
- `data/demo_threads.json`: seed threads. `data/eval_comments.jsonl`: labeled comments (gold, gold_alt,
  gold_target, gold_evasion, gloss = English translation used when the comment is part of later context).

## Decisions Nathan made (2026-12-21)
- Rude humans always get the chance to rephrase. Exception: severe AND clearly deliberate evasion -> blocked.
- Spam bots get no courtesy: silent heaven-ban. Claude added: account-level heaven-ban only after 2 spam
  verdicts, so one false positive can't silently ban a human; all heaven-bans are in the moderator log.
- Evasion flags are moderator-only information; users are not told. They wear off after 10 clean comments.
- All thresholds are moderator settings (a real forum would have a settings page); defaults are just defaults.
- Links: check before showing, serve the saved copy (anti bait-and-switch, anti link rot), bare links are
  not spam, repair broken links when possible (typo, Internet Archive, same-site search) else ask the author
  to fix; recheck saved copies ~every 4 months, replace only if the information improved.
- Second opinions: any visible decision can be appealed once to a different model; appeals only help.
- Translate everything into the reader's language, always from the stored original (one step, never via
  the English pivot). Keep the original phrasing and every language of a mixed comment; parts already in
  the reader's language stay verbatim. Translations into the primary language (+ `pretranslate_languages`)
  are made at posting time and stored on the comment; others on first read, then stored.
- `primary_language` is the first mod setting: settings page language, moderation pivot language,
  always pre-translated, readers' default. Languages are listed by their own names (autonyms).
- Prompts are in French or Chinese when the primary language is (model makers mostly train en/zh/fr first);
  otherwise English. `prompt_language` setting: "auto" applies that rule; mods can override to suit the model.
  A new prompt string must be added to all three languages (an assert checks key parity).
- Live-model testing: spot-check affected eval items; one full eval per batch of changes (the free quota
  of 1,000 requests/day was burned once by repeated full evals).
- FastAPI's JSON encoder drops dict keys starting with "_sa"; don't use underscore-prefixed keys in responses.
- Emotion is legitimate, attacks are not: rewrites keep the author's strength of feeling as their own feeling;
  pure emotion with no information becomes an emoji (😡, 😢...). Rude authors may react with an emoji instead.
- One reaction of each emoji type per person; repeating a feeling doesn't raise the count.
- Test with free OpenRouter models; the point is that it's cheap.

## Conventions
- Eval runs go in `outputs/run_<timestamp>_eval/` (metadata.json, results.jsonl, report.md, plots/), resumable.
- Unit tests are offline; `pytest -m live` hits the API.
- Never call Opus/Fable via API.
