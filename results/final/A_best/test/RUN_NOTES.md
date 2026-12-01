# MMMU test — g100 (step100 재학습, lr 1e-4) 실행 기록

## 설정
- 코드: `exp/mmmu-test-eval` @ `2f41eeb` (두 파드 모두 같은 커밋)
- 모델: Qwen3-VL-4B-Instruct @ `ebb281e` + `MMDL-team4/hypA-grpo-step100-ckpt` step100 @ `7af4beb`. `scripts/test_merge_adapter.py`(PEFT 0.17.1)로 병합, base·adapter 해시 확인. 병합본 해시 `80b45835…` / `29c82534…` — 두 번 병합해 같은 값
- 데이터: MMMU/MMMU @ `98e6ac0` test 10,500문항. preflight 10,500 / exceeds 0 / validation_failures 0
- 생성: sampling·engine seed 3407, RTX 4090 ×2 (GPU0 15과목 5,321문항 / GPU1 15과목 5,179문항), 드라이버 595.112.07
- 채점: `prepare_test_scoring.py` → `run_test_judge.sh`, judge `gpt-4.1-mini-2025-04-14`, judge 4,238건, 기록 비용 $7.06

## 진행 중 있었던 일 (KST)
1. 11-22 03:58 full 시작(파드 1, RunPod 표시 RAM 62GB). GPU1은 10:22 정상 완료. GPU0은 08:03 3,466문항에서 exit 137 — RunPod 화면에 RAM OOM 표시.
2. 정지한 파드를 다시 켤 때 GPU가 반납돼 RunPod 마이그레이션 선택. 새 파드(RunPod 표시 RAM 93GB, 같은 드라이버)의 `/workspace`가 비어 있어 HF 사본(해시 확인)으로 복구하고, GPU0만 같은 폴더·설정으로 다시 실행(`generate.py` resume, 남은 1,855문항).
3. 생성 도중 마이그레이션 데이터가 늦게 도착해 `/workspace`를 첫 파드 원본으로 덮어씀(gpu0 `raw.jsonl`·`env.json`·logs, HF 토큰). 실행 중인 `generate.py`가 쓰던 파일(삭제된 inode)을 `/proc/<pid>/fd`로 붙잡아 두었다가 종료 후 복구. 앞 3,466줄이 원본과 바이트 동일하고 5,321문항 `validate_raw` 통과를 확인한 뒤 교체(`pod_scripts/finish_gpu0.sh`).
4. gpu0 `env.json`에 `environment`가 없었음. 첫 실행이 OOM으로 env 저장 전에 종료됐고, `generate.py`는 environment를 첫 invocation에서만 기록함. 같은 파드에서 `CUDA_VISIBLE_DEVICES=0`으로 `envinfo.environment_info()`를 호출해 채움(원본 `env.json.before_env_fix`, 설명 `ENVIRONMENT_NOTE.txt`). 이후 gpu0/gpu1 `run_metadata` 설정 차이는 `CUDA_VISIBLE_DEVICES`뿐(`pod_scripts/fix_gpu0_env.sh`).
5. merge: `scripts/test_shards.py` 사본에서 `len(env["invocations"]) == 1` → `>= 1` 한 줄만 바꿔 실행(`test_shards_resume.py`). gpu0 invocations 4(첫 실행, resume, 마무리 2회 — 마무리는 남은 문항 0이라 모델을 올리지 않음). merge PASS, `validate_raw` 10,500 위반 0, 합친 raw 해시 `a9886c24…`.
6. judge: 맥에서 실행. 1건 timeout → 같은 명령 재실행으로 완료.

## 결과
| 구분 | 정확도 (%) |
|---|---|
| 전체 (문항 수 가중) | 65.11 (6,837/10,500) |
| 30과목 단순 평균 | 66.43 |
| Art & Design | 61.56 |
| Business | 79.06 |
| Science | 63.52 |
| Health & Medicine | 67.07 |
| Humanities & Social Sci | 75.08 |
| Tech & Engineering | 56.21 |
| 객관식 / 주관식 | 64.83 / 69.54 |
| stop / length | 71.85 / 36.31 (length 1,991건) |
| MMMU 규칙 단독 | 46.81 |

`summary/REPORT.md`의 "과목당 30문항이므로 종합 정확도는 단순 평균과 같다" 문장은 val 템플릿 문구라 test에는 해당하지 않음(위 표 참고).

## 파일
- `run/full/raw.jsonl`, `run/full/merge_receipt.json`: 합친 10,500문항 raw와 merge 기록
- `run/full/gpu0`, `run/full/gpu1`: shard별 결과·로그 (gpu0: `worker.exit.run1`=137, `worker_resume.log`, `worker_finalize*.log`, `host_memory_resume.log`)
- `summary/`: 채점 결과 (`REPORT.md`, `summary.json`, `final_results.jsonl` 등)
- `pod_scripts/`: 파드에서 실행한 스크립트 (`autopilot.sh` → `resume_all.sh` → `finish_gpu0.sh` → `fix_gpu0_env.sh`)
- `*.log`: 단계별 로그
