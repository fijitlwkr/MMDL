# hypA RL 학습 풀 생성 스크립트

담당: fijitlwkr
원본 스크립트를 수정 없이 복사했다. 데이터, 이미지, 모델 응답은 포함하지 않는다.
결과 데이터: HF `MMDL-team4/hypA-rl-data` (`train_pool_v1`, 524문항)

## 흐름

| 단계 | 스크립트 |
|---|---|
| 원본 받기 | `download_wave1.sh` (Honey-Data-V2 추가 subset) |
| D2 후보 스캔 | `d2_scan_candidates.py`, `d2_summary.py`, `d2_scan_musixqa.py` |
| D3 MMMU/MMMU-Pro 유사 이미지 제거, 추출 | `d3_select_decontaminate.py`, `d3_mx.py`, `build_index_sizes.py` |
| D4 프롬프트 생성, 보기 섞기 | `d4_format.py` (1차 선별 패키지) |
| D5 보상 규칙 점검 | `d5_validate.py` |
| D6 2·3차 선별 패키지 | `filter_reserve_round2.py`, `d6b_make_screen2.py`, `d6c_make_screen3_pilot.py`, `verify_screen2_pkg.py`, `verify_screen3_pkg.py`, `run_round2.sh` |
| 선별 롤아웃 (MusiXQA) | `run_screen_v3_pilot.py` |
| D7 섞인 문항 선정 | `d7_analyze.py`, `summarize_screen2.py`, `p8_analyze.py`, `build_confirmed_mixed.py`, `apply_pool_exclusions.py` |
| 라벨 감사 | `make_label_audit.py`, `make_audit_batch.py`, `merge_audit_ai.py` |
| D8 학습 파일 병합 | `make_train_pool.py` |

## 실행 시 필요한 것

- `d5_validate.py`, `d7_analyze.py`, `p8_analyze.py`: `reward_rules.py` 가 필요하다. `--rules ../hypA-rl-train` 으로 지정한다.
- `d3_*.py`: MMMU/MMMU-Pro pHash 색인(`mmmu_union_phash.npy`, `mmmu_union_meta.jsonl`)이 필요하다. 색인과 색인 생성 코드는 이 폴더에 없다.
- `run_screen_v3_pilot.py`: `test_a_generate.py` (`experiments/hypA-rl-bench/`, 커밋 `66a9cfc`)
- `run_round2.sh` 는 실행하면 HF에 업로드한다. 기록용이며 그대로 다시 실행하지 않는다.
  2차 선별에서는 이 스크립트 전체 대신 `filter_reserve_round2.py` 후 `d6b_make_screen2.py` 를 실행했다.
- 문항 제외 목록(`bad_items.txt` 등)은 포함하지 않았다.

MMMU/MMMU-Pro 데이터는 유사 이미지 제거에만 썼고 학습에는 넣지 않았다.
