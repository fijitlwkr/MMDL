#!/usr/bin/env bash
# hypA GRPO step100 실행기. 파드에서 nohup 으로 한 번 돌리면 학습 → 체크포인트 업로드 → 로그 업로드 → 파드 정지까지 한다.
#
#   하는 일
#     1. 하경님 파일 6개 해시 확인 (원본은 고치지 않는다)
#     2. train_pilot30.sh 사본(train_step100.sh)에 하경님 README 의 두 줄 변경만 적용
#        (--learning_rate, --save_total_limit 를 환경변수로). 주석 줄은 건드리지 않는다.
#     3. 드라이런으로 swift 인자 확인 (lr, 스텝, 저장 간격, 보관 개수, micro_batch 4 x grad_accum 32 등)
#     4. setup 결과(B=ok), 패키지 버전(파일럿과 같은지), 학습 데이터(해시·행 수·이미지), HF 쓰기·업로드 제외 규칙 확인
#     5. 학습 + 체크포인트 업로더(upload_ckpts.sh). 스텝마다 reward·kl·lr 를 이 로그에 한 줄씩 남긴다
#     6. 끝나면 체크포인트가 다 올라갔는지 확인 → 로그 업로드 → /workspace 에 백업 → 파드 정지
#   1~4 에서 멈추면 파드는 그대로 둔다(사람이 보고 있을 때다). 5 이후는 실패해도 로그를 올리고 파드를 정지한다.
#
#   실행 (venv 활성화 후):
#     cd /root/hypA && nohup bash run_step100.sh > /root/step100_nohup.log 2>&1 &
#     tail -f /root/hypA_step100/main.log
#   환경변수로 바꿀 수 있는 것: OUT REPO LR STEPS SAVE_STEPS SAVE_LIMIT MAX_HOURS END_MODE(stop|none) DATA SETUP_OUT
#   토큰은 다루지 않는다. HF 로그인은 미리 `hf auth login` 으로 직접 한다.
set -uo pipefail
HYPA="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export HF_HOME="${HF_HOME:-/root/.cache/huggingface}"
OUT="${OUT:-/root/hypA_step100}"
REPO="${REPO:-MMDL-team4/hypA-grpo-step100-ckpt}"
LR="${LR:-1e-4}"; STEPS="${STEPS:-100}"; SAVE_STEPS="${SAVE_STEPS:-25}"; SAVE_LIMIT="${SAVE_LIMIT:-4}"
MAX_HOURS="${MAX_HOURS:-11}"           # 학습 시간 상한. 파일럿 실측 약 250초/스텝 → 100스텝 약 7시간
PDBS="${PDBS:-4}"                      # 마이크로배치. 파일럿 4(RTX 6000 Ada 49140MiB 에서 최대 48504MiB 사용). 메모리가 작은 GPU 는 2
GA_WANT=$(( 128 / PDBS ))              # 스텝당 응답 128개(16문항 x 8)는 PDBS 와 상관없이 같다
END_MODE="${END_MODE:-stop}"           # stop = 끝나면 파드 정지, none = 그대로 둠
DATA="${DATA:-/root/data/train_pool_v1/train.jsonl}"
DATA_SHA="${DATA_SHA:-9e4dc4cf2a210d82b8e8831d902ee19993acceab323a98f664bd815e2895bf79}"   # MMDL-team4/hypA-rl-data@43bad2f train_pool_v1/train.jsonl (파일럿 시점 버전)
SETUP_OUT="${SETUP_OUT:-/root/hypA_rl_bench}"
if [[ -f "$HYPA/SHA256SUMS.txt" ]]; then SUMS="$HYPA/SHA256SUMS.txt"; else SUMS="$(dirname "$HYPA")/SHA256SUMS.txt"; fi
SWIFT_OUT="$OUT/run/swift"

mkdir -p "$OUT"
exec > >(tee -a "$OUT/main.log") 2>&1
log() { echo "[$(date '+%F %T')] $*"; }
die() { log "ABORT: $*"; log "파드는 그대로 둡니다. 원인을 고친 뒤 다시 실행하세요."; exit 1; }
log "=== step100 시작: lr $LR, $STEPS 스텝, $SAVE_STEPS 스텝마다 저장(최대 $SAVE_LIMIT 개), micro_batch $PDBS, HF $REPO, 상한 ${MAX_HOURS}시간, 종료 후 $END_MODE ==="
log "참고(파일럿 lr 1e-5): reward 0.41~0.62 에서 평평, kl 약 0.0012 에서 평평, 약 250초/스텝"

# ---------------------------------------------------------------- 1. 하경님 파일 해시
log "1. 하경님 파일 해시 확인 ($SUMS)"
[[ -f "$SUMS" ]] || die "SHA256SUMS.txt 없음"
( cd "$HYPA" && sha256sum -c "$SUMS" ) || die "해시 불일치. 받은 파일과 다르다"

# ---------------------------------------------------------------- 2. 실행기 사본 + README 의 두 줄 변경
log "2. train_step100.sh 만들기 (train_pilot30.sh 사본에서 두 줄만 변경)"
sed '/^[[:space:]]*#/!{s/--learning_rate 1e-5/--learning_rate "${LR:-1e-5}"/;s/--save_total_limit 3/--save_total_limit "${SAVE_LIMIT:-3}"/;}' \
  "$HYPA/train_pilot30.sh" > "$HYPA/train_step100.sh"
diff "$HYPA/train_pilot30.sh" "$HYPA/train_step100.sh" > "$OUT/train_step100.diff"
CHANGED=$(grep -c '^>' "$OUT/train_step100.diff")
(( CHANGED == 2 )) || die "바뀐 줄이 2개가 아님($CHANGED). $OUT/train_step100.diff 확인"
cat "$OUT/train_step100.diff"

# ---------------------------------------------------------------- 3. 드라이런
log "3. 드라이런"
GPU_MIB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null | head -1); GPU_MIB="${GPU_MIB:-0}"
log "   GPU $(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1) ${GPU_MIB}MiB, micro_batch $PDBS x grad_accum $GA_WANT"
if (( PDBS == 4 && GPU_MIB < 49000 )); then
  die "이 GPU 는 ${GPU_MIB}MiB 다. 파일럿은 49140MiB 중 최대 48504MiB 를 썼으므로 메모리가 모자랄 수 있다. PDBS=2 로 다시 실행 (스텝당 16문항 x 8응답은 같다)"
fi
RUNENV=(LR="$LR" STEPS="$STEPS" SAVE_STEPS="$SAVE_STEPS" SAVE_LIMIT="$SAVE_LIMIT" PDBS="$PDBS" DATA="$DATA" SETUP_OUT="$SETUP_OUT" HYPA="$HYPA")
env "${RUNENV[@]}" DRY_RUN=1 OUT="$OUT/dryrun" bash "$HYPA/train_step100.sh" > "$OUT/cmdline.txt" 2>&1 || { cat "$OUT/cmdline.txt"; die "드라이런 실패"; }
cat "$OUT/cmdline.txt"
for want in "--learning_rate $LR" "--max_steps $STEPS" "--save_steps $SAVE_STEPS" "--save_total_limit $SAVE_LIMIT" \
            "--per_device_train_batch_size $PDBS" "--gradient_accumulation_steps $GA_WANT" "--vllm_gpu_memory_utilization 0.45" \
            "--num_generations 8" "--lora_rank 16" "--lora_alpha 32" "--max_completion_length 2048" "--seed 3407" "--data_seed 3407"; do
  grep -qF -- "$want " "$OUT/cmdline.txt" || die "드라이런 명령에 '$want' 가 없음 ($OUT/cmdline.txt). GPU 가 48GB 인지 확인"
done
log "   swift 인자 확인 완료"

# ---------------------------------------------------------------- 4. 환경·데이터·HF
log "4. 환경·데이터·HF 확인"
grep -qx 'B=ok' "$SETUP_OUT/setup/STATUS" 2>/dev/null || die "setup 결과가 B=ok 가 아님 ($SETUP_OUT/setup/STATUS)"
python - <<'PY' || die "패키지 버전이 파일럿과 다름 (위 출력 참고)"
import importlib.metadata as m
want = {"torch": "2.8.0", "vllm": "0.11.0", "transformers": "4.57.1", "tokenizers": "0.22.2", "ms-swift": "4.6.0",
        "trl": "0.29.1", "peft": "0.20.0", "accelerate": "1.11.0", "datasets": "4.8.4", "huggingface-hub": "0.35.3"}
bad = {}
for k, v in want.items():
    try:
        got = m.version(k).split("+")[0]
    except m.PackageNotFoundError:
        got = None
    if got != v:
        bad[k] = (got, v)
if bad:
    print("파일럿과 다른 패키지 (지금, 파일럿):", bad)
    print("고치기 예: pip install " + " ".join(f"{k}=={v}" for k, (_, v) in bad.items()))
    raise SystemExit(1)
print("   패키지 버전 = 파일럿")
PY
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
[[ -f "$DATA" ]] || die "데이터 없음: $DATA"
echo "$DATA_SHA  $DATA" | sha256sum -c --quiet - || die "train.jsonl 이 파일럿 데이터(hypA-rl-data@43bad2f)와 다름"
python - "$DATA" <<'PY' || die "학습 데이터 행 수 또는 이미지 문제"
import json, os, sys
rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8")]
miss = [p for r in rows for p in r["images"] if not os.path.isfile(p)]
print(f"   데이터 {len(rows)}행, 없는 이미지 {len(miss)}개")
raise SystemExit(0 if len(rows) == 524 and not miss else 1)
PY
if [[ "$END_MODE" == stop ]]; then
  { command -v runpodctl >/dev/null && [[ -n "${RUNPOD_POD_ID:-}" ]]; } || die "runpodctl 또는 RUNPOD_POD_ID 가 없어 자동 정지를 못 한다. END_MODE=none 으로 실행하고 직접 끄기"
  log "   자동 정지 대상 파드: $RUNPOD_POD_ID"
fi
python - "$REPO" <<'PY' || die "HF 저장소 확인 실패. 'hf auth login'(쓰기 토큰)을 했는지 확인"
import sys
from huggingface_hub import HfApi
api, repo = HfApi(), sys.argv[1]
api.create_repo(repo, repo_type="model", private=True, exist_ok=True)
if not api.model_info(repo).private:
    print("저장소가 공개(public) 상태다. 비공개로 바꾼 뒤 다시 실행"); raise SystemExit(1)
old = sorted({f.split("/")[0] for f in api.list_repo_files(repo) if f.startswith("step")})
if old:
    print(f"이미 체크포인트 폴더가 있다: {old}. 섞이지 않게 REPO 를 바꾸거나 확인"); raise SystemExit(1)
print(f"   HF 저장소 {repo} (비공개) 확인")
PY
# 업로더와 같은 명령으로 시험. README.md 에는 파일럿 첫 업로드를 실패시킨 것과 같은 base_model 값을 넣어, 제외가 안 되면 여기서 실패하게 한다.
T="$(mktemp -d)"; echo "preflight $(date -u +%FT%TZ)" > "$T/ok.txt"
printf -- '---\nbase_model: /root/.cache/huggingface/hub/not-a-model-id\n---\n' > "$T/README.md"
hf upload "$REPO" "$T" preflight --repo-type model --private \
   --exclude "optimizer.pt" "scheduler.pt" "rng_state*.pth" "README.md" --commit-message preflight < /dev/null \
   || die "hf upload 시험 실패"
rm -rf "$T"
log "   업로드 시험 통과. 사전 점검 끝"

# ---------------------------------------------------------------- 5. 학습 + 업로더
log "5. 학습 시작"
T0=$(date +%s)
env "${RUNENV[@]}" OUT="$OUT" bash "$HYPA/train_step100.sh" > "$OUT/train_stdout.log" 2>&1 &
TPID=$!
SWIFT_PAT="rlhf_type grpo"   # swift 학습 프로세스 찾기용 (명령줄에 --rlhf_type grpo 가 들어 있다)
UPID=""; LAST=0; TIMEOUT=0; PP=0
start_uploader() {
  nohup bash "$HYPA/upload_ckpts.sh" "$SWIFT_OUT" "$REPO" >> "$OUT/upload_ckpts.log" 2>&1 &
  UPID=$!; log "   업로더 시작 (pid $UPID)"
}
show_steps() {   # logging.jsonl 의 새 줄(완성된 줄만)을 한 줄 요약으로
  local lj n
  lj=$(ls -1 "$SWIFT_OUT"/v*/logging.jsonl 2>/dev/null | tail -1); [[ -n "$lj" ]] || return 0
  n=$(wc -l < "$lj"); (( n > LAST )) || return 0
  python - "$lj" "$LAST" "$n" <<'PY'
import json, sys
lines = open(sys.argv[1], encoding="utf-8").read().split("\n")[int(sys.argv[2]):int(sys.argv[3])]
for l in lines:
    try:
        d = json.loads(l)
    except Exception:
        continue
    if "reward" not in d:
        continue
    print(f"   step {d.get('global_step/max_steps')}  reward {d['reward']:.3f}  kl {d.get('kl', 0):.5f}  "
          f"lr {d.get('learning_rate', 0):.2e}  잘림 {d.get('completions/clipped_ratio', 0):.2f}  "
          f"길이 {d.get('completions/mean_length', 0):.0f}  {d.get('train_speed(s/it)', 0):.0f}s/step  남은 {d.get('remaining_time')}", flush=True)
PY
  LAST=$n
}
check_presence() {
  if (( PP == 0 )) && grep -q "applied presence_penalty" "$OUT/run/presence_patch.log" 2>/dev/null; then
    log "   $(grep -m1 'applied presence_penalty' "$OUT/run/presence_patch.log")"; PP=1
  fi
}
while kill -0 "$TPID" 2>/dev/null; do
  [[ -z "$UPID" && -d "$SWIFT_OUT" ]] && start_uploader
  check_presence
  show_steps
  if (( $(date +%s) - T0 > MAX_HOURS * 3600 )); then
    log "시간 상한 ${MAX_HOURS}시간 초과 → 학습 중단 (이미 저장된 체크포인트는 남는다)"; TIMEOUT=1
    pkill -INT -f "$SWIFT_PAT"; sleep 90
    pkill -TERM -f "$SWIFT_PAT"; sleep 30
    pkill -KILL -f "$SWIFT_PAT"
    break
  fi
  sleep 60
done
wait "$TPID" 2>/dev/null
show_steps
check_presence
(( PP == 1 )) || log "경고: presence_penalty 적용 기록이 없다 ($OUT/run/presence_patch.log)"
RC=$(cat "$OUT/run/exit_code.txt" 2>/dev/null || echo none)
ELAPSED=$(( ($(date +%s) - T0) / 60 ))
log "학습 종료 rc=$RC (파일럿은 245 로 끝났고 정상이었다) timeout=$TIMEOUT ${ELAPSED}분"

# ---------------------------------------------------------------- 6. 업로드 확인 → 로그 업로드 → 백업 → 정지
[[ -z "$UPID" && -d "$SWIFT_OUT" ]] && start_uploader
CKPTS=$(find "$SWIFT_OUT" -maxdepth 2 -type d -name 'checkpoint-*' 2>/dev/null | sed 's/.*checkpoint-/step/' | sort -V | tr '\n' ' ')
log "6. 체크포인트: ${CKPTS:-없음}. 업로드 기다림(최대 45분)"
MISSING=""
for _ in $(seq 1 90); do
  MISSING=""
  for t in $CKPTS; do grep -qxF "$t" "$SWIFT_OUT/.uploaded" 2>/dev/null || MISSING+="$t "; done
  [[ -z "$MISSING" ]] && break
  sleep 30
done
if [[ -n "$UPID" ]]; then pkill -P "$UPID" 2>/dev/null; kill "$UPID" 2>/dev/null; fi
UPLOADED=$(tr '\n' ' ' < "$SWIFT_OUT/.uploaded" 2>/dev/null)
[[ -z "$MISSING" ]] && log "   체크포인트 업로드 완료: $UPLOADED" || log "경고: 업로드 안 된 체크포인트: $MISSING (/workspace 백업에는 들어간다)"

mkdir -p "$OUT/setup_copy"
for f in STATUS 06_imports.json pip_freeze.txt nvidia_smi.txt constraints.txt model_dir.txt; do cp "$SETUP_OUT/setup/$f" "$OUT/setup_copy/" 2>/dev/null; done
cp "$HYPA/train_step100.sh" "$HYPA/run_step100.sh" "$OUT/" 2>/dev/null
( cd "$HYPA" && sha256sum ./*.sh ./*.py ) > "$OUT/files_sha256.txt"
echo "rc=$RC timeout=$TIMEOUT elapsed_min=$ELAPSED lr=$LR steps=$STEPS save_steps=$SAVE_STEPS checkpoints=[${CKPTS% }] uploaded=[${UPLOADED% }] missing=[${MISSING% }] repo=$REPO" > "$OUT/STATUS.txt"
cat "$OUT/STATUS.txt"
python - "$OUT" "$REPO" <<'PY' && log "   로그 업로드 완료: $REPO/logs" || log "경고: 로그 업로드 실패 (/workspace 백업 확인)"
import sys
from huggingface_hub import HfApi
out, repo = sys.argv[1:3]
HfApi().upload_folder(folder_path=out, repo_id=repo, repo_type="model", path_in_repo="logs", commit_message="logs",
                      ignore_patterns=["*.safetensors", "*.pt", "*.pth", "*.bin", "*README.md"])
PY
if [[ -d /workspace ]]; then
  tar czf /workspace/hypA_step100_backup.tgz -C "$(dirname "$OUT")" "$(basename "$OUT")" \
    && log "   백업: /workspace/hypA_step100_backup.tgz (어댑터 포함)" || log "경고: /workspace 백업 실패"
fi

if pgrep -f "$SWIFT_PAT" >/dev/null; then
  log "경고: swift 학습 프로세스가 아직 살아 있다. 파드를 끄지 않는다. 확인 필요"
elif [[ "$END_MODE" == stop ]]; then
  log "=== 끝. 파드 정지 ($RUNPOD_POD_ID). 결과 확인 후 RunPod 화면에서 Terminate 하세요 ==="
  sleep 5
  runpodctl stop pod "$RUNPOD_POD_ID"
else
  log "=== 끝. END_MODE=none 이라 파드는 켜져 있다. 직접 끄세요 ==="
fi
