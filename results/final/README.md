# 최종 결과

최종 선정 모델 3개의 결과만 둔다. 중간 실험 결과는 각 `experiments/<실험>/results/`에 있다. 큰 raw는 HF(비공개)에 있고, 여기에는 요약만 둔다.

| 모델 | 정체 | 담당 |
|---|---|---|
| baseline | `Qwen/Qwen3-VL-4B-Instruct` rev `ebb281ec`, 학습 없음 | fijitlwkr |
| A_best | baseline + GRPO step100 (`MMDL-team4/hypA-grpo-step100`, 공개. 원본 `hypA-grpo-step100-ckpt`의 `step100/`) | fijitlwkr (학습 풀·코드), mo9ul (step100 학습·평가) |
| B_best | baseline + D3-e1 DPO (`MMDL-team4/hypB-d3e1-dpo`), RNE 병합 | codezerodone |

## 결과

| 모델 | MMMU validation (900) | MMMU test (10,500) | MMMU-Pro standard (1,730) | Pro 중 validation과 겹치지 않는 1,153문항 |
|---|---:|---:|---:|---:|
| baseline | 66.67 (600, seed 3407) | 65.06 (6,831) | 53.53 (926) | 55.25 (637) |
| A_best | 67.67 (609, seed 42) | 65.11 (6,837) | 53.35 (923) | 55.51 (640) |
| B_best | 67.00 (603, seed 3407) | 66.07 (6,937) | 52.89 (915) | 53.69 (619) |

- test·Pro: 세 모델 모두 같은 평가 코드(`experiments/mmmu-test-eval/`, `experiments/mmmu-pro-eval/`), sampling·engine seed 3407, v2 채점 + Judge `gpt-4.1-mini-2025-04-14`.
- validation: 팀마다 기준 seed가 달라 괄호에 적었다. 괄호의 seed는 추론 sampling seed다(학습 seed는 3407). 같은 sampling seed 42의 validation: baseline 66.22 (596), A_best 67.67 (609), B_best 67.00 (603).
- MMMU-Pro는 공식 MMMU-Pro 프롬프트가 아니라 MMMU와 같은 프롬프트로 평가했다. MMMU-Pro 1,730문항 중 577문항은 MMMU validation 문항이라 겹치지 않는 1,153문항도 함께 적었다.

## 폴더

| 폴더 | 내용 | 원본(HF) |
|---|---|---|
| `baseline/validation/` | `results/mmmu_team_baseline/` 안내 | – |
| `baseline/test/` | 요약 | `MMDL-team4/mmmu-test-eval-raw` `baseline_seed_3407/` |
| `baseline/pro/` | 요약 | `MMDL-team4/mmmu-pro-eval-raw` `baseline/standard/` |
| `A_best/validation/` | raw·채점 결과 | – |
| `A_best/test/`, `A_best/pro/` | 실행 기록·요약 | `MMDL-team4/hypA-eval-raw` `test_g100/`, `pro_g100/` |
| `B_best/validation/` | raw·채점 결과 | `MMDL-team4/hypB-eval-raw` `d3e1_seed_3407/` |
| `B_best/test/`, `B_best/pro/` | 요약 | `MMDL-team4/hypB-eval-raw` `d3e1_test_seed_3407/`, `d3e1_mmmu_pro_seed_3407/` |
