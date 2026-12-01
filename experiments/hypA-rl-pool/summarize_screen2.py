#!/usr/bin/env python3
# 읽기 전용(--out을 주면 새 CSV 하나만 씀, 기존 파일이면 거부). 표준 라이브러리만.
# 팀원이 기록한 `correct`만 사용한 잠정 집계다. reward_rules.py 재채점 전의 값이다.
# 실행(rft_pool/): python3 -I summarize_screen2.py screen_v2_out/batch2/responses.jsonl [--out item_summary_team.csv]
import json, sys, os, csv
from collections import Counter, defaultdict
args = sys.argv[1:]
out = args[args.index("--out") + 1] if "--out" in args else None
if out and os.path.exists(out): sys.exit(f"ERROR: {out} 이미 있음 (덮어쓰지 않음)")
rows = [json.loads(l) for l in open(args[0], encoding="utf-8") if l.strip()]
items = defaultdict(list)
for r in rows: items[r["id"]].append(r)
trunc_correct = sum(1 for r in rows if r["finish_reason"] == "length" and r["correct"])
print(f"응답 {len(rows)} | 잘림 {sum(r['finish_reason']=='length' for r in rows)} (그중 팀원 correct=True {trunc_correct})")
rec = []
for i, rs in items.items():
    n = len(rs); st = [r for r in rs if r["finish_reason"] == "stop"]
    kA = sum(r["correct"] for r in rs)                               # A: 팀원 correct 그대로
    kB = sum(1 for r in st if r["correct"])                          # B: 잘린 응답은 오답으로 셈
    nv, kC = len(st), kB                                             # C: 잘린 응답 제외(유효 응답만)
    mixA = 2 <= kA <= n - 2
    mixB = 2 <= kB <= n - 2
    mixC = nv >= 4 and 2 <= kC <= nv - 2
    odd = sum(r["parse_route"] in ("none", "conflict_stated") for r in rs)
    rec.append(dict(id=i, source=rs[0]["source"], type=rs[0]["type"], n=n, n_trunc=n - nv, kA=kA, kB=kB, mixA=mixA, mixB=mixB, mixC=mixC, n_unparsed=odd))
bysrc = defaultdict(list)
for x in rec: bysrc[x["source"]].append(x)
print("== 소스별 (A: correct 그대로 / B: 잘림=오답 / C: 잘림 제외, 유효 4개 이상) ==")
print(f"{'소스':10}{'문항':>6}{'평균정답':>9}{'전부오답':>8}{'전부정답':>8}{'섞임A':>7}{'섞임B':>7}{'섞임C':>7}{'섞임률A':>9}")
tot = Counter()
for s, xs in sorted(bysrc.items()):
    m = sum(x["kA"] for x in xs) / (8 * len(xs))
    z, f = sum(x["kA"] == 0 for x in xs), sum(x["kA"] == x["n"] for x in xs)
    a, b, c = sum(x["mixA"] for x in xs), sum(x["mixB"] for x in xs), sum(x["mixC"] for x in xs)
    print(f"{s:10}{len(xs):>6}{m:>9.1%}{z:>8}{f:>8}{a:>7}{b:>7}{c:>7}{a/len(xs):>9.1%}")
    tot.update(dict(n=len(xs), a=a, b=b, c=c))
print(f"{'합계':10}{tot['n']:>6}{'':>9}{'':>8}{'':>8}{tot['a']:>7}{tot['b']:>7}{tot['c']:>7}{tot['a']/tot['n']:>9.1%}")
print("== 정답 횟수(kA) 분포 ==")
for s, xs in sorted(bysrc.items()):
    h = Counter(x["kA"] for x in xs); print(" ", s, [h.get(k, 0) for k in range(9)], "(0~8회)")
bd = [x for x in rec if x["n_unparsed"] and (x["mixA"] or x["kA"] in (1, 7))]
print(f"== 재채점에 민감한 문항: 파싱 실패(none/conflict) 응답이 있고 섞임이거나 kA가 1·7인 문항 {len(bd)}개 ==")
if out:
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rec[0])); w.writeheader(); w.writerows(rec)
    print("문항별 표:", out)
