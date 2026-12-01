"""Reference reward rules for hypA RL (spec: handoff section 6). Pure python, no swift dependency.

Return value of score_*: (reward, route)
  reward: 1.0 / 0.0 / None (None = masked, exclude from learning)
Team parsers (code/scoring/frozen/parsers.py qwen_parse, marker) are NOT bundled here:
pass them in via `team_parsers` (callables: response -> letter or None).
"""
import re

TAIL = 600
LETTERS = "ABCDE"

# keyword part is case-insensitive, the option letter is case-sensitive (blocks article "a")
_STATED = re.compile(
    r"(?i:answer\s+is|answer\s*:|correct\s+answer\s*(?:is)?|final\s+answer)\s*[:\-]?\s*\(?\**\s*([A-E])\b(?![a-z])"
)
_BOXED = re.compile(r"\\boxed\{\s*\(?([A-E])\)?\s*\}")
_BOLD = re.compile(r"\*\*\s*\(?([A-E])[\.\):]")


def _fallback_letters(text):
    """-> (kind, letters) from the last TAIL chars.
    stated / boxed are declarations: if they name different letters the answer is a conflict (0 points).
    Bold options ("**D. Masseter muscle hematoma** -> Incorrect") are usually an option-by-option review, not a declaration,
    so bold is used only when there is no stated / boxed declaration, and then the LAST bold option counts."""
    tail = text[-TAIL:]
    decl = [m.group(1) for pat in (_STATED, _BOXED) for m in pat.finditer(tail)]
    if decl:
        return "stated", decl
    bold = [m.group(1) for m in _BOLD.finditer(tail)]
    if bold:
        return "bold", bold[-1:]
    return None, []


def parse_mc(response, team_parsers=()):
    """-> (letter or None, route)"""
    reads = [p(response) for p in team_parsers]
    reads = [r for r in reads if r]
    if reads:
        if len(set(reads)) == 1:
            return reads[0], "team"
        # parsers disagree -> team rule failure, go to fallback
    kind, letters = _fallback_letters(response)
    if len(set(letters)) > 1:
        return None, "conflict"
    if letters:
        return letters[0], "fallback_" + kind
    return None, "unparsed"


def score_mc(response, gold, finish_reason="stop", team_parsers=()):
    if finish_reason == "length":
        return None, "masked_truncated"
    letter, route = parse_mc(response, team_parsers)
    return (1.0 if letter == gold else 0.0), route


# ---------- open answer ----------
_NUMWORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
_NUM = re.compile(r"-?\d[\d,]*\.?\d*|-?\.\d+")


_BOLDSPAN = re.compile(r"\*\*(.+?)\*\*")
_BOXEDANY = re.compile(r"\\boxed\{([^}]*)\}")


def final_part(response, want_num=None):
    """Return (answer text, route). Ladder, first hit wins:
      1. text after the last "Answer:" on that line  /  last \\boxed{...}
      2. the bold spans of the LAST line, 3. the bold spans of the whole response
         (2 and 3 only count spans of the expected kind: numeric spans for numeric answers, non-numeric for text;
          exactly one distinct span must remain, otherwise the ladder continues)
      4. the whole last line (strict: a prose sentence will not parse as one value).
    """
    ms = list(re.finditer(r"(?i)answer\s*:", response))
    if ms:
        return response[ms[-1].end():].split("\n")[0].strip().strip("*").strip(), "marker"
    bx = _BOXEDANY.findall(response)
    if bx:
        return bx[-1].strip(), "boxed"
    lines = [l for l in response.strip().split("\n") if l.strip()]
    if want_num is not None:
        def pick(text):
            spans = [x.strip() for x in _BOLDSPAN.findall(text) if x.strip()]
            spans = [x for x in spans if bool(_values(x)) == want_num]
            return spans[-1] if len({_norm_text(x) for x in spans}) == 1 else None
        for text, route in ((lines[-1] if lines else "", "bold_last_line"), (response, "bold_single")):
            hit = pick(text)
            if hit:
                return hit, route
    return (lines[-1].strip() if lines else ""), "last_line"


def _norm_text(s):
    s = s.strip().strip("*").strip()
    s = s.rstrip(".").strip().lower()
    return re.sub(r"\s+", " ", s)


def _to_num(s):
    s = s.replace("$", "").replace(",", "").strip().rstrip(".").lower()
    if s in _NUMWORDS:
        return float(_NUMWORDS[s])
    try:
        return float(s)
    except ValueError:
        return None


def _values(part):
    """numbers found (number words included); empty list if the part is not numeric."""
    p = part.replace("$", "").lower()
    vals = [float(x.replace(",", "")) for x in _NUM.findall(p) if x.strip(",.")]
    vals += [float(_NUMWORDS[w]) for w in re.findall(r"[a-z]+", p) if w in _NUMWORDS]
    return vals


def score_open(response, gold_list, finish_reason="stop", mode="text"):
    """mode: 'int' (TallyQA), 'rel5' (ChartQA numeric, 5% relative), 'text'."""
    if finish_reason == "length":
        return None, "masked_truncated"
    part, how = final_part(response, mode in ("int", "rel5"))
    if not part:
        return 0.0, "unparsed"
    if mode in ("int", "rel5"):
        vals = _values(part)
        if len(set(vals)) != 1:
            return 0.0, "multi_or_none"
        v = vals[0]
        for g in gold_list:
            gv = _to_num(str(g))
            if gv is None:
                continue
            if mode == "int" and v == gv:
                return 1.0, "num"
            if mode == "rel5" and (abs(v - gv) <= 0.05 * abs(gv) if gv else v == 0):
                return 1.0, "num"
        return 0.0, "num"
    # text: one value only -> split on or/and/comma-like alternatives
    if re.search(r"\b(or|and)\b|/", part, re.I) and not any(
            re.search(r"\b(or|and)\b|/", str(g), re.I) for g in gold_list):
        return 0.0, "multi_value"
    ok = _norm_text(part) in {_norm_text(str(g)) for g in gold_list}
    return (1.0 if ok else 0.0), "text"


if __name__ == "__main__":
    cases = [
        ("To answer a question about the image, think.\nSo the Correct answer: **B.** foo", "B", 1.0),
        ("... answer is C. but also the answer is D.", "C", 0.0),   # conflict
        ("To answer a question, we look.", "A", 0.0),               # article 'a' must not be A
        ("Reasoning...\n\\boxed{E}", "E", 1.0),
        ("✅ **Answer: E. 8**", "E", 1.0),
        ("no letter here", "A", 0.0),
    ]
    for r, g, exp in cases:
        got, route = score_mc(r, g)
        print("MC", "OK " if got == exp else "FAIL", route, repr(r[:40]))
    print(score_mc("answer is A", "A", "length"))
    for r, g, mode, exp in [
        ("Answer: 2 or 3", ["2"], "int", 0.0),
        ("Answer: two", ["2"], "int", 1.0),
        ("Answer: $970 million", ["970"], "rel5", 1.0),
        ("thinking\nAnswer: Sweden", ["Sweden."], "text", 1.0),
        ("Answer: Sweden or Norway", ["Sweden"], "text", 0.0),
    ]:
        got, route = score_open(r, g, mode=mode)
        print("OPEN", "OK " if got == exp else "FAIL", route, repr(r))
