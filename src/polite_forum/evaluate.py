"""Score the moderation pipeline against hand-labeled comments.

    uv run polite-forum-eval --models nvidia/nemotron-3.5-super-vl:free
    uv run polite-forum-eval --resume outputs/run_..._eval

Each comment is judged against the thread as it would look if every earlier comment had been
handled correctly (teacher forcing): gold-ok comments are posted, gold duplicates add co-signers.
So units are independent, run in parallel, and are appended to results.jsonl as they finish.
"""

import argparse
import copy
import json
import statistics
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from polite_forum.forum import Forum
from polite_forum.links import Fetched, LinkCache, LinkError, LinkFixer
from polite_forum.moderator import Moderator
from polite_forum.models import Category, Comment, Draft, UserRecord

ROOT = Path(__file__).resolve().parents[2]
CATS = [c.value for c in Category]


class FixtureFetcher:
    """Serves the pages in data/link_fixtures/ instead of the live web, so the eval is repeatable."""

    def __init__(self, root: Path):
        self.root = root
        self.index = json.loads((root / "index.json").read_text())

    def fetch(self, url: str) -> Fetched:
        if url not in self.index:
            raise LinkError("the address doesn't exist")
        page = self.index[url]
        if "error" in page:
            raise LinkError(page["error"])
        return Fetched(url, page["content_type"], (self.root / page["file"]).read_bytes())


def thread_before(seed: Forum, rows: list[dict], i: int):
    row = rows[i]
    thread = copy.deepcopy(seed.threads[row["thread_id"]])
    for prev in rows[:i]:
        if prev["thread_id"] != row["thread_id"]:
            continue
        if prev["gold"] == "ok":
            thread.comments[prev["id"]] = Comment(prev["id"], prev["author"], prev["text"], prev["parent_id"],
                                                  pivot=prev["gloss"] or prev["text"])
        elif prev["gold"] == "duplicate":
            thread.comments[prev["gold_target"]].cosigners.append(prev["author"])
    return thread


def run_unit(moderator: Moderator, seed: Forum, rows: list[dict], i: int) -> dict:
    row = rows[i]
    d = moderator.moderate(thread_before(seed, rows, i), Draft(row["author"], row["text"], row["parent_id"]), UserRecord())
    return {"id": row["id"], "model": moderator.llm.model, **asdict(d)}


def correct(row: dict, r: dict) -> bool:
    if r["category"] not in [row["gold"], *row["gold_alt"]]:
        return False
    if r["category"] == "duplicate" and row["gold_target"]:
        return r["target_id"] == row["gold_target"]
    return True


def report(run_dir: Path, rows: list[dict], results: list[dict]) -> str:
    by_id = {r["id"]: r for r in rows}
    out = [f"# Eval report: {run_dir.name}\n", f"{len(rows)} labeled comments, `data/eval_comments.jsonl`.\n"]
    (run_dir / "plots").mkdir(exist_ok=True)
    for model in sorted({r["model"] for r in results}):
        res = [r for r in results if r["model"] == model]
        n = len(res)
        ok_rows = [r for r in res if by_id[r["id"]]["gold"] == "ok"]
        false_block = [r for r in ok_rows if r["category"] != "ok" and not correct(by_id[r["id"]], r)]
        harmful = [r for r in res if by_id[r["id"]]["gold"] in ("spam", "rude")]
        let_through = [r for r in harmful if r["category"] == "ok"]
        ev_gold = [r for r in res if by_id[r["id"]]["gold_evasion"]]
        ev_fp = [r for r in res if r["evasion"] != "none" and not by_id[r["id"]]["gold_evasion"]]
        dup_rows = [r for r in res if by_id[r["id"]]["gold"] == "duplicate"]
        cluster = [r for r in res if (by_id[r["id"]]["note"] or "").startswith("dedup cluster")]
        link_rows = [r for r in res if (by_id[r["id"]]["note"] or "").startswith("link:")]
        lat = sorted(r["latency_s"] for r in res if r["stage"] == "llm")
        cost = sum(r["cost_usd"] for r in res)
        out += [
            f"\n## `{model}`\n",
            f"- Correct (gold or an accepted alternative; duplicates must name the right comment): "
            f"**{sum(correct(by_id[r['id']], r) for r in res)}/{n}**",
            f"- Legitimate comments wrongly stopped: **{len(false_block)}/{len(ok_rows)}**",
            f"- Rude or spam comments let through as ok: **{len(let_through)}/{len(harmful)}**",
            f"- Duplicates merged into the right comment: {sum(r['category'] == 'duplicate' and correct(by_id[r['id']], r) for r in dup_rows)}/{len(dup_rows)}"
            + (f" (multilingual cluster: {sum(r['target_id'] == by_id[r['id']]['gold_target'] for r in cluster)}/{len(cluster)})" if cluster else ""),
            f"- Comments with links handled correctly: {sum(correct(by_id[r['id']], r) for r in link_rows)}/{len(link_rows)}",
            f"- Filter evasion caught: {sum(r['evasion'] != 'none' for r in ev_gold)}/{len(ev_gold)}; false evasion flags: {len(ev_fp)}",
            f"- Settled by string rules alone (no LLM): {sum(r['stage'] == 'lexical' for r in res)}/{n}; "
            f"by the link check, before the comment was judged: {sum(r['stage'] == 'link check' for r in res)}/{n}",
            f"- Cost at paid prices: ${cost:.5f} total, **${1000 * cost / n:.4f} per 1,000 comments**",
            f"- LLM-path latency: median {statistics.median(lat):.2f}s, max {lat[-1]:.2f}s" if lat else "- No LLM calls",
            "",
            "| gold \\ predicted | " + " | ".join(CATS) + " |",
            "|---|" + "---|" * len(CATS),
        ]
        conf = Counter((by_id[r["id"]]["gold"], r["category"]) for r in res)
        out += [f"| {g} | " + " | ".join(str(conf[g, p]) for p in CATS) + " |" for g in CATS]

        fig, ax = plt.subplots(figsize=(5, 4.2))
        m = [[conf[g, p] for p in CATS] for g in CATS]
        ax.imshow(m, cmap="Greens")
        ax.set_xticks(range(len(CATS)), CATS, rotation=30)
        ax.set_yticks(range(len(CATS)), CATS)
        ax.set_xlabel("predicted")
        ax.set_ylabel("gold")
        for gi, row_ in enumerate(m):
            for pi, v in enumerate(row_):
                ax.text(pi, gi, v, ha="center", va="center", color="white" if v > max(map(max, m)) / 2 else "black")
        ax.set_title(model, fontsize=9)
        fig.tight_layout()
        fig.savefig(run_dir / "plots" / f"confusion_{model.replace('/', '_').replace(':', '_')}.png", dpi=150)
        plt.close(fig)

        wrong = [r for r in res if not correct(by_id[r["id"]], r)]
        out.append(f"\n### Mistakes ({len(wrong)})\n")
        for r in sorted(wrong, key=lambda r: r["id"]):
            g = by_id[r["id"]]
            tgt = f" → {r['target_id']}" if r["target_id"] else ""
            out.append(f"- `{r['id']}` gold **{g['gold']}**{' → ' + g['gold_target'] if g['gold_target'] else ''}, "
                       f"got **{r['category']}**{tgt} ({r['stage']}): {g['text']!r}  \n  _{r['reason']}_")
        rw = [r for r in res if r["action"] in ("return", "block") and r["category"] == "rude"]
        out.append(f"\n### Rude comments and suggested rewrites ({len(rw)}), for human review\n")
        for r in sorted(rw, key=lambda r: r["id"]):
            out.append(f"- `{r['id']}` [{r['action']}, {r['severity']}, evasion {r['evasion']}] {by_id[r['id']]['text']!r}  \n"
                       f"  → {r['rewrite']!r}")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="nvidia/nemotron-3.5-super-vl:free", help="comma-separated OpenRouter ids")
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "eval_comments.jsonl")
    ap.add_argument("--seed", type=Path, default=ROOT / "data" / "demo_threads.json")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--resume", type=Path, help="existing run dir; skips units already in results.jsonl")
    args = ap.parse_args()

    if args.resume:
        run_dir = args.resume
        meta = json.loads((run_dir / "metadata.json").read_text())
        models = meta["models"]
    else:
        models = args.models.split(",")
        run_dir = ROOT / "outputs" / f"run_{datetime.now():%Y%m%d_%H%M%S}_eval"
        run_dir.mkdir(parents=True)
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
        meta = {"models": models, "data": str(args.data.relative_to(ROOT)), "seed": str(args.seed.relative_to(ROOT)),
                "git_commit": commit or None, "started": datetime.now().isoformat(timespec="seconds")}
        (run_dir / "metadata.json").write_text(json.dumps(meta, indent=1))

    rows = [json.loads(l) for l in args.data.read_text().splitlines()]
    results_path = run_dir / "results.jsonl"
    done = [json.loads(l) for l in results_path.read_text().splitlines()] if results_path.exists() else []
    have = {(r["model"], r["id"]) for r in done}
    seed = Forum.from_seed(None, args.seed)
    cache = LinkCache(run_dir / "link_cache", FixtureFetcher(ROOT / "data" / "link_fixtures"))
    # No Internet Archive or web search in the eval: only offline typo repair, so runs are repeatable.
    fixer = LinkFixer(archive=None, search=None)
    moderators = {m: Moderator(m, link_cache=cache, link_fixer=fixer) for m in models}
    todo = [(m, i) for m in models for i, row in enumerate(rows) if (m, row["id"]) not in have]
    print(f"{run_dir}: {len(done)} done, {len(todo)} to go")

    with ThreadPoolExecutor(args.workers) as pool, results_path.open("a") as f:
        futures = [pool.submit(run_unit, moderators[m], seed, rows, i) for m, i in todo]
        for k, fut in enumerate(as_completed(futures), 1):
            r = fut.result()
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            done.append(r)
            print(f"[{k}/{len(todo)}] {r['model']} {r['id']}: {r['category']} ({r['stage']})", flush=True)

    (run_dir / "report.md").write_text(report(run_dir, rows, done))
    print(f"report: {run_dir / 'report.md'}")
