#!/usr/bin/env python3
"""D4: turn D3 selections into prompts (eval format), shuffle options, balance the gold position.

Read-only on d3_out/. Writes to --out (default d4_out/):
  candidates_batch1.jsonl, candidates_reserve.jsonl, heldout200.jsonl   full records
  screen_batch1.jsonl, screen_heldout.jsonl   pre-screen inputs, bench64 schema: id, image_path, prompt, gold, type, n_options
  screen_pkg/         what to upload for the pre-screen: screen_batch1/heldout.jsonl + images (batch1+heldout only) + SHA256SUMS
  images/             hard links (or copies) of the images, image_path is relative to --out
  d4_report.json      gold-position / option-count distributions, prompt lengths, self-check results

Prompt (same as the eval build_prompt):
  mc  : "Question: {stem}\nOptions:\nA. {opt}\n...\nPlease select the correct answer from the options above."
  open: "Question: {stem}" (no options, no instruction line; same as the open items of bench64)
The prompt carries no <image> token; the image goes before the text at inference (D8 adds the token).

Run from rft_pool/ (any python3 works, standard library only):
  python3 d4_format.py --d3 d3_out2 --out d4_out
"""
import argparse
import hashlib
import json
import os
import random
import shutil
from collections import Counter, defaultdict

SEED = 3407
SUFFIX = "Please select the correct answer from the options above."


def build_mc_prompt(stem, options):
    lines = [f"{chr(65 + i)}. {o}" for i, o in enumerate(options)]
    return f"Question: {stem.strip()}\nOptions:\n" + "\n".join(lines) + "\n" + SUFFIX


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--d3", default="d3_out")
    ap.add_argument("--out", default="d4_out")
    a = ap.parse_args()

    rows = [json.loads(l) for l in open(os.path.join(a.d3, "d3_selected.jsonl"), encoding="utf-8")]
    os.makedirs(os.path.join(a.out, "images"), exist_ok=True)
    rnd = random.Random(SEED)

    # balanced target gold positions per (source, split, n_options)
    groups = defaultdict(list)
    for r in rows:
        if r["qtype"] == "mc":
            groups[(r["source"], r["split"], r["n_options"])].append(r)
    for (_, _, n), lst in sorted(groups.items()):
        targets = [i % n for i in range(len(lst))]
        rnd.shuffle(targets)
        for r, t in zip(lst, targets):
            r["_target"] = t

    out = {"heldout": [], "batch1": [], "reserve": []}
    check = Counter()
    for r in rows:
        fn = os.path.basename(r["image_file"])
        dst = os.path.join(a.out, "images", fn)
        if not os.path.exists(dst):
            src = os.path.join(a.d3, r["image_file"])
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
        if r["source"] == "omr":
            subset = f"train-{r['shard']:05d}-of-00031"
        else:
            subset = os.path.splitext(r.get("source_file") or "")[0]
        base = {"id": r["item_id"], "source": r["source"], "subset": subset, "split": r["split"], "image_path": f"images/{fn}",
                "ori_prefix": r.get("ori_prefix"), "width": r.get("width"), "height": r.get("height"),
                "has_answer_consist": r.get("has_answer_consist"), "cot_levels": r.get("cot_levels")}
        if r["qtype"] == "mc":
            opts = list(r["options"])
            gold_text = opts[r["gold_idx"]]
            others = [o for i, o in enumerate(opts) if i != r["gold_idx"]]
            rnd.shuffle(others)
            t = r["_target"]
            new = others[:t] + [gold_text] + others[t:]
            letter = chr(65 + t)
            assert new[t] == gold_text and sorted(new) == sorted(opts)
            check["mc_gold_text_matches_letter"] += 1
            base.update(prompt=build_mc_prompt(r["stem"], new), choices=new, gold=[letter], type="mc",
                        n_options=len(new), gold_text=gold_text, orig_gold_letter=chr(65 + r["gold_idx"]))
        else:
            base.update(prompt="Question: " + r["stem"].strip(), choices=None, gold=list(r["gold"]), type="open",
                        n_options=0, gold_mode=r.get("gold_mode"))
        out[r["split"]].append(base)

    def dump(name, lst, keys=None, root=None):
        with open(os.path.join(root or a.out, name), "w", encoding="utf-8") as f:
            for d in lst:
                if keys:
                    x = {k: d[k] for k in keys}
                    if d["type"] == "mc":      # bench64: gold of a multiple-choice item is a plain letter string
                        x["gold"] = d["gold"][0]
                else:
                    x = d
                f.write(json.dumps(x, ensure_ascii=False) + "\n")

    scr = ["id", "source", "subset", "type", "n_options", "image_path", "prompt", "gold"]
    dump("candidates_batch1.jsonl", out["batch1"])
    dump("candidates_reserve.jsonl", out["reserve"])
    dump("heldout200.jsonl", out["heldout"])
    dump("screen_batch1.jsonl", out["batch1"], scr)
    dump("screen_heldout.jsonl", out["heldout"], scr)

    # upload package for the pre-screen: only batch1 + heldout (reserve images are not needed yet)
    pkg = os.path.join(a.out, "screen_pkg")
    os.makedirs(os.path.join(pkg, "images"), exist_ok=True)
    dump("screen_batch1.jsonl", out["batch1"], scr, root=pkg)
    dump("screen_heldout.jsonl", out["heldout"], scr, root=pkg)
    for d in out["batch1"] + out["heldout"]:
        dst = os.path.join(pkg, d["image_path"])
        if not os.path.exists(dst):
            try:
                os.link(os.path.join(a.out, d["image_path"]), dst)
            except OSError:
                shutil.copy2(os.path.join(a.out, d["image_path"]), dst)
    sums = []
    for root, _, fs in os.walk(pkg):
        for f in sorted(fs):
            p = os.path.join(root, f)
            h = hashlib.sha256(open(p, "rb").read()).hexdigest()
            sums.append(f"{h}  {os.path.relpath(p, pkg)}")
    open(os.path.join(pkg, "SHA256SUMS"), "w").write("\n".join(sorted(sums, key=lambda l: l.split("  ")[1])) + "\n")

    rep = {"counts": {k: len(v) for k, v in out.items()}, "self_check": dict(check)}
    for split, lst in out.items():
        mc = [d for d in lst if d["type"] == "mc"]
        rep[f"{split}_gold_position"] = dict(sorted(Counter(d["gold"][0] for d in mc).items()))
        rep[f"{split}_n_options"] = dict(sorted(Counter(d["n_options"] for d in mc).items()))
        rep[f"{split}_by_source"] = dict(sorted(Counter(d["source"] for d in lst).items()))
        pl = sorted(len(d["prompt"]) for d in lst)
        rep[f"{split}_prompt_chars"] = {"min": pl[0], "median": pl[len(pl) // 2], "p95": pl[int(len(pl) * .95)], "max": pl[-1]} if pl else {}
    allmc = [d for v in out.values() for d in v if d["type"] == "mc"]
    rep["gold_position_by_source"] = {s: dict(sorted(Counter(d["gold"][0] for d in allmc if d["source"] == s).items()))
                                      for s in sorted({d["source"] for d in allmc})}
    imgs = [d["image_path"] for v in out.values() for d in v]
    rep["items"] = len(imgs)
    rep["unique_images"] = len(set(imgs))
    sp = defaultdict(set)
    for split, lst in out.items():
        for d in lst:
            sp[d["ori_prefix"] if False else d["image_path"]].add(split)
    json.dump(rep, open(os.path.join(a.out, "d4_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
