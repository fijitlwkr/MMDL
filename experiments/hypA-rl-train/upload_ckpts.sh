#!/usr/bin/env bash
# 체크포인트가 새로 생기면 HF 의 step10/, step20/ ... 하위 폴더로 올린다(어댑터). pod 에서 학습과 함께 백그라운드로 실행.
#   nohup bash upload_ckpts.sh /root/hypA_pilot/run/swift MMDL-team4/hypA-grpo-pilot30-ckpt > /root/upload_ckpts.log 2>&1 &
# 사전: `hf auth login` 을 사용자가 직접 마쳐 둘 것. 토큰은 이 스크립트에 넣지 않는다. repo 가 없으면 --private 로 만들어진다 [추정].
# 본 학습(30스텝)에만 쓴다. 2스텝 검증의 step2 가 같은 repo 에 올라가지 않게, 본 학습 시작 후에 실행한다.
# 끝내기: 마지막 step 이 `.uploaded` 에 찍힌 뒤 `pkill -f upload_ckpts.sh`.
OUT="${1:?swift 출력 폴더 (예: /root/hypA_pilot/run/swift)}"; REPO="${2:?HF repo id}"
DONE="$OUT/.uploaded"; touch "$DONE"
while true; do
  while IFS= read -r d; do
    [ -f "$d/adapter_model.safetensors" ] || continue
    newest=$(find "$d" -type f -printf '%T@\n' | sort -n | tail -1)
    (( $(date +%s) - ${newest%.*} < 20 )) && continue          # 쓰는 중이면 다음 주기에
    tag="step${d##*checkpoint-}"
    grep -qxF "$tag" "$DONE" && continue
    echo "[$(date +%T)] upload $tag"
    if hf upload "$REPO" "$d" "$tag" --repo-type model --private \
         --exclude "optimizer.pt" "scheduler.pt" "rng_state*.pth" "README.md" --commit-message "$tag" < /dev/null; then
      echo "$tag" >> "$DONE"
    else
      echo "[$(date +%T)] 실패 $tag — 다음 주기에 재시도"
    fi
  done < <(find "$OUT" -maxdepth 2 -type d -name 'checkpoint-*' | sort)
  sleep 30
done
