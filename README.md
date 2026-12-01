## Project Overview

본 프로젝트는 Qwen3-VL-4B-Instruct 을 파인튜닝하여 MMMU&MMMU-Pro 에서의 성능을 개선하는 것을 목표로 한다.

- 모델: `Qwen/Qwen3-VL-4B-Instruct` rev `ebb281ec70b05090aa6165b016eac8ec08e71b17`, bf16
- 평가: MMMU validation 900문항(개발), MMMU test 10,500문항, MMMU-Pro standard 10지선다 1,730문항(최종 각 1회)
- 학습·개발에는 MMMU·MMMU-Pro의 어떤 split도 쓰지 않았다.

---

## 가설과 방법

| | 방법 | 최종 모델 | 자세히 |
|---|---|---|---|
| 가설 A | 약한 분야(의료 등) 데이터로 SFT → GRPO | A_best = GRPO step100 | [`experiments/hypA-eval/`](experiments/hypA-eval/README.md), [`experiments/hypA-rl-bench/`](experiments/hypA-rl-bench/README.md), [`experiments/hypA-omr-data/`](experiments/hypA-omr-data/README.md), [`experiments/hypA-rl-pool/`](experiments/hypA-rl-pool/README.md), [`experiments/hypA-rl-train/`](experiments/hypA-rl-train/README.md) |
| 가설 B | 교사 정리 풀이 SFT(E1~E3) → 자기 응답 DPO(D1·D2'·D3) | B_best = D3-e1 | [`experiments/hypB-data/`](experiments/hypB-data/README.md), [`experiments/hypB-train/`](experiments/hypB-train/README.md) |

---

## 최종 결과

자세한 내용과 원본 위치: [`results/final/`](results/final/README.md)

| 모델 | MMMU validation (900) | MMMU test (10,500) | MMMU-Pro (1,730) | Pro 중 validation 비중복 (1,153) |
|---|---:|---:|---:|---:|
| baseline | 66.67 (seed 3407) | 65.06 | 53.53 | 55.25 |
| A_best (GRPO step100) | 67.67 (seed 42) | 65.11 | 53.35 | 55.51 |
| B_best (D3-e1) | 67.00 (seed 3407) | 66.07 | 52.89 | 53.69 |

- test·Pro는 세 모델 모두 같은 평가 코드와 seed 3407로 한 번씩 평가했다. validation은 팀마다 기준 seed가 달라 괄호에 적었다.
- MMMU-Pro는 공식 MMMU-Pro 프롬프트가 아니라 MMMU와 같은 프롬프트로 평가했다. 1,730문항 중 577문항이 MMMU validation 문항이라 겹치지 않는 1,153문항도 적었다.

baseline 과제 자료: [과제 제출 보고서](reports/mmmu_baseline.md) · [확정 baseline 결과](results/mmmu_team_baseline/README.md) · [baseline 실험 근거 목차](assignment/experiments/README.md)

---

## 평가 조건

| 항목 | 값 |
|---|---|
| 추론 | vLLM 0.11.0, max_model_len 16384, max_new_tokens 8192 |
| 샘플링 | temperature 0.7, top_p 0.8, top_k 20, repetition_penalty 1.0, presence_penalty 1.5 |
| 이미지 | min_pixels 1,003,520 / max_pixels 4,014,080, 이미지를 텍스트 앞에 배치 |
| 프롬프트 | Qwen3-VL 공식 `evaluation/mmmu/run_mmmu.py` 구조 |
| 채점 | `hybrid100_mc_qwen_ab_open_no_length_gate_v2`, Judge `gpt-4.1-mini-2025-04-14` (temperature 0, seed 3407) |
| 데이터 revision | MMMU `98e6ac0cb9b7b2cd2c991b85a50762edc4aedc68`, MMMU-Pro `0d7426df4ccb3d8704a992fe6850abee7c262127` |

---

## Directory Structure

```
.
├── code/                         # [동결] baseline 평가 파이프라인 (validation)
├── assignment/                   # [동결] baseline 과제 근거 자료
├── reports/
│   └── mmmu_baseline.md          # [동결] baseline 과제 보고서
├── results/                      # 최종 선정 모델의 결과만
│   ├── mmmu_team_baseline/       # [동결] baseline validation 확정 결과
│   └── final/                    # baseline · A_best · B_best 의 validation / test / pro
├── experiments/                  # 실험 코드와 중간 결과
│   ├── baseline-seed-robustness/ # baseline seed 흔들림 (+ results/)
│   ├── error-analysis/           # baseline 오답 분석 (+ results/)
│   ├── hypA-eval/                # 가설 A 평가 (results/sft, results/grpo)
│   ├── hypA-rl-bench/            # 가설 A GRPO 사전 테스트
│   ├── hypA-omr-data/            # 가설 A 데이터 준비·중복 검사
│   ├── hypA-rl-pool/             # 가설 A GRPO 학습 풀 생성
│   ├── hypA-rl-train/            # 가설 A GRPO 학습·보상 코드
│   ├── hypB-data/                # 가설 B SFT 데이터·학습·평가
│   ├── hypB-train/               # 가설 B DPO·개발 세트·병합 (results/eval, results/dev)
│   ├── mmmu-test-eval/           # MMMU test 평가 코드 (공통)
│   └── mmmu-pro-eval/            # MMMU-Pro 평가 코드 (공통)
├── LICENSE
└── README.md
```

### 실험 폴더 담당

| 폴더 | 내용 | 담당 (GitHub) |
|---|---|---|
| `experiments/baseline-seed-robustness/` | baseline seed 흔들림 | fijitlwkr |
| `experiments/error-analysis/` (스크립트·가이드) | baseline 오답 분석 | fijitlwkr |
| `experiments/error-analysis/results/` | 오답 라벨·교차 검수 결과 | fijitlwkr, OnlyDev321, mo9ul, codezerodone (공동) |
| `experiments/hypA-eval/`, `hypA-rl-bench/`, `hypA-omr-data/` | 가설 A SFT·GRPO·데이터 준비 | mo9ul |
| `experiments/hypA-rl-pool/` | 가설 A GRPO 학습 풀 생성 | fijitlwkr |
| `experiments/hypA-rl-train/` | 가설 A GRPO 학습·보상 코드 | fijitlwkr (`run_step100.sh`는 mo9ul) |
| `experiments/hypB-data/data/` | 가설 B SFT 데이터 구성 | codezerodone |
| `experiments/hypB-data/train/jinho/`, `eval/jinho/` | 가설 B SFT 학습·평가 | OnlyDev321 |
| `experiments/hypB-data/train/yoonseok/`, `eval/yoonseok/` | 가설 B SFT 학습·평가 | codezerodone |
| `experiments/hypB-train/` | 가설 B DPO·개발 세트·병합 실험 | codezerodone |
| `experiments/mmmu-test-eval/`, `mmmu-pro-eval/` | 팀 공통 test·Pro 평가 코드 | codezerodone |

### 데이터·모델 (Hugging Face `MMDL-team4`)

최종 adapter 2개는 공개(Apache-2.0)이고, 나머지는 팀 비공개다.

| 종류 | 저장소 |
|---|---|
| 최종 adapter (공개) | [`hypA-grpo-step100`](https://huggingface.co/MMDL-team4/hypA-grpo-step100) (A_best), [`hypB-d3e1-dpo`](https://huggingface.co/MMDL-team4/hypB-d3e1-dpo) (B_best) |
| 학습 데이터 | `hypA-train-data`, `hypA-rl-data`, `hypA-rl-bench64`, `hypB-train-data`, `hypB-rl-data` |
| 평가 raw | `mmmu-test-eval-raw`, `mmmu-pro-eval-raw`, `hypA-eval-raw`, `hypB-eval-raw` |
| adapter (비공개) | `hypA-e1-matched-2k`, `hypA-e2-control-2k`, `hypA-e3-general-2k`, `hypA-grpo-pilot30-ckpt`, `hypA-grpo-merger30-ckpt`, `hypA-grpo-step100-ckpt`(학습 로그·중간 체크포인트 포함), `hypB-e1-structured-3k`, `hypB-e2-answer-3k`, `hypB-d1-dpo`, `hypB-d2p-dpo`, `hypB-d3e1-dpo` |

---

## 재현

### 0. 평가할 모델 준비

| 모델 | 준비 |
|---|---|
| baseline | `Qwen/Qwen3-VL-4B-Instruct` rev `ebb281ec70b05090aa6165b016eac8ec08e71b17` 그대로 |
| A_best | baseline + `MMDL-team4/hypA-grpo-step100` adapter를 병합 |
| B_best | baseline + `MMDL-team4/hypB-d3e1-dpo` adapter를 병합 |

adapter 병합은 test 패키지의 병합 스크립트를 쓴다 (PEFT 0.17.1 환경). base·adapter 해시를 확인하고 병합본 해시를 기록한다.

```bash
cd experiments/mmmu-test-eval
python scripts/test_merge_adapter.py --base <BASE_DIR> --adapter <ADAPTER_DIR> --out <MERGED_DIR> \
  --base-sha256 <BASE_SHARD1_SHA> <BASE_SHARD2_SHA> --adapter-sha256 <ADAPTER_SHA>
```

### 1. MMMU validation (900문항)

```bash
HF_HOME=<HF_CACHE_DIR> bash code/run_mmmu_eval.sh --install --out <OUT_DIR> --data_root <HF_DATASETS_DIR> [--model_path <MERGED_DIR>]
```

`--model_path`를 빼면 baseline을 평가한다.

### 2. MMMU test (10,500문항)

`experiments/mmmu-test-eval/` 안에서 실행한다. RTX 4090 1장 약 12시간, 2장 약 6시간.

```bash
cd experiments/mmmu-test-eval
export HF_HOME=<HF_CACHE_DIR> MODEL=<MODEL_DIR> DATA_CACHE=<HF_DATASETS_DIR> OUTPUT_ROOT=<OUT_DIR> GPU_COUNT=1   # 2장이면 2

bash scripts/setup_test_generation.sh code "${OUTPUT_ROOT}-environment"
python code/preflight.py --config code/config_test.yaml --model_path "$MODEL" --data_root "$DATA_CACHE" --out "${OUTPUT_ROOT}-preflight"
bash scripts/run_test_dual.sh smoke code code/config_test.yaml "$MODEL" "$DATA_CACHE" "$OUTPUT_ROOT" "$GPU_COUNT"
bash scripts/run_test_dual.sh full  code code/config_test.yaml "$MODEL" "$DATA_CACHE" "$OUTPUT_ROOT" "$GPU_COUNT"
python scripts/prepare_test_scoring.py --code code --config code/config_test.yaml --raw "$OUTPUT_ROOT/full/raw.jsonl" --out <SCORING_DIR>
bash scripts/run_test_judge.sh code <SCORING_DIR>
```

- preflight에서 10,500행, 검증 실패 0, 프롬프트 길이 초과 0을 확인한 뒤 생성한다.
- `prepare_test_scoring.py`는 네트워크 없이 Judge 요청 수와 예상 비용만 출력한다. Judge는 그다음 따로 실행한다.

### 3. MMMU-Pro standard 10지선다 (1,730문항)

`experiments/mmmu-pro-eval/` 안에서 실행한다. RTX 4090 1장.

```bash
cd experiments/mmmu-pro-eval
export HF_HOME=<HF_CACHE_DIR> MODEL=<MODEL_DIR> DATA_CACHE=<HF_DATASETS_DIR> OUTPUT_ROOT=<OUT_DIR>

bash scripts/setup_test_generation.sh code <RECORDS_DIR>/environment
python code/preflight.py --config code/config_pro.yaml --model_path "$MODEL" --data_root "$DATA_CACHE" --out <RECORDS_DIR>/preflight
bash scripts/run_pro.sh smoke code code/config_pro.yaml "$MODEL" "$DATA_CACHE" "$OUTPUT_ROOT"
bash scripts/run_pro.sh full  code code/config_pro.yaml "$MODEL" "$DATA_CACHE" "$OUTPUT_ROOT"
python scripts/prepare_test_scoring.py --code code --config code/config_pro.yaml --raw "$OUTPUT_ROOT/full/raw.jsonl" --out <SCORING_DIR> --expect-total 1730
bash scripts/run_test_judge.sh code <SCORING_DIR>
```

- 데이터는 한 번 받은 뒤 `HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1`로 실행한다. preflight에서 1,730행을 확인한다.
- `Final Answer` 문자 범위를 A~L로 넓힌 것 외에는 test 패키지와 같다 (변경 내역: [`PRO_CHANGES.md`](experiments/mmmu-pro-eval/PRO_CHANGES.md)).

### 채점·재현 시 주의

- Judge 채점에는 `OPENAI_API_KEY`가 필요하다 (유료). 키는 실행 중 숨김 입력으로 넣는다. 키 없이 baseline validation 점수만 재계산하는 방법은 [results/mmmu_team_baseline/README.md](results/mmmu_team_baseline/README.md)에 있다.
- 같은 seed여도 vLLM 출력은 완전히 같지 않아 몇 문항 차이가 날 수 있다. 정확한 비교는 `results/final/`의 요약과 HF에 둔 raw로 한다.
- 단계별 세부 설명: [`experiments/mmmu-test-eval/README.md`](experiments/mmmu-test-eval/README.md), [`experiments/mmmu-pro-eval/PRO_README.md`](experiments/mmmu-pro-eval/PRO_README.md)

---

## 규칙

1. **동결 폴더는 수정하지 않는다**: `code/`, `assignment/`, `reports/mmmu_baseline.md`, `results/mmmu_team_baseline/`. 과제 제출본이며 채점 결과에 해시가 기록되어 있다.
2. **`results/final/`에는 최종 선정 모델의 결과만 둔다.** 중간 실험 결과는 `experiments/<실험>/results/`에 둔다.
3. **큰 raw는 HF에 두고 GitHub에는 요약만** 둔다.
4. **폴더·파일 이름에 실험 날짜를 넣지 않는다.**
5. **경로는 인자로 받는다.** 코드 안에 `assignment`, `results` 같은 경로를 넣지 않는다.
6. **값은 config 파일에만 쓴다** (`code/config.yaml` 등).
7. **`raw.jsonl`과 `run_metadata.json`은 수정하지 않는다.** 보완할 사실은 `run_metadata.supplement.json`에 적는다.
8. **`code/`는 `assignment/` 아래 어떤 것도 import하지 않는다.**
9. **채점기(`code/scoring/evaluate.py`, `frozen/`)는 수정하지 않는다.** 채점 방식을 바꿔야 하면 새 버전으로 추가하고 baseline을 다시 채점한다.

---

## Commit Convention

commit은 수동으로 해도 되고, agent에게 시켜도 됩니다.

```
<type>(<scope>): <subject>

예: exp(lora): rank 16 -> 32 비교 실험 추가
```

| Type | 설명 |
| :--- | :--- |
| `data` | 데이터셋 수집, 전처리, 클리닝 관련 변경 |
| `exp` | 실험 설정 추가/변경 (하이퍼파라미터, 학습 전략 등) |
| `train` | 학습 스크립트/파이프라인 변경 |
| `eval` | 평가 스크립트, 벤치마크 실행 관련 변경 |
| `model` | 모델 구조, 체크포인트 관련 변경 |
| `docs` | 문서(README, 발표자료 설명 등) 변경 |
| `fix` | 버그 수정 |
| `refactor` | 코드 구조 개선 (기능 변화 없음) |
| `chore` | 의존성, 설정 파일 등 기타 변경 |

**Scope**는 세부 대상(예: `preprocess`, `lora`, `mmmu`, `qwen3vl`)을 자유롭게 명시.

---

## Branch Naming

```
<type>/<short-description>
예: exp/lora-rank-search, eval/mmmu-baseline
```
