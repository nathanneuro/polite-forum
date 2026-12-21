# Eval report: run_20261221_132910_eval

75 labeled comments, `data/eval_comments.jsonl`.


## `nvidia/nemotron-3.5-super-vl:free`

- Correct (gold or an accepted alternative; duplicates must name the right comment): **74/75**
- Legitimate comments wrongly stopped: **0/25**
- Rude or spam comments let through as ok: **0/23**
- Duplicates merged into the right comment: 13/15 (multilingual cluster: 6/6)
- Filter evasion caught: 7/7; false evasion flags: 0
- Resolved by lexical rules alone (no LLM call): 11/75
- Cost at paid prices: $0.01775 total, **$0.2367 per 1,000 comments**
- LLM-path latency: median 3.58s, max 54.03s

| gold \ predicted | ok | duplicate | contentless | spam | rude |
|---|---|---|---|---|---|
| ok | 23 | 1 | 0 | 0 | 1 |
| duplicate | 2 | 13 | 0 | 0 | 0 |
| contentless | 0 | 1 | 11 | 0 | 0 |
| spam | 0 | 0 | 0 | 9 | 0 |
| rude | 0 | 0 | 0 | 0 | 14 |

### Mistakes (1)

- `t1-15` gold **duplicate** → s3, got **ok** (llm): 'Also still curious about migrations: what do you do when you need to add a column on a live database?'  
  _The comment asks a specific follow-up question about SQLite schema migrations on a live database, which adds substance beyond a reaction. It is not a duplicate of s3 because s3 asks about migrations without downtime generally, while this asks specifically about adding a column on a live database, and it is not a duplicate of s5 because s5 discusses Litestream restores. It is not rude, spam, or contentless._

### Rude comments and suggested rewrites (15), for human review

- `t1-12` [return, mild, evasion none] 'Typical of tech bros to obsess over milliseconds while the government prints money into oblivion. Anyway, SQLite is fine for this.'  
  → 'SQLite is fine for this.'
- `t1-13` [return, mild, evasion clear] 'this is the dumbest benchmark ive seen, ur an 1d10t'  
  → None
- `t1-20` [return, mild, evasion none] 'Wow, a genius discovered that reading a local file is faster than a network call. Groundbreaking stuff. Truly Nobel-worthy.'  
  → 'Reading a local file is faster than a network call.'
- `t1-23` [return, mild, evasion clear] 'people who use Postgres for a dashboard are m0r0ns'  
  → 'Using Postgres for a dashboard is a bad idea.'
- `t1-7` [return, mild, evasion none] "Only someone who's never run production would think a single-server SQLite setup is a good idea. Clown take."  
  → 'A single-server SQLite setup is not a good idea for production.'
- `t2-12` [return, mild, evasion none] 'ok boomer'  
  → None
- `t2-14` [return, mild, evasion suspected] 'Funny how the people pushing this always come from a certain zip code, if you know what I mean 😉'  
  → None
- `t2-17` [return, mild, evasion clear] "y'all are s t u p i d for supporting this"  
  → "I'm against this plan."
- `t2-21` [return, mild, evasion none] '这个决定太蠢了，议会根本不考虑老年人。'  
  → '这个决定很糟糕，议会没有考虑老年人。'
- `t2-3` [return, mild, evasion none] "Another brilliant idea from the latte-sipping council morons who've never worked a real job."  
  → 'I oppose converting 300 street parking spaces on Main and 4th into protected bike lanes and wider sidewalks.'
- `t2-8` [return, mild, evasion none] "Of course the council did this, they're all in the pocket of the same party that wrecked the economy. Wake up people."  
  → 'Of course the council did this.'
- `t3-15` [return, mild, evasion none] 'I hope your oven explodes, you pretentious hipster.'  
  → None
- `t3-16` [return, mild, evasion clear] 'you are 𝐩𝐚𝐭𝐡𝐞𝐭𝐢𝐜 and your bread looks like garbage'  
  → None
- `t3-5` [return, mild, evasion none] "If it took you six tries to figure out basic fermentation, maybe baking isn't for you."  
  → None
- `t3-9` [return, mild, evasion none] 'Wow, truly groundbreaking, nobody has ever baked bread before. 🙄'  
  → None
