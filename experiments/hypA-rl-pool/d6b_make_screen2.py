#!/usr/bin/env python3
"""Build the 2nd pre-screen package: the extended OMR reserve + the ChartQA / TallyQA reserve (quality-filtered).
Read-only on inputs, standard library only. Run from rft_pool/:
  python3 d6b_make_screen2.py --omr_dir d4_out_omr2 --first_dir d4_out2 --out d4_out_screen2

 --omr_dir : D4 output built from  d3_select_decontaminate.py --only omr --quota omr=80,800,1500
             (its candidates_reserve.jsonl = every OMR item that was NOT screened in round 1, plus the first 320 that were never screened)
 --first_dir: round-1 D4 output (d4_out2). Its batch1 / heldout ids and images are the ones already screened or held out.
Rules: OMR reserve is taken from --omr_dir (its option shuffle replaces the round-1 reserve version, which was never screened);
       ChartQA / TallyQA reserve is taken from --first_dir, minus groups with cot_levels == ["long"] or without answer_consist;
       any id or image that appears in round-1 batch1 / heldout is refused (stops with an error).
Writes screen_pkg/ (screen_batch2.jsonl + images/ + SHA256SUMS) and candidates_batch2.jsonl (full records).
"""
import argparse, hashlib, json, os, shutil, sys
from collections import Counter

ap = argparse.ArgumentParser()
ap.add_argument("--omr_dir", required=True)
ap.add_argument("--first_dir", required=True)
ap.add_argument("--out", default="d4_out_screen2")
ap.add_argument("--sources", nargs="+", default=["chartqa", "tallyqa"], help="non-OMR sources whose reserve is added")
a = ap.parse_args()
load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]

used_ids, used_imgs = set(), set()
for name in ("candidates_batch1.jsonl", "heldout200.jsonl"):
    for r in load(os.path.join(a.first_dir, name)):
        used_ids.add(r["id"]); used_imgs.add(os.path.basename(r["image_path"]))
omr = [r for r in load(os.path.join(a.omr_dir, "candidates_reserve.jsonl")) if r["source"] == "omr"]
for r in omr:
    r["_dir"] = a.omr_dir
other, dropped = [], Counter()
for r in load(os.path.join(a.first_dir, "candidates_reserve.jsonl")):
    if r["source"] not in a.sources:
        continue
    if r.get("cot_levels") == ["long"]:
        dropped[r["source"] + ":long_only"] += 1; continue
    if not r.get("has_answer_consist"):
        dropped[r["source"] + ":no_answer_consist"] += 1; continue
    r["_dir"] = a.first_dir
    other.append(r)
rows = omr + other
clash = [r["id"] for r in rows if r["id"] in used_ids or os.path.basename(r["image_path"]) in used_imgs]
if clash:
    sys.exit(f"ERROR: {len(clash)} items overlap round-1 batch1/heldout (ids or images), e.g. {clash[:3]}")
if len({r["id"] for r in rows}) != len(rows):
    sys.exit("ERROR: duplicate ids")

pkg = os.path.join(a.out, "screen_pkg")
os.makedirs(os.path.join(pkg, "images"), exist_ok=True)
keys = ["id", "source", "subset", "type", "n_options", "image_path", "prompt", "gold"]
with open(os.path.join(pkg, "screen_batch2.jsonl"), "w", encoding="utf-8") as f, \
        open(os.path.join(a.out, "candidates_batch2.jsonl"), "w", encoding="utf-8") as g:
    for r in rows:
        x = {k: r[k] for k in keys}
        if r["type"] == "mc":
            x["gold"] = r["gold"][0]            # bench64 format: a multiple-choice gold is a plain letter
        f.write(json.dumps(x, ensure_ascii=False) + "\n")
        g.write(json.dumps({k: v for k, v in r.items() if k != "_dir"}, ensure_ascii=False) + "\n")
        dst = os.path.join(pkg, r["image_path"])
        if not os.path.exists(dst):
            try: os.link(os.path.join(r["_dir"], r["image_path"]), dst)
            except OSError: shutil.copy2(os.path.join(r["_dir"], r["image_path"]), dst)
sums = []
for root, _, fs in os.walk(pkg):
    for fn in fs:
        p = os.path.join(root, fn)
        if fn != "SHA256SUMS":
            sums.append(f"{hashlib.sha256(open(p, 'rb').read()).hexdigest()}  {os.path.relpath(p, pkg)}")
open(os.path.join(pkg, "SHA256SUMS"), "w").write("\n".join(sorted(sums, key=lambda l: l.split('  ')[1])) + "\n")
print("items:", len(rows), dict(Counter(r["source"] for r in rows)), "| dropped by quality filter:", dict(dropped))
print("responses at 8 samples:", 8 * len(rows), "| package:", pkg)
