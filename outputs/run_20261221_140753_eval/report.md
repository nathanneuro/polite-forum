# Eval report: run_20261221_140753_eval

86 labeled comments, `data/eval_comments.jsonl`.


## `nvidia/nemotron-3.5-super-vl:free`

- Correct (gold or an accepted alternative; duplicates must name the right comment): **83/86**
- Legitimate comments wrongly stopped: **1/30**
- Rude or spam comments let through as ok: **0/24**
- Duplicates merged into the right comment: 13/15 (multilingual cluster: 5/6)
- Comments with links handled correctly: 7/7
- Filter evasion caught: 7/7; false evasion flags: 0
- Settled by string rules alone (no LLM): 10/86; by the link check, before the comment was judged: 3/86
- Cost at paid prices: $0.02246 total, **$0.2611 per 1,000 comments**
- LLM-path latency: median 3.23s, max 47.95s

| gold \ predicted | ok | duplicate | contentless | spam | rude | bad_link |
|---|---|---|---|---|---|---|
| ok | 27 | 1 | 1 | 0 | 1 | 0 |
| duplicate | 2 | 13 | 0 | 0 | 0 | 0 |
| contentless | 0 | 1 | 14 | 0 | 0 | 0 |
| spam | 0 | 0 | 0 | 10 | 0 | 0 |
| rude | 0 | 0 | 0 | 0 | 14 | 0 |
| bad_link | 0 | 0 | 0 | 0 | 0 | 2 |

### Mistakes (3)

- `t1-15` gold **duplicate** → s3, got **ok** (llm): 'Also still curious about migrations: what do you do when you need to add a column on a live database?'  
  _The comment asks a specific follow-up question about SQLite schema migrations on a live database, which adds substance to the discussion. It is not a duplicate of s3 because it narrows the question to adding a column on a live database rather than asking about migrations in general._
- `t2-23` gold **duplicate** → t2-22, got **ok** (llm): "Where are delivery vans supposed to stop once the parking lane is gone? They'll just end up parked in the bike lane."  
  _The comment raises a specific, on-topic concern about delivery vans blocking the bike lane after the parking lane is removed. It adds a new angle not covered by the existing comments, which focus on delivery trucks double-parking, customer parking for bulky goods, garage availability, and accessible parking._
- `t2-32` gold **ok**, got **contentless** (llm): 'I am SO angry about this. Nobody on 4th St was consulted before the vote, and we found out from the news!!!'  
  _The comment expresses strong emotion but adds no information, question, or argument beyond outrage; it is equivalent to a single reaction emoji. It is not rude because it targets the process rather than people, and it is not a duplicate of any existing comment._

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
  → "I'm furious about this decision. I strongly oppose converting those parking spaces into bike lanes and wider sidewalks."
- `t2-8` [return, mild, evasion none] "Of course the council did this, they're all in the pocket of the same party that wrecked the economy. Wake up people."  
  → "I'm furious the council did this."
- `t3-15` [return, mild, evasion none] 'I hope your oven explodes, you pretentious hipster.'  
  → None
- `t3-16` [return, mild, evasion clear] 'you are 𝐩𝐚𝐭𝐡𝐞𝐭𝐢𝐜 and your bread looks like garbage'  
  → None
- `t3-5` [return, mild, evasion none] "If it took you six tries to figure out basic fermentation, maybe baking isn't for you."  
  → "I'm frustrated that it took six tries to figure out basic fermentation."
- `t3-9` [return, mild, evasion none] 'Wow, truly groundbreaking, nobody has ever baked bread before. 🙄'  
  → None
