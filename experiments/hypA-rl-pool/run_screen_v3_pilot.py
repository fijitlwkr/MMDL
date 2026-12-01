#!/usr/bin/env python3
"""hypA MusiXQA 파일럿(screen_v3_pilot) 롤아웃 러너.

원본 test_a_generate.py 는 수정하지 않고, 같은 폴더(experiments/hypA-rl-bench/)에 두고 import 해서
채점(grade)·집계(summarize)·보기 파싱(choices_of)만 재사용한다. 그래서 pred/correct/parse_route 는 bench64·1·2차와 같은 규칙이다.

실행(GPU pod, 저장소 루트에서):
  python experiments/hypA-rl-bench/run_screen_v3_pilot.py --pkg <work>/screen_v3_pilot \
      --job screen_batch3.jsonl:8 --job screen_heldout3.jsonl:4 \
      --model_dir <모델 폴더> --out <work>/screen_v3_pilot_out [--head 10 --tail 10]

  --job FILE:N[:SEED_OFFSET]  입력 파일(pkg 안)과 문항당 생성 횟수. 여러 번 줄 수 있다(batch3 = 8회, heldout = 4회).
  --head/--tail               각 파일의 앞 H행 + 뒤 T행만 실행(시험 실행용). 시드는 파일 안 원래 순번으로 계산한다.
  --dry_run                   GPU·vllm 없이 입력만 점검한다(행 수, 선택 행, 보기 파싱, 이미지 열기·모드, 시드 중복).

1·2차(팀 채팅 11/10, 11/12)와 같게 둔 것: config.yaml 의 temperature 0.7, top_p 0.8, top_k 20, presence_penalty 1.5 등 그대로,
  max_tokens 2048(config 의 8192 를 덮어씀), 이미지 min/max_pixels 는 config, 시드 = base_seed + seed_offset + 파일 안 문항 순번 × n + rep,
  응답 행에 pred/correct/parse_route/raw_text/finish_reason/output_tokens 포함, sampling_params.json·run_info.json 저장.
다른 것: 이미지를 convert("RGB") 로 명시 변환하고 원래 모드를 image_mode 로 기록한다(1·2차 러너에는 없을 수 있다 [미확인]).
출력: <out>/<입력파일 이름>/responses.jsonl, summary.json, <out>/sampling_params.json, run_info.json
"""
import argparse
import collections
import hashlib
import importlib.metadata
import json
import os
import statistics as st
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_a_generate as T  # noqa: E402  (원본은 수정하지 않는다)

DEFAULT_MAX_TOKENS = 2048
JOB_STRIDE = 100_000          # job 번호 × 이 값 = 기본 seed_offset (파일끼리 시드가 겹치지 않게)
TEAM_BASE_SEED = 3407         # 팀 채팅의 sampling_params.json seed_rule 값. dry_run 에서만 쓴다(실행 때는 config 값을 쓴다)
SEC_PER_RESP = (0.19, 0.24)   # 1차 batch1 56분/17,600, 2차 49.8분/12,608 [계산]


def parse_job(spec, index):
    parts = spec.split(":")
    if len(parts) not in (2, 3):
        raise SystemExit(f"--job 형식은 FILE:N[:SEED_OFFSET] 이다: {spec}")
    return {"file": parts[0], "n": int(parts[1]), "stem": Path(parts[0]).stem,
            "seed_offset": int(parts[2]) if len(parts) == 3 else index * JOB_STRIDE}


def load_rows(path):
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"{path}: id 중복")
    for r in rows:
        if r["type"] == "mc":
            r["choices"] = T.choices_of(r)
    return rows


def select_rows(rows, head, tail):
    """(파일 안 원래 순번, 행) 목록. head/tail 이 둘 다 0이면 전부."""
    if not (head or tail):
        return list(enumerate(rows))
    idx = sorted(set(range(min(head, len(rows)))) | set(range(max(len(rows) - tail, 0), len(rows))))
    return [(i, rows[i]) for i in idx]


def make_requests(sel, n, base_seed, seed_offset):
    reqs = [(r, k, base_seed + seed_offset + i * n + k) for i, r in sel for k in range(n)]
    seeds = [s for _, _, s in reqs]
    if len(set(seeds)) != len(seeds):
        raise SystemExit("시드 중복: --job 의 SEED_OFFSET 을 조정하라")
    return reqs


def coverage(sel):
    return collections.Counter((r["source"], r.get("subset"), r["type"]) for _, r in sel)


def run_job(llm, SamplingParams, prepared, sel, job, base, P, out_dir, image_modes):
    """한 입력 파일을 생성·채점해 out_dir/<stem>/ 에 쓴다. llm 은 vllm.LLM(또는 같은 generate 시그니처의 대체물)."""
    n = job["n"]
    reqs = make_requests(sel, n, base["seed"], job["seed_offset"])
    print(f"=== {job['stem']}: {len(sel)} items x {n} = {len(reqs)} requests (seed_offset {job['seed_offset']})", flush=True)
    started = time.monotonic()
    outs = llm.generate([dict(prepared[r["id"]]) for r, _, _ in reqs],
                        [SamplingParams(**{**base, "seed": seed}) for _, _, seed in reqs], use_tqdm=True)
    seconds = time.monotonic() - started
    recs = []
    for (r, k, seed), out in zip(reqs, outs):
        c = out.outputs[0]
        pred, ok, route = T.grade(P, r, c.text)
        recs.append({"id": r["id"], "source": r["source"], "subset": r.get("subset"), "type": r["type"], "gold": r["gold"],
                     "rep": k, "seed": seed, "image_size": r["image_size"], "image_mode": image_modes[r["id"]],
                     "prompt_tokens": len(out.prompt_token_ids), "output_tokens": len(c.token_ids),
                     "finish_reason": c.finish_reason, "pred": pred, "correct": ok, "parse_route": route, "raw_text": c.text})
    d = Path(out_dir) / job["stem"]
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "responses.jsonl", "w", encoding="utf-8") as f:
        for rec in recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    summary = T.summarize(recs, n, base["max_tokens"], seconds)
    (d / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print(f"=== {job['stem']}: {seconds / 60:.1f} min, {seconds / len(recs):.3f} s/response, "
          f"truncated {sum(r['finish_reason'] == 'length' for r in recs)}/{len(recs)}, unparsed {summary['unparsed']}", flush=True)
    return {"stem": job["stem"], "file": job["file"], "n": n, "seed_offset": job["seed_offset"], "items": len(sel),
            "responses": len(recs), "seconds": seconds, "seconds_per_response": seconds / len(recs),
            "output_tokens_sum": summary["output_tokens_sum"]}


def dry_run(a, jobs):
    from PIL import Image
    problems = []
    for job in jobs:
        rows = load_rows(a.pkg / job["file"])
        sel = select_rows(rows, a.head, a.tail)
        reqs = make_requests(sel, job["n"], TEAM_BASE_SEED, job["seed_offset"])
        modes, sizes, toks = collections.Counter(), collections.Counter(), []
        for _, r in sel:
            p = a.pkg / r["image_path"]
            if not p.exists():
                problems.append(f"{job['file']}: 이미지 없음 {r['image_path']}")
                continue
            im = Image.open(p)
            im.load()
            modes[im.mode] += 1
            sizes[im.size] += 1
            im.convert("RGB")
            px = min(max(im.size[0] * im.size[1], 1003520), 4014080)
            toks.append(px / 1024)   # 32px 당 1토큰 가정 [추정]
        print(f"[dry] {job['file']}: 전체 {len(rows)}행, 선택 {len(sel)}행 x {job['n']} = {len(reqs)}응답, "
              f"시드 {reqs[0][2]}..{reqs[-1][2]} (중복 없음)")
        print(f"      이미지 모드 {dict(modes)} | 크기 {dict(sizes.most_common(3))} | 시각 토큰 중앙값(추정) {st.median(toks):.0f}" if toks else "      이미지 없음")
        print(f"      예상 생성 시간 {len(reqs) * SEC_PER_RESP[0] / 60:.1f}~{len(reqs) * SEC_PER_RESP[1] / 60:.1f}분 [계산, 1·2차 4090 값]")
        for key, cnt in sorted(coverage(sel).items(), key=lambda kv: str(kv[0])):
            print(f"      {key}: {cnt}")
    ids = []
    print("[dry] PROBLEMS:" if problems else "[dry] 문제 없음")
    for p in problems:
        print(" -", p)
    return 1 if problems else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", type=Path, required=True, help="screen_v3_pilot 폴더(jsonl 과 images/ 가 있는 곳)")
    ap.add_argument("--job", action="append", required=True, help="FILE:N[:SEED_OFFSET], 여러 번 가능")
    ap.add_argument("--model_dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--config", type=Path, default=T.REPO / "code" / "config.yaml")
    ap.add_argument("--max_tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--head", type=int, default=0)
    ap.add_argument("--tail", type=int, default=0)
    ap.add_argument("--dry_run", action="store_true")
    a = ap.parse_args()
    jobs = [parse_job(s, i) for i, s in enumerate(a.job)]
    if a.dry_run:
        return dry_run(a, jobs)
    if a.model_dir is None or a.out is None:
        ap.error("--model_dir 와 --out 이 필요하다")

    import yaml
    from PIL import Image
    code_dir = a.config.resolve().parent
    sys.path.insert(0, str(code_dir))
    from inputs import load_processor, prepare_inputs
    from vllm_engine import VLLMEngine, sampling_kwargs

    config_bytes = a.config.read_bytes()
    cfg = yaml.safe_load(config_bytes)
    P = T.load_parsers(code_dir)
    a.out.mkdir(parents=True, exist_ok=True)

    data = []
    seen = set()
    for job in jobs:
        rows = load_rows(a.pkg / job["file"])
        sel = select_rows(rows, a.head, a.tail)
        for _, r in sel:
            if r["id"] in seen:
                raise SystemExit(f"입력 파일 사이에 id 가 겹친다: {r['id']}")
            seen.add(r["id"])
        data.append((job, sel, hashlib.sha256((a.pkg / job["file"]).read_bytes()).hexdigest()))

    t0 = time.monotonic()
    processor = load_processor(a.model_dir, cfg)
    prepared, image_modes = {}, {}
    for _, sel, _ in data:
        for _, r in sel:
            image = Image.open(a.pkg / r["image_path"])
            image.load()
            image_modes[r["id"]] = image.mode
            image = image.convert("RGB")
            messages = [{"role": "user", "content": [
                {"type": "image", "image": image, "min_pixels": cfg["image"]["min_pixels"], "max_pixels": cfg["image"]["max_pixels"]},
                {"type": "text", "text": r["prompt"]}]}]
            prepared[r["id"]], sizes = prepare_inputs(messages, processor)
            r["image_size"] = list(sizes[0])
    prepare_seconds = time.monotonic() - t0
    print("image modes:", dict(collections.Counter(image_modes.values())), flush=True)

    engine = VLLMEngine(cfg, a.model_dir)
    from vllm import SamplingParams
    base = sampling_kwargs(cfg)
    config_max_tokens = base["max_tokens"]
    base = {**base, "max_tokens": a.max_tokens}
    print("sampling", base, f"(config max_tokens {config_max_tokens} -> {a.max_tokens})", flush=True)

    sampling_doc = {
        "applied": {k: v for k, v in base.items() if k != "seed"},
        "config_max_tokens": config_max_tokens, "base_seed": base["seed"],
        "seed_rule": f"{base['seed']} + seed_offset + 문항 순번(파일 안 0부터) × n + rep (job 별 seed_offset·n 은 run_info.json)",
        "image_min_pixels": cfg["image"]["min_pixels"], "image_max_pixels": cfg["image"]["max_pixels"],
        "engine": engine.describe()}
    (a.out / "sampling_params.json").write_text(json.dumps(sampling_doc, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")

    results = []
    for job, sel, sha in data:
        res = run_job(engine.llm, SamplingParams, prepared, sel, job, base, P, a.out, image_modes)
        res["input_sha256"] = sha
        res["head"], res["tail"] = a.head, a.tail
        results.append(res)

    versions = {}
    for dist in ["torch", "vllm", "transformers", "tokenizers", "qwen-vl-utils", "datasets", "ms-swift"]:
        try:
            versions[dist] = importlib.metadata.version(dist)
        except Exception:
            versions[dist] = None
    try:
        import torch
        versions["gpu"] = torch.cuda.get_device_name(0)
    except Exception:
        pass
    info = {"jobs": results, "model_dir": str(a.model_dir), "model": cfg.get("model"), "config_sha256": hashlib.sha256(config_bytes).hexdigest(),
            "vllm_plugins_env": os.environ.get("VLLM_PLUGINS"), "env": versions, "memory": engine.memory_report(),
            "timing": {"prepare_seconds": prepare_seconds, "engine_init_seconds": engine.init_seconds}}
    (a.out / "run_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(a.out), "jobs": [{k: j[k] for k in ("stem", "responses", "seconds_per_response")} for j in results]}, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main() or 0)
