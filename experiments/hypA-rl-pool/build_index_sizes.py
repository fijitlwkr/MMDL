#!/usr/bin/env python3
"""Build index_sizes.json: {src: [width, height]} for the MMMU entries of the pHash index (read-only on the HF cache).

Entries that are not resolvable (MMMU-Pro, omr:*, id not found) are listed in the report and left out of the JSON;
d3_mx.py treats a left-out entry as "size unknown" (= flagged, conservative) unless --ignore_pro masks it.

Usage: python build_index_sizes.py --index_dir ../honey-data-v2/honey_stats/out/prep --out index_sizes.json
"""
import argparse, collections, glob, io, json, os
import pyarrow.parquet as pq
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument("--index_dir", required=True)
ap.add_argument("--out", default="index_sizes.json")
a = ap.parse_args()

meta = [json.loads(l)["src"] for l in open(os.path.join(a.index_dir, "mmmu_union_meta.jsonl"), encoding="utf-8")]
print("index entries:", len(meta))
roots = [os.path.expanduser("~/.cache/huggingface"), os.path.expanduser("~/2026f/MMDL")]
pqs = []
for rt in roots:
    pqs += glob.glob(os.path.join(rt, "**", "*.parquet"), recursive=True)
mm = {}
for p in sorted(set(pqs)):
    if "MMMU_Pro" in p:
        continue
    if "datasets--MMMU--MMMU" in p or "/MMMU/" in p:
        d_, b_ = os.path.basename(os.path.dirname(p)), os.path.basename(p)
        for sp in ("test", "validation", "dev"):
            if b_.startswith(sp + "-"):
                mm.setdefault((d_, sp), p)
print("MMMU parquet (subject, split):", len(mm))

need = collections.defaultdict(set)      # (parquet, col) -> ids
kinds = collections.Counter()
for s in meta:
    p = s.split("/")
    if s.startswith("MMMU/MMMU/") and len(p) >= 6:
        f = mm.get((p[2], p[3]))
        if f:
            need[(f, p[5])].add(p[4]); kinds["mmmu_lookup"] += 1
        else:
            kinds["mmmu_no_parquet"] += 1
    elif s.startswith("MMMU/MMMU_Pro/"):
        kinds["pro"] += 1
    else:
        kinds["other:" + s.split("/")[0]] += 1

sizes = {}
for (path, col), ids in sorted(need.items()):
    try:
        t = pq.read_table(path, columns=["id", col]).to_pylist()
    except Exception as e:  # noqa
        print("read fail", os.path.basename(path), col, e); continue
    subj, sp = os.path.basename(os.path.dirname(path)), os.path.basename(path).split("-")[0]
    for row in t:
        if row["id"] in ids and row[col] and row[col].get("bytes"):
            try:
                w, h = Image.open(io.BytesIO(row[col]["bytes"])).size
                sizes[f"MMMU/MMMU/{subj}/{sp}/{row['id']}/{col}"] = [w, h]
            except Exception:  # noqa
                pass
miss = [s for s in meta if s.startswith("MMMU/MMMU/") and s not in sizes]
json.dump(sizes, open(a.out, "w"))
print("kinds:", dict(kinds))
print(f"sizes resolved: {len(sizes)} | MMMU entries without size: {len(miss)} (e.g. {miss[:3]})")
