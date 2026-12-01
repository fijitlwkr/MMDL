"""보상 플러그인 검증: 파일럿 응답을 플러그인으로 다시 채점해 기록된 correct 와 비교한다. GPU·swift 불필요.
  python3 verify_reward.py --responses responses.jsonl --plugin_dir . [--prompts screen_batch3.jsonl] [--code_dir <HYPA_CODE_DIR>]
--prompts 와 --code_dir 를 주면 진짜 팀 파서로, 없으면 기록된 pred(parse_route==team)를 팀 파서 대용으로 쓴다.
"""
import argparse, collections, importlib.util, json, os, sys, types
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--responses", required=True)
ap.add_argument("--plugin_dir", default=".")
ap.add_argument("--prompts", nargs="*", default=[])
ap.add_argument("--code_dir")
a = ap.parse_args()

if "swift" not in sys.modules:           # swift 없이 시험: 스텁
    try:
        import swift.rewards  # noqa
    except Exception:
        m = types.ModuleType("swift"); r = types.ModuleType("swift.rewards")
        class ORM:
            def __init__(self, args=None, **k): self.args = args
        r.ORM, r.orms = ORM, {}
        sys.modules["swift"], sys.modules["swift.rewards"] = m, r

os.environ.setdefault("HYPA_RULES_DIR", str(Path(a.plugin_dir).resolve()))
if a.code_dir:
    os.environ["HYPA_CODE_DIR"] = a.code_dir
else:
    os.environ["HYPA_ALLOW_NO_TEAM_PARSERS"] = "1"
spec = importlib.util.spec_from_file_location("hypA_reward_plugin", Path(a.plugin_dir) / "hypA_reward_plugin.py")
pl = importlib.util.module_from_spec(spec); spec.loader.exec_module(pl)

prompts = {}
for p in a.prompts:
    for l in open(p, encoding="utf-8"):
        if l.strip():
            r = json.loads(l); prompts[r["id"]] = r["prompt"]
rows = [json.loads(l) for l in open(a.responses, encoding="utf-8") if l.strip()]
rows = [r for r in rows if r.get("type") == "mc" or r.get("type") == "open"]

stub = not a.code_dir
rew = pl.HypARules(args=types.SimpleNamespace(num_generations=8))
bad = collections.Counter(); tot = collections.Counter(); ex = []
for r in rows:
    p = prompts.get(r["id"]) or "Q\nOptions:\nA. a\nB. b\nC. c\nD. d\nE. e"
    if r["type"] == "mc" and stub:
        recorded, rt = r.get("pred"), r.get("parse_route")
        rew.P = types.SimpleNamespace(qwen_parse=lambda t, c, v=recorded if rt == "team" else None: v,
                                      marker=lambda t, c, v=recorded if rt == "team" else None: {"answer": v})
    fin = r["finish_reason"]
    out = rew([r["raw_text"]], messages=[[{"role": "user", "content": "<image>" + p}]],
              gold=[[r["gold"]] if not isinstance(r["gold"], list) else r["gold"]],
              qtype=[r["type"]], finish_reason=[fin], is_truncated=[fin == "length"],
              bench_source=[r.get("source")], gold_mode=[r.get("gold_mode")], prompt_id=["p"])[0] if True else None
    # groupmean 은 그룹 단위라 단일 응답 검증에서는 마스킹 여부만 본다 -> 잘린 응답은 건너뛴다
    if fin == "length":
        tot["truncated(skip)"] += 1; continue
    key = r.get("subset") or r.get("type")
    tot[key] += 1
    if bool(out) != bool(r["correct"]):
        bad[key] += 1
        if len(ex) < 5: ex.append((r["id"], r["gold"], r.get("pred"), r.get("parse_route"), out))
print("유형별 (불일치/검증):")
for k in sorted(tot):
    print(f"  {k}: {bad[k]}/{tot[k]}")
print("불일치 합계", sum(bad.values()), "/", sum(v for k, v in tot.items() if "skip" not in k))
for e in ex: print("  예:", e)
# 그룹 평균 채움 단위 시험
rew2 = pl.HypARules(args=types.SimpleNamespace(num_generations=4))
rew2.P = None
msg = [[{"role": "user", "content": "Q\nOptions:\nA. a\nB. b"}]] * 4
o = rew2(["answer is A", "answer is B", "answer is A", "..."], messages=msg, gold=[["A"]] * 4, qtype=["mc"] * 4,
         finish_reason=["stop", "stop", "stop", "length"], is_truncated=[0, 0, 0, 1], prompt_id=["p"] * 4,
         bench_source=[None] * 4, gold_mode=[None] * 4)
print("groupmean 시험(기대 [1,0,1,0.667]):", [round(x, 3) for x in o])
