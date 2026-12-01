#!/usr/bin/env python3
# 읽기 전용(입력). 1차·2차 d7_mixed.jsonl을 합치고, 응답 형식 때문에 섞임이 된 단답 문항을 제외한다(11/13 결정 1).
# 제외 규칙: type == "open" 이고 오답 응답이 전부 multi_or_none / multi_value 경로인 문항 (wrong == multi_or_none + multi_value).
# 새 파일 두 개(<prefix>_confirmed.jsonl, <prefix>_excluded.csv)만 쓰고, 이미 있으면 거부한다. 표준 라이브러리만 사용.
# 실행(rft_pool/): python3 -I build_confirmed_mixed.py --round r1 d7_out/d7_mixed.jsonl --round r2 d7_out_batch2/d7_mixed.jsonl --prefix pool_mixed
import argparse, csv, json, os, sys
from collections import Counter, defaultdict
ap = argparse.ArgumentParser()
ap.add_argument("--round", nargs=2, action="append", metavar=("NAME", "MIXED"), required=True)
ap.add_argument("--prefix", default="pool_mixed")
a = ap.parse_args()
outs = [a.prefix + "_confirmed.jsonl", a.prefix + "_excluded.csv"]
for p in outs:
    if os.path.exists(p): sys.exit(f"ERROR: {p} 이미 있음 (덮어쓰지 않음)")
keep, drop, seen = [], [], {}
for name, path in a.round:
    for l in open(path, encoding="utf-8"):
        if not l.strip(): continue
        r = json.loads(l); r["round"] = name
        if r["id"] in seen: sys.exit(f"ERROR: id 중복 {r['id']} ({seen[r['id']]} 와 {name})")
        seen[r["id"]] = name
        fmt = r["type"] == "open" and r["wrong"] == r["routes"].get("multi_or_none", 0) + r["routes"].get("multi_value", 0)
        (drop if fmt else keep).append(r)
with open(outs[0], "w", encoding="utf-8") as f:
    for r in keep: f.write(json.dumps(r, ensure_ascii=False) + "\n")
with open(outs[1], "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["id", "source", "round", "correct", "wrong", "gold", "routes"])
    for r in drop: w.writerow([r["id"], r["source"], r["round"], r["correct"], r["wrong"], json.dumps(r["gold"], ensure_ascii=False), json.dumps(r["routes"])])
tab = defaultdict(Counter)
for r in keep: tab[r["source"]][r["round"] + "_keep"] += 1
for r in drop: tab[r["source"]][r["round"] + "_drop"] += 1
rn = [n for n, _ in a.round]
print(f"{'소스':14}" + "".join(f"{n}유지 {n}제외 " for n in rn) + "유지합")
for s, c in sorted(tab.items(), key=lambda x: -sum(v for k, v in x[1].items() if k.endswith('_keep'))):
    print(f"{s:14}" + "".join(f"{c[n + '_keep']:>6} {c[n + '_drop']:>6} " for n in rn) + f"{sum(c[n + '_keep'] for n in rn):>6}")
print(f"합계 유지 {len(keep)} | 제외 {len(drop)} | OMR 비중 {sum(r['source'] == 'omr' for r in keep) / len(keep):.1%}")
print("쓴 파일:", *outs)
