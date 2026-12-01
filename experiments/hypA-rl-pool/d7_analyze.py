#!/usr/bin/env python3
"""D7: score the pre-screen responses and find the 'mixed' questions (some right, some wrong out of 8).
Read-only on inputs, standard library only. Needs reward_rules.py in the same folder (or --rules DIR).

Run from rft_pool/ after downloading screen_v1_out/ :
  python3 d7_analyze.py --batch1 hf_screen_out/screen_v1_out/batch1/responses.jsonl \
     --heldout hf_screen_out/screen_v1_out/heldout/responses.jsonl \
     --cands d4_out2/candidates_batch1.jsonl --cands_heldout d4_out2/heldout200.jsonl --out d7_out

Scoring = reward_rules.py. Multiple-choice: the team parser result is taken from the recorded `pred`/`parse_route`
(parse_route == "team"), our fallback rules (stated / boxed / bold) cover the rest. Truncated responses (finish_reason=length) are masked.
Mixed (primary) = 2..6 correct of the 8 AND at least 2 valid wrong (masked responses carry no signal).
Mixed (spec)    = 2..6 correct of the 8 (the literal decision of 11-09).
Writes: d7_out/d7_summary.txt, d7_items.jsonl (every item), d7_mixed.jsonl (primary mixed), d7_suspect_labels.jsonl.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("--batch1", required=True)
ap.add_argument("--heldout", default=None)
ap.add_argument("--cands", required=True)
ap.add_argument("--cands_heldout", default=None)
ap.add_argument("--out", default="d7_out")
ap.add_argument("--rules", default=os.path.dirname(os.path.abspath(__file__)))
a = ap.parse_args()
sys.path.insert(0, a.rules)
import reward_rules as rr  # noqa: E402

load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
os.makedirs(a.out, exist_ok=True)
out_lines = []
def say(s=""):
    print(s); out_lines.append(s)


def score(r, c):
    """-> (reward 1/0/None, route, letter)"""
    fr = r.get("finish_reason")
    if c["type"] == "mc":
        team = [lambda _x, p=r.get("pred"), rt=r.get("parse_route"): p if rt == "team" else None]
        letter, route = rr.parse_mc(r["raw_text"], team)
        if fr == "length":
            return None, "masked_truncated", letter
        return (1.0 if letter == c["gold"][0] else 0.0), route, letter
    v, route = rr.score_open(r["raw_text"], c["gold"], fr, c.get("gold_mode") or "text")
    return v, route, None


def per_item(resp_path, cand_path):
    cands = {c["id"]: c for c in load(cand_path)}
    by = defaultdict(list)
    for r in load(resp_path):
        by[r["id"]].append(r)
    items, missing = [], [i for i in cands if i not in by]
    for i, rs in by.items():
        c = cands.get(i)
        if not c:
            continue
        cc = Counter(); letters = Counter(); routes = Counter(); toks = []
        for r in rs:
            v, route, letter = score(r, c)
            routes[route] += 1; toks.append(r.get("output_tokens", 0))
            if v is None: cc["t"] += 1
            elif v == 1.0: cc["c"] += 1
            else:
                cc["w"] += 1
                if letter: letters[letter] += 1
        n = len(rs)
        items.append({"id": i, "source": c["source"], "subset": c.get("subset"), "type": c["type"], "n": n,
                      "correct": cc["c"], "wrong": cc["w"], "trunc": cc["t"], "gold": c["gold"],
                      "top_wrong": letters.most_common(1)[0] if letters else None, "routes": dict(routes),
                      "cot_levels": c.get("cot_levels"), "has_answer_consist": c.get("has_answer_consist"),
                      "median_tokens": sorted(toks)[len(toks) // 2]})
    return items, missing


items, missing = per_item(a.batch1, a.cands)
say(f"batch1: items {len(items)} (candidates without any response: {len(missing)})")
for it in items:
    n = it["n"]
    it["mixed_spec"] = n == 8 and 2 <= it["correct"] <= 6
    it["mixed"] = it["mixed_spec"] and it["wrong"] >= 2
sources = sorted({i["source"] for i in items})
say("\n## per source (batch1)\n")
say("source | items | accuracy(valid) | trunc% | all-wrong | all-right | mixed(spec) | mixed(primary) | mixed% | routes")
tot = Counter()
for s in sources:
    its = [i for i in items if i["source"] == s]
    c = sum(i["correct"] for i in its); w = sum(i["wrong"] for i in its); t = sum(i["trunc"] for i in its); N = sum(i["n"] for i in its)
    allw = sum(1 for i in its if i["correct"] == 0 and i["wrong"] > 0)
    allr = sum(1 for i in its if i["wrong"] == 0 and i["correct"] > 0)
    ms = sum(i["mixed_spec"] for i in its); mp = sum(i["mixed"] for i in its)
    routes = Counter()
    for i in its: routes.update(i["routes"])
    say(f"{s} | {len(its)} | {c / max(c + w, 1):.3f} | {100 * t / N:.1f} | {allw} | {allr} | {ms} | {mp} | {100 * mp / len(its):.1f} | {dict(routes)}")
    tot.update(items=len(its), mixed=mp, spec=ms)
say(f"TOTAL | {tot['items']} | | | | | {tot['spec']} | {tot['mixed']} | {100 * tot['mixed'] / tot['items']:.1f}")

# OMR by parquet shard (baseline accuracy differs strongly by shard)
say("\n## OMR by shard\n")
by = defaultdict(lambda: Counter())
for i in items:
    if i["source"] == "omr":
        by[i["subset"]].update(items=1, c=i["correct"], w=i["wrong"], mixed=int(i["mixed"]))
for k, v in sorted(by.items()):
    say(f"{k}: items {v['items']}, accuracy {v['c'] / max(v['c'] + v['w'], 1):.3f}, mixed {v['mixed']} ({100 * v['mixed'] / v['items']:.1f}%)")

# data-quality breakdowns of the mixing rate
say("\n## mixing rate by cot_levels / answer_consist (per source, primary mixed)\n")
for s in sources:
    for name, fn in (("cot long-only", lambda i: i["cot_levels"] == ["long"]), ("answer_consist", lambda i: bool(i["has_answer_consist"]))):
        yes = [i for i in items if i["source"] == s and fn(i)]; no = [i for i in items if i["source"] == s and not fn(i)]
        if yes and no:
            say(f"{s} {name}: yes n={len(yes)} mixed {100 * sum(i['mixed'] for i in yes) / len(yes):.1f}% allwrong {100 * sum(1 for i in yes if i['correct'] == 0) / len(yes):.1f}% | "
                f"no n={len(no)} mixed {100 * sum(i['mixed'] for i in no) / len(no):.1f}% allwrong {100 * sum(1 for i in no if i['correct'] == 0) / len(no):.1f}%")

# suspicious labels: a single wrong letter chosen in >= 7 of 8 samples
sus = [i for i in items if i["type"] == "mc" and i["top_wrong"] and i["top_wrong"][1] >= 7 and i["correct"] <= 1]
say(f"\n## suspect labels (one wrong letter in >=7/8, <=1 correct): {len(sus)} -> d7_suspect_labels.jsonl")
for s in sources:
    k = sum(1 for i in sus if i["source"] == s)
    if k: say(f"  {s}: {k}")

# held-out: unbiased estimate (chosen at random, independent of mixing)
if a.heldout and a.cands_heldout:
    hs, hmiss = per_item(a.heldout, a.cands_heldout)
    say(f"\n## held-out (4 samples each): items {len(hs)} (missing {len(hmiss)})\n")
    say("source | items | accuracy(valid) | trunc% | has both right and wrong (of 4)")
    for s in sorted({i["source"] for i in hs}):
        its = [i for i in hs if i["source"] == s]
        c = sum(i["correct"] for i in its); w = sum(i["wrong"] for i in its); t = sum(i["trunc"] for i in its); N = sum(i["n"] for i in its)
        both = sum(1 for i in its if i["correct"] >= 1 and i["wrong"] >= 1)
        say(f"{s} | {len(its)} | {c / max(c + w, 1):.3f} | {100 * t / N:.1f} | {both} ({100 * both / len(its):.0f}%)")

for name, rows in (("d7_items.jsonl", items), ("d7_mixed.jsonl", [i for i in items if i["mixed"]]), ("d7_suspect_labels.jsonl", sus)):
    with open(os.path.join(a.out, name), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
open(os.path.join(a.out, "d7_summary.txt"), "w", encoding="utf-8").write("\n".join(out_lines) + "\n")
