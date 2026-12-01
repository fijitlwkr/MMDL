#!/usr/bin/env python3
# 읽기 전용(입력). pool_mixed_confirmed.jsonl에서 지정한 id를 빼 새 풀 파일을 쓴다. 이미 있으면 거부. 표준 라이브러리만 사용.
# 실행(rft_pool/): python3 -I apply_pool_exclusions.py --pool pool_mixed_confirmed.jsonl --out pool_mixed_final \
#   --id omr_21_04343 --id omr_8_03409 --id omr_8_04661 --reason "ai_label_audit_suspect_20261113"
import argparse, csv, json, os, sys
from collections import Counter
ap = argparse.ArgumentParser()
ap.add_argument("--pool", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--id", action="append", required=True); ap.add_argument("--reason", required=True)
a = ap.parse_args()
outs = [a.out + ".jsonl", a.out + "_excluded.csv"]
for p in outs:
    if os.path.exists(p): sys.exit(f"ERROR: {p} 이미 있음 (덮어쓰지 않음)")
rows = [json.loads(l) for l in open(a.pool, encoding="utf-8") if l.strip()]
ids = {r["id"] for r in rows}
if len(set(a.id)) != len(a.id): sys.exit("ERROR: --id 중복")
bad = [i for i in a.id if i not in ids]
if bad: sys.exit(f"ERROR: 풀에 없는 id: {bad} (아무것도 쓰지 않음)")
drop = set(a.id)
keep = [r for r in rows if r["id"] not in drop]
with open(outs[0], "w", encoding="utf-8") as f:
    for r in keep: f.write(json.dumps(r, ensure_ascii=False) + "\n")
with open(outs[1], "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["id", "source", "reason"])
    for r in rows:
        if r["id"] in drop: w.writerow([r["id"], r["source"], a.reason])
c = Counter(r["source"] for r in keep)
print(f"입력 {len(rows)} -> 유지 {len(keep)} | 제외 {len(drop)} | OMR 비중 {c['omr'] / len(keep):.1%}"); print(dict(c.most_common()))
print("쓴 파일:", *outs)
