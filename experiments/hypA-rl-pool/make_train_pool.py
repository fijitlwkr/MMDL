#!/usr/bin/env python3
"""D8 학습 파일 병합: 확정 풀(pool_mixed_final.jsonl, 505) + 악보 섞임(주) 문항 -> swift GRPO 입력(train.jsonl).

입력은 읽기만 하고, 결과는 새 폴더(--out)에만 쓴다. 이미지는 --out/images/ 로 복사한다(원본 불변).
  pool_mixed_final.jsonl : d7 문항 통계(프롬프트·이미지 없음) -> id 로 screen_batch*.jsonl 에서 프롬프트·이미지·gold 를 가져온다.
  p8_items.jsonl         : P8 문항 통계. source == musixqa 이고 mixed == true(섞임(주)) 인 문항만 쓴다.
  --lookup               : screen_batch1.jsonl, screen_batch2.jsonl, screen_batch3.jsonl (이미지는 각 파일 폴더 기준 image_path)

출력 행(D8 스펙, hypA_rl_data_handoff_20261109.md 4절):
  {"messages":[{"role":"user","content":"<image>"+prompt}], "images":["images/<id>.<ext>"], "gold":["B"],
   "qtype":"mc"|"open", "item_id":..., "bench_source":<source>}
순서: 소스 그룹(omr / musixqa / 기타)별로 시드 3407 로 섞고, 그룹 비율이 앞에서부터 고르게 퍼지도록 끼워 넣는다
      (한 스텝 16문제에 비율이 비슷하게 들어간다). 앞 480개가 30스텝분이다.

  python3 make_train_pool.py --pool pool_mixed_final.jsonl --music p8_out/p8_items.jsonl \
      --lookup A/screen_batch1.jsonl B/screen_batch2.jsonl C/screen_batch3.jsonl --out train_pool_v1 \
      [--exclude_ids heldout_ids.txt|screen_heldout3.jsonl ...] [--image_prefix images]
"""
import argparse
import collections
import csv
import hashlib
import json
import os
import random
import shutil
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--pool", required=True)
ap.add_argument("--music", required=True)
ap.add_argument("--lookup", nargs="+", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--exclude_ids", nargs="*", default=[], help="학습에 들어가면 안 되는 id 목록(jsonl 은 id 필드, 그 외는 한 줄에 id 하나)")
ap.add_argument("--image_prefix", default="images", help="train.jsonl 안의 이미지 경로 앞부분(팀원 pod 기준과 맞춘다)")
ap.add_argument("--seed", type=int, default=3407)
ap.add_argument("--allow_missing", action="store_true", help="룩업에 없는 id 가 있어도 중단하지 않고 보고만 한다(기본은 중단)")
a = ap.parse_args()

loadj = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
problems = []

# 1) 대상 id
pool = loadj(a.pool)
music = [r for r in loadj(a.music) if r.get("source") == "musixqa" and r.get("mixed")]
want = []
seen = set()
for r in pool:
    want.append((r["id"], "pool", r.get("round")))
for r in music:
    want.append((r["id"], "music", "p3"))
ids = [w[0] for w in want]
dup = [k for k, c in collections.Counter(ids).items() if c > 1]
if dup:
    problems.append(f"id 중복 {len(dup)}: {dup[:5]}")
print(f"대상: 풀 {len(pool)} + 악보 {len(music)} = {len(want)}")

# 2) 룩업
lookup = {}
for p in a.lookup:
    root = os.path.dirname(os.path.abspath(p))
    for r in loadj(p):
        if r["id"] in lookup:
            problems.append(f"룩업 id 중복: {r['id']} ({p})")
        lookup[r["id"]] = (r, root)
print(f"룩업 행 {len(lookup)} ({len(a.lookup)}개 파일)")

# 3) 제외 목록
excl = set()
for p in a.exclude_ids:
    if p.endswith(".jsonl"):
        excl |= {r["id"] for r in loadj(p)}
    else:
        excl |= {l.strip() for l in open(p, encoding="utf-8") if l.strip()}
hit = [i for i in ids if i in excl]
if hit:
    problems.append(f"제외 목록과 겹침 {len(hit)}: {hit[:5]}")

# 4) 행 만들기
import re as _re
def gold_mode_of(r, gold):
    """주관식 채점 방식. 룩업에 gold_mode 가 있으면 그대로, 없으면 출처로 추정(tallyqa int / chartqa 숫자면 rel5 아니면 text). 객관식은 빈 문자열."""
    if r["type"] != "open":
        return ""
    if r.get("gold_mode") in ("int", "rel5", "text"):
        return r["gold_mode"]
    s = (r.get("source") or "").lower()
    if "tallyqa" in s:
        return "int"
    if "chartqa" in s:
        return "rel5" if all(_re.fullmatch(r"-?[\d,]*\.?\d+%?", str(g).strip()) for g in gold) else "text"
    return "text"
rows, missing = [], []
for i, kind, rnd in want:
    if i not in lookup:
        missing.append(i)
        continue
    r, root = lookup[i]
    gold = r["gold"] if isinstance(r["gold"], list) else [r["gold"]]
    img_src = os.path.join(root, r["image_path"])
    if not os.path.exists(img_src):
        problems.append(f"이미지 없음: {i} -> {img_src}")
        continue
    ext = os.path.splitext(img_src)[1] or ".png"
    rows.append({"item_id": i, "kind": kind, "round": rnd, "source": r["source"], "subset": r.get("subset"), "qtype": r["type"],
                 "n_options": r.get("n_options"), "prompt": r["prompt"], "gold": gold, "img_src": img_src, "img_name": f"{i}{ext}",
                 "gold_mode": gold_mode_of(r, gold)})
if missing:
    msg = f"룩업에 없는 id {len(missing)}: {missing[:5]}"
    if a.allow_missing:
        problems.append(msg)
    else:
        sys.exit("중단: " + msg + "\n(--lookup 에 screen_batch 파일이 빠졌는지 확인. 보고만 하려면 --allow_missing)")

# 5) 형식 검사
for r in rows:
    if r["qtype"] == "mc":
        n = r["n_options"]
        letters = "ABCDE"[: n] if n else "ABCDE"
        if len(r["gold"]) != 1 or r["gold"][0] not in letters:
            problems.append(f"gold 형식 이상: {r['item_id']} gold={r['gold']} n_options={n}")
        if not r["prompt"].startswith("Question:") or not r["prompt"].rstrip().endswith("Please select the correct answer from the options above."):
            problems.append(f"객관식 프롬프트 형식 이상: {r['item_id']}")
    elif r["qtype"] == "open":
        if not r["gold"] or any(not str(g).strip() for g in r["gold"]):
            problems.append(f"단답 gold 비어 있음: {r['item_id']}")
    else:
        problems.append(f"type 이상: {r['item_id']} {r['qtype']}")
    if "<image>" in r["prompt"]:
        problems.append(f"프롬프트에 <image> 이미 포함: {r['item_id']}")

# 6) 순서: 그룹별 셔플 후 비율이 고르게 퍼지게 정렬
def group(r):
    return "musixqa" if r["source"] == "musixqa" else ("omr" if r["source"] == "omr" else "other")
rnd = random.Random(a.seed)
by = collections.defaultdict(list)
for r in sorted(rows, key=lambda x: x["item_id"]):
    by[group(r)].append(r)
keyed = []
for g in sorted(by):
    lst = by[g][:]
    rnd.shuffle(lst)
    n = len(lst)
    off = rnd.random()
    for k, r in enumerate(lst):
        keyed.append(((k + off) / n, g, r["item_id"], r))
keyed.sort(key=lambda t: (t[0], t[1], t[2]))
ordered = [t[3] for t in keyed]

# 7) 쓰기
os.makedirs(os.path.join(a.out, "images"), exist_ok=True)
with open(os.path.join(a.out, "train.jsonl"), "w", encoding="utf-8") as f:
    for r in ordered:
        shutil.copyfile(r["img_src"], os.path.join(a.out, "images", r["img_name"]))
        obj = {"messages": [{"role": "user", "content": "<image>" + r["prompt"]}],
               "images": [f"{a.image_prefix}/{r['img_name']}"], "gold": r["gold"], "qtype": r["qtype"],
               "item_id": r["item_id"], "bench_source": r["source"], "gold_mode": r["gold_mode"]}
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
with open(os.path.join(a.out, "manifest.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["order", "item_id", "source", "subset", "qtype", "round", "kind", "n_options", "gold"])
    for k, r in enumerate(ordered, 1):
        w.writerow([k, r["item_id"], r["source"], r["subset"], r["qtype"], r["round"], r["kind"], r["n_options"], "|".join(r["gold"])])
with open(os.path.join(a.out, "SHA256SUMS"), "w", encoding="utf-8") as f:
    for fn in ["train.jsonl", "manifest.csv"]:
        f.write(hashlib.sha256(open(os.path.join(a.out, fn), "rb").read()).hexdigest() + "  " + fn + "\n")

# 8) 보고
print(f"\n쓴 파일: {a.out}/train.jsonl ({len(ordered)}행), manifest.csv, SHA256SUMS, images/ ({len(ordered)}장)")
print("\n소스별 건수:", dict(collections.Counter(r["source"] for r in ordered)))
print("gold_mode:", dict(collections.Counter(r["gold_mode"] for r in ordered)))
print("qtype:", dict(collections.Counter(r["qtype"] for r in ordered)))
print("라운드:", dict(collections.Counter(r["round"] for r in ordered)))
gl = collections.Counter(r["gold"][0] for r in ordered if r["qtype"] == "mc")
tot = sum(gl.values()) or 1
print("객관식 정답 위치:", {k: f"{v} ({100 * v / tot:.0f}%)" for k, v in sorted(gl.items())})
for g in ("omr", "musixqa"):
    c = collections.Counter(r["gold"][0] for r in ordered if group(r) == g and r["qtype"] == "mc")
    if c:
        print(f"  {g} 정답 위치:", dict(sorted(c.items())))
print("보기 개수:", dict(collections.Counter(r["n_options"] for r in ordered if r["qtype"] == "mc")))
print("\n앞 480개(30스텝분)의 소스 구성:", dict(collections.Counter(group(r) for r in ordered[:480])))
print("16개 단위 구간별 악보 개수(앞 30구간):", [sum(1 for r in ordered[i:i + 16] if group(r) == "musixqa") for i in range(0, min(len(ordered), 480), 16)])
mus_sub = collections.Counter(r["subset"] for r in ordered if group(r) == "musixqa")
print("악보 유형:", dict(sorted(mus_sub.items())))
print("\n문제:" + (" 없음" if not problems else ""))
for p in problems[:30]:
    print("  -", p)
if problems:
    sys.exit(1)
