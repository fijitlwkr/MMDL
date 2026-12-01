#!/usr/bin/env python3
# 읽기 전용(입력). AI 답변(jsonl, 모델별 1개 이상)을 label_audit.tsv와 합쳐 새 TSV를 쓴다. 이미 있으면 거부.
# 판정은 AI 추정이지 사람 검증이 아니다: gold_ok / gold_wrong_suspect / unresolved 로만 나눈다.
# 실행: python3 -I merge_audit_ai.py --tsv label_audit.tsv --ai ai1_answers.jsonl [--ai ai2_answers.jsonl] --out label_audit_ai.tsv
import argparse, json, os, re, sys
from collections import Counter
ap = argparse.ArgumentParser()
ap.add_argument("--tsv", required=True); ap.add_argument("--ai", action="append", required=True); ap.add_argument("--out", required=True)
a = ap.parse_args()
if os.path.exists(a.out): sys.exit(f"ERROR: {a.out} 이미 있음 (덮어쓰지 않음)")
rows = [l.rstrip("\n").split("\t") for l in open(a.tsv, encoding="utf-8")][1:]
rows = [r for r in rows if len(r) >= 5 and r[1]]
ans = []
for p in a.ai:
    d = {}
    for l in open(p, encoding="utf-8"):
        l = l.strip()
        if not l or not l.startswith("{"): continue
        try: j = json.loads(l)
        except Exception: sys.exit(f"ERROR: JSON 해석 실패 ({p}): {l[:80]}")
        if j.get("n") in d: sys.exit(f"ERROR: n={j['n']} 중복 ({p})")
        d[j["n"]] = j
    miss = [n for n in range(1, len(rows) + 1) if n not in d]
    if miss: sys.exit(f"ERROR: {p} 에 없는 n: {miss}")
    ans.append(d)
def one(j, gold, wrong):
    a_, c, amb = str(j.get("ans", "X")).strip().upper(), str(j.get("conf", "low")).lower(), int(j.get("amb", 0))
    if not re.fullmatch(r"[A-JX]", a_): sys.exit(f"ERROR: ans 형식 이상: {j}")
    if a_ == "X" or c == "low" or amb: return "unsure"
    if a_ == gold: return "gold"
    if a_ == wrong: return "wrong"
    return "other"
cnt = Counter()
with open(a.out, "w", encoding="utf-8") as f:
    hd = ["n", "round", "id", "data_gold", "model_wrong_letter", "correct_of_8"]
    for k in range(len(ans)): hd += [f"ai{k+1}_ans", f"ai{k+1}_conf", f"ai{k+1}_amb", f"ai{k+1}_why"]
    f.write("\t".join(hd + ["ai_verdict"]) + "\n")
    for n, r in enumerate(rows, 1):
        gold, wrong = r[2], r[3]; v = [one(d[n], gold, wrong) for d in ans]
        verdict = "ai_gold_ok" if all(x == "gold" for x in v) else "ai_gold_wrong_suspect" if all(x == "wrong" for x in v) else "ai_unresolved"
        cnt[verdict] += 1
        cols = [str(n), r[0], r[1], gold, wrong, r[4]]
        for d in ans:
            j = d[n]; cols += [str(j.get("ans")), str(j.get("conf")), str(j.get("amb", 0)), str(j.get("why", "")).replace("\t", " ").replace("\n", " ")]
        f.write("\t".join(cols + [verdict]) + "\n")
print(f"AI {len(ans)}개 모델 합의 기준 | 총 {len(rows)}문항:", dict(cnt)); print("쓴 파일:", a.out)
