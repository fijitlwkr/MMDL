# hypA GRPO 학습·보상 코드

담당: fijitlwkr (step100 학습 실행 담당은 별도 팀원)
원본 스크립트를 수정 없이 복사했다. 경로는 RunPod pod 기준(`/root/...`)이다.

## 파일

| 파일 | 역할 |
|---|---|
| `reward_rules.py` | 보상 규칙 (정답 1, 오답 0). 객관식은 팀 파서 우선, 실패 시 보충 규칙 |
| `hypA_reward_plugin.py` | swift GRPO 보상 플러그인. `--reward_funcs hypA_rules` |
| `hypA_presence_patch.py` | vLLM 롤아웃에 presence_penalty 적용 |
| `train_pilot30.sh` | GRPO 학습 실행기 (pilot30: lr 1e-5, 30 step) |
| `run_main.sh` | pilot30 래퍼 (업로드, 시간 제한, pod 종료) |
| `upload_ckpts.sh` | 체크포인트 HF 업로드 |
| `verify_reward.py`, `check_train_pool.py`, `check_prompt_dump.py` | 사전 점검 |

## 의존 파일 (이 폴더에 복사하지 않음)

- `test_b_plugin.py`: `experiments/hypA-rl-bench/` 의 커밋 `71b6669` 버전을 이 폴더에 두고 실행했다.
  최신 버전(`6a250c3`)에는 presence_penalty 패치가 들어 있어 실행 때의 파일과 다르다.
- `setup.sh` (`experiments/hypA-rl-bench/`), `code/config.yaml`, `code/scoring/frozen/parsers.py`

`train_pilot30.sh` 는 `HYPA` 환경변수가 가리키는 한 폴더에서 `reward_rules.py`, 플러그인 3개를 찾는다.

## 데이터

- HF `MMDL-team4/hypA-rl-data` 의 `train_pool_v1/train.jsonl` (524문항)
- 사용한 파일의 sha256 앞자리 `9e4dc4cf`
- 생성 스크립트: `experiments/hypA-rl-pool/`

## A_best = step100 학습의 step100 체크포인트

- 어댑터: HF `MMDL-team4/hypA-grpo-step100-ckpt` (step25/50/75/100)
- 설정: lr 1e-4, 100 step, 25 step마다 저장, 마이크로배치 2 × 누적 64, GPU L40S, 학습 데이터는 pilot30과 같음
- 실행 스크립트 `train_step100.sh` 는 `train_pilot30.sh` 의 변형이다. **원본은 아직 이 폴더에 없다.**
