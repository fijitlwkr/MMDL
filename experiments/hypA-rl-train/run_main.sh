#!/usr/bin/env bash
# 본 학습(30스텝) + 체크포인트 자동 업로드 + 로그 업로드 + pod 자동 종료. tmux 안에서 실행한다. 2스텝 검증을 통과한 뒤에만 쓴다.
#   bash /root/hypA/run_main.sh                   # 기본 END_MODE=stop: 끝나면 항상 Stop(디스크 유지, Terminate 안 함)
#   END_MODE=auto ...  성공 시 terminate, 실패 시 stop      END_MODE=none ... 종료하지 않음
#   MAX_HOURS=3(기본)                            # 학습이 이 시간을 넘으면 강제 중단(요금 보호). 정상 30스텝은 1.6~2.0시간 [추정]
# 성공 기준: step30 어댑터가 만들어짐 + HF 에 step30 업로드 확인. (swift 종료코드는 보지 않는다: 팀 2스텝에서 245 가 저장 후 정상이었다)
# terminate 는 되돌릴 수 없다: 성공 기준과 로그 업로드가 모두 맞을 때만 한다. 하나라도 틀리면 stop 만 한다(파일은 남는다).
set -uo pipefail
export HF_HOME="${HF_HOME:-/root/.cache/huggingface}"
PROV_TAG="${PROV_TAG:-run_$(date -u +%Y%m%dT%H%M%SZ)}"   # provenance 를 덮어쓰지 않도록 실행마다 고유 폴더
HYPA="${HYPA:-/root/hypA}"; OUT="${OUT:-/root/hypA_pilot}"; SETUP_OUT="${SETUP_OUT:-/root/hypA_rl_bench}"
REPO="${REPO:-MMDL-team4/hypA-grpo-pilot30-ckpt}"
MAX_HOURS="${MAX_HOURS:-3}"; END_MODE="${END_MODE:-stop}"; STEPS="${STEPS:-30}"; UPLOAD_WAIT_MIN="${UPLOAD_WAIT_MIN:-20}"
RUN="$OUT/run"; LOG=/root/run_main.log
say() { echo "[$(date +%F\ %T)] $*" | tee -a "$LOG"; }

# --- 시작 전 점검: 하나라도 안 되면 학습을 시작하지 않는다(자고 있는 동안 멈춰 있거나 요금만 나가는 것을 막는다)
hf auth whoami >/dev/null 2>&1 || { say "ABORT: hf 로그인 안 됨(hf auth login)"; exit 5; }
if [[ "$END_MODE" != none ]]; then
  [[ -n "${RUNPOD_POD_ID:-}" ]] || { say "ABORT: RUNPOD_POD_ID 없음 -> 자동 종료 불가. END_MODE=none 으로 실행하거나 확인"; exit 5; }
  [[ -n "${RUNPOD_API_KEY:-}" ]] || { say "ABORT: RUNPOD_API_KEY 없음. export RUNPOD_API_KEY=<pod 제어 권한 키> 후 실행, 또는 END_MODE=none"; exit 5; }
  CODE=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer $RUNPOD_API_KEY" "https://rest.runpod.io/v1/pods/$RUNPOD_POD_ID")
  if [[ "$CODE" == 200 ]]; then
    say "RunPod 키 점검 OK (pod 조회 HTTP 200)"
  elif [[ "$END_MODE" == stop ]]; then
    # 조회가 안 되면, 존재하지 않는 pod 에 stop 요청: 404 면 권한 통과(아무것도 꺼지지 않음), 401/403 이면 stop 불가
    CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST -H "Authorization: Bearer $RUNPOD_API_KEY" "https://rest.runpod.io/v1/pods/nonexistentpod000/stop")
    if [[ "$CODE" == 401 || "$CODE" == 403 || -z "$CODE" || "$CODE" == 000 ]]; then
      if [[ "${FORCE:-0}" == 1 ]]; then say "경고: stop 사전점검 HTTP $CODE. FORCE=1 이라 계속함(종료 시 stop 이 실패할 수 있음)"
      else say "ABORT: 키 점검 실패(HTTP $CODE). 새 키를 export 했는지 확인. 그래도 시도하려면 FORCE=1, 종료 없이는 END_MODE=none"; exit 5; fi
    else say "stop 권한 사전점검 HTTP $CODE (404 류면 권한 통과)"; fi
  else
    say "ABORT: pod 조회 HTTP $CODE (200 아님) -> 이 키로는 자동 종료 불가. 새 키 export 또는 END_MODE=stop/none"; exit 5
  fi
  # 잔액 확인(경고만, 실패해도 계속) [미확인: GraphQL 필드명]
  BAL=$(curl -s -m 15 -H "Authorization: Bearer $RUNPOD_API_KEY" -H "Content-Type: application/json" -d '{"query":"query { myself { clientBalance currentSpendPerHr } }"}' https://api.runpod.io/graphql 2>/dev/null)
  python3 - "$BAL" <<'PY' 2>&1 | while IFS= read -r l; do say "$l"; done
import json,sys
try:
    m=json.loads(sys.argv[1])["data"]["myself"]; b=float(m["clientBalance"]); r=float(m.get("currentSpendPerHr") or 0)
    print(f"잔액 ${b:.2f}, 현재 시간당 지출 ${r:.2f}" + (f" -> 약 {b/r:.1f}시간 분" if r>0 else ""))
    if r>0 and b/r<4.0: print("경고: 잔액이 4시간 분 미만. 충전 권장(정상 학습 약 2시간 + 마무리 0.4시간, 한도 3시간)")
except Exception as e:
    print("잔액 조회 실패(무시):", type(e).__name__)
PY
fi
[[ -f "$HYPA/train_pilot30.sh" && -f "$HYPA/upload_ckpts.sh" ]] || { say "ABORT: $HYPA 에 스크립트 없음"; exit 5; }

# HF 쓰기 테스트: 실제로 repo 에 작은 파일을 올려 본다. 실패하면 학습을 시작하지 않는다(지난번: 체크포인트 업로드가 전부 실패한 것을 학습 후에야 알았다)
HC=$(mktemp); echo "healthcheck $(date -u +%FT%TZ)" > "$HC"
hf upload "$REPO" "$HC" "healthcheck.txt" --repo-type model --private --commit-message "healthcheck" < /dev/null >> "$LOG" 2>&1 \
  || { say "ABORT: HF 쓰기 테스트 실패 -> 체크포인트 업로드 불가. hf auth login / HF_HOME / repo 권한 확인"; exit 5; }
say "HF 쓰기 테스트 OK"
MARK="$(mktemp)"; T0=$(date +%s); MAX_SEC=$(python3 -c "print(int(float('$MAX_HOURS')*3600))")
say "start: steps=$STEPS max_hours=$MAX_HOURS end_mode=$END_MODE pod=${RUNPOD_POD_ID:-none} repo=$REPO"
STEPS="$STEPS" setsid bash "$HYPA/train_pilot30.sh" > /root/train_stdout.log 2>&1 < /dev/null &
TP=$!      # setsid: 별도 세션(pgid=TP), 터미널 입력/시그널과 분리

# --- 새 run/ 이 만들어지면(이전 2스텝 결과는 .partial 로 옮겨진 뒤) 업로더 시작
UP=""
while kill -0 "$TP" 2>/dev/null; do
  if [[ -d "$RUN/swift" && "$RUN/settings.txt" -nt "$MARK" ]]; then
    setsid nohup bash "$HYPA/upload_ckpts.sh" "$RUN/swift" "$REPO" > /root/upload_ckpts.log 2>&1 < /dev/null &
    UP=$!; say "uploader pid=$UP"; break
  fi
  (( $(date +%s) - T0 > 1800 )) && break
  sleep 5
done
[[ -n "$UP" ]] || say "경고: 30분 안에 run/swift 가 생기지 않음(학습 시작 실패 가능). 아래 처리로 진행"

# --- 학습이 끝나거나 시간 한도를 넘길 때까지 기다린다
TIMEOUT=0
while kill -0 "$TP" 2>/dev/null; do
  if (( $(date +%s) - T0 > MAX_SEC )); then
    say "TIMEOUT: ${MAX_HOURS}h 초과 -> 학습 강제 중단"; TIMEOUT=1
    kill -TERM -- "-$TP" 2>/dev/null; sleep 30; kill -KILL -- "-$TP" 2>/dev/null; break
  fi
  sleep 20
done
wait "$TP" 2>/dev/null; RC=$?
say "학습 종료 rc=$RC (245 는 저장 후 정상일 수 있음) timeout=$TIMEOUT"

# --- step 어댑터 확인 + 업로드 완료 대기
LAST="step${STEPS}"
CK=$(find "$RUN/swift" -maxdepth 2 -type d -name "checkpoint-$STEPS" 2>/dev/null | head -1)
HAVE_CK=0; [[ -n "$CK" && -f "$CK/adapter_model.safetensors" ]] && HAVE_CK=1
UPLOADED=0
if [[ -n "$UP" ]]; then
  for ((i = 0; i < UPLOAD_WAIT_MIN * 6; i++)); do
    DONE="$RUN/swift/.uploaded"
    if [[ -f "$DONE" ]] && grep -qxF "$LAST" "$DONE"; then UPLOADED=1; break; fi
    (( HAVE_CK == 0 )) && [[ $i -ge 12 ]] && break     # step30 이 없으면 2분만 더 기다림(남은 step 업로드)
    sleep 10
  done
  sleep 15; kill "$UP" 2>/dev/null
fi
SUCCESS=$(( HAVE_CK && UPLOADED && ! TIMEOUT ))
say "adapter_step${STEPS}=$HAVE_CK uploaded_$LAST=$UPLOADED success=$SUCCESS"
{ echo "rc=$RC timeout=$TIMEOUT have_checkpoint=$HAVE_CK uploaded=$UPLOADED success=$SUCCESS elapsed_min=$(( ($(date +%s) - T0) / 60 ))"
  echo "uploaded_steps: $(tr '\n' ' ' < "$RUN/swift/.uploaded" 2>/dev/null)"; } > "$RUN/RUN_MAIN_STATUS.txt" 2>/dev/null
cp /root/upload_ckpts.log "$RUN/upload_ckpts.log" 2>/dev/null; cp "$LOG" "$RUN/run_main.log" 2>/dev/null; cp /root/train_stdout.log "$RUN/train_stdout.log" 2>/dev/null

# --- 로그 업로드(체크포인트 제외). 이게 실패하면 terminate 하지 않는다
PROV=1
hf upload "$REPO" "$RUN" provenance/$PROV_TAG/run --repo-type model --private --exclude "*checkpoint-*" "*.safetensors" --commit-message "main run logs" >> "$LOG" 2>&1 || PROV=0
for d in "$OUT"/run.partial.*; do
  [[ -d "$d" ]] && { hf upload "$REPO" "$d" "provenance/$PROV_TAG/$(basename "$d")" --repo-type model --private --exclude "*checkpoint-*" "*.safetensors" --commit-message "earlier run logs" >> "$LOG" 2>&1 || true; }
done
[[ -d "$SETUP_OUT/setup" ]] && { hf upload "$REPO" "$SETUP_OUT/setup" provenance/$PROV_TAG/setup --repo-type model --private --commit-message "setup logs" >> "$LOG" 2>&1 || true; }
say "provenance_upload=$PROV"

# --- 종료
api() { local code; code=$(curl -s -o /root/pod_api_resp.txt -w "%{http_code}" -X "$1" -H "Authorization: Bearer $RUNPOD_API_KEY" "https://rest.runpod.io/v1/pods/$RUNPOD_POD_ID$2"); say "REST $1 $2 -> HTTP $code"; [[ "$code" =~ ^2 ]]; }
stop_pod()   { api POST /stop   || runpodctl stop pod "$RUNPOD_POD_ID"; }
remove_pod() { api DELETE ""    || runpodctl remove pod "$RUNPOD_POD_ID"; }
ACTION=none
if [[ "$END_MODE" == auto ]]; then
  if (( SUCCESS && PROV )); then ACTION=remove; else ACTION=stop; fi
elif [[ "$END_MODE" == stop || "$END_MODE" == remove ]]; then
  ACTION="$END_MODE"
  if [[ "$ACTION" == remove ]] && ! (( SUCCESS && PROV )); then ACTION=stop; fi
fi
say "종료 동작: $ACTION"
sleep 20
case "$ACTION" in
  remove) remove_pod || { say "remove 실패 -> stop 시도"; stop_pod || say "경고: pod 를 끄지 못함. 직접 Stop/Terminate 하세요(요금 발생 중)"; } ;;
  stop)   stop_pod   || say "경고: pod 를 끄지 못함. 직접 Stop/Terminate 하세요(요금 발생 중)" ;;
  none)   say "자동 종료 안 함(END_MODE=none). 직접 종료하세요." ;;
esac
