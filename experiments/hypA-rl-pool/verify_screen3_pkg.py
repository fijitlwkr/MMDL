#!/usr/bin/env python3
# Read-only. Checks the MusiXQA pilot package: files present, SHA256SUMS valid, no overlap with rounds 1/2 (id, file name, content),
# prompt format, gold letters, image readable as RGB. Run (music_check/):
#   python3 -I verify_screen3_pkg.py ../rft_pool/d4_out2 ../rft_pool/d4_out_screen2 screen_v3_pilot
import hashlib, json, os, re, sys
first, second, pkg = sys.argv[1:4]
rows = lambda p: [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
used_id, used_name, used_sha = set(), set(), set()
for d, files, sub in ((first, ("candidates_batch1.jsonl", "heldout200.jsonl"), ""), (second, ("candidates_batch2.jsonl",), "screen_pkg")):
    for fn in files:
        for r in rows(os.path.join(d, fn)):
            used_id.add(r["id"]); used_name.add(os.path.basename(r["image_path"]))
            p = os.path.join(d, sub, r["image_path"])
            if os.path.isfile(p):
                used_sha.add(sha(p))
SUFFIX = "Please select the correct answer from the options above."
bad = 0
for name, reps in (("screen_batch3.jsonl", 8), ("screen_heldout3.jsonl", 4)):
    p = rows(os.path.join(pkg, name))
    miss = [r["id"] for r in p if not os.path.isfile(os.path.join(pkg, r["image_path"]))]
    ok = [r for r in p if r["id"] not in miss]
    ovl_id = sum(r["id"] in used_id for r in p)
    ovl_nm = sum(os.path.basename(r["image_path"]) in used_name for r in p)
    ovl_sh = sum(sha(os.path.join(pkg, r["image_path"])) in used_sha for r in ok)
    mc = [r for r in p if r["type"] == "mc"]
    badg = sum(not (isinstance(r["gold"], str) and len(r["gold"]) == 1 and r["gold"] in "ABCDE"[: r["n_options"]]) for r in mc)
    badp = 0
    for r in mc:
        letters = re.findall(r"(?m)^([A-E])\. ", r["prompt"])
        if not (r["prompt"].startswith("Question: ") and r["prompt"].endswith(SUFFIX) and letters == list("ABCDE"[: r["n_options"]])):
            badp += 1
    unreadable = 0
    try:
        from PIL import Image
        for r in ok:
            im = Image.open(os.path.join(pkg, r["image_path"])); im.load()
            unreadable += im.convert("RGB").size[0] == 0
    except ImportError:
        unreadable = "PIL 없음"
    print(f"{name}: {len(p)}행 (x{reps}회 = {reps * len(p)}응답) | id 중복 {len(p) - len({r['id'] for r in p})} | 이미지 없음 {len(miss)} | "
          f"1·2차와 id {ovl_id} / 파일명 {ovl_nm} / 내용 {ovl_sh} 겹침 | 객관식 {len(mc)} gold 이상 {badg} 프롬프트 형식 이상 {badp} | 열기 실패 {unreadable}")
    bad += len(miss) + ovl_id + ovl_nm + ovl_sh + badg + badp
sumbad = 0
for l in open(os.path.join(pkg, "SHA256SUMS"), encoding="utf-8"):
    h, _, rel = l.rstrip("\n").partition("  ")
    if not os.path.isfile(os.path.join(pkg, rel)) or sha(os.path.join(pkg, rel)) != h:
        sumbad += 1
print(f"SHA256SUMS 불일치 {sumbad} | 전체 판정: {'통과' if bad == 0 and sumbad == 0 else '문제 있음'}")
