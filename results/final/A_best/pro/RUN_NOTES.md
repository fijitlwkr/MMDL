# MMMU-Pro standard (10 options) — g100 (step100 재학습, lr 1e-4) 실행 기록

## 설정
- 코드: `exp/mmmu-pro-eval` @ `a08008b` (`experiments/mmmu-pro-eval`, 패키지 파일 47개 `PRO_FILE_HASHES.json` 해시 일치)
- 데이터: `MMMU/MMMU_Pro` @ `0d7426df`, config `standard (10 options)`, split `test`, 1,730문항. preflight 1,730 / exceeds 0 / validation_failures 0
- 모델: Qwen3-VL-4B-Instruct @ `ebb281e` + `MMDL-team4/hypA-grpo-step100-ckpt` step100 @ `7af4beb`, `scripts/test_merge_adapter.py`(PEFT 0.17.1)로 병합. 병합본 해시 `80b45835…` / `29c82534…` (MMMU test 때와 동일)
- 생성: seed 3407, `scripts/run_pro.sh` smoke → full, RTX 4090 1장 (nvidia-smi 표시 메모리 49,140MiB), 드라이버 595.112.07
- 채점: `prepare_test_scoring.py --expect-total 1730` → `run_test_judge.sh`, judge `gpt-4.1-mini-2025-04-14`, judge 571건, 기록 비용 $1.07
- 실행 순서: `pod_scripts/pro_autopilot.sh` (`tools/pro_pod_pipeline.sh`와 같은 순서, 단위 테스트 단계 제외)

## 결과
| 구분 | 정확도 (%) |
|---|---|
| 전체 1,730 | 53.35 (923/1,730) |
| test_* ID 1,153 | 55.51 (640/1,153) |
| validation_* ID 577 (MMMU val 중복) | 49.05 (283/577) |
| Art & Design | 52.19 |
| Business | 73.43 |
| Science | 52.58 |
| Health & Medicine | 48.25 |
| Humanities & Social Sci | 53.60 |
| Tech & Engineering | 44.12 |
| stop / length | 60.42 / 20.33 (length 305건) |
| MMMU 규칙 단독 | 35.20 |

`PRO_README.md`: 프롬프트가 공식 MMMU-Pro 프롬프트와 달라 리더보드 수치와 직접 비교되지 않음.

## 파일
- `run/full/raw.jsonl` (1,730행, sha256 `49295518…`), `run/full/run_metadata.json` 등
- `records/`: data·preflight·smoke·generation 로그
- `summary/`: 채점 결과 (`REPORT.md`, `summary.json`, `final_results.jsonl` 등)
- `pod_scripts/`: 파드에서 실행한 스크립트
