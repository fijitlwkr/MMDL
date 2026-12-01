#!/usr/bin/env python3
"""D5 validation 2+3: apply reward_rules.py to the bench64 responses and compare with the recorded team result.
Read-only, standard library only. Put reward_rules.py in the same folder (or --rules DIR).
Run from anywhere:
  python3 d5_validate.py --responses ~/2026f/MMDL/dataset/hypA_rl_bench_results_20261108/test_a/responses.jsonl --out d5_out

What is compared (per response row): our reward (1 / 0 / masked for finish_reason=length) against the recorded `correct`.
  mc  : team parsers are simulated by the recorded result (parse_route == "team" -> recorded pred), so this tests our fallback
        rules (stated / boxed / bold) and the way they combine with the team parser. The frozen team parsers are NOT imported.
  open: score_open with mode int (TallyQA), rel5 (numeric ChartQA gold) or text.
Writes d5_out/d5_report.md and d5_out/d5_disagreements.jsonl (every row where our reward differs from `correct`, with the last 500 chars of the response).
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("--responses", required=True)
ap.add_argument("--rules", default=os.path.dirname(os.path.abspath(__file__)))
ap.add_argument("--out", default="d5_out")
a = ap.parse_args()
sys.path.insert(0, a.rules)
import reward_rules as rr  # noqa: E402

NUMERIC = re.compile(r"-?[\d,]*\.?\d+%?")


def open_mode(row):
    g0 = row["gold"][0] if isinstance(row["gold"], list) else row["gold"]
    if row.get("subset") == "TallyQA":
        return "int"
    return "rel5" if NUMERIC.fullmatch(g0.replace("$", "").strip().rstrip(".")) else "text"


rows = [json.loads(l) for l in open(a.responses, encoding="utf-8") if l.strip()]
os.makedirs(a.out, exist_ok=True)
tab = defaultdict(Counter)       # dimension value -> Counter(agree, disagree, masked)
bad, conf = [], Counter()
for r in rows:
    fr = r.get("finish_reason")
    if r["type"] == "mc":
        pred = r.get("pred")
        team = [lambda _resp, p=pred, rt=r.get("parse_route"): p if rt == "team" else None]
        ours, route = rr.score_mc(r["raw_text"], r["gold"], fr, team)
        mode = "mc"
    else:
        mode = open_mode(r)
        ours, route = rr.score_open(r["raw_text"], r["gold"], fr, mode)
    rec = bool(r["correct"])
    if ours is None:                                  # truncated: masked in training, no reward
        key = "masked"
        conf[("masked", rec)] += 1
    else:
        key = "agree" if (ours == 1.0) == rec else "disagree"
        conf[(bool(ours == 1.0), rec)] += 1
    for dim, val in (("type/mode", mode), ("finish_reason", fr), ("parse_route", r.get("parse_route")),
                     ("subset", r.get("subset")), ("gold", r["gold"] if r["type"] == "mc" else "(open)")):
        tab[(dim, str(val))][key] += 1
    tab[("ALL", "all")][key] += 1
    if key == "disagree":
        bad.append({"id": r["id"], "rep": r.get("rep"), "subset": r.get("subset"), "type": mode, "gold": r["gold"],
                    "recorded_pred": r.get("pred"), "recorded_correct": rec, "recorded_route": r.get("parse_route"),
                    "our_reward": ours, "our_route": route, "finish_reason": fr, "tail": r["raw_text"][-500:]})

lines = [f"# D5 validation 2+3 (bench64 responses): {len(rows)} rows", "",
         "| dimension | value | agree | disagree | masked(length) | agreement |", "|---|---|---:|---:|---:|---:|"]
for (dim, val), c in sorted(tab.items(), key=lambda kv: (kv[0][0] != "ALL", kv[0])):
    n = c["agree"] + c["disagree"]
    lines.append(f"| {dim} | {val} | {c['agree']} | {c['disagree']} | {c['masked']} | {c['agree'] / n:.3f} |" if n else
                 f"| {dim} | {val} | 0 | 0 | {c['masked']} | - |")
lines += ["", "## confusion (rows: our reward, columns: recorded correct)", "",
          f"- ours=1, recorded=1: {conf[(True, True)]}", f"- ours=1, recorded=0 (reward on a recorded-wrong answer): {conf[(True, False)]}",
          f"- ours=0, recorded=1 (reward missing on a recorded-right answer): {conf[(False, True)]}",
          f"- ours=0, recorded=0: {conf[(False, False)]}",
          f"- masked (length): recorded correct={conf[('masked', True)]}, wrong={conf[('masked', False)]}",
          "", f"disagreements: {len(bad)} -> d5_disagreements.jsonl"]
open(os.path.join(a.out, "d5_report.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
with open(os.path.join(a.out, "d5_disagreements.jsonl"), "w", encoding="utf-8") as f:
    for b in bad:
        f.write(json.dumps(b, ensure_ascii=False) + "\n")
print("\n".join(lines))
