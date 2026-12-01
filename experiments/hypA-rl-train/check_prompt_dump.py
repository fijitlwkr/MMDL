"""2스텝 검증용: prompt_dump.json(vLLM 에 들어간 첫 요청)을 읽어 평가 형식과 맞는지 본다. GPU 불필요.
  python3 /root/hypA/check_prompt_dump.py --dump /root/hypA_pilot/run/prompt_dump.json --model_dir /root/models/qwen3-vl-4b
기대: system_prompt False, image_before_text True, user_text_trailing_whitespace False, presence_penalty=1.5, temperature 0.7, top_p 0.8, top_k 20.
"""
import argparse, json, re

ap = argparse.ArgumentParser()
ap.add_argument("--dump", required=True)
ap.add_argument("--model_dir", required=True)
a = ap.parse_args()
from transformers import AutoTokenizer
tok = AutoTokenizer.from_pretrained(a.model_dir)
d = json.load(open(a.dump, encoding="utf-8"))
text = tok.decode(d["input_ids"], skip_special_tokens=False)
user = text.split("<|vision_end|>", 1)[-1].split("<|im_end|>", 1)[0]
vs, q = text.find("<|vision_start|>"), text.find("Question:")
sp = d.get("sampling_params") or ""
def val(k):
    m = re.search(rf"\b{k}=([^,\s)]+)", sp)
    return m.group(1) if m else None
res = {"system_prompt": "<|im_start|>system" in text,
       "image_before_text": 0 <= vs < q if q >= 0 else None,
       "user_text_trailing_whitespace": user != user.rstrip(),
       "user_text_tail": user[-60:],
       "image_sizes": d.get("image_sizes"),
       "tokens": len(d["input_ids"]),
       "sampling": {k: val(k) for k in ("temperature", "top_p", "top_k", "presence_penalty", "repetition_penalty", "max_tokens")}}
print(json.dumps(res, ensure_ascii=False, indent=1))
