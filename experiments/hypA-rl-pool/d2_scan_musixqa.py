#!/usr/bin/env python3
"""T4a: build the MusiXQA multiple-choice candidate pool in D2 field format.

Read-only on the QA json files (stream with ijson). Writes to --out:
  d2_eligible_musixqa.jsonl   one candidate per line (D2 fields + mx_* extras)
  d2_musixqa_report.json      counts, drops, domains, distributions
  filter_counts.csv           per (mx_type, split_origin): scanned / dedup / unusable / pool
Screen output: short summary only.

Types (T3 conversion rules): mx_time mx_clef mx_bars mx_key mx_bpm mx_pitch mx_chord_read mx_chord_est
(mx_repeat is deferred.)  Reservoir sampling (seeded) caps each (type, split_origin) pool at --pool_train / --pool_test.
Distractors are generated at the end (the per-key chord vocabulary and the domains are known only after the full scan).

Usage:
  python d2_scan_musixqa.py --out OUT \
     --train_simple train_qa_simple.json --train_omr train_qa_omr.json \
     --test_simple test_qa_simple.json --test_omr test_qa_omr.json
Any subset of the four files may be given (e.g. test only for a dry run).
"""
import argparse, collections, csv, hashlib, json, os, random, re, sys, time

try:
    import ijson
except ImportError:
    sys.exit("ijson is missing: run  <venv python> -m pip install ijson")

SEED = 3407
TYPES = ["mx_time", "mx_clef", "mx_bars", "mx_key", "mx_bpm", "mx_pitch", "mx_chord_read", "mx_chord_est"]

Q_TIME = "What is the time signature?"
Q_CLEF = "What clef is included in the music sheet?"
Q_BARS = "How many measures are in the music sheet?"
Q_SCALE = "What scale is this music in?"
Q_BPM = "What is the tempo in BPM?"
RE_PITCH_Q = re.compile(r"^Please extract the pitch of all notes in the (\d+(?:st|nd|rd|th)) bar of the (treble|bass) clef\.$")
RE_CHORD_READ_Q = re.compile(r"^What is the chord of the (\d+(?:st|nd|rd|th)) bar\?$")
RE_CHORD_EST_Q = re.compile(r"^What might be a good chord for the (\d+(?:st|nd|rd|th)) bar\?$")
RE_SCALE = re.compile(r"^([A-G][#b]?) (Major|Minor) scale$")
RE_NOTE = re.compile(r"^([A-G])(#|b)?(\d)$")
RE_CHORD = re.compile(r"^([A-G][#b]?)(m|dim|aug|sus\d|maj7|m7|7)? chord$")

CLEF_TEXT = {"The music sheet includes both treble and bass clefs.": "Both treble and bass clefs",
             "The music sheet only has a treble clef.": "Treble clef only",
             "The music sheet only has a bass clef.": "Bass clef only"}
CLEF_OPTS = ["Treble clef only", "Bass clef only", "Both treble and bass clefs"]
TIME_OPTS = ["2/4", "3/4", "4/4"]

# key signature count (+ sharps, - flats); relative-minor table
MAJOR = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7, "F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7}
MINOR = {"A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6, "A#": 7, "D": -1, "G": -2, "C": -3, "F": -4, "Bb": -5, "Eb": -6, "Ab": -7}
SHARP_ORDER = "FCGDAEB"
FLAT_ORDER = "BEADGCF"
LETTERS = "CDEFGAB"

STEM = {
    "mx_time": Q_TIME, "mx_clef": Q_CLEF, "mx_bars": Q_BARS, "mx_bpm": Q_BPM,
    "mx_key": "What is the key signature of this music sheet?",
}


def sig_text(n):
    if n == 0:
        return "no sharps or flats"
    if n > 0:
        return f"{n} sharp" + ("" if n == 1 else "s")
    return f"{-n} flat" + ("" if n == -1 else "s")


def key_acc(n):
    """letter -> accidental ('#','b','') implied by the key signature count n."""
    acc = {c: "" for c in LETTERS}
    if n > 0:
        for c in SHARP_ORDER[:n]:
            acc[c] = "#"
    elif n < 0:
        for c in FLAT_ORDER[:-n]:
            acc[c] = "b"
    return acc


class Reservoir:
    def __init__(self, cap, rnd):
        self.cap, self.rnd, self.n, self.items = cap, rnd, 0, []

    def add(self, x):
        self.n += 1
        if len(self.items) < self.cap:
            self.items.append(x)
        else:
            j = self.rnd.randrange(self.n)
            if j < self.cap:
                self.items[j] = x


def h8(*parts):
    return int.from_bytes(hashlib.blake2b("\x1f".join(parts).encode(), digest_size=8).digest(), "big")


def stream(path):
    with open(path, "rb") as f:
        for x in ijson.items(f, "item"):
            yield x


def ordn(s):
    return int(re.match(r"\d+", s).group())


# ---------------------------------------------------------------- distractors
def pick_numeric(rnd, gold, domain, steps, need=3, min_near=1, near=1):
    """choose `need` distinct values != gold from domain, at least `min_near` at distance `near` (when available)."""
    cand = sorted({v for v in domain if v != gold})
    nearv = [v for v in cand if abs(v - gold) == near]
    rnd.shuffle(nearv)
    out = nearv[:min_near]
    rest = [v for v in cand if v not in out and abs(v - gold) <= steps]
    rnd.shuffle(rest)
    out += rest[: need - len(out)]
    if len(out) < need:  # widen
        more = [v for v in cand if v not in out]
        more.sort(key=lambda v: abs(v - gold))
        out += more[: need - len(out)]
    return out[:need]


def make_pitch_distractors(rnd, gold_tokens, nsig, octaves, n=3):
    acc = key_acc(nsig)
    parsed = [RE_NOTE.match(t) for t in gold_tokens]
    if any(m is None for m in parsed):
        return None
    notes = [(m.group(1), m.group(2) or "", int(m.group(3))) for m in parsed]
    lo, hi = min(octaves), max(octaves)
    gold = " ".join(gold_tokens)

    def fmt(ns):
        return " ".join(f"{l}{a}{o}" for l, a, o in ns)

    def step(note, d):
        l, a, o = note
        i = LETTERS.index(l) + d
        o2 = o + (1 if i >= 7 else -1 if i < 0 else 0)
        l2 = LETTERS[i % 7]
        return (l2, acc[l2], o2)

    def m_adjacent(ns):
        i = rnd.randrange(len(ns))
        ns = list(ns); ns[i] = step(ns[i], rnd.choice([-1, 1])); return ns

    def m_octave(ns):
        i = rnd.randrange(len(ns))
        ns = list(ns); l, a, o = ns[i]; ns[i] = (l, a, o + rnd.choice([-1, 1])); return ns

    def m_swap(ns):
        pairs = [(i, j) for i in range(len(ns)) for j in range(i + 1, len(ns)) if ns[i] != ns[j]]
        if not pairs:
            return m_adjacent(ns)
        i, j = rnd.choice(pairs)
        ns = list(ns); ns[i], ns[j] = ns[j], ns[i]; return ns

    methods = [m_adjacent, m_octave, m_swap]
    out, seen = [], {gold}
    order = methods[:]  # one of each first, then random
    tries = 0
    while len(out) < n and tries < 200:
        m = order[len(out)] if len(out) < len(order) and tries < 30 else rnd.choice(methods)
        cand = m(notes)
        tries += 1
        if any(not (lo <= o <= hi) for _, _, o in cand):
            continue
        s = fmt(cand)
        if s in seen:
            continue
        seen.add(s); out.append(s)
    return out if len(out) == n else None


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    for k in ("train_simple", "train_omr", "test_simple", "test_omr"):
        ap.add_argument("--" + k, default=None)
    ap.add_argument("--pool_train", type=int, default=20000)
    ap.add_argument("--pool_test", type=int, default=2000)
    ap.add_argument("--pitch_min", type=int, default=3)
    ap.add_argument("--pitch_max", type=int, default=9)
    ap.add_argument("--progress_every", type=int, default=1_000_000)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()

    cap = {"train": a.pool_train, "test": a.pool_test}
    res = {(t, s): Reservoir(cap[s], random.Random(f"{SEED}-{t}-{s}")) for t in TYPES for s in cap}
    cnt = collections.defaultdict(collections.Counter)   # (type, split) -> counters
    doc = {}                                             # doc_id -> dict(scale, enc, nsig, ...)
    seen = set()
    dom = {"bars": collections.Counter(), "bpm": collections.Counter(), "octaves": {"treble": collections.Counter(), "bass": collections.Counter()}}
    vocab = collections.defaultdict(collections.Counter)  # scale -> chord -> n
    rep = {"files": {}, "enc_mismatch": 0, "doc_missing": 0, "bad_scale": 0}

    def count_all(split, items_iter):
        n = 0
        for x in items_iter:
            n += 1
            if a.progress_every and n % a.progress_every == 0:
                print(f"  {split}: {n:,} rows, {time.time() - t0:.0f}s", flush=True)
            yield x

    # ---- pass A: simple files (also doc attributes)
    for split in ("train", "test"):
        p = getattr(a, f"{split}_simple")
        if not p:
            continue
        n = 0
        for x in count_all(f"{split}_simple", stream(p)):
            n += 1
            d, q, ans, enc = x["doc_id"], x["question"], x["answer"], x.get("encode_format")
            D = doc.setdefault(d, {"split": split})
            if D["split"] != split:
                sys.exit(f"doc_id {d} appears in both train and test files")
            if enc:
                if D.get("enc") not in (None, enc):
                    rep["enc_mismatch"] += 1
                D["enc"] = enc
            typ = None
            if q == Q_SCALE:
                m = RE_SCALE.match(ans)
                if not m:
                    rep["bad_scale"] += 1; continue
                D["scale"] = f"{m.group(1)} {m.group(2)}"
                D["nsig"] = (MAJOR if m.group(2) == "Major" else MINOR).get(m.group(1))
                if D["nsig"] is None:
                    rep["bad_scale"] += 1; D.pop("nsig"); continue
                typ = "mx_key"
            elif q == Q_TIME:
                typ = "mx_time" if ans in TIME_OPTS else None
            elif q == Q_CLEF:
                typ = "mx_clef" if ans in CLEF_TEXT else None
            elif q == Q_BARS:
                m = re.match(r"^(\d+) measures / bars$", ans)
                if m:
                    D["bars"] = int(m.group(1)); dom["bars"][int(m.group(1))] += 1; typ = "mx_bars"
            elif q == Q_BPM:
                m = re.match(r"^(\d+) BPM$", ans)
                if m:
                    dom["bpm"][int(m.group(1))] += 1; typ = "mx_bpm"
            if typ is None:
                continue
            c = cnt[(typ, split)]
            c["scanned"] += 1
            key = h8(d, q)
            if key in seen:
                c["dup_doc_question"] += 1; continue
            seen.add(key)
            res[(typ, split)].add((d, q, ans))
        rep["files"][f"{split}_simple"] = n

    # ---- pass B: omr files (pitch + chord)
    for split in ("train", "test"):
        p = getattr(a, f"{split}_omr")
        if not p:
            continue
        n = 0
        for x in count_all(f"{split}_omr", stream(p)):
            n += 1
            d, q, ans = x["doc_id"], x["question"], x["answer"]
            typ = None
            m = RE_PITCH_Q.match(q)
            if m:
                typ = "mx_pitch"
            else:
                m = RE_CHORD_READ_Q.match(q)
                if m:
                    typ = "mx_chord_read"
                else:
                    m = RE_CHORD_EST_Q.match(q)
                    if m:
                        typ = "mx_chord_est"
            if typ is None:
                continue
            D = doc.get(d)
            c = cnt[(typ, split)]
            c["scanned"] += 1
            if D is None or "scale" not in D or "nsig" not in D:
                rep["doc_missing"] += 1; c["no_doc_attr"] += 1; continue
            enc_o = x.get("encode_format")
            if enc_o and D.get("enc") and enc_o != D["enc"]:
                rep["enc_mismatch"] += 1; c["enc_mismatch"] += 1; continue
            if typ == "mx_pitch":
                toks = ans.split()
                if not all(RE_NOTE.match(t) for t in toks):
                    c["unparsable"] += 1; continue
                for t in toks:
                    dom["octaves"][m.group(2)][int(RE_NOTE.match(t).group(3))] += 1
                if not (a.pitch_min <= len(toks) <= a.pitch_max):
                    c["len_out_of_range"] += 1; continue
            else:
                cm = RE_CHORD.match(ans)
                if not cm:
                    c["unparsable"] += 1; continue
                vocab[D["scale"]][cm.group(1) + (cm.group(2) or "")] += 1
            key = h8(d, q)
            if key in seen:
                c["dup_doc_question"] += 1; continue
            seen.add(key)
            res[(typ, split)].add((d, q, ans))
        rep["files"][f"{split}_omr"] = n

    # ---- finalize: options
    vocab_l = {s: sorted(v) for s, v in vocab.items()}
    bars_dom = sorted(dom["bars"])
    bpm_dom = sorted(dom["bpm"])
    key_dom = list(range(-7, 8))
    rep["domains"] = {"bars": {str(k): v for k, v in sorted(dom["bars"].items())},
                      "bpm_min_max_distinct": [min(bpm_dom) if bpm_dom else None, max(bpm_dom) if bpm_dom else None, len(bpm_dom)],
                      "octaves": {k: dict(sorted(v.items())) for k, v in dom["octaves"].items()},
                      "chord_vocab_sizes": {s: len(v) for s, v in sorted(vocab_l.items())}}
    big = [s for s, v in vocab_l.items() if len(v) != 6]
    if big:
        print(f"[WARN] chord vocabulary size != 6 for scales: { {s: len(vocab_l[s]) for s in big} }", file=sys.stderr)

    out_rows, gold_hist = [], collections.defaultdict(collections.Counter)
    for (typ, split), R in sorted(res.items()):
        c = cnt[(typ, split)]
        for (d, q, ans) in R.items:
            D = doc[d]
            iid = None
            ex = {}
            if typ in ("mx_time", "mx_clef", "mx_bars", "mx_key", "mx_bpm"):
                kk = "0"
            else:
                kk = ""
            if typ == "mx_time":
                opts, gold = list(TIME_OPTS), ans
                rule = "all 3 values"
            elif typ == "mx_clef":
                opts, gold = list(CLEF_OPTS), CLEF_TEXT[ans]
                rule = "all 3 values"
            elif typ == "mx_bars":
                g = int(re.match(r"\d+", ans).group())
                dis = pick_numeric(random.Random(f"{SEED}-{d}-{typ}-d"), g, bars_dom, 2)
                if len(dis) < 3:
                    c["too_few_distractors"] += 1; continue
                opts, gold = [str(g)] + [str(v) for v in dis], str(g)
                rule = "domain +-1/+-2, >=1 neighbour"
            elif typ == "mx_bpm":
                g = int(re.match(r"\d+", ans).group())
                dom_v = [v for v in bpm_dom if abs(v - g) in (10, 20, 30)]
                dis = pick_numeric(random.Random(f"{SEED}-{d}-{typ}-d"), g, dom_v, 30, near=10)
                if len(dis) < 3:
                    c["too_few_distractors"] += 1; continue
                opts, gold = [f"{g} BPM"] + [f"{v} BPM" for v in dis], f"{g} BPM"
                rule = "+-10/20/30 in domain, >=1 at +-10"
            elif typ == "mx_key":
                g = D["nsig"]
                rnd = random.Random(f"{SEED}-{d}-{typ}-d")
                pool_n = [v for v in (g - 1, g + 1) if v in key_dom]
                dis = [rnd.choice(pool_n)]
                mir = -g
                if mir != g and mir not in dis:
                    dis.append(mir)
                rest = [v for v in key_dom if v != g and v not in dis]
                rnd.shuffle(rest)
                dis += rest[: 3 - len(dis)]
                opts, gold = [sig_text(g)] + [sig_text(v) for v in dis], sig_text(g)
                rule = "neighbour + mirror + random over -7..+7"
                ex["key_count"] = g
            elif typ == "mx_pitch":
                m = RE_PITCH_Q.match(q)
                ordt, clef = m.group(1), m.group(2)
                toks = ans.split()
                tot_oc = sum(dom["octaves"][clef].values())
                oc = {o for o, v in dom["octaves"][clef].items() if v >= 0.005 * tot_oc}  # ignore rare octaves
                dis = make_pitch_distractors(random.Random(f"{SEED}-{d}-{q}-d"), toks, D["nsig"], oc)
                if not dis:
                    c["too_few_distractors"] += 1; continue
                opts, gold = [ans] + dis, ans
                rule = "one-note change: adjacent step / octave / swap"
                ex.update(clef=clef, ordinal=ordn(ordt), n_notes=len(toks))
                kk = f"{clef[0]}{ordn(ordt)}"
            else:  # chord
                m = (RE_CHORD_READ_Q if typ == "mx_chord_read" else RE_CHORD_EST_Q).match(q)
                ordt = m.group(1)
                g = RE_CHORD.match(ans)
                gname = g.group(1) + (g.group(2) or "")
                v = [x for x in vocab_l.get(D["scale"], []) if x != gname]
                rnd = random.Random(f"{SEED}-{d}-{q}-d")
                rnd.shuffle(v)
                same_root = [x for x in v if re.match(r"^[A-G][#b]?", x).group() == re.match(r"^[A-G][#b]?", gname).group()]
                dis = same_root[:1] + [x for x in v if x not in same_root[:1]]
                dis = dis[:3]
                if len(dis) < 3:
                    c["too_few_distractors"] += 1; continue
                opts, gold = ["Chord " + gname] + ["Chord " + x for x in dis], "Chord " + gname
                rule = "same-key chord vocabulary (>=1 same root when available)"
                ex.update(ordinal=ordn(ordt))
                kk = str(ordn(ordt))
            iid = f"{typ}_{d}_{kk}"
            rnd2 = random.Random(f"{SEED}-{iid}-pos")
            rnd2.shuffle(opts)
            if len(set(opts)) != len(opts):
                c["dup_options"] += 1; continue
            gi = opts.index(gold)
            if typ == "mx_pitch":
                stem = f"Which option lists the pitches of all notes in the {ordt} bar of the {clef} clef, in order?"
            elif typ in STEM:
                stem = STEM[typ]
            else:
                stem = q
            row = {"item_id": iid, "source": "musixqa", "qtype": "mc", "stem": stem, "options": opts, "gold_idx": gi,
                   "gold_text": gold, "n_options": len(opts), "image_key": d, "source_file": f"{typ}.json",
                   "ori_prefix": "musixqa", "mx_type": typ, "doc_id": d, "split_origin": split,
                   "encode_format": D.get("enc"), "scale": D["scale"], "orig_question": q, "orig_answer": ans,
                   "distractor_rule": rule, "seed": SEED}
            row.update(ex)
            out_rows.append(row)
            gold_hist[(typ, split)][gold] += 1
            c["pool"] += 1

    # ---- write
    with open(os.path.join(a.out, "d2_eligible_musixqa.jsonl"), "w", encoding="utf-8") as f:
        for r in out_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(a.out, "filter_counts.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        keys = ["scanned", "dup_doc_question", "no_doc_attr", "enc_mismatch", "unparsable", "len_out_of_range", "too_few_distractors", "dup_options", "reservoir_seen", "pool"]
        w.writerow(["mx_type", "split_origin"] + keys)
        for (typ, split), R in sorted(res.items()):
            c = cnt[(typ, split)]; c["reservoir_seen"] = R.n
            w.writerow([typ, split] + [c.get(k, 0) for k in keys])
    rep["gold_hist_top"] = {f"{t}/{s}": dict(h.most_common(8)) for (t, s), h in sorted(gold_hist.items())}
    rep["pool_by_type_split"] = {f"{t}/{s}": cnt[(t, s)].get("pool", 0) for (t, s) in sorted(res)}
    rep["docs"] = {"total": len(doc), "with_scale": sum(1 for v in doc.values() if "nsig" in v)}
    rep["args"] = vars(a)
    json.dump(rep, open(os.path.join(a.out, "d2_musixqa_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"docs {rep['docs']} | pool rows {len(out_rows):,} | enc_mismatch {rep['enc_mismatch']} doc_missing {rep['doc_missing']} bad_scale {rep['bad_scale']} | {time.time() - t0:.0f}s")
    for k, v in rep["pool_by_type_split"].items():
        print(f"  {k}: {v}")
    print(f"wrote {a.out}/ (d2_eligible_musixqa.jsonl, filter_counts.csv, d2_musixqa_report.json)")


if __name__ == "__main__":
    main()
