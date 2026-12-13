"""Which parts of a record are worth playing: measured, so the planner picks from facts instead of timestamp guesses.

  beat windows   runs of bars with a trustworthy grid (no bar-length glitches), a real groove (drums loud) and energy,
                 i.e. not intros, breakdowns, outros or the bars where the beat tracker lost the plot
  vocal lines    Whisper lines that are real words, sit on a loud vocal, aren't a duplicate hallucination, and
                 repeat across the song (repeated = the hook people know)
check() holds a routine to the same facts, so a take can't use a sloppy section however the planner pitched it.
"""
import re
import numpy as np

JUNK = re.compile(r"^(thank you|thanks for watching|subtitles|music|\W*)$", re.I)


def _p90(a):
    return float(np.percentile(a, 90)) + 1e-9


def bar_facts(m):
    """Per bar: ok (reliable grid) and groove (drums loud and the bar energetic)."""
    n = m["n_bars"]
    db = np.asarray(m["downbeats"], float)
    ln = np.diff(db)[:n]
    ok = np.abs(ln / np.median(ln) - 1) < 0.06
    ok = ok & np.r_[ok[1:], True] & np.r_[True, ok[:-1]]  # a glitch poisons its neighbours too
    drums = np.asarray(m["stem_profile"]["drums"], float)[:n]
    en = np.asarray(m["bar_energy"], float).mean(axis=1)[:n]
    groove = (drums >= 0.5 * _p90(drums)) & (en >= 0.5 * _p90(en))
    return ok, groove


def beat_windows(m, min_bars=8):
    ok, groove = bar_facts(m)
    good = ok & groove
    out, s = [], None
    for b, g in enumerate(list(good) + [False]):
        if g and s is None:
            s = b
        if not g and s is not None:
            if b - s >= min_bars:
                out.append((s, b))
            s = None
    return out


def vocal_lines(m, top=10):
    """Singable lines, best first: [(start_bar, end_bar, text, hook_score)]."""
    vox = np.asarray(m["stem_profile"]["vocals"], float)
    lines = [ln for ln in m.get("lyrics", []) if len(ln["words"]) >= 4 and not JUNK.match(ln["text"].strip())
             and 1.5 <= ln["end_bar"] - ln["start_bar"] <= 8]
    norm = lambda t: re.sub(r"\W+", " ", t.lower()).strip()
    out = []
    for ln in lines:
        a, b = ln["start_bar"], ln["end_bar"]
        seg = vox[int(a): int(np.ceil(b)) + 1]
        dup = any(o is not ln and min(b, o["end_bar"]) - max(a, o["start_bar"]) > 0.3 * (b - a) for o in m["lyrics"])
        if not len(seg) or seg.mean() < 0.3 * _p90(vox) or dup:
            continue
        rep = sum(norm(o["text"]) == norm(ln["text"]) for o in lines)
        out.append((round(a, 2), round(b, 2), ln["text"].strip(), rep + float(seg.mean() / _p90(vox))))
    return sorted(out, key=lambda x: -x[3])[:top]


def menu(m):
    """What the planner may use from this record."""
    return {"safe_beat_windows_bars": [[a, b] for a, b in beat_windows(m)],
            "best_vocal_lines": [{"bars": [a, b], "text": t, "hook_score": round(s, 1)} for a, b, t, s in vocal_lines(m)]}


def check(m, e, tag):
    """Violations (rule, hard, weight, score, message) for one routine event on record m."""
    v = []
    stems_ = e.get("stems") or ["vocals", "drums", "bass", "other"]
    src = float(e.get("src", 0))
    dur = float(e.get("bars", 1)) if e["move"] == "play" else float(e.get("beats", 4)) / 4
    a, b = src, src + dur
    if {"drums", "bass"} & set(stems_) and e["move"] in ("play", "loop"):
        ok, groove = bar_facts(m)
        bars = range(int(a), min(int(np.ceil(b)), len(ok)))
        if any(not ok[i] for i in bars):
            v.append(("SEC1", True, 1, 0, f"{tag}: source bars {int(a)}-{int(np.ceil(b))} of {m['title'][:18]} have a broken beat grid (sloppy, will wobble); pick from safe_beat_windows_bars"))
        elif dur >= 2 and np.mean([groove[i] for i in bars]) < 0.75:
            v.append(("SEC2", True, 1, 0, f"{tag}: source bars {int(a)}-{int(np.ceil(b))} of {m['title'][:18]} are an intro/breakdown/outro with no groove; pick from safe_beat_windows_bars"))
    if "vocals" in stems_ and e["move"] == "play":
        lines = [ln for ln in m.get("lyrics", []) if min(b, ln["end_bar"]) - max(a, ln["start_bar"]) > 0.2]
        real = [ln for ln in lines if len(ln["words"]) >= 3 and not JUNK.match(ln["text"].strip())]
        if dur >= 1.5 and not real:
            v.append(("SEC3", True, 1, 0, f"{tag}: no real sung words at {m['title'][:18]} bars {a}-{b} (ad-lib or noise, not a hook); pick from best_vocal_lines"))
        for ln in real:
            if ln["end_bar"] - b > 1.25 and ln["end_bar"] - ln["start_bar"] > 1.5:
                v.append(("SEC4", True, 1, 0, f"{tag}: cuts the line '{ln['text'][:30]}' off mid-phrase (it runs to bar {ln['end_bar']:.1f}); end the vocal where the line ends"))
            elif a - ln["start_bar"] > 1.25 and ln["end_bar"] - ln["start_bar"] > 1.5:
                v.append(("SEC4", True, 1, 0, f"{tag}: starts inside the line '{ln['text'][:30]}' (it begins at bar {ln['start_bar']:.1f}); start where the line starts"))
        if dur < 1.5:
            v.append(("SEC5", False, 2, 0.4, f"{tag}: a {dur}-bar vocal scrap isn't a hook"))
    return v
