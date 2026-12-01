"""train_pool_v1 사전 점검 (GPU·swift 불필요). 플러그인이 보기를 읽을 수 있는지, 이미지·열이 맞는지 본다.
  python3 check_train_pool.py --pool <폴더>/train_pool_v1 [--plugin hypA_reward_plugin.py] [--skip_images]
객관식 프롬프트에서 `Options:` 줄 아래 `A. ...` 보기가 안 읽히면 플러그인은 팀 파서 없이 fallback 규칙만 쓰게 되어 보상이 달라진다.
"""
import argparse, csv, importlib.util, json, os, sys, types, collections

ap = argparse.ArgumentParser()
ap.add_argument("--pool", required=True)
ap.add_argument("--skip_images", action="store_true", help="이미지 파일 존재 점검을 건너뛴다(로컬에서 pod 절대경로를 점검할 때)")
ap.add_argument("--plugin", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "hypA_reward_plugin.py"))
a = ap.parse_args()

if "swift" not in sys.modules:
    try:
        import swift.rewards  # noqa
    except Exception:
        m = types.ModuleType("swift"); r = types.ModuleType("swift.rewards")
        r.ORM, r.orms = object, {}
        sys.modules["swift"], sys.modules["swift.rewards"] = m, r
spec = importlib.util.spec_from_file_location("hypA_reward_plugin", a.plugin)
pl = importlib.util.module_from_spec(spec); spec.loader.exec_module(pl)

rows = [json.loads(l) for l in open(os.path.join(a.pool, "train.jsonl"), encoding="utf-8") if l.strip()]
nopt = {}
mp = os.path.join(a.pool, "manifest.csv")
if os.path.exists(mp):
    for r in csv.DictReader(open(mp, encoding="utf-8")):
        nopt[r["item_id"]] = int(r["n_options"]) if r["n_options"].isdigit() else None

bad = []
cnt = collections.Counter()
for r in rows:
    cnt[r.get("qtype")] += 1
    iid = r.get("item_id")
    for k in ("messages", "images", "gold", "qtype", "item_id", "bench_source", "gold_mode"):
        if k not in r:
            bad.append(f"{iid}: 열 없음 {k}")
    for im in ([] if a.skip_images else r.get("images", [])):
        p = im if os.path.isabs(im) else os.path.join(a.pool, im)
        if not os.path.exists(p):
            bad.append(f"{iid}: 이미지 없음 {im}")
    if r.get("qtype") == "mc":
        opts = pl.choices_of(pl.prompt_text(r["messages"]))
        letters = sorted(opts)
        want = "ABCDEFGHI"[: len(letters)]
        if not opts:
            bad.append(f"{iid}: 보기 못 읽음")
        elif "".join(letters) != want:
            bad.append(f"{iid}: 보기 글자 이상 {letters}")
        elif r["gold"][0] not in opts:
            bad.append(f"{iid}: gold {r['gold'][0]} 가 보기에 없음 {letters}")
        elif nopt.get(iid) and nopt[iid] != len(opts):
            bad.append(f"{iid}: n_options {nopt[iid]} != 읽은 보기 {len(opts)}")
    elif r.get("qtype") == "open":
        if r.get("gold_mode") not in ("int", "rel5", "text"):
            bad.append(f"{iid}: gold_mode 이상 {r.get('gold_mode')!r}")
print("행", len(rows), dict(cnt))
print("문제:", "없음" if not bad else len(bad))
for b in bad[:30]:
    print("  -", b)
sys.exit(1 if bad else 0)
