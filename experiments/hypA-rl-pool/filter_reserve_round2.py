#!/usr/bin/env python3
"""2차 OMR reserve에서 1차 batch1/heldout과 겹치는 행을 걸러 새 폴더에 쓴다. d6b의 중복 검사는 건드리지 않는다.
제거 규칙(d6b의 규칙보다 엄격): id 일치, 이미지 파일명 일치, 이미지 내용(sha256) 일치.
입력 폴더는 읽기만 한다. 출력 폴더가 이미 있으면 중단한다. 1차 heldout과 하나라도 겹치면 아무것도 쓰지 않고 비정상 종료한다.
실행(rft_pool/): python3 -I filter_reserve_round2.py --first_dir d4_out2 --omr_dir d4_out_omr2 --out d4_out_omr2f
"""
import argparse, hashlib, json, os, sys
from collections import Counter
ap = argparse.ArgumentParser()
ap.add_argument("--first_dir", required=True); ap.add_argument("--omr_dir", required=True); ap.add_argument("--out", required=True)
a = ap.parse_args()
if os.path.exists(a.out): sys.exit(f"ERROR: {a.out} already exists (거부: 덮어쓰지 않음)")
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
rows = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
used_id, used_name, used_sha = {}, {}, {}
for name, split in (("candidates_batch1.jsonl", "batch1"), ("heldout200.jsonl", "heldout")):
    for r in rows(os.path.join(a.first_dir, name)):
        used_id[r["id"]] = split; used_name.setdefault(os.path.basename(r["image_path"]), (r["id"], split))
        p = os.path.join(a.first_dir, r["image_path"])
        if not os.path.isfile(p): sys.exit(f"ERROR: 1차 이미지 없음: {p} (내용 비교 불가, 중단)")
        used_sha.setdefault(sha(p), (r["id"], split))
lines = [l for l in open(os.path.join(a.omr_dir, "candidates_reserve.jsonl"), encoding="utf-8") if l.strip()]
kept, dropped = [], []
for l in lines:
    r = json.loads(l)
    p = os.path.join(a.omr_dir, r["image_path"])
    if not os.path.isfile(p): sys.exit(f"ERROR: 2차 이미지 없음: {p}")
    if r["id"] in used_id: dropped.append((r["id"], "id", r["id"], used_id[r["id"]])); continue
    n = os.path.basename(r["image_path"])
    if n in used_name: dropped.append((r["id"], "image_name", *used_name[n])); continue
    h = sha(p)
    if h in used_sha: dropped.append((r["id"], "image_content", *used_sha[h])); continue
    kept.append(l)
held = [d for d in dropped if d[3] == "heldout"]
print(f"입력 {len(lines)}행 | 제거 {len(dropped)} {dict(Counter(d[1] for d in dropped))} | 1차 분할별 {dict(Counter(d[3] for d in dropped))} | 유지 {len(kept)}")
if held:
    sys.exit(f"STOP: 1차 heldout과 겹친 행 {len(held)}건 {[d[0] for d in held][:5]} - 아무것도 쓰지 않음. 원인부터 확인할 것.")
os.makedirs(a.out)
open(os.path.join(a.out, "candidates_reserve.jsonl"), "w", encoding="utf-8").writelines(kept)
os.symlink(os.path.relpath(os.path.realpath(os.path.join(a.omr_dir, "images")), os.path.realpath(a.out)), os.path.join(a.out, "images"))
with open(os.path.join(a.out, "DROPPED.tsv"), "w", encoding="utf-8") as f:
    f.write("id\treason\tround1_id\tround1_split\n")
    for d in dropped: f.write("\t".join(d) + "\n")
print("쓴 곳:", a.out, "(candidates_reserve.jsonl, images -> 심볼릭 링크, DROPPED.tsv)")
