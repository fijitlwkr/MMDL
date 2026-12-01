"""vLLM 롤아웃에 presence_penalty 를 넣는 swift 플러그인 (팀 test_b_plugin.py 는 수정하지 않는다).

배경: ms-swift 4.6.0 GRPO 는 RequestConfig.presence_penalty(기본 0)를 vLLM SamplingParams 에 그대로 넘기지만
      GRPO 학습 경로에서 이 값을 채우지 않는다(팀 test_b_grpo.sh 주석: "presence_penalty 는 0"). 평가는 1.5 다.
동작: 환경변수 HYPA_PRESENCE_PENALTY 가 있으면 VllmEngine._add_request 로 들어오는 SamplingParams 의 presence_penalty 를 그 값으로 바꾼다.
      환경변수가 없으면 아무것도 하지 않는다. 값이 있는데 패치에 실패하면 학습이 시작되지 않게 예외를 낸다(조용히 0 으로 학습하지 않는다).
사용: --external_plugins <test_b_plugin.py> <이 파일> <hypA_reward_plugin.py>   (이 순서: 팀 덤프 패치가 안쪽, 이 패치가 바깥쪽이라
      prompt_dump.json 의 sampling_params 에 바뀐 값이 찍힌다.)
기록: $HYPA_B_OUT/presence_patch.log 에 첫 적용 한 줄.
"""
import importlib.util
import os
import time
from pathlib import Path

VALUE = os.environ.get("HYPA_PRESENCE_PENALTY")


def _note(msg):
    out = os.environ.get("HYPA_B_OUT")
    if out:
        with open(Path(out) / "presence_patch.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


def _patch(value):
    from swift.infer_engine.vllm_engine import VllmEngine
    original = VllmEngine._add_request
    state = {"n": 0}

    def _add_request(self, inputs, generation_config, *args, **kwargs):
        generation_config.presence_penalty = value
        if state["n"] == 0:
            _note(f"applied presence_penalty={generation_config.presence_penalty}")
        state["n"] += 1
        return original(self, inputs, generation_config, *args, **kwargs)

    VllmEngine._add_request = _add_request
    _note(f"patched VllmEngine._add_request (value={value})")


if VALUE not in (None, "") and importlib.util.find_spec("swift") is not None:
    _patch(float(VALUE))
