"""hypA RL reward plugin for ms-swift 4.6.0 GRPO  (reward_rules.py 연결부).

사용: swift rlhf ... --external_plugins <test_b_plugin.py> <이 파일> --reward_funcs hypA_rules
환경변수:
  HYPA_CODE_DIR        팀 코드 폴더 (scoring/frozen/parsers.py 가 있는 곳).  필수.
  HYPA_RULES_DIR       reward_rules.py 가 있는 폴더. 기본: 이 파일과 같은 폴더.
  HYPA_TRUNC_REWARD    groupmean(기본) | zero
                       잘린 응답(finish_reason == length)은 손실에서 이미 제외된다(overlong_filter).
                       다만 보상이 0 으로 들어가면 같은 문항 그룹의 평균·표준편차에 끼어 다른 응답의 advantage 를 흔든다.
                       groupmean = 잘린 응답 보상을 같은 문항의 유효 응답 평균으로 채워 평균을 유지한다.
                       zero      = 0점으로 둔다(잘리면 오답 취급).
  HYPA_REWARD_LOG      지정하면 호출마다 통계 한 줄(jsonl)을 덧붙인다.
  HYPA_ALLOW_NO_TEAM_PARSERS=1   팀 파서 없이 fallback 규칙만 쓴다(시험용. 학습에는 쓰지 않는다).

원본 reward_rules.py 는 수정하지 않고 import 만 한다. 토큰·키는 다루지 않는다.
"""
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

try:
    from swift.rewards import ORM, orms
except Exception:  # 구버전 경로 / 시험용 스텁
    try:
        from swift.plugin import ORM, orms
    except Exception:
        ORM = object
        orms = {}

OPTION = re.compile(r"^([A-I])\. (.*)$")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_rules():
    d = Path(os.environ.get("HYPA_RULES_DIR") or Path(__file__).resolve().parent)
    return _load("hypa_reward_rules", d / "reward_rules.py")


def _load_parsers():
    code = os.environ.get("HYPA_CODE_DIR")
    if code:
        p = Path(code) / "scoring" / "frozen" / "parsers.py"
        if p.exists():
            return _load("frozen_parsers", p)
    if os.environ.get("HYPA_ALLOW_NO_TEAM_PARSERS") == "1":
        return None
    raise RuntimeError("HYPA_CODE_DIR/scoring/frozen/parsers.py 를 찾지 못했다. 팀 파서 없이 학습하면 보상이 달라진다.")


def prompt_text(messages):
    """첫 user 메시지의 텍스트."""
    for m in messages or []:
        if m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
            return c or ""
    return ""


def choices_of(prompt):
    """프롬프트의 'Options:' 아래 'A. ...' 줄들 -> {글자: 보기}. 없으면 {}."""
    lines = prompt.split("\n")
    if "Options:" not in lines:
        return {}
    opts = {}
    for line in lines[lines.index("Options:") + 1:]:
        m = OPTION.match(line)
        if m:
            opts[m.group(1)] = m.group(2)
    return opts


def open_mode(gold_mode, source, golds):
    """gold_mode 열이 있으면 그것. 없으면 출처로 추정(tallyqa -> int, chartqa -> 전부 숫자면 rel5, 아니면 text)."""
    if gold_mode in ("int", "rel5", "text"):
        return gold_mode
    s = (source or "").lower()
    if "tallyqa" in s:
        return "int"
    if "chartqa" in s:
        return "rel5" if all(re.fullmatch(r"-?[\d,]*\.?\d+%?", str(g).strip()) for g in golds) else "text"
    return "text"


class HypARules(ORM):
    def __init__(self, args=None, **kw):
        super().__init__(args=args, **kw) if ORM is not object else None
        self.args = args
        self.rr = _load_rules()
        self.P = _load_parsers()
        self.mode = os.environ.get("HYPA_TRUNC_REWARD", "groupmean")
        if self.mode not in ("groupmean", "zero"):
            raise ValueError("HYPA_TRUNC_REWARD 는 groupmean 또는 zero")
        self.K = int(getattr(args, "num_generations", 0) or 8)
        self.log = os.environ.get("HYPA_REWARD_LOG")
        self.calls = 0

    # ---- 한 응답 채점 -> (보상 또는 None, route)
    def _score_one(self, text, finish, messages, gold, qtype, source, gold_mode):
        golds = gold if isinstance(gold, (list, tuple)) else [gold]
        choices = choices_of(prompt_text(messages))
        if qtype == "mc" or (qtype in (None, "") and choices):
            letter = str(golds[0]).strip().upper()
            parsers = ()
            if self.P is not None and choices:
                P = self.P

                def qwen(t, c=choices):
                    try:
                        return P.qwen_parse(t, c)
                    except Exception:
                        return None

                def mark(t, c=choices):
                    try:
                        return P.marker(t, c)["answer"]
                    except Exception:
                        return None

                parsers = (qwen, mark)
            return self.rr.score_mc(text, letter, finish, parsers)
        return self.rr.score_open(text, [str(g) for g in golds], finish, open_mode(gold_mode, source, golds))

    def __call__(self, completions, **kw):
        n = len(completions)
        col = lambda k: kw.get(k) or [None] * n
        msgs, golds, fin = col("messages"), col("gold"), col("finish_reason")
        qt, src, gm = col("qtype"), col("bench_source"), col("gold_mode")
        trunc = kw.get("is_truncated") or [False] * n
        pids = col("prompt_id")

        rewards, routes = [], []
        for i in range(n):
            f = "length" if (trunc[i] or fin[i] == "length") else (fin[i] or "stop")
            try:
                r, route = self._score_one(completions[i], f, msgs[i], golds[i], qt[i], src[i], gm[i])
            except Exception as e:  # 한 샘플의 오류가 학습 전체를 멈추지 않게. 기록은 남긴다.
                r, route = None, f"error:{type(e).__name__}"
            rewards.append(r)
            routes.append(route)

        # 그룹(같은 문항의 K개 응답) 단위로 잘린/오류 응답 보상을 채운다.
        groups = {}
        for i in range(n):
            key = pids[i] if pids[i] is not None else i // self.K
            groups.setdefault(key, []).append(i)
        out = list(rewards)
        for idx in groups.values():
            valid = [rewards[i] for i in idx if rewards[i] is not None]
            fill = 0.0
            if self.mode == "groupmean" and valid:
                fill = sum(valid) / len(valid)
            for i in idx:
                if out[i] is None:
                    out[i] = fill

        self.calls += 1
        if self.log:
            cnt = {}
            for r in routes:
                cnt[r] = cnt.get(r, 0) + 1
            nv = [r for r in rewards if r is not None]
            rec = {"call": self.calls, "n": n, "n_masked": n - len(nv),
                   "acc_valid": (sum(nv) / len(nv)) if nv else None, "routes": cnt, "mode": self.mode}
            with open(self.log, "a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return out


orms["hypA_rules"] = HypARules
