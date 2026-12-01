#!/usr/bin/env bash
# hypA GRPO 파일럿 실행기. 팀 test_b_grpo.sh(스모크 테스트)에서 아래만 바꿨다. 나머지 swift 인자는 같다.
#   바꾼 것: (1) 경로를 /root 로(/workspace 는 할당량 문제), (2) 데이터 train_pool_v1/train.jsonl, (3) 보상 플러그인 hypA_rules,
#            (4) --dataset_shuffle false(풀 순서 유지), (5) --save_steps 10 / --save_total_limit 3,
#            (6) presence_penalty 1.5: 팀 test_b_plugin.py 에는 이 패치가 없어(확인) 별도 플러그인 hypA_presence_patch.py 로 넣는다,
#            (7) setup/STATUS·bench64·prepare·compare 제거(summarize 는 끝에 실행).
#   2스텝 검증:  STEPS=2 bash train_pilot30.sh        본 학습(30스텝):  STEPS=30 bash train_pilot30.sh
#   명령만 보기:  DRY_RUN=1 bash train_pilot30.sh
# 기본 경로는 환경변수로 바꾼다: OUT TEAM HYPA SETUP_OUT MODEL_DIR DATA
set -uo pipefail
OUT="${OUT:-/root/hypA_pilot}"
TEAM="${TEAM:-/root/team_code}"            # exp/hypA-rl-bench 체크아웃
HYPA="${HYPA:-/root/hypA}"                 # reward_rules.py, hypA_reward_plugin.py, test_b_plugin.py
SETUP_OUT="${SETUP_OUT:-/root/hypA_rl_bench}"   # 팀 setup.sh 의 OUT. 모델 경로는 $SETUP_OUT/setup/model_dir.txt 에 있다
MODEL_DIR="${MODEL_DIR:-$(cat "$SETUP_OUT/setup/model_dir.txt" 2>/dev/null)}"
DATA="${DATA:-/root/data/train_pool_v1/train.jsonl}"
STEPS="${STEPS:-30}"
SAVE_STEPS="${SAVE_STEPS:-$(( STEPS >= 10 ? 10 : STEPS ))}"
REWARD_FUNCS="${REWARD_FUNCS:-hypA_rules}"  # 팀 test_b_plugin.py 의 프롬프트 덤프·overlong 로그는 보상 함수와 무관하게 import 때 붙는다 [확인, 소스]
N_ITEMS=16; NUM_GEN=8

export HF_HOME="${HF_HOME:-/root/.cache/huggingface}"
export VLLM_PLUGINS=""                                      # swift 의 vLLM 플러그인이 vllm 0.11.0 에서 실패 [확인, 팀 스크립트 주석]
export HYPA_CODE_DIR="${HYPA_CODE_DIR:-$TEAM/code}"        # scoring/frozen/parsers.py 의 상위 폴더 [추정: code/]
export HYPA_RULES_DIR="${HYPA_RULES_DIR:-$HYPA}"
export HYPA_TRUNC_REWARD="${HYPA_TRUNC_REWARD:-groupmean}"
export HYPA_PRESENCE_PENALTY="${HYPA_PRESENCE_PENALTY:-1.5}"

need() { [[ -e "$1" ]] || { echo "ABORT: 없음: $1" >&2; exit 5; }; }
need "$MODEL_DIR"; need "$DATA"; need "$HYPA/reward_rules.py"; need "$HYPA/hypA_reward_plugin.py"; need "$HYPA/test_b_plugin.py"; need "$HYPA/hypA_presence_patch.py"
need "$HYPA_CODE_DIR/scoring/frozen/parsers.py"; need "$TEAM/code/config.yaml"
ROWS=$(wc -l < "$DATA"); (( ROWS == 524 )) || echo "경고: $DATA 가 ${ROWS}행(기대 524)"

B="$OUT/run"
if [[ -d "$B" ]]; then mv "$B" "$B.partial.$(date -u +%Y%m%dT%H%M%SZ)"; fi
mkdir -p "$B"
export HYPA_B_OUT="$B" HYPA_REWARD_LOG="$B/reward_log.jsonl"

GPU_MIB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -1); GPU_MIB="${GPU_MIB:-0}"
if (( GPU_MIB >= 40000 )); then PDBS="${PDBS:-4}"; VLLM_MEM="${VLLM_MEM:-0.45}"; else PDBS="${PDBS:-2}"; VLLM_MEM="${VLLM_MEM:-0.35}"; fi
GA=$(( N_ITEMS * NUM_GEN / PDBS ))   # 한 스텝 = 마이크로배치 PDBS × GA = 128 응답 = 16문항 × 8
read -r MIN_TOK MAX_TOK < <(python -c "import sys, yaml; c = yaml.safe_load(open(sys.argv[1]))['image']; f = (c['image_patch_size'] * c['spatial_merge_size']) ** 2; print(c['min_pixels'] // f, c['max_pixels'] // f)" "$TEAM/code/config.yaml")
export IMAGE_MIN_TOKEN_NUM="$MIN_TOK" IMAGE_MAX_TOKEN_NUM="$MAX_TOK"
echo "GPU ${GPU_MIB}MiB micro_batch=$PDBS grad_accum=$GA vllm_mem=$VLLM_MEM steps=$STEPS save_steps=$SAVE_STEPS image tokens ${MIN_TOK}~${MAX_TOK} reward=$REWARD_FUNCS" | tee "$B/settings.txt"

read -ra RF <<< "$REWARD_FUNCS"
RW=(); [[ -n "${REWARD_WEIGHTS:-}" ]] && { read -ra W <<< "$REWARD_WEIGHTS"; RW=(--reward_weights "${W[@]}"); }
CMD=(swift rlhf
  --rlhf_type grpo
  --model "$MODEL_DIR" --model_type qwen3_vl --template qwen3_vl --torch_dtype bfloat16
  --external_plugins "$HYPA/test_b_plugin.py" "$HYPA/hypA_presence_patch.py" "$HYPA/hypA_reward_plugin.py" --reward_funcs "${RF[@]}" "${RW[@]}"
  --dataset "$DATA" --dataset_shuffle false --max_length 8192 --dataloader_num_workers 0
  --tuner_type lora --lora_rank 16 --lora_alpha 32 --target_modules all-linear
  --freeze_llm false --freeze_vit true --freeze_aligner true
  --num_generations "$NUM_GEN" --per_device_train_batch_size "$PDBS" --gradient_accumulation_steps "$GA"
  --max_completion_length 2048 --overlong_filter true
  --temperature 0.7 --top_p 0.8 --top_k 20 --repetition_penalty 1.0
  --use_vllm true --vllm_mode colocate --vllm_gpu_memory_utilization "$VLLM_MEM" --vllm_max_model_len 8192
  --vllm_limit_mm_per_prompt '{"image": 1, "video": 0}' --sleep_level 1
  --max_steps "$STEPS" --learning_rate "${LR:-1e-5}" --gradient_checkpointing true
  --logging_steps 1 --save_steps "$SAVE_STEPS" --save_total_limit "${SAVE_LIMIT:-3}" --save_only_model true --eval_strategy no
  --log_completions true --report_to none --seed 3407 --data_seed 3407
  --output_dir "$B/swift")

if [[ "${DRY_RUN:-0}" == 1 ]]; then printf '%q ' "${CMD[@]}"; echo; exit 0; fi

nvidia-smi --query-gpu=timestamp,memory.used,memory.total,utilization.gpu --format=csv,noheader,nounits -l 1 > "$B/vram.csv" &
SMI=$!
T0=$(date +%s)
"${CMD[@]}" 2>&1 | tee "$B/run.log"
RC=${PIPESTATUS[0]}
kill "$SMI" 2>/dev/null
echo "$RC" > "$B/exit_code.txt"
echo "=== swift rlhf exit $RC, $(( ($(date +%s) - T0) / 60 )) min ==="
python "$HYPA/test_b_plugin.py" summarize --b_out "$B" --out "$B" > "$B/summarize.log" 2>&1 && echo "요약: $B/b_summary.json" || echo "summarize 실패(무시): $B/summarize.log"
echo "최대 VRAM(MiB): $(sort -t, -k2 -n -r "$B/vram.csv" 2>/dev/null | head -1 | cut -d, -f2)"

# LoRA 가 비전 쪽에 붙지 않았는지: 저장된 어댑터 키 중 visual 이 들어간 것의 개수 (팀 스크립트와 같은 점검)
python - "$B" <<'PY' 2>&1 | tee "$B/adapter_check.log"
import json, sys
from pathlib import Path
from safetensors import safe_open
files = sorted(Path(sys.argv[1]).glob("swift/**/adapter_model.safetensors"))
if not files:
    print("저장된 어댑터 없음"); sys.exit()
keys = list(safe_open(str(files[-1]), "pt").keys())
cfg = json.loads((files[-1].parent / "adapter_config.json").read_text())
print(json.dumps({"adapter": str(files[-1]), "lora_keys": len(keys), "visual_keys": sum("visual" in k for k in keys),
                  "r": cfg.get("r"), "lora_alpha": cfg.get("lora_alpha"), "target_modules": cfg.get("target_modules")}, indent=1))
PY
exit "$RC"
