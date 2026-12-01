"""D2 scan: build the eligible-question universe for hypA RL from raw parquet.

Question-side filters only (no response-based filters). No randomness: selection,
shuffling, contamination removal (D3) and the 2-per-image cap (D4) come later.

Read-only on inputs. Never touches token files. Needs pyarrow only.

Outputs (in --out, default d2_out/):
  d2_eligible_omr.jsonl, d2_eligible_tqa.jsonl, d2_eligible_tallyqa.jsonl
  d2_scan_stats.json        counts per reason (unit stated in the key name)
  d2_parse_fail_samples.jsonl   up to 25 raw examples per (source, reason)
No image bytes are written; image_sha1 (OMR) / image_key=pHash (Honey) identify images.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict

import pyarrow.parquet as pq

# ---------------------------------------------------------------- text rules

OPT_RE = re.compile(r"^\s*\(?([A-J])[\.\):]\s*(.*\S)\s*$")

# (name, regex). Applied to the whole question text. The name goes into the stats,
# so over-capture is visible. D21 line-start rules plus mid-line ones (decided 11-09 review).
INSTR = [
    # "Hint:" is a real ScienceQA context line ("Hint: Select the best answer."); only wrapper-like hints count
    ("hint", re.compile(r"(?im)^\s*hint\s*:.*\b(please|provide|conclude|final answer|step|single word|answer the question|directly)\b")),
    ("expert_prompt", re.compile(r"(?i)you\s+are\s+an\s+expert")),
    ("answer_x", re.compile(r"ANSWER:\s*X")),
    ("option_letter", re.compile(r"(?i)option\s+letter")),
    ("please_solve", re.compile(r"(?i)please\s+solve")),
    ("step_by_step", re.compile(r"(?i)step[\s-]*by[\s-]*step")),
    ("lets_think", re.compile(r"(?i)let.?s\s+think")),
    ("think_carefully", re.compile(r"(?i)think\s+(carefully|first|about\s+it)")),
    ("conclude", re.compile(r"(?i)conclude\s+your\s+answer")),
    ("answer_xxx", re.compile(r"(?i)answer\s*:\s*xxx")),
    ("visual_elements", re.compile(r"(?i)describe\s+the\s+visual\s+elements")),
    ("reason_through", re.compile(r"(?i)reason\s+through")),
    ("single_word", re.compile(r"(?i)single\s+(word|phrase)")),
    ("give_answer", re.compile(r"(?i)(give|provide)\s+the\s+(correct\s+)?(final\s+)?answer")),
    ("final_answer", re.compile(r"(?i)final\s+answer")),
    ("answer_with_option", re.compile(r"(?i)answer\s+with\s+the\s+option")),
    ("please_answer", re.compile(r"(?i)please\s+answer")),
    ("please_select", re.compile(r"(?i)please\s+(select|choose)")),
    ("multi_choice_header", re.compile(r"(?i)following\s+are\s+multi(ple)?[\s-]*choice")),
    ("answer_the_question", re.compile(r"(?im)^\s*answer\s+the\s+question")),
    # paraphrased suffixes seen in d2_samples_tqa (11-10)
    ("think_out_loud", re.compile(r"(?i)think\s+out\s+loud")),
    ("break_down", re.compile(r"(?i)break\s+(it\s+|the\s+problem\s+)?down")),
    ("analyze_carefully", re.compile(r"(?i)analy[sz]e\s+(it\s+|the\s+problem\s+)?carefully")),
    ("before_giving", re.compile(r"(?i)before\s+(giving|answering|you\s+answer|providing|responding|concluding|stating)")),
    ("final_conclusion", re.compile(r"(?i)final\s+conclusion")),
    ("explain_reasoning", re.compile(r"(?i)(explain|show|walk\s+through)\s+(your|the)\s+(reasoning|work|thinking|steps)")),
]

COMPOSITE = [
    re.compile(r"(?i)\b(all|none|neither|any|both)\s+of\s+(the\s+)?(above|these|them)\b"),
    re.compile(r"(?i)\bthe\s+above\b"),
    re.compile(r"\b(?:[Oo]ptions?|[Cc]hoices?|[Aa]nswers?)\s+\(?[A-E]\)?(?![a-z])"),
    re.compile(r"^\(?[A-E]\)?\s*(and|&|,|or|\+)\s*\(?[A-E]\)?\.?$"),
    re.compile(r"(?i)\bboth\s+\(?[A-E]\)?\s+and\s+\(?[A-E]\)?\b"),
    re.compile(r"(?i)^(the\s+)?(first|second|third|fourth|fifth|last)(\s+(option|choice|one|answer|statement))?\.?$"),
]

LABEL_TAIL = re.compile(r"(?is)\n*\s*(options|choices)\s*:\s*$")


def norm_key(s):
    return re.sub(r"\s+", " ", s.strip().lower())


# the question points at pictures that a one-image record cannot contain ("Look at the images of their lunches")
MISSING_IMG = re.compile(r"(?i)\blook\s+at\s+the\s+(?:images|pictures|photos)\b")


def instr_hit(text):
    for name, rx in INSTR:
        if rx.search(text):
            return name
    return None


def split_stem_options(text):
    """-> (stem, options, reason). reason is None when parsing worked.
    Options = the last run of consecutive lines 'A. x', 'B. y', ... (2+ lines)."""
    lines = text.split("\n")
    m = [OPT_RE.match(l) for l in lines]
    starts = [i for i, mm in enumerate(m) if mm and mm.group(1) == "A"]
    for s in reversed(starts):
        run, j, exp = [], s, "A"
        while j < len(lines) and m[j] and m[j].group(1) == exp:
            run.append(m[j].group(2).strip())
            exp = chr(ord(exp) + 1)
            j += 1
        if len(run) >= 2:
            rest = [l for l in lines[j:] if l.strip()]
            if rest:
                return None, None, "trailing_text"
            stem = LABEL_TAIL.sub("", "\n".join(lines[:s]).strip()).strip()
            if not stem:
                return None, None, "empty_stem"
            return stem, run, None
    return None, None, "no_option_run"


def check_options(opts):
    n = len(opts)
    if n == 2:
        return "n_options_2"
    if n > 5:
        return "n_options_gt5"
    if any(not o.strip() for o in opts):
        return "empty_option"
    low = [o.strip().lower() for o in opts]
    if len(set(low)) != len(low):
        return "duplicate_option"
    single = sum(1 for o in opts if len(o.strip()) == 1 and o.strip().isalpha())
    if single >= max(2, (n + 1) // 2):
        return "label_only_options"
    for o in opts:
        for rx in COMPOSITE:
            if rx.search(o.strip()):
                return "composite_or_positional_option"
    return None


LETTER_RE = re.compile(r"^\(?([A-J])\)?[\.\)]?$")


def letter_to_idx(s, n):
    if not isinstance(s, str):
        return None, "answer_not_letter"
    m = LETTER_RE.match(s.strip())
    if not m:
        return None, "answer_not_letter"
    i = ord(m.group(1)) - 65
    if i >= n:
        return None, "answer_out_of_range"
    return i, None


WRAP_LINES = [
    re.compile(r"(?im)^\s*hint\s*:\s*please\b.*$"),
    re.compile(r"(?im)^\s*answer\s+the\s+mathem\w*\s+geometry\s+problem.*$"),
]
INLINE_RE = re.compile(r"(?im)^\s*choices\s*:\s*(\(?A[\.\):].*)$")
CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def strip_wrapper(q):
    """Remove the fixed prompt wrapper some subsets put around the question (MathV360K style)."""
    for rx in WRAP_LINES:
        q = rx.sub("", q)
    q = re.sub(r"\n{2,}", "\n", q).strip()
    return re.sub(r"(?i)^question\s*:\s*", "", q).strip()


def cjk_frac(q):
    q = re.sub(r"\s", "", q)
    return len(CJK_RE.findall(q)) / len(q) if q else 0.0


def split_inline_options(text):
    """'Choices: A: 8 B: 12 C: 20 D: 34' on one line."""
    m = INLINE_RE.search(text)
    if not m:
        return None, None, "no_inline_choices"
    if text[m.end():].strip():
        return None, None, "trailing_text"
    stem = LABEL_TAIL.sub("", text[:m.start()].strip()).strip()
    if not stem:
        return None, None, "empty_stem"
    parts = re.split(r"\s+(?=\(?[B-J][\.\):]\s)", m.group(1).strip())
    opts, exp = [], "A"
    for p in parts:
        mm = re.match(r"^\(?([A-J])[\.\):]\s*(.*\S)\s*$", p)
        if not mm or mm.group(1) != exp:
            return None, None, "inline_parse"
        opts.append(mm.group(2))
        exp = chr(ord(exp) + 1)
    if len(opts) < 2:
        return None, None, "inline_parse"
    return stem, opts, None


GLUE_RE = re.compile(r"^(.+?\?)([^\s?\"')\]].*)$")
BARE_GLUE_FIXED = [0]


def split_bare_options(text):
    """AI2D style: first line is the question, every following line is one option (no letters)."""
    lines = [l.strip() for l in text.strip().split("\n") if l.strip()]
    if len(lines) < 3:
        return None, None, "bare_too_few_lines"
    stem, opts = lines[0], lines[1:]
    # AI2D quirk: the first option is glued to the question without a line break ("...diagram?rat\nbird\nfrog")
    m = GLUE_RE.match(stem)
    if m and len(m.group(2)) <= 80:
        stem, opts = m.group(1), [m.group(2)] + opts
        BARE_GLUE_FIXED[0] += 1
    if len(stem.split()) < 3:
        return None, None, "bare_stem_too_short"
    if any(len(o) > 80 for o in opts):
        return None, None, "bare_long_option"
    return stem, opts, None


def gold_to_idx(oa0, opts, mode):
    """mode 'letter_or_text': letter first ('B', 'The answer is B'), else exact option text.
    mode 'text': exact option text only (letters could be diagram labels)."""
    if not isinstance(oa0, str):
        return None, "gold_not_str"
    s2 = re.sub(r"(?i)^the\s+answer\s+is\s+", "", oa0.strip()).strip().rstrip(".").strip()
    if mode == "letter_or_text":
        m = LETTER_RE.match(s2)
        if m:
            i = ord(m.group(1)) - 65
            return (i, None) if i < len(opts) else (None, "answer_out_of_range")
    low = [o.strip().rstrip(".").strip().lower() for o in opts]
    hits = [i for i, o in enumerate(low) if o == s2.lower()]
    if len(hits) == 1:
        return hits[0], None
    return None, "gold_unmatched"


def ori_prefix(ori_id):
    parts = (ori_id or "").split("/")
    return "/".join(parts[:2]) if len(parts) >= 2 else (ori_id or "")


def shard_no(path):
    m = re.search(r"train-(\d+)-of-", os.path.basename(path))
    return int(m.group(1)) if m else -1


# ---------------------------------------------------------------- bookkeeping

class Ctx:
    def __init__(self, outdir):
        self.stats = defaultdict(Counter)       # source -> reason -> count
        self.samples = defaultdict(list)        # (source, reason) -> [dict]
        self.extra = defaultdict(lambda: defaultdict(Counter))
        self.outdir = outdir
        self.fh = {}

    def count(self, src, reason, n=1):
        self.stats[src][reason] += n

    def sample(self, src, reason, **kw):
        k = (src, reason)
        if len(self.samples[k]) < 25:
            self.samples[k].append(kw)

    def fail(self, src, reason, text, ans=None, ident=None):
        self.count(src, reason)
        self.sample(src, reason, id=ident, answer=ans, text=(text or "")[:600])

    def emit(self, src, obj):
        if src not in self.fh:
            self.fh[src] = open(os.path.join(self.outdir, f"d2_eligible_{src}.jsonl"), "w", encoding="utf-8")
        self.fh[src].write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.count(src, "ELIGIBLE")

    def close(self):
        for f in self.fh.values():
            f.close()


def load_bench_exclusions(path):
    omr_ids, honey_recs = set(), set()
    if not path or not os.path.exists(path):
        print(f"[warn] bench file not found: {path} (no bench64 exclusion applied)", file=sys.stderr)
        return omr_ids, honey_recs
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            ident = d.get("id") or d.get("item_id") or ""
            if ident.startswith("omr_"):
                omr_ids.add(ident)
            elif ident.startswith("honey_"):
                parts = ident.split("_")      # honey, tqa, <record>, <entry>
                if len(parts) >= 4:
                    honey_recs.add(parts[2])
    return omr_ids, honey_recs


# ---------------------------------------------------------------- OMR

def scan_omr(files, excl_ids, ctx):
    S = "omr"
    for f in files:
        shard = shard_no(f)
        pf = pq.ParquetFile(f)
        row = 0
        shard_total = shard_ok = 0
        for batch in pf.iter_batches(batch_size=128, columns=["image", "question", "answer"]):
            imgs = batch.column("image").to_pylist()
            qs = batch.column("question").to_pylist()
            ans = batch.column("answer").to_pylist()
            for img, q, a in zip(imgs, qs, ans):
                ident = f"omr_{shard}_{row:05d}"
                row += 1
                shard_total += 1
                ctx.count(S, "rows")
                if ident in excl_ids:
                    ctx.count(S, "bench64_excluded")
                    continue
                if not q or not img or not img.get("bytes"):
                    ctx.count(S, "no_question_or_image")
                    continue
                if "<image" in q:
                    ctx.fail(S, "image_token_in_question", q, a, ident)
                    continue
                stem, opts, why = split_stem_options(q)
                if why:
                    ctx.fail(S, "parse:" + why, q, a, ident)
                    continue
                why = check_options(opts)
                if why:
                    ctx.fail(S, why, q, a, ident)
                    continue
                gi, why = letter_to_idx(a, len(opts))
                if why:
                    ctx.fail(S, why, q, a, ident)
                    continue
                sha = hashlib.sha1(img["bytes"]).hexdigest()
                ctx.emit(S, {
                    "item_id": ident, "source": S, "qtype": "mc", "shard": shard, "row": row - 1,
                    "stem": stem, "options": opts, "gold_idx": gi, "gold_text": opts[gi],
                    "n_options": len(opts), "image_sha1": sha, "image_name": img.get("path"),
                })
                ctx.extra[S]["gold_letter_orig"][chr(65 + gi)] += 1
                ctx.extra[S]["n_options"][len(opts)] += 1
                shard_ok += 1
        ctx.extra[S]["shard_rows"][str(shard)] = shard_total
        ctx.extra[S]["shard_eligible"][str(shard)] = shard_ok
        print(f"[omr] shard {shard:>2}: {shard_ok}/{shard_total} eligible", flush=True)


# ---------------------------------------------------------------- Honey

# per-source adapters (formats seen in d1b_new_subsets.txt, 11-10)
#   parse: letters = 'A. x' lines | letters_or_inline = also 'Choices: A: 8 B: 12' | letters_or_bare = AI2D lines as fallback
#   gold : letter_or_text = 'B' / 'The answer is B' / exact option text | text = exact option text only
#   wrap : strip the MathV360K-style prompt wrapper before the instruction check
CFG = {
    "tqa": dict(kind="mc", parse="letters", gold="letter_or_text", wrap=False,
                default=["raw_honey/Grounding/TQA/*.parquet"]),
    "scienceqa": dict(kind="mc", parse="letters", gold="letter_or_text", wrap=False,
                      default=["raw_honey/STEM/ScienceQA/*.parquet"]),
    "mathv360k_tqa": dict(kind="mc", parse="letters", gold="letter_or_text", wrap=True,
                          default=["raw_honey/STEM/MathV360K_TQA/*.parquet"]),
    "geometry3k": dict(kind="mc", parse="letters_or_inline", gold="letter_or_text", wrap=True,
                       default=["raw_honey/STEM/Geometry3K/*.parquet"]),
    "ai2d": dict(kind="mc", parse="letters_or_bare", gold="letter_or_text", wrap=False,
                 default=["raw_honey/STEM/AI2D/*.parquet"]),
    "tallyqa": dict(kind="open", gold_type="int", wrap=False,
                    default=["raw_honey/Grounding/TallyQA/*.parquet", "bench/_raw/Grounding/TallyQA/*.parquet"]),
    "chartqa": dict(kind="open", gold_type="any", wrap=False,
                    default=["raw_honey/Chart/ChartQA/*.parquet"]),
}


def parse_mc(q, how):
    """-> (stem, options, reason, style) ; style is 'letters', 'inline' or 'bare'."""
    if how == "bare":
        return (*split_bare_options(q), "bare")
    stem, opts, why = split_stem_options(q)
    style = "letters"
    if why == "no_option_run" and how == "letters_or_inline":
        stem, opts, why = split_inline_options(q)
        style = "inline"
    elif why == "no_option_run" and how == "letters_or_bare":
        stem, opts, why = split_bare_options(q)
        style = "bare"
    return stem, opts, why, style


def scan_honey(files, kind, excl_recs, ctx):
    S = kind
    for f in files:
        shard = shard_no(f)
        pf = pq.ParquetFile(f)
        cols = ["id", "n_images", "image_phashes", "data"]
        row = 0
        ok = total = 0
        before = Counter(ctx.stats[S])
        for batch in pf.iter_batches(batch_size=200, columns=cols):
            for rec in batch.to_pylist():
                row += 1
                total += 1
                ok += _honey_record(rec, row - 1, shard, os.path.basename(f), S, excl_recs, ctx)
        ctx.extra[S]["shard_rows"][str(shard)] = total
        ctx.extra[S]["shard_eligible_groups"][str(shard)] = ok
        delta = Counter(ctx.stats[S])
        delta.subtract(before)
        top = ", ".join(f"{k}={v}" for k, v in delta.most_common(8)
                        if k not in ("records", "entries", "ELIGIBLE", "group:clean") and v > 0)[:300]
        ctx.extra[S]["shard_top_reasons"][f"{shard}: {top}"] = 1
        print(f"[{S}] shard {shard:>2}: {ok} eligible groups / {total} records | {top}", flush=True)


def _honey_record(rec, row, shard, fname, S, excl_recs, ctx):
    ctx.count(S, "records")
    rid = rec["id"]
    if rid in excl_recs:
        ctx.count(S, "record:bench64_excluded")
        return 0
    if rec.get("n_images") != 1:
        ctx.count(S, "record:n_images_not_1")
        return 0
    phs = rec.get("image_phashes") or []
    image_key = phs[0] if phs else "rec:" + rid
    groups = {}
    for e in rec.get("data") or []:
        ctx.count(S, "entries")
        pre = ori_prefix(e.get("ori_id"))
        ctx.extra[S]["ori_prefix_all_entries"][pre] += 1
        oa = e.get("original_answers")
        if e.get("n_turns") != 1:
            ctx.count(S, "entry:multi_turn")
            # does the first original answer plausibly belong to the first turn?
            ctx.extra[S]["multi_turn_len_original_answers==n_turns"][str(oa is not None and len(oa) == e.get("n_turns"))] += 1
            continue
        msgs = e.get("messages") or []
        if len(msgs) < 2 or msgs[0].get("from") != "human":
            ctx.count(S, "entry:bad_messages")
            continue
        text = msgs[0]["value"]
        if text.count("<image>") != 1:
            ctx.count(S, "entry:image_token_mismatch")
            continue
        q = text.replace("<image>", "").strip()
        if CFG[S].get("wrap"):
            q = strip_wrapper(q)
        hit = instr_hit(q)
        if hit:
            ctx.count(S, "entry:instruction:" + hit)
            continue
        if MISSING_IMG.search(q):
            ctx.count(S, "entry:refs_missing_image")
            continue
        if not oa:
            ctx.count(S, "entry:missing_original_answers")
            continue
        groups.setdefault(norm_key(q), []).append((e, q, list(oa)))
    if not groups:
        ctx.count(S, "record:no_clean_entry")
        return 0
    # a question that contains another question of the same record as a substring is that
    # question plus extra text (an instruction we did not list): keep the shorter one only
    keys = list(groups)
    for k in keys:
        if any(j != k and len(j) >= 10 and j in k for j in keys):
            del groups[k]
            ctx.count(S, "group:superstring_dropped")
    n_ok = 0
    for key, items in groups.items():
        ctx.count(S, "group:clean")
        if len({tuple(a) for _, _, a in items}) > 1:
            ctx.count(S, "group:gold_conflict")
            continue
        q, oa = items[0][1], items[0][2]
        eid = items[0][0]["id"]
        ident = f"honey_{S}_{rid}_{eid}"
        base = {
            "item_id": ident, "source": S, "shard": shard, "row": row, "rec_id": rid,
            "entry_ids": [x[0]["id"] for x in items], "image_key": image_key,
            "ori_prefix": ori_prefix(items[0][0].get("ori_id")), "source_file": fname,
            "cot_levels": sorted({x[0].get("cot_level") or "" for x in items}),
            "has_answer_consist": any((x[0].get("provenance") or {}).get("answer_consist") for x in items),
        }
        cfg = CFG[S]
        if cjk_frac(q) > 0.1:
            ctx.fail(S, "cjk_question", q, oa, ident)
            continue
        if cfg["kind"] == "mc":
            stem, opts, why, style = parse_mc(q, cfg["parse"])
            if why:
                ctx.fail(S, "parse:" + why, q, oa, ident)
                continue
            why = check_options(opts)
            if why:
                ctx.fail(S, why, q, oa, ident)
                continue
            if len(oa) != 1:
                ctx.fail(S, "gold_multi", q, oa, ident)
                continue
            gi, why = gold_to_idx(oa[0], opts, "text" if style == "bare" else cfg["gold"])
            if why:
                ctx.fail(S, why, q, oa, ident)
                continue
            base.update({"qtype": "mc", "stem": stem, "options": opts, "gold_idx": gi,
                         "gold_text": opts[gi], "n_options": len(opts)})
            ctx.extra[S]["gold_letter_orig"][chr(65 + gi)] += 1
            ctx.extra[S]["n_options"][len(opts)] += 1
        else:  # open question, rule-checkable short answer
            if "\n" in q.strip():
                ctx.fail(S, "multiline_question", q, oa, ident)
                continue
            if OPT_RE.match(q.split("\n")[-1]) or re.search(r"(?i)\b(options|choices)\s*:", q):
                ctx.fail(S, "unexpected_options_in_open_question", q, oa, ident)
                continue
            if len(oa) != 1:
                ctx.fail(S, "gold_multi", q, oa, ident)
                continue
            g = str(oa[0]).strip().rstrip(".").strip()
            if cfg["gold_type"] == "int":
                if not re.fullmatch(r"\d+", g):
                    ctx.fail(S, "gold_not_int", q, oa, ident)
                    continue
                gv = int(g)
                base.update({"qtype": "open", "stem": q, "gold": [str(gv)], "gold_mode": "int", "n_options": 0})
                ctx.extra[S]["gold_value"][str(gv) if gv <= 10 else ">10"] += 1
            else:
                if not g or len(g) > 40:
                    ctx.fail(S, "gold_empty_or_long", q, oa, ident)
                    continue
                if g.lower() in ("yes", "no", "true", "false"):
                    ctx.fail(S, "gold_yes_no", q, oa, ident)
                    continue
                numeric = bool(re.fullmatch(r"-?[\d,]*\.?\d+%?", g.replace("$", "")))
                base.update({"qtype": "open", "stem": q, "gold": [g], "n_options": 0,
                             "gold_mode": "rel5" if numeric else "text"})
                ctx.extra[S]["gold_mode"]["rel5" if numeric else "text"] += 1
        ctx.emit(S, base)
        ctx.extra[S]["ori_prefix_eligible_groups"][base["ori_prefix"]] += 1
        ctx.extra[S]["answer_consist_present"][str(base["has_answer_consist"])] += 1
        if base["cot_levels"] == ["long"]:
            ctx.count(S, "group:eligible_only_via_long_entries")
        n_ok += 1
    return n_ok


# ---------------------------------------------------------------- main

def expand(globs):
    seen, out = set(), []
    for g in globs:
        for p in sorted(glob.glob(os.path.expanduser(g))):
            key = os.path.realpath(p)
            if key in seen:
                continue
            seen.add(key)
            out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--omr_glob", action="append", default=None)
    ap.add_argument("--tqa_glob", action="append", default=None, help="alias of --glob tqa=PATTERN")
    ap.add_argument("--tally_glob", action="append", default=None, help="alias of --glob tallyqa=PATTERN")
    ap.add_argument("--glob", action="append", default=[], metavar="NAME=PATTERN",
                    help="override input files of a Honey source (repeatable)")
    ap.add_argument("--bench", default="bench/bench64.jsonl")
    ap.add_argument("--out", default="d2_out")
    ap.add_argument("--only", nargs="+", choices=["omr"] + list(CFG), default=None,
                    help="scan only these sources (stats/outputs then cover only them)")
    a = ap.parse_args()

    omr_g = a.omr_glob or ["~/.cache/huggingface/hub/datasets--neginb--OpenMedReason/snapshots/*/data/train-*.parquet"]
    over = {}
    for item in a.glob:
        name, _, pat = item.partition("=")
        over.setdefault(name, []).append(pat)
    if a.tqa_glob:
        over.setdefault("tqa", []).extend(a.tqa_glob)
    if a.tally_glob:
        over.setdefault("tallyqa", []).extend(a.tally_glob)

    os.makedirs(a.out, exist_ok=True)
    ctx = Ctx(a.out)
    omr_ex, honey_ex = load_bench_exclusions(a.bench)
    print(f"bench64 exclusions: omr ids {len(omr_ex)}, honey records {len(honey_ex)}")

    plan = [("omr", expand(omr_g))] + [(n, expand(over.get(n) or c["default"])) for n, c in CFG.items()]
    for name, files in plan:
        print(f"{name}: {len(files)} files")
    for name, files in plan:
        if a.only and name not in a.only:
            continue
        if not files:
            print(f"[warn] no files for {name}", file=sys.stderr)
            continue
        if name == "omr":
            scan_omr(files, omr_ex, ctx)
        else:
            scan_honey(files, name, honey_ex, ctx)
    ctx.close()
    print(f"bare glued first option repaired: {BARE_GLUE_FIXED[0]}")

    out = {"stats": {s: dict(c.most_common()) for s, c in ctx.stats.items()},
           "extra": {s: {k: dict(v.most_common()) for k, v in d.items()} for s, d in ctx.extra.items()}}
    with open(os.path.join(a.out, "d2_scan_stats.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out, "d2_parse_fail_samples.jsonl"), "w", encoding="utf-8") as f:
        for (s, r), lst in sorted(ctx.samples.items()):
            for d in lst:
                f.write(json.dumps({"source": s, "reason": r, **d}, ensure_ascii=False) + "\n")

    for s, c in ctx.stats.items():
        print(f"\n=== {s} ===")
        for k, v in c.most_common():
            print(f"{v:>9}  {k}")
        for k, d in ctx.extra[s].items():
            if k.startswith("shard_"):
                continue
            top = ", ".join(f"{kk}:{vv}" for kk, vv in d.most_common(12))
            print(f"  [{k}] {top}")
    print(f"\nwrote {a.out}/ (stats json, eligible jsonl, parse-fail samples)")


if __name__ == "__main__":
    main()
