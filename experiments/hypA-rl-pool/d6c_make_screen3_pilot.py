#!/usr/bin/env python3
"""T8: build the MusiXQA pilot pre-screen package  screen_v3_pilot/  (read-only on inputs, standard library only).

  python3 d6c_make_screen3_pilot.py --mx_dir d4_mx_out --first_dir ../rft_pool/d4_out2 \
        --second_dir ../rft_pool/d4_out_screen2 --out screen_v3_pilot

Inputs
  --mx_dir     D4 output of the MusiXQA run (candidates_batch1.jsonl = 240 pilot items, heldout200.jsonl = 36 held-out items,
               candidates_reserve.jsonl is NOT screened now and is not packaged; images/)
  --first_dir  round-1 D4 output (candidates_batch1.jsonl, heldout200.jsonl, images/)
  --second_dir round-2 output (candidates_batch2.jsonl, screen_pkg/images/)
Refuses (stops with an error) when any pilot id, image file name or image content (sha256) already occurs in round 1 or 2.
Like d6b, it does not modify or bypass any duplicate-prevention logic of the earlier rounds.
Writes
  screen_v3_pilot/screen_batch3.jsonl    240 rows, to be run 8 times per item   (8 fields like screen_batch1/2)
  screen_v3_pilot/screen_heldout3.jsonl   36 rows, to be run 4 times per item
  screen_v3_pilot/images/, SHA256SUMS
  candidates_batch3.jsonl (full records: pilot + held-out), pilot_manifest.csv (per type / split counts)
"""
import argparse, collections, csv, hashlib, json, os, shutil, sys

ap = argparse.ArgumentParser()
ap.add_argument("--mx_dir", required=True)
ap.add_argument("--first_dir", required=True)
ap.add_argument("--second_dir", required=True)
ap.add_argument("--out", default="screen_v3_pilot")
a = ap.parse_args()
load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()

pilot = load(os.path.join(a.mx_dir, "candidates_batch1.jsonl"))
held = load(os.path.join(a.mx_dir, "heldout200.jsonl"))
reserve = load(os.path.join(a.mx_dir, "candidates_reserve.jsonl"))
rows = [("batch3", r) for r in pilot] + [("heldout3", r) for r in held]

used_id, used_name, used_sha = set(), set(), set()
for d, files, imgdir in ((a.first_dir, ("candidates_batch1.jsonl", "heldout200.jsonl"), None),
                         (a.second_dir, ("candidates_batch2.jsonl",), "screen_pkg")):
    for fn in files:
        for r in load(os.path.join(d, fn)):
            used_id.add(r["id"]); used_name.add(os.path.basename(r["image_path"]))
            p = os.path.join(d, imgdir, r["image_path"]) if imgdir else os.path.join(d, r["image_path"])
            if os.path.isfile(p):
                used_sha.add(sha(p))
print(f"earlier rounds: {len(used_id)} ids, {len(used_name)} image names, {len(used_sha)} image contents")

errs = []
ids = [r["id"] for _, r in rows]
if len(set(ids)) != len(ids):
    errs.append("duplicate ids inside the pilot package")
for kind, r in rows:
    src = os.path.join(a.mx_dir, r["image_path"])
    if not os.path.isfile(src):
        errs.append(f"missing image {r['image_path']}"); continue
    if r["id"] in used_id:
        errs.append(f"id overlap {r['id']}")
    if os.path.basename(r["image_path"]) in used_name:
        errs.append(f"image name overlap {r['image_path']}")
    if sha(src) in used_sha:
        errs.append(f"image content overlap {r['image_path']}")
if errs:
    sys.exit(f"ERROR: {len(errs)} problems, e.g. {errs[:3]}")

# pilot/held-out vs reserve: report only (reserve is screened later, in the main run)
pimg = {os.path.basename(r["image_path"]) for _, r in rows}
shared_reserve = [r["id"] for r in reserve if os.path.basename(r["image_path"]) in pimg]
print(f"reserve items that share an image with a pilot/held-out item: {len(shared_reserve)} {shared_reserve[:3]}")

pkg = a.out
os.makedirs(os.path.join(pkg, "images"), exist_ok=True)
keys = ["id", "source", "subset", "type", "n_options", "image_path", "prompt", "gold"]
f3 = open(os.path.join(pkg, "screen_batch3.jsonl"), "w", encoding="utf-8")
fh = open(os.path.join(pkg, "screen_heldout3.jsonl"), "w", encoding="utf-8")
full = open(os.path.join(os.path.dirname(os.path.abspath(pkg)), "candidates_batch3.jsonl") if False else os.path.join(pkg + "_meta_candidates_batch3.jsonl"), "w", encoding="utf-8")
for kind, r in rows:
    x = {k: r[k] for k in keys}
    if r["type"] == "mc":
        x["gold"] = r["gold"][0]       # bench64 format: a multiple-choice gold is a plain letter
    (f3 if kind == "batch3" else fh).write(json.dumps(x, ensure_ascii=False) + "\n")
    full.write(json.dumps(r, ensure_ascii=False) + "\n")
    dst = os.path.join(pkg, r["image_path"])
    if not os.path.exists(dst):
        try:
            os.link(os.path.join(a.mx_dir, r["image_path"]), dst)
        except OSError:
            shutil.copy2(os.path.join(a.mx_dir, r["image_path"]), dst)
f3.close(); fh.close(); full.close()

sums = []
for root, _, fs in os.walk(pkg):
    for fn in fs:
        if fn != "SHA256SUMS":
            p = os.path.join(root, fn)
            sums.append(f"{sha(p)}  {os.path.relpath(p, pkg)}")
open(os.path.join(pkg, "SHA256SUMS"), "w").write("\n".join(sorted(sums, key=lambda l: l.split('  ')[1])) + "\n")

cnt = collections.Counter((r["subset"], k) for k, r in rows)
with open(pkg + "_manifest.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["subset", "file", "items"])
    for (s, k), n in sorted(cnt.items()):
        w.writerow([s, "screen_batch3" if k == "batch3" else "screen_heldout3", n])
nb = sum(1 for k, _ in rows if k == "batch3"); nh = len(rows) - nb
print(f"items: batch3 {nb}, heldout3 {nh} | by subset: " + ", ".join(f"{s}:{sum(n for (ss, _), n in cnt.items() if ss == s)}" for s in sorted({s for s, _ in cnt})))
print(f"responses: batch3 {8 * nb} (8x) + heldout3 {4 * nh} (4x) = {8 * nb + 4 * nh}")
print("package:", pkg, "| full records:", pkg + "_meta_candidates_batch3.jsonl", "| manifest:", pkg + "_manifest.csv")
