#!/usr/bin/env python3
# 읽기 전용(입력). OMR 섞임 문항 중 "오답이 전부 한 보기에 쏠린 문항(오답 5개 이상)"에서 표본을 뽑아 육안 점검표(HTML + TSV)를 만든다.
# 새 파일 두 개만 쓰고 이미 있으면 거부한다. 표준 라이브러리만 사용.
# 실행(rft_pool/에서, HTML은 rft_pool/ 안에 두어야 이미지 상대경로가 맞는다):
#  python3 -I make_label_audit.py --n 30 --out label_audit \
#    --round r1 d7_out/d7_mixed.jsonl d4_out2/candidates_batch1.jsonl d4_out2/images \
#    --round r2 d7_out_batch2/d7_mixed.jsonl d4_out_screen2/candidates_batch2.jsonl d4_out_screen2/screen_pkg/images
import argparse, html, json, os, random, sys
ap = argparse.ArgumentParser()
ap.add_argument("--round", nargs=4, action="append", metavar=("NAME", "MIXED", "CANDS", "IMGDIR"), required=True)
ap.add_argument("--n", type=int, default=30); ap.add_argument("--min_wrong", type=int, default=5)
ap.add_argument("--seed", type=int, default=3407); ap.add_argument("--out", default="label_audit")
a = ap.parse_args()
for ext in (".html", ".tsv"):
    if os.path.exists(a.out + ext): sys.exit(f"ERROR: {a.out + ext} 이미 있음 (덮어쓰지 않음)")
load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
pool, counts = [], {}
for name, mixed, cands, imgdir in a.round:
    cd = {r["id"]: r for r in load(cands)}
    sel = [r for r in load(mixed) if r["source"] == "omr" and r.get("top_wrong") and r["top_wrong"][1] == r["wrong"] and r["wrong"] >= a.min_wrong]
    counts[name] = len(sel)
    for r in sel:
        c = cd.get(r["id"])
        if not c: sys.exit(f"ERROR: {r['id']} 가 {cands} 에 없음")
        pool.append(dict(round=name, id=r["id"], gold=r["gold"][0], wrong_letter=r["top_wrong"][0], correct=r["correct"], wrong=r["wrong"],
                         prompt=c["prompt"], img=os.path.join(imgdir, os.path.basename(c["image_path"]))))
random.Random(a.seed).shuffle(pool)
pick = sorted(pool[:a.n], key=lambda x: (x["round"], x["id"]))
print("대상 문항 수(라운드별):", counts, "| 합계", len(pool), "| 표본", len(pick), "| seed", a.seed)
miss = [p["img"] for p in pick if not os.path.isfile(p["img"])]
if miss: print("경고: 이미지 없음", len(miss), miss[:3])
with open(a.out + ".tsv", "w", encoding="utf-8") as f:
    f.write("round\tid\tdata_gold\tmodel_wrong_letter\tcorrect_of_8\tverdict\tnote\n")
    for p in pick: f.write(f"{p['round']}\t{p['id']}\t{p['gold']}\t{p['wrong_letter']}\t{p['correct']}\t\t\n")
with open(a.out + ".html", "w", encoding="utf-8") as f:
    f.write("<meta charset='utf-8'><style>body{font-family:sans-serif;max-width:900px;margin:auto}.it{border:1px solid #999;margin:14px 0;padding:10px}"
            "pre{white-space:pre-wrap}img{max-width:100%;max-height:420px}.k{background:#eef;padding:3px 6px}</style>")
    f.write(f"<h2>OMR 라벨 육안 점검 ({len(pick)}문항, seed {a.seed})</h2><p>판정은 label_audit.tsv의 verdict 칸에 gold_ok / gold_wrong / ambiguous / cannot_judge 중 하나로 적는다.</p>")
    for i, p in enumerate(pick, 1):
        f.write(f"<div class='it'><b>{i}. {html.escape(p['id'])}</b> ({p['round']}) "
                f"<span class='k'>데이터 gold: {p['gold']}</span> <span class='k'>모델이 자주 고른 오답: {p['wrong_letter']}</span> "
                f"<span class='k'>8회 중 정답 {p['correct']}회</span><br><img src='{html.escape(p['img'])}'><pre>{html.escape(p['prompt'])}</pre></div>")
print("쓴 파일:", a.out + ".html", a.out + ".tsv")
