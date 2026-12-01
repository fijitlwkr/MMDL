#!/usr/bin/env python3
"""P8: MusiXQA 파일럿 응답 분석. 표준 라이브러리만 쓰고 입력은 읽기만 한다. reward_rules.py 가 같은 폴더에 있어야 한다(또는 --rules).

채점은 d7_analyze.py 와 같다: 객관식은 reward_rules.parse_mc, 팀 파서 결과는 기록된 pred 를 parse_route == "team" 일 때만 쓰고,
finish_reason == "length" 응답은 마스킹(채점 제외). 문항별 정의도 d7 과 같다.
  항상 오답  = 정답 0회 and 유효 오답 >= 1          항상 정답 = 오답 0회 and 정답 >= 1
  섞임(명세) = n == 8 and 정답 2~6회                 섞임(주)  = 섞임(명세) and 유효 오답 >= 2
(항상 정답과 섞임(명세)는 잘림 때문에 겹칠 수 있다: 정답 3회, 오답 0회, 잘림 5회 등)

단계 1(기본): 유형(subset)별 요약표만 출력한다. Q2 문장은 이 표를 본 뒤에 적는다(plan 3절).
단계 2(--detail): 정답 글자별 정답률·예측 글자 분포, 의심 라벨, 사람 판독 20건 샘플, held-out 표.
--q2: 2026-11-16 확정 Q2 규칙(섞임=주, 기준 28.1%, 유효 응답 4개 미만 문항을 분모에서 제외, 분모 20문항 미만 유형은 판정 불가)으로
      8.3 항목 4·6 을 유형별로 적용한 표(p8_q2_application.csv). 규칙 값은 --q2_* 로 바꿀 수 있지만 확정 후에는 바꾸지 않는다.

  python3 p8_analyze.py --batch3 screen_v3_pilot_out/screen_batch3/responses.jsonl
  python3 p8_analyze.py --batch3 ... --heldout screen_v3_pilot_out/screen_heldout3/responses.jsonl \
      --screen_dir screen_v3_pilot --detail
쓰는 파일(--out, 기본 p8_out/): p8_type_summary.csv, p8_items.jsonl, p8_summary.txt, (--detail) p8_suspect_labels.jsonl,
  p8_review_sample.md, p8_heldout_summary.csv
"""
import argparse
import collections
import csv
import json
import math
import os
import random
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--batch3", required=True)
ap.add_argument("--heldout", default=None)
ap.add_argument("--rules", default=os.path.dirname(os.path.abspath(__file__)))
ap.add_argument("--screen_dir", default=None, help="screen_batch3.jsonl / screen_heldout3.jsonl 이 있는 폴더(판독 샘플에 보기를 붙임)")
ap.add_argument("--out", default="p8_out")
ap.add_argument("--detail", action="store_true")
ap.add_argument("--q2", action="store_true", help="2026-11-16 확정 Q2 규칙으로 8.3 항목 4·6 을 유형별로 적용")
ap.add_argument("--q2_min_valid", type=int, default=4, help="분모에 넣을 문항의 최소 유효(잘리지 않은) 응답 수")
ap.add_argument("--q2_min_den", type=int, default=20, help="분모 문항이 이보다 적은 유형은 판정 불가")
ap.add_argument("--q2_thresh", type=float, default=0.281, help="항목 4: 섞임(주) 비율 기준")
ap.add_argument("--q2_allwrong_max", type=float, default=0.50, help="항목 6: 항상 오답 비율 상한")
a = ap.parse_args()
sys.path.insert(0, a.rules)
import reward_rules as rr  # noqa: E402

load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
os.makedirs(a.out, exist_ok=True)
out_lines = []


def say(s=""):
    print(s)
    out_lines.append(s)


def gold_of(r):
    g = r["gold"]
    return g[0] if isinstance(g, list) else g


def score(r):
    """-> (reward 1.0 / 0.0 / None, route, letter, gold). d7_analyze.score 와 같은 규칙."""
    if r["type"] != "mc":
        raise SystemExit(f"객관식이 아닌 행: {r['id']}")
    team = [lambda _x, p=r.get("pred"), rt=r.get("parse_route"): p if rt == "team" else None]
    letter, route = rr.parse_mc(r["raw_text"], team)
    if r.get("finish_reason") == "length":
        return None, "masked_truncated", letter, gold_of(r)
    return (1.0 if letter == gold_of(r) else 0.0), route, letter, gold_of(r)


def per_item(path):
    by = collections.defaultdict(list)
    for r in load(path):
        by[r["id"]].append(r)
    items, scored = [], []
    for i, rs in by.items():
        cc, letters, routes, toks = collections.Counter(), collections.Counter(), collections.Counter(), []
        for r in rs:
            v, route, letter, gold = score(r)
            scored.append((r, v, route, letter, gold))
            routes[route] += 1
            toks.append(r.get("output_tokens", 0))
            if v is None:
                cc["t"] += 1
            elif v == 1.0:
                cc["c"] += 1
            else:
                cc["w"] += 1
                if letter:
                    letters[letter] += 1
        n = len(rs)
        it = {"id": i, "source": rs[0]["source"], "subset": rs[0]["subset"], "type": rs[0]["type"], "n": n,
              "correct": cc["c"], "wrong": cc["w"], "trunc": cc["t"], "gold": gold_of(rs[0]),
              "top_wrong": letters.most_common(1)[0] if letters else None, "routes": dict(routes),
              "median_tokens": sorted(toks)[len(toks) // 2]}
        it["mixed_spec"] = n == 8 and 2 <= it["correct"] <= 6
        it["mixed"] = it["mixed_spec"] and it["wrong"] >= 2
        items.append(it)
    return items, scored


def wilson(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - h) / d), min(1.0, (c + h) / d)


def type_row(name, its):
    n_items = len(its)
    resp = sum(i["n"] for i in its)
    tr = sum(i["trunc"] for i in its)
    c = sum(i["correct"] for i in its)
    w = sum(i["wrong"] for i in its)
    return {"type": name, "items": n_items, "responses": resp, "trunc": tr, "trunc_pct": 100 * tr / resp,
            "valid_per_item": (c + w) / n_items, "valid_acc": c / max(c + w, 1),
            "all_wrong": sum(1 for i in its if i["correct"] == 0 and i["wrong"] > 0),
            "all_right": sum(1 for i in its if i["wrong"] == 0 and i["correct"] > 0),
            "mixed_spec": sum(i["mixed_spec"] for i in its), "mixed_primary": sum(i["mixed"] for i in its),
            "valid_lt4": sum(1 for i in its if i["correct"] + i["wrong"] < 4),
            "no_valid": sum(1 for i in its if i["correct"] + i["wrong"] == 0)}


def pct(k, n):
    return f"{k:3d} ({100 * k / n:4.1f}%)"


# ------------------------------------------------------------------ 단계 1: 유형별 요약표
items, scored = per_item(a.batch3)
bad_n = [i for i in items if i["n"] != 8]
say(f"batch3: 문항 {len(items)}, 응답 {sum(i['n'] for i in items)}" + (f" | 경고: 8회가 아닌 문항 {len(bad_n)}" if bad_n else " (문항마다 8회)"))
types = sorted({i["subset"] for i in items})
rows = [type_row(t, [i for i in items if i["subset"] == t]) for t in types] + [type_row("전체", items)]

say("\n## 유형별 요약표 (batch3, 잘린 응답은 채점 제외)\n")
say("유형           | 문항 | 응답 | 잘림% | 유효/문항 | 유효정답률 | 항상 오답     | 항상 정답     | 섞임(명세)    | 섞임(주)      | 유효<4 | 판정불가")
for r in rows:
    n = r["items"]
    say(f"{r['type']:14s} | {n:4d} | {r['responses']:4d} | {r['trunc_pct']:5.1f} | {r['valid_per_item']:9.1f} | {100 * r['valid_acc']:9.1f}% | "
        f"{pct(r['all_wrong'], n)} | {pct(r['all_right'], n)} | {pct(r['mixed_spec'], n)} | {pct(r['mixed_primary'], n)} | {r['valid_lt4']:6d} | {r['no_valid']:7d}")
say("\n표본이 작다: 유형당 문항 24~36개. 95% 구간(Wilson):\n")
say("유형           | 항상 오답 %         | 섞임(주) %          | 섞임(명세) %")
for r in rows:
    n = r["items"]
    cells = []
    for k in ("all_wrong", "mixed_primary", "mixed_spec"):
        lo, hi = wilson(r[k], n)
        cells.append(f"{100 * r[k] / n:5.1f} [{100 * lo:4.1f}-{100 * hi:5.1f}]")
    say(f"{r['type']:14s} | " + " | ".join(cells))
say("\n주: '유효<4'는 잘리지 않은 응답이 4개 미만인 문항 수(판정불가 포함). '판정불가'는 8개 모두 잘린 문항. "
    "항상 오답/항상 정답은 d7 정의 그대로라 유효 응답 1개만으로도 분류될 수 있다.")

with open(os.path.join(a.out, "p8_type_summary.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
with open(os.path.join(a.out, "p8_items.jsonl"), "w", encoding="utf-8") as f:
    for it in items:
        f.write(json.dumps(it, ensure_ascii=False) + "\n")

# ------------------------------------------------------------------ Q2 적용 (규칙 확정 후)
if a.q2:
    say(f"\n## Q2 적용표 (8.3 항목 4·6, 유형 단위). 규칙(2026-11-16 확정): 섞임=주, 분모=잘리지 않은 응답 {a.q2_min_valid}개 이상인 문항, "
        f"항목 4: 섞임(주) >= {100 * a.q2_thresh:.1f}%, 항목 6: 항상 오답 <= {100 * a.q2_allwrong_max:.0f}%, 분모 {a.q2_min_den}문항 미만은 판정 불가\n")
    say("유형           | 문항 | 분모(제외) | 섞임(주)  비율 [95% 구간]    | 항목 4 | 항상 오답 비율 [95% 구간]   | 항목 6")
    qrows = []
    for t in types:
        allt = [i for i in items if i["subset"] == t]
        its = [i for i in allt if i["correct"] + i["wrong"] >= a.q2_min_valid]
        den = len(its)
        mp = sum(i["mixed"] for i in its)
        aw = sum(1 for i in its if i["correct"] == 0 and i["wrong"] > 0)
        undecidable = den < a.q2_min_den
        v4 = "판정 불가" if undecidable else ("통과" if den and mp / den >= a.q2_thresh else "미달")
        v6 = "판정 불가" if undecidable else ("통과" if den and aw / den <= a.q2_allwrong_max else "탈락")
        lo4, hi4 = wilson(mp, den)
        lo6, hi6 = wilson(aw, den)
        r4 = 100 * mp / den if den else float("nan")
        r6 = 100 * aw / den if den else float("nan")
        say(f"{t:14s} | {len(allt):4d} | {den:3d} ({len(allt) - den:2d}) | {mp:3d}/{den:<3d} {r4:5.1f}% [{100 * lo4:4.1f}-{100 * hi4:5.1f}] | {v4:6s} | "
            f"{aw:3d}/{den:<3d} {r6:5.1f}% [{100 * lo6:4.1f}-{100 * hi6:5.1f}] | {v6}")
        qrows.append({"type": t, "items": len(allt), "denominator": den, "excluded": len(allt) - den, "mixed_primary": mp, "mixed_rate": r4,
                      "mixed_lo": lo4, "mixed_hi": hi4, "item4": v4, "all_wrong": aw, "all_wrong_rate": r6, "all_wrong_lo": lo6, "all_wrong_hi": hi6, "item6": v6})
    say("\n주: 구간은 참고용(판정은 점추정). '판정 불가'인 유형의 비율은 참고로만 적었다. 분모 조건 때문에 짧게 답한 문항 쪽으로 치우친 값이다.")
    with open(os.path.join(a.out, "p8_q2_application.csv"), "w", newline="", encoding="utf-8") as f:
        wq = csv.DictWriter(f, fieldnames=list(qrows[0].keys()))
        wq.writeheader()
        wq.writerows(qrows)

# ------------------------------------------------------------------ 단계 2: 상세
if not a.detail:
    say("\n(단계 1 끝. 정답 글자별·의심 라벨·판독 샘플·held-out 은 --detail 로 본다. Q2 문장을 먼저 적고 날짜를 붙인다.)")
else:
    say("\n## 정답 글자별 유효 정답률과 예측 글자 분포 (batch3, 유형별)\n")
    for t in types:
        gold_acc = collections.defaultdict(lambda: [0, 0])
        pred = collections.Counter()
        unparsed = 0
        for r, v, route, letter, gold in scored:
            if r["subset"] != t or v is None:
                continue
            gold_acc[gold][1] += 1
            gold_acc[gold][0] += int(v == 1.0)
            if letter:
                pred[letter] += 1
            else:
                unparsed += 1
        tot = sum(pred.values()) or 1
        say(f"{t}: 정답 글자별 " + ", ".join(f"{g} {100 * c / max(n, 1):.0f}%(n={n})" for g, (c, n) in sorted(gold_acc.items()))
            + " | 예측 글자 " + ", ".join(f"{g} {100 * c / tot:.0f}%" for g, c in sorted(pred.items())) + f" | 읽지 못함 {unparsed}")

    sus = [i for i in items if i["top_wrong"] and i["top_wrong"][1] >= 7 and i["correct"] <= 1]
    say(f"\n## 의심 라벨 (한 오답 글자가 8개 중 7개 이상, 정답 1회 이하): {len(sus)}건 -> p8_suspect_labels.jsonl")
    for t in types:
        k = sum(1 for i in sus if i["subset"] == t)
        if k:
            say(f"  {t}: {k}")
    with open(os.path.join(a.out, "p8_suspect_labels.jsonl"), "w", encoding="utf-8") as f:
        for r in sus:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 사람 판독 샘플: 잘리지 않은 응답 중 정답 판정 10 + 오답 판정 10, 보조 규칙(non-team) 우선, 유형 라운드로빈
    prompts = {}
    if a.screen_dir:
        for fn in ("screen_batch3.jsonl", "screen_heldout3.jsonl"):
            p = os.path.join(a.screen_dir, fn)
            if os.path.exists(p):
                for r in load(p):
                    prompts[r["id"]] = r.get("prompt", "")
    rnd = random.Random(20261116)
    prio = ["mx_chord_est", "mx_chord_read", "mx_key", "mx_pitch", "mx_bars", "mx_time", "mx_clef", "mx_bpm"]
    order = prio + [t for t in types if t not in prio]
    pick = []
    for want in (1.0, 0.0):
        pool = collections.defaultdict(list)
        for r, v, route, letter, gold in scored:
            if v == want:
                pool[r["subset"]].append((r, v, route, letter, gold))
        for t in pool:
            rnd.shuffle(pool[t])
            pool[t].sort(key=lambda x: x[2] == "team")   # 보조 규칙으로 읽은 응답을 앞에
        chosen = []
        while len(chosen) < 10 and any(pool.values()):
            for t in order:
                if pool.get(t) and len(chosen) < 10:
                    chosen.append(pool[t].pop(0))
        pick += chosen
    lines = ["# P8 사람 판독 샘플 (20건)", "",
             "기준(8.3 3항): 오답을 정답으로 판정한 것 0건, 정답을 놓친 것 <= 1건. 각 항목에서 응답이 가리킨 보기를 직접 읽고 `판독`에 적는다.",
             "추출 규칙: team = 기록된 팀 파서 결과, fallback_* = reward_rules 보조 규칙. 잘린 응답은 표본에서 제외했다.", ""]
    for k, (r, v, route, letter, gold) in enumerate(pick, 1):
        txt = r["raw_text"]
        body = txt if len(txt) <= 1200 else txt[:300] + "\n…[중략]…\n" + txt[-600:]
        lines += [f"## {k}. [{r['subset']}] id={r['id']} rep={r['rep']} tokens={r['output_tokens']}",
                  f"- 정답(gold) {gold} | 재채점 읽은 글자 {letter} ({route}) → 판정 {'정답' if v == 1.0 else '오답'} | 기록 pred={r.get('pred')} route={r.get('parse_route')}"]
        if r["id"] in prompts:
            lines += ["- 문항:", "```", prompts[r["id"]], "```"]
        lines += ["- 응답:", "```", body, "```", "- 판독: 응답이 가리킨 보기 = ___ / 판정이 맞음? [ ] 예 [ ] 아니오(오답→정답) [ ] 아니오(정답 놓침)", ""]
    with open(os.path.join(a.out, "p8_review_sample.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    say(f"\n## 사람 판독 샘플 {len(pick)}건 -> p8_review_sample.md" + ("" if prompts else " (보기 없음: --screen_dir 를 주면 문항·보기가 붙는다)"))
    say("  구성: " + ", ".join(f"{k} {v}" for k, v in sorted(collections.Counter((p[0]['subset'], p[2]) for p in pick).items())))

    if a.heldout:
        hs, _ = per_item(a.heldout)
        say("\n## held-out (문제당 4회, 잘린 응답 제외)\n")
        say("유형           | 문항 | 응답 | 잘림% | 유효정답률 | 유효 응답에 정답·오답이 모두 있음")
        hrows = []
        for t in sorted({i["subset"] for i in hs}) + ["전체"]:
            its = hs if t == "전체" else [i for i in hs if i["subset"] == t]
            c = sum(i["correct"] for i in its)
            w = sum(i["wrong"] for i in its)
            tr = sum(i["trunc"] for i in its)
            N = sum(i["n"] for i in its)
            both = sum(1 for i in its if i["correct"] >= 1 and i["wrong"] >= 1)
            say(f"{t:14s} | {len(its):4d} | {N:4d} | {100 * tr / N:5.1f} | {100 * c / max(c + w, 1):9.1f}% | {both} ({100 * both / len(its):.0f}%)")
            hrows.append({"type": t, "items": len(its), "responses": N, "trunc_pct": 100 * tr / N, "valid_acc": c / max(c + w, 1), "both": both})
        with open(os.path.join(a.out, "p8_heldout_summary.csv"), "w", newline="", encoding="utf-8") as f:
            wr = csv.DictWriter(f, fieldnames=list(hrows[0].keys()))
            wr.writeheader()
            wr.writerows(hrows)

open(os.path.join(a.out, "p8_summary.txt"), "w", encoding="utf-8").write("\n".join(out_lines) + "\n")
