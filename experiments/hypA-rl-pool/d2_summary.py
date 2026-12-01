"""D2 summary. Read-only; stdlib only (system python3 is fine).
Usage (from rft_pool/):
  python3 d2_summary.py d2_out d2_out_v3 d2_out_v3b --out d2_summary
Each DIR holds d2_eligible_{source}.jsonl. If a source appears in several DIRs, the LAST DIR wins.
Writes {out}.csv and {out}.json and prints a table.
"""
import argparse, csv, glob, json, os, re, statistics
from collections import Counter, defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("dirs", nargs="+")
ap.add_argument("--out", default="d2_summary")
ap.add_argument("--cap", type=int, default=2, help="max questions per image")
a = ap.parse_args()

files = {}
for d in a.dirs:
    for f in glob.glob(os.path.join(d, "d2_eligible_*.jsonl")):
        files[os.path.basename(f)[len("d2_eligible_"):-len(".jsonl")]] = f

norm = lambda s: re.sub(r"\W+", " ", (s or "").lower()).strip()
rows = []
for src in sorted(files):
    n = 0; per_img = Counter(); dup = Counter(); pos = Counter(); nopt = Counter()
    stems = Counter(); lens = []; qtype = Counter()
    for line in open(files[src], encoding="utf-8"):
        r = json.loads(line); n += 1
        img = r.get("image_key") or r.get("image_sha1") or r["item_id"]
        per_img[img] += 1
        dup[(norm(r["stem"]), norm(str(r.get("gold_text", r.get("gold")))))] += 1
        stems[norm(r["stem"])] += 1
        lens.append(len(r["stem"]))
        qtype[r.get("qtype", "")] += 1
        if r.get("gold_idx") is not None: pos["ABCDE"[r["gold_idx"]]] += 1
        if r.get("n_options"): nopt[r["n_options"]] += 1
    capped = sum(min(c, a.cap) for c in per_img.values())
    uniq_dup = len(dup)
    rows.append(dict(source=src, qtype="/".join(k for k in qtype if k), groups=n,
        unique_images=len(per_img), after_cap=capped, max_per_image=max(per_img.values()),
        unique_stem_gold=uniq_dup, unique_stems=len(stems),
        top_stem_share=round(stems.most_common(1)[0][1] / n, 3),
        stem_len_median=int(statistics.median(lens)),
        gold_pos=dict(sorted(pos.items())), n_options=dict(sorted(nopt.items()))))

cols = ["source", "qtype", "groups", "unique_images", "after_cap", "max_per_image", "unique_stem_gold", "unique_stems", "top_stem_share", "stem_len_median", "gold_pos", "n_options"]
with open(a.out + ".csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, cols); w.writeheader()
    for r in rows: w.writerow({k: (json.dumps(v) if isinstance(v, dict) else v) for k, v in r.items()})
json.dump(rows, open(a.out + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"{'source':14}{'groups':>8}{'imgs':>8}{'cap2':>8}{'maxImg':>7}{'uniqQG':>8}{'uniqQ':>7}{'topQ%':>7}{'len':>5}  gold_pos | n_options")
for r in rows:
    print(f"{r['source']:14}{r['groups']:>8}{r['unique_images']:>8}{r['after_cap']:>8}{r['max_per_image']:>7}{r['unique_stem_gold']:>8}{r['unique_stems']:>7}{r['top_stem_share']*100:>7.1f}{r['stem_len_median']:>5}  {r['gold_pos']} | {r['n_options']}")
print("files:", {k: v for k, v in files.items()})
