#!/usr/bin/env python3
"""T6a: D3 for MusiXQA (decontaminate against the MMMU/MMMU-Pro pHash index, select per-type quotas).

Differences from d3_select_decontaminate.py (kept in the same directory; its helpers are imported unchanged):
  * the pool is d2_eligible_musixqa.jsonl (one file, all mx_types) and images are PNG files <image_dir>/<doc_id>.png
    (made by extract_tar_members.py), not parquet rows;
  * NO stem_cap and NO dup_stem_gold (decision c, 11/13): the template stem repeats by design;
    instead: per-type quotas, per-gold-value caps, stratified round-robin drawing;
  * image_cap (default 2) and pHash removal (<= --remove) / review (--remove+1 .. --review) are kept;
  * heldout comes from the test-origin pool (doc_id >= 86400), batch1/reserve from the train-origin pool;
  * rounds: if a type is short after decontamination it draws more (up to --max_rounds).
Output rows: D2 fields + split, image_file, phash, width, height, min_dist, nearest_src  (D4 reads them as is).

Usage (from the dir that holds d3_select_decontaminate.py and d2_scan_candidates.py, or pass --d3_dir):
  python d3_mx.py --pool OUT/d2_eligible_musixqa.jsonl --image_dir images --index_dir INDEX --out d3_mx_out
"""
import argparse, collections, csv, json, math, os, random, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
pre = argparse.ArgumentParser(add_help=False)
pre.add_argument("--d3_dir", default=None)
pre_a, _ = pre.parse_known_args()
sys.path.insert(0, pre_a.d3_dir or HERE)
try:
    from d3_select_decontaminate import load_index, hamming_many, norm, POP  # noqa: E402  (unchanged originals)
except SystemExit:
    raise
except Exception as e:  # noqa
    sys.exit(f"cannot import d3_select_decontaminate (pass --d3_dir): {e}")
import io, shutil  # noqa: E402
import imagehash  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

SEED = 3407
# type: (heldout, batch1, reserve)
QUOTA = {"mx_time": (4, 24, 48), "mx_clef": (4, 24, 48), "mx_bars": (4, 30, 60), "mx_key": (5, 36, 72),
         "mx_bpm": (4, 30, 60), "mx_pitch": (5, 36, 72), "mx_chord_read": (5, 30, 60), "mx_chord_est": (5, 30, 60)}
# max items per gold value, per split (heldout, batch1, reserve)
GOLD_CAP = {"mx_time": (2, 8, 16), "mx_clef": (2, 8, 16), "mx_bars": (1, 3, 6), "mx_key": (1, 3, 6),
            "mx_bpm": (1, 1, 1), "mx_pitch": (99, 99, 99), "mx_chord_read": (1, 2, 4), "mx_chord_est": (1, 2, 4)}
# pitch: max items per clef per split
CLEF_CAP = {"mx_pitch": (3, 18, 36)}
SPLITS = ["heldout", "batch1", "reserve"]


def stratum(r):
    t = r["mx_type"]
    if t == "mx_bpm":
        return int(r["gold_text"].split()[0]) // 10
    if t == "mx_pitch":
        return (r["clef"], r["n_notes"])
    return r["gold_text"]


class Drawer:
    """stratified round-robin over a candidate list; image_cap is global across all drawers."""

    def __init__(self, rows, tag, img_count, image_cap):
        rnd = random.Random(f"{SEED}-{tag}")
        by = collections.defaultdict(list)
        for r in rows:
            by[stratum(r)].append(r)
        for v in by.values():
            rnd.shuffle(v)
        self.by, self.rnd, self.img, self.cap = by, rnd, img_count, image_cap
        self.st = collections.Counter(pool=len(rows))

    def draw(self, n):
        out = []
        while len(out) < n:
            keys = [k for k, v in self.by.items() if v]
            if not keys:
                break
            self.rnd.shuffle(keys)
            for k in keys:
                if len(out) >= n:
                    break
                r = self.by[k].pop()
                self.st["scanned"] += 1
                if self.img[r["image_key"]] >= self.cap:
                    self.st["image_cap"] += 1
                    continue
                self.img[r["image_key"]] += 1
                out.append(r)
        self.st["drawn"] += len(out)
        return out


def assign(clean, quota, gold_cap, clef_cap, names):
    """group items by image, fill splits in order; returns (list[(row, split)], stats)."""
    left = dict(zip(names, quota))
    gcount = {s: collections.Counter() for s in names}
    ccount = {s: collections.Counter() for s in names}
    groups, order = collections.defaultdict(list), []
    for r in clean:
        if r["image_key"] not in groups:
            order.append(r["image_key"])
        groups[r["image_key"]].append(r)
    out, st = [], collections.Counter()
    for k in order:
        grp = groups[k]
        placed = False
        for ni, s in enumerate(names):
            gc = gold_cap[ni]
            cc = clef_cap[ni] if clef_cap else None
            if left[s] < len(grp):
                continue
            tg, tc = collections.Counter(), collections.Counter()
            for r in grp:
                tg[r["gold_text"]] += 1
                tc[r.get("clef")] += 1
            if any(gcount[s][g] + n > gc for g, n in tg.items()):
                continue
            if cc is not None and any(ccount[s][c] + n > cc for c, n in tc.items()):
                continue
            for r in grp:
                out.append((r, s)); left[s] -= 1
                gcount[s][r["gold_text"]] += 1; ccount[s][r.get("clef")] += 1
            placed = True
            break
        if not placed:
            st["unused_cap_or_quota"] += len(grp)
    st["short_of_quota"] = sum(left.values())
    return out, st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pool", required=True)
    ap.add_argument("--image_dir", required=True)
    ap.add_argument("--index_dir", required=True)
    ap.add_argument("--out", default="d3_mx_out")
    ap.add_argument("--d3_dir", default=None)
    ap.add_argument("--image_cap", type=int, default=2)
    ap.add_argument("--remove", type=int, default=8)
    ap.add_argument("--review", type=int, default=12)
    ap.add_argument("--oversample", type=float, default=1.3)
    ap.add_argument("--max_rounds", type=int, default=6)
    ap.add_argument("--only", nargs="+", default=None)
    ap.add_argument("--quota", action="append", default=[], metavar="TYPE=H,Q,R")
    ap.add_argument("--ignore_pro", action="store_true",
                    help="mask MMMU-Pro (and omr:*) index entries: the evaluation is MMMU-val only (user decision 11/14)")
    ap.add_argument("--aspect_sizes", default=None, help="index_sizes.json from build_index_sizes.py; enables the aspect rule")
    ap.add_argument("--aspect_tol", type=float, default=0.10,
                    help="a neighbour within --review counts only if its size is unknown or |aspect/page-1| <= tol")
    a = ap.parse_args()
    for item in a.quota:
        k, _, v = item.partition("=")
        QUOTA[k] = tuple(int(x) for x in v.split(","))

    t0 = time.time()
    meta, idx = load_index(a.index_dir)
    pc = POP[idx.view(np.uint8).reshape(-1, 8)].sum(axis=1)
    print(f"index: {len(idx)} hashes, mean popcount {pc.mean():.1f} (random 64-bit = 32)")
    ign = np.zeros(len(meta), bool)
    if a.ignore_pro:
        ign = np.array([m.startswith("MMMU/MMMU_Pro/") or m.startswith("omr:") for m in meta])
        print(f"ignore_pro: masked {int(ign.sum())} of {len(meta)} index entries")
    asp = None
    if a.aspect_sizes:
        sz = json.load(open(a.aspect_sizes))
        asp = np.array([(sz[m][0] / sz[m][1]) if m in sz else np.nan for m in meta])
        print(f"aspect rule: tol {a.aspect_tol}; sizes known for {int((~np.isnan(asp)).sum())} entries "
              f"({int((np.isnan(asp) & ~ign).sum())} unknown -> always counted)")
    pool = [json.loads(l) for l in open(a.pool, encoding="utf-8")]
    by_ts = collections.defaultdict(list)
    for r in pool:
        by_ts[(r["mx_type"], r["split_origin"])].append(r)
    for sub in ("d3_images", "d3_review"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)
    img_count = collections.Counter()
    selected, removed = [], []
    report = {"args": vars(a), "per_type": {}}
    rows_csv = []

    def process(rows):
        """extract + pHash + contamination test -> (clean rows, stats)"""
        st = collections.Counter()
        clean = []
        for r in rows:
            fp = os.path.join(a.image_dir, f"{r['doc_id']}.png")
            try:
                im = Image.open(fp); im.load()
            except Exception:  # noqa
                st["image_missing_or_bad"] += 1
                continue
            r["_h"] = int(str(imagehash.phash(im, hash_size=8)), 16)
            r["_wh"] = list(im.size); r["_fp"] = fp
            d = hamming_many(idx, r["_h"]).astype(np.int32)
            if ign.any():
                d = np.where(ign, 99, d)
            j = int(d.argmin()); r["min_dist_raw"] = int(d[j]); r["nearest_src"] = meta[j]
            if asp is not None:     # a neighbour counts only if its size is unknown or its aspect is close to this page
                page = im.size[0] / im.size[1]
                flagged = (d <= a.review) & (np.isnan(asp) | (np.abs(asp / page - 1) <= a.aspect_tol))
                d = np.where(flagged, d, 99)
            md = int(d.min())
            if md < 99:
                r["nearest_src"] = meta[int(d.argmin())]
            r["min_dist"] = md
            if md <= a.remove:
                st["contaminated"] += 1
                removed.append({k: v for k, v in r.items() if not k.startswith("_")})
            elif md <= a.review:
                st["review"] += 1
                shutil.copyfile(fp, os.path.join(a.out, "d3_review", f"{r['item_id']}__d{md}.png"))
                removed.append({**{k: v for k, v in r.items() if not k.startswith("_")}, "review": True})
            else:
                clean.append(r)
        return clean, st

    for typ in QUOTA:
        if a.only and typ not in a.only:
            continue
        H, Q, R = QUOTA[typ]
        gcap, ccap = GOLD_CAP[typ], CLEF_CAP.get(typ)
        rep_t = {}
        for origin, names, quota, ni0 in (("test", ["heldout"], (H,), 0), ("train", ["batch1", "reserve"], (Q, R), 1)):
            rows = by_ts.get((typ, origin), [])
            target = sum(quota)
            gc = gcap[ni0:ni0 + len(names)]
            cc = ccap[ni0:ni0 + len(names)] if ccap else None
            dr = Drawer(rows, f"{typ}-{origin}", img_count, a.image_cap)
            clean_all, st_all, assigned, ast = [], collections.Counter(), [], collections.Counter()
            need = int(math.ceil(target * a.oversample))
            for rnd_i in range(a.max_rounds):
                drawn = dr.draw(need)
                if not drawn:
                    break
                clean, st = process(drawn)
                st_all.update(st)
                clean_all += clean
                assigned, ast = assign(clean_all, quota, gc, cc, names)
                if ast["short_of_quota"] == 0:
                    break
                need = int(math.ceil(ast["short_of_quota"] * 1.6)) + 3
            st_all.update(dr.st)
            st_all["rounds"] = rnd_i + 1
            st_all.update(ast)
            # write kept
            for r, s in assigned:
                fn = f"{r['item_id']}.png"
                shutil.copyfile(r["_fp"], os.path.join(a.out, "d3_images", fn))
                row = {k: v for k, v in r.items() if not k.startswith("_")}
                row.update(split=s, image_file=f"d3_images/{fn}", phash=f"{r['_h']:016x}", width=r["_wh"][0], height=r["_wh"][1])
                selected.append(row); st_all["kept_" + s] += 1
            rep_t[origin] = dict(st_all)
            rows_csv.append([typ, origin, len(rows), target] + [st_all.get(k, 0) for k in
                             ("scanned", "image_cap", "image_missing_or_bad", "contaminated", "review", "unused_cap_or_quota", "short_of_quota", "rounds")])
        report["per_type"][typ] = rep_t
        print(f"[{typ}] " + " | ".join(f"{o}: " + ", ".join(f"{k}={v}" for k, v in s.items() if k in
              ("pool", "scanned", "contaminated", "review", "image_cap", "short_of_quota", "kept_heldout", "kept_batch1", "kept_reserve", "rounds"))
              for o, s in rep_t.items()), flush=True)

    with open(os.path.join(a.out, "d3_selected.jsonl"), "w", encoding="utf-8") as f:
        for r in selected:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(a.out, "d3_removed.jsonl"), "w", encoding="utf-8") as f:
        for r in removed:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(a.out, "filter_counts_d3.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["mx_type", "origin", "pool", "target", "scanned", "image_cap", "image_missing_or_bad", "contaminated", "review", "unused_cap_or_quota", "short_of_quota", "rounds"])
        w.writerows(rows_csv)
    # near-duplicate check inside the selection (informational)
    hs = np.array([int(r["phash"], 16) for r in selected], dtype=np.uint64) if selected else np.zeros(0, np.uint64)
    close = 0
    for i in range(len(hs)):
        if i + 1 < len(hs):
            close += int((hamming_many(hs[i + 1:], int(hs[i])) <= 2).sum())
    allr = selected + removed
    report["min_dist_hist"] = dict(sorted(collections.Counter(min(r["min_dist"] // 4 * 4, 32) for r in allr).items()))
    report["min_dist_raw_hist"] = dict(sorted(collections.Counter(min(r.get("min_dist_raw", r["min_dist"]) // 4 * 4, 32) for r in allr).items()))
    report["kept_by_split"] = {f"{t}/{s}": n for (t, s), n in sorted(collections.Counter((r["mx_type"], r["split"]) for r in selected).items())}
    report["selected_pairs_phash_le2"] = close
    json.dump(report, open(os.path.join(a.out, "d3_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("min Hamming histogram, rule applied (bucket start: count):", report["min_dist_hist"])
    print("min Hamming histogram, raw (Pro masked):", report["min_dist_raw_hist"])
    print("selected pairs with pHash distance <= 2 (informational):", close)
    print("kept by split:", dict(collections.Counter(r["split"] for r in selected)))
    print(f"removed/review: {len(removed)} | {time.time() - t0:.0f}s | wrote {a.out}/")


if __name__ == "__main__":
    main()
