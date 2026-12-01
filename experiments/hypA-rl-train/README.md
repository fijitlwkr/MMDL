# hypA GRPO 학습·보상 코드

담당: fijitlwkr (`run_step100.sh` 와 step100 학습 실행은 별도 팀원)
원본 스크립트를 수정 없이 복사했다. 경로는 RunPod pod 기준(`/root/...`)이다.

## 파일

| 파일 | 역할 |
|---|---|
| `reward_rules.py` | 보상 규칙 (정답 1, 오답 0). 객관식은 팀 파서 우선, 실패 시 보충 규칙 |
| `hypA_reward_plugin.py` | swift GRPO 보상 플러그인. `--reward_funcs hypA_rules` |
| `hypA_presence_patch.py` | vLLM 롤아웃에 presence_penalty 적용 |
| `train_pilot30.sh` | GRPO 학습 실행기 (pilot30: lr 1e-5, 30 step) |
| `run_step100.sh` | **step100 래퍼** (해시·환경·데이터 확인, `train_step100.sh` 생성, 학습, 업로드, pod 정지). 실행 담당 팀원 작성 |
| `train_step100.sh` | step100 학습 실행기. `train_pilot30.sh` 에서 `--learning_rate`, `--save_total_limit` 두 줄만 환경변수로 바꾼 것 |
| `step100_dryrun_cmdline.txt` | step100 드라이런이 출력한 swift 전체 인자 |
| `run_main.sh` | pilot30 래퍼 (업로드, 시간 제한, pod 종료) |
| `upload_ckpts.sh` | 체크포인트 HF 업로드 |
| `verify_reward.py`, `check_train_pool.py`, `check_prompt_dump.py` | 사전 점검 |

## 의존 파일 (이 폴더에 복사하지 않음)

- `test_b_plugin.py`: `experiments/hypA-rl-bench/` 의 커밋 `71b6669` 버전을 이 폴더에 두고 pilot30을 실행했다.
  step100이 쓴 파일의 해시는 `run_step100.sh` 가 `logs/files_sha256.txt` 로 남기게 되어 있다.
  최신 버전(`6a250c3`)에는 presence_penalty 패치가 들어 있어 실행 때의 파일과 다르다.
- `setup.sh` (`experiments/hypA-rl-bench/`), `code/config.yaml`, `code/scoring/frozen/parsers.py`

`train_pilot30.sh` 는 `HYPA` 환경변수가 가리키는 한 폴더에서 `reward_rules.py`, 플러그인 3개를 찾는다.

## 데이터

- HF `MMDL-team4/hypA-rl-data` 의 `train_pool_v1/train.jsonl` (524문항)
- 사용한 파일의 sha256 앞자리 `9e4dc4cf`
- 생성 스크립트: `experiments/hypA-rl-pool/`

## A_best = step100 학습의 step100 체크포인트

- 어댑터: HF `MMDL-team4/hypA-grpo-step100-ckpt` (step25/50/75/100). 실행 로그는 같은 저장소의 `logs/` 에 올리도록 되어 있다.
- 설정: lr 1e-4, 100 step, 25 step마다 저장(최대 4개), 마이크로배치 2 × 누적 64, GPU 46068 MiB(L40S), seed 3407
- 데이터: pilot30과 같은 `train.jsonl` (`hypA-rl-data@43bad2f`, sha256 `9e4dc4cf2a210d82b8e8831d902ee19993acceab323a98f664bd815e2895bf79`)
- 패키지 버전: `run_step100.sh` 의 4단계에 적혀 있다.

### 실행

pod에서 venv를 활성화한 뒤:

```bash
cd /root/hypA && PDBS=2 nohup bash run_step100.sh > /root/step100_nohup.log 2>&1 &
```

- `train_step100.sh` 를 단독 실행하면 기본값이 lr 1e-5, 30 step이다. step100 값(`LR=1e-4 STEPS=100 SAVE_STEPS=25 SAVE_LIMIT=4`)은 `run_step100.sh` 가 환경변수로 넘긴다. `PDBS=2` 는 위 실행 명령에서 준다.
- `run_step100.sh` 는 실행 때 `train_step100.sh` 를 `train_pilot30.sh` 에서 다시 만든다.
- `run_step100.sh` 가 요구하는 `SHA256SUMS.txt`(전달받은 파일의 해시 목록)는 이 폴더에 없다. 이 폴더의 `SHA256SUMS` 와는 다른 파일이다.
- `run_step100.sh` 는 HF에 업로드하고, 끝나면 RunPod pod를 정지한다(`END_MODE=none` 이면 정지하지 않음).
