#!/usr/bin/env python3
# 읽기 전용. 최종 패키지가 1차 batch1/heldout과 id·파일명·이미지 내용으로 겹치지 않는지, 파일이 모두 있는지 확인한다.
# 실행(rft_pool/): python3 -I verify_screen2_pkg.py d4_out2 d4_out_screen2/screen_pkg
import hashlib, json, os, sys
first, pkg = sys.argv[1:3]
rows = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
u = rows(f"{first}/candidates_batch1.jsonl") + rows(f"{first}/heldout200.jsonl")
uid = {r["id"] for r in u}; unm = {os.path.basename(r["image_path"]) for r in u}
ush = {sha(os.path.join(first, r["image_path"])) for r in u}
p = rows(f"{pkg}/screen_batch2.jsonl")
miss = [r["id"] for r in p if not os.path.isfile(f"{pkg}/{r['image_path']}")]
print(f"패키지 {len(p)}행 | id 중복 {len(p) - len({r['id'] for r in p})} | 이미지 파일 없음 {len(miss)}")
print(f"1차와 id 겹침 {sum(r['id'] in uid for r in p)} | 파일명 겹침 {sum(os.path.basename(r['image_path']) in unm for r in p)} | 내용 겹침 {sum(sha(f'{pkg}/{r['image_path']}') in ush for r in p if r['id'] not in miss)}")
mc = [r for r in p if r["type"] == "mc"]
print(f"객관식 {len(mc)} | gold가 한 글자(A~E)가 아닌 행 {sum(not (isinstance(r['gold'], str) and len(r['gold']) == 1 and r['gold'] in 'ABCDE') for r in mc)}")
