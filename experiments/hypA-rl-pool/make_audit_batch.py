#!/usr/bin/env python3
# 읽기 전용(입력). label_audit.tsv의 30문항을 외부 AI(ChatGPT 등)에 맡기기 좋은 형태로 만든다.
# 정답(gold)과 모델 오답 글자는 AI에게 보이지 않게 뺀다(블라인드). 문항은 n(1..30)과 이미지 번호로만 식별한다.
# 출력 폴더(--out)는 새로 만들며 이미 있으면 거부한다. 이미지는 긴 변 --max_px(기본 1024)로 줄여 JPEG로 저장(토큰 절약).
# 실행(rft_pool/): python3 -I make_audit_batch.py --tsv label_audit.tsv --out audit_ai \
#   --round r1 d4_out2/candidates_batch1.jsonl d4_out2/images --round r2 d4_out_screen2/candidates_batch2.jsonl d4_out_screen2/screen_pkg/images
import argparse, json, os, sys
ap = argparse.ArgumentParser()
ap.add_argument("--tsv", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--round", nargs=3, action="append", metavar=("NAME", "CANDS", "IMGDIR"), required=True)
ap.add_argument("--max_px", type=int, default=1024); ap.add_argument("--batch", type=int, default=10)
a = ap.parse_args()
if os.path.exists(a.out): sys.exit(f"ERROR: {a.out} 이미 있음 (덮어쓰지 않음)")
try: from PIL import Image
except ImportError: Image = None; print("경고: Pillow 없음 -> 이미지를 줄이지 않고 원본 복사(토큰 증가)")
cands = {}
for name, cp, imgdir in a.round:
    for l in open(cp, encoding="utf-8"):
        if l.strip():
            r = json.loads(l); cands[(name, r["id"])] = (r, imgdir)
rows = [l.rstrip("\n").split("\t") for l in open(a.tsv, encoding="utf-8")][1:]
rows = [r for r in rows if len(r) >= 2 and r[1]]
os.makedirs(os.path.join(a.out, "img"))
items = []
for n, r in enumerate(rows, 1):
    key = (r[0], r[1])
    if key not in cands: sys.exit(f"ERROR: {key} 가 candidates에 없음")
    c, imgdir = cands[key]; src = os.path.join(imgdir, os.path.basename(c["image_path"]))
    if not os.path.isfile(src): sys.exit(f"ERROR: 이미지 없음 {src}")
    dst = f"{n:02d}.jpg"
    if Image:
        im = Image.open(src).convert("RGB"); im.thumbnail((a.max_px, a.max_px)); im.save(os.path.join(a.out, "img", dst), quality=88)
    else:
        import shutil; dst = f"{n:02d}" + os.path.splitext(src)[1]; shutil.copy(src, os.path.join(a.out, "img", dst))
    items.append({"n": n, "q": c["prompt"], "img": dst})
for b in range(0, len(items), a.batch):
    ch = items[b:b + a.batch]; tag = b // a.batch + 1
    with open(os.path.join(a.out, f"batch_{tag}.jsonl"), "w", encoding="utf-8") as f:
        for it in ch: f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"batch_{tag}.jsonl: n={ch[0]['n']}..{ch[-1]['n']} (이미지 {len(ch)}장)")
print("총", len(items), "문항 ->", a.out)
