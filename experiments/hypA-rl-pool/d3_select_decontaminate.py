#!/usr/bin/env python3
"""D3: draw candidates from the D2 eligible pools, remove MMMU / MMMU-Pro look-alike images, split by image.

Read-only on all inputs. Writes only to --out (default d3_out/):
  d3_selected.jsonl   one row per kept item: D2 fields + split (heldout|batch1|reserve), image_file, phash, min_dist, nearest_src
  d3_removed.jsonl    items dropped for contamination (min Hamming <= --remove) with the nearest MMMU image
  d3_images/          the image of every kept item, <item_id>.<ext>   (needed later by D6/D8)
  d3_review/          images with --remove < min Hamming <= --review (human check; NOT in d3_selected)
  d3_report.json      per-source counts of every filter

Steps per source (sources processed in a fixed order, shuffle seed 3407):
  1. shuffle the D2 eligible groups; drop (stem, gold) duplicates; cap identical stems (--stem_cap);
     cap questions per image across ALL sources (--image_cap, default 2; image = Honey pHash or OMR sha1)
  2. take the first (heldout+batch1+reserve) * OVERSAMPLE[source] groups that pass
  3. extract their images from the original parquet files, compute pHash (imagehash.phash, hash_size=8)
  4. Hamming distance to the MMMU/MMMU-Pro index: <= 8 removed, 9..12 set aside for review
  5. assign whole images to heldout, then batch1, then reserve (an image never spans two splits)
Counts of steps 1-2 cover only the scanned prefix of the shuffled pool (it stops once enough groups are drawn).

Run from rft_pool/ with the honey_stats venv python (needs pyarrow, pillow, numpy, imagehash):
  python d3_select_decontaminate.py d2_out d2_out_v3 d2_out_v3b --index_dir ../honey-data-v2/honey_stats/out/prep
"""
import argparse
import glob
import hashlib
import io
import json
import os
import random
import re
import shutil
import sys
from collections import Counter, defaultdict

import numpy as np
import pyarrow.parquet as pq
from PIL import Image

try:
    import imagehash
except ImportError:
    sys.exit("imagehash is missing: run  <venv python> -m pip install imagehash")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d2_scan_candidates as d2  # CFG defaults, expand(), shard_no()

# source: (heldout, batch1, reserve) -- agreed composition, 2,200 screening candidates + 200 held-out
QUOTA = {
    "omr": (80, 800, 320),
    "ai2d": (26, 300, 120),
    "scienceqa": (16, 200, 80),
    "mathv360k_tqa": (10, 150, 60),
    "chartqa": (16, 200, 80),
    "geometry3k": (16, 200, 80),
    "tqa": (16, 200, 80),
    "tallyqa": (20, 150, 60),
}
ORDER = ["omr", "mathv360k_tqa", "ai2d", "scienceqa", "geometry3k", "chartqa", "tqa", "tallyqa"]
STEM_CAP = {"omr": 3, "chartqa": 10, "geometry3k": 10}  # others: --stem_cap
# draw this many times the quota; sources with many 9..12 review hits (simple white-background images) need more
OVERSAMPLE = {"omr": 1.25, "mathv360k_tqa": 1.5, "ai2d": 1.2, "scienceqa": 1.25, "geometry3k": 1.9,
              "chartqa": 2.2, "tqa": 1.15, "tallyqa": 1.15}
SEED = 3407

norm = lambda s: re.sub(r"\W+", " ", (s or "").lower()).strip()
POP = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def hamming_many(idx, h):
    x = np.bitwise_xor(idx, np.uint64(h)).view(np.uint8).reshape(-1, 8)
    return POP[x].sum(axis=1)


def load_index(index_dir):
    meta = [json.loads(l)["src"] for l in open(os.path.join(index_dir, "mmmu_union_meta.jsonl"), encoding="utf-8")]
    arr = np.load(os.path.join(index_dir, "mmmu_union_phash.npy"))
    if arr.dtype == np.uint64 and arr.ndim == 1:
        idx = arr
    elif arr.dtype == np.bool_ and arr.shape[1:] in ((64,), (8, 8)):
        idx = np.packbits(arr.reshape(len(arr), 64), axis=1).view(">u8").reshape(-1).astype(np.uint64)
    elif arr.dtype == np.uint8 and arr.shape[1:] == (8,):
        idx = arr.view(">u8").reshape(-1).astype(np.uint64)
    else:
        sys.exit(f"unsupported index layout dtype={arr.dtype} shape={arr.shape}")
    if len(idx) != len(meta):
        sys.exit(f"index rows {len(idx)} != meta rows {len(meta)}")
    return meta, idx


def load_pool(dirs):
    files = {}
    for d in dirs:
        for f in glob.glob(os.path.join(d, "d2_eligible_*.jsonl")):
            files[os.path.basename(f)[len("d2_eligible_"):-len(".jsonl")]] = f
    return files


def fetch_rows(path, col, rows):
    """-> {row: bytes} reading only the row groups that hold the wanted rows."""
    pf = pq.ParquetFile(path)
    want = sorted(set(rows))
    out, start, k = {}, 0, 0
    for g in range(pf.num_row_groups):
        n = pf.metadata.row_group(g).num_rows
        mine = []
        while k < len(want) and want[k] < start + n:
            mine.append(want[k]); k += 1
        if mine:
            tbl = pf.read_row_group(g, columns=[col])
            for r in mine:
                v = tbl.slice(r - start, 1).to_pylist()[0][col]
                if isinstance(v, list):
                    v = v[0] if v else None
                out[r] = (v or {}).get("bytes")
        start += n
        if k >= len(want):
            break
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", nargs="+", help="D2 output dirs; for a repeated source the LAST dir wins")
    ap.add_argument("--index_dir", required=True, help="dir with mmmu_union_meta.jsonl + mmmu_union_phash.npy")
    ap.add_argument("--out", default="d3_out")
    ap.add_argument("--omr_glob", action="append", default=None)
    ap.add_argument("--glob", action="append", default=[], metavar="NAME=PATTERN")
    ap.add_argument("--image_cap", type=int, default=2)
    ap.add_argument("--stem_cap", type=int, default=5)
    ap.add_argument("--remove", type=int, default=8)
    ap.add_argument("--review", type=int, default=12)
    ap.add_argument("--only", nargs="+", default=None, help="debug: restrict to these sources")
    ap.add_argument("--quota", action="append", default=[], metavar="SRC=H,Q,R",
                    help="override heldout,batch1,reserve of a source, e.g. omr=80,800,1320 (repeatable)")
    ap.add_argument("--drop_long_only", action="store_true",
                    help="Honey sources: drop groups whose entries are all cot_level=long (pre-screen: 13-56%% all-wrong vs <7%%)")
    ap.add_argument("--require_answer_consist", action="store_true",
                    help="Honey sources: drop groups without provenance.answer_consist (ChartQA: 46%% all-wrong vs 7.5%%)")
    ap.add_argument("--blocklist", default=None, help="text file, one item_id per line (# comments ok): never selected")
    a = ap.parse_args()

    for item in a.quota:
        k, _, v = item.partition("=")
        QUOTA[k] = tuple(int(x) for x in v.split(","))
    block = set()
    if a.blocklist:
        block = {l.split("#")[0].strip() for l in open(a.blocklist, encoding="utf-8")} - {""}
        print(f"blocklist: {len(block)} ids")
    meta, idx = load_index(a.index_dir)
    pc = POP[idx.view(np.uint8).reshape(-1, 8)].sum(axis=1)
    pref = Counter(m.split("/")[0] + "/" + m.split("/")[1] if "/" in m else m for m in meta)
    print(f"index: {len(idx)} hashes, mean popcount {pc.mean():.1f} (random 64-bit = 32), prefixes {dict(pref)}")
    files = load_pool(a.dirs)
    print("pools:", {k: v for k, v in sorted(files.items())})

    over = {}
    for item in a.glob:
        n, _, p = item.partition("=")
        over.setdefault(n, []).append(p)
    omr_g = a.omr_glob or ["~/.cache/huggingface/hub/datasets--neginb--OpenMedReason/snapshots/*/data/train-*.parquet"]
    locate = {"omr": {d2.shard_no(p): p for p in d2.expand(omr_g)}}
    for n, c in d2.CFG.items():
        m = {}
        for p in d2.expand(over.get(n) or c["default"]):
            m.setdefault(os.path.basename(p), p)
        locate[n] = m

    for sub in ("d3_images", "d3_review"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)
    report = {"args": vars(a), "per_source": {}}
    img_count = Counter()
    selected, removed = [], []
    agree = Counter()

    for src in ORDER:
        if src not in files or (a.only and src not in a.only):
            print(f"[{src}] no pool, skipped")
            continue
        H, Q, R = QUOTA[src]
        need = int(np.ceil((H + Q + R) * OVERSAMPLE[src]))
        rows = [json.loads(l) for l in open(files[src], encoding="utf-8")]
        rnd = random.Random(f"{SEED}-{src}")
        rnd.shuffle(rows)
        st = Counter(pool=len(rows))
        seen_qg, stem_n, drawn = set(), Counter(), []
        for r in rows:
            if len(drawn) >= need:
                break
            st["scanned"] += 1
            if r["item_id"] in block:
                st["blocklisted"] += 1; continue
            if src != "omr":
                if a.drop_long_only and r.get("cot_levels") == ["long"]:
                    st["long_only_dropped"] += 1; continue
                if a.require_answer_consist and not r.get("has_answer_consist"):
                    st["no_answer_consist_dropped"] += 1; continue
            key = r.get("image_key") or r.get("image_sha1")
            qg = (norm(r["stem"]), norm(str(r.get("gold_text", r.get("gold")))))
            if qg in seen_qg:
                st["dup_stem_gold"] += 1; continue
            if stem_n[(norm(r["stem"]))] >= STEM_CAP.get(src, a.stem_cap):
                st["stem_cap"] += 1; continue
            if img_count[key] >= a.image_cap:
                st["image_cap"] += 1; continue
            seen_qg.add(qg); stem_n[norm(r["stem"])] += 1; img_count[key] += 1
            r["_key"] = key
            drawn.append(r)
        st["drawn"] = len(drawn)

        # ---- extract images + pHash
        by_file = defaultdict(list)
        for r in drawn:
            if src == "omr":
                path = locate["omr"].get(r["shard"])
            else:
                path = locate[src].get(r["source_file"])
            if not path:
                st["parquet_not_found"] += 1; r["_bad"] = True; continue
            by_file[(path, "image" if src == "omr" else "images")].append(r)
        for (path, col), lst in by_file.items():
            got = fetch_rows(path, col, [r["row"] for r in lst])
            for r in lst:
                b = got.get(r["row"])
                try:
                    im = Image.open(io.BytesIO(b)); im.load()
                    r["_h"] = int(str(imagehash.phash(im, hash_size=8)), 16)
                    r["_fmt"] = (im.format or "PNG").lower().replace("jpeg", "jpg")
                    r["_wh"] = list(im.size); r["_bytes"] = b
                except Exception as e:  # noqa
                    st["image_decode_fail"] += 1; r["_bad"] = True
        clean = []
        for r in drawn:
            if r.get("_bad"):
                continue
            d = hamming_many(idx, r["_h"])
            j = int(d.argmin()); md = int(d[j])
            r["min_dist"], r["nearest_src"] = md, meta[j]
            prov = (r.get("image_key") or "")
            if src != "omr" and re.fullmatch(r"[0-9a-f]{16}", prov):
                agree["match" if bin(int(prov, 16) ^ r["_h"]).count("1") <= 2 else "mismatch"] += 1
            if md <= a.remove:
                st["contaminated_le_%d" % a.remove] += 1
                removed.append({k: v for k, v in r.items() if not k.startswith("_")})
            elif md <= a.review:
                st["review_%d_%d" % (a.remove + 1, a.review)] += 1
                open(os.path.join(a.out, "d3_review", f"{r['item_id']}__d{md}.{r['_fmt']}"), "wb").write(r["_bytes"])
                removed.append({**{k: v for k, v in r.items() if not k.startswith("_")}, "review": True})
            else:
                clean.append(r)
        # ---- split by whole image
        groups, order = defaultdict(list), []
        for r in clean:
            if r["_key"] not in groups:
                order.append(r["_key"])
            groups[r["_key"]].append(r)
        left = {"heldout": H, "batch1": Q, "reserve": R}
        names = ["heldout", "batch1", "reserve"]
        cur = 0
        for k in order:
            while cur < 3 and left[names[cur]] == 0:
                cur += 1
            if cur == 3:
                st["unused_after_quota"] += len(groups[k]); continue
            for r in groups[k]:
                if left[names[cur]] == 0:
                    st["trimmed_same_image"] += 1; continue
                left[names[cur]] -= 1
                ext = r["_fmt"]
                fn = f"{r['item_id']}.{ext}"
                open(os.path.join(a.out, "d3_images", fn), "wb").write(r["_bytes"])
                row = {k2: v for k2, v in r.items() if not k2.startswith("_")}
                row.update(split=names[cur], image_file=f"d3_images/{fn}", phash=f"{r['_h']:016x}", width=r["_wh"][0], height=r["_wh"][1])
                selected.append(row); st["kept_" + names[cur]] += 1
        st["short_of_quota"] = sum(left.values())
        report["per_source"][src] = dict(st)
        print(f"[{src}] quota H/Q/R {H}/{Q}/{R} | " + ", ".join(f"{k}={v}" for k, v in st.items()), flush=True)

    report["provided_vs_computed_phash"] = dict(agree)
    tot = sum(agree.values())
    if tot and agree["match"] / tot < 0.9:
        print(f"\n[WARNING] provided Honey pHash and recomputed pHash agree for only {agree['match']}/{tot}. "
              "The index packing or hash algorithm may differ; Hamming results are NOT trustworthy.", file=sys.stderr)
    with open(os.path.join(a.out, "d3_selected.jsonl"), "w", encoding="utf-8") as f:
        for r in selected:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(a.out, "d3_removed.jsonl"), "w", encoding="utf-8") as f:
        for r in removed:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    # min-distance histogram of kept + removed (is anything near the threshold?)
    allr = selected + removed
    report["min_dist_hist"] = dict(sorted(Counter(min(r["min_dist"] // 4 * 4, 32) for r in allr).items()))
    report["kept_by_split"] = dict(Counter((r["source"], r["split"]) for r in selected).most_common()) and \
        {f"{s}/{sp}": n for (s, sp), n in sorted(Counter((r["source"], r["split"]) for r in selected).items())}
    json.dump(report, open(os.path.join(a.out, "d3_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\nprovided vs recomputed pHash (Hamming<=2):", dict(agree))
    print("min Hamming distance histogram (bucket start: count):", report["min_dist_hist"])
    print("kept:", report["kept_by_split"])
    print(f"removed/review: {len(removed)}  | wrote {a.out}/")


if __name__ == "__main__":
    main()
