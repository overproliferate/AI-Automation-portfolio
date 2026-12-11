#!/usr/bin/env python3
"""Rule-based brief checker for prompts and routine briefs.

Estimates size (about 4 characters per token), flags long or padded text and
heavy schedules, and suggests shorter wording. Numbers are a rough estimate,
not real credits or billing. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

CHARS_PER_TOKEN = 4
WARN_TOKENS = 600
HIGH_TOKENS = 1500
MIN_GAP_HOURS = 4
OVERNIGHT_HOURS = set(range(22, 24)) | set(range(0, 7))  # 10 PM–6:59 AM
WEEKEND_DOW = {0, 6}  # cron Sunday=0, Saturday=6
LONG_LIST_ITEMS = 12
MAX_BYTES = 2_000_000

LIST_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)]|[A-Za-z]\))\s+\S")
JSONISH_RE = re.compile(
    r'(?:"\s*:\s*)|(?:\'type\'\s*:)|(?:"\$schema")|'
    r'(?:^\s*interface\s+\w)|(?:^\s*type\s+\w+\s*=\s*\{)|(?:^\s*[{}\[\],]\s*$)',
    re.I,
)
FENCE_RE = re.compile(r"^```")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])")

MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

SHORTHAND = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

FILLERS = [
    (r"\bdue to the fact that\b", "because"),
    (r"\bin light of the fact that\b", "because"),
    (r"\bfor the reason that\b", "because"),
    (r"\bin spite of the fact that\b", "although"),
    (r"\bin the event that\b", "if"),
    (r"\bin order to\b", "to"),
    (r"\bin order for\b", "for"),
    (r"\bin an effort to\b", "to"),
    (r"\bfor the purposes of\b", "for"),
    (r"\bwith regard to\b", "about"),
    (r"\bwith respect to\b", "about"),
    (r"\bin close proximity to\b", "near"),
    (r"\bat this point in time\b", "now"),
    (r"\bat the present time\b", "now"),
    (r"\bprior to\b", "before"),
    (r"\bsubsequent to\b", "after"),
    (r"\bhas the ability to\b", "can"),
    (r"\btake into consideration\b", "consider"),
    (r"\ba number of\b", "several"),
    (r"\bas well as\b", "and"),
    (r"\bit is important to note that\b", "(cut; lead with the point)"),
    (r"\bit should be noted that\b", "(cut; lead with the point)"),
    (r"\bit is worth mentioning that\b", "(cut)"),
    (r"\bplease be sure to\b", "(do the verb directly)"),
    (r"\bmake sure to\b", "(do the verb directly)"),
    (r"\bbe sure to\b", "(do the verb directly)"),
    (r"\bdon't forget to\b", "(do the verb directly)"),
    (r"\bplease note that\b", "(cut)"),
    (r"\bas mentioned above\b", "(cut; say it once)"),
    (r"\bas stated above\b", "(cut; say it once)"),
    (r"\bas previously mentioned\b", "(cut; say it once)"),
    (r"\bin addition to the above\b", "also"),
    (r"\bit is necessary to\b", "(do the verb directly)"),
    (r"\bi would like you to\b", "(imperative: do X)"),
    (r"\bneedless to say\b", "(cut)"),
    (r"\bfor all intents and purposes\b", "(cut)"),
    (r"\bin the process of\b", "(cut or 'now')"),
    (r"\bat your earliest convenience\b", "soon"),
    (r"\bin this context,?\b", "(cut)"),
    (r"\bthe fact that\b", "(rephrase without it)"),
]
FILLER_RES = [(re.compile(p, re.I), p, sug) for p, sug in FILLERS]


def est_tokens(n_chars: int) -> int:
    if n_chars <= 0:
        return 0
    return math.ceil(n_chars / CHARS_PER_TOKEN)


def fmt_int(n: int | float) -> str:
    if isinstance(n, float) and abs(n - round(n)) >= 0.05:
        return f"{n:,.1f}"
    return f"{int(round(n)):,}"


# ---------------------------------------------------------------------------
# Cron
# ---------------------------------------------------------------------------
class CronError(ValueError):
    pass


def _atom(raw: str, names: dict[str, int] | None) -> int:
    s = raw.strip().lower()
    if names and s in names:
        return names[s]
    return int(s)


def expand_field(field: str, lo: int, hi: int, names: dict[str, int] | None = None) -> list[int]:
    field = field.strip()
    if field == "":
        raise CronError("empty cron field")
    out: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        step = 1
        if "/" in part:
            body, step_s = part.split("/", 1)
            step = int(step_s)
            if step < 1:
                raise CronError(f"invalid step in {field!r}")
            part = body or "*"
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = _atom(a, names), _atom(b, names)
        else:
            start = end = _atom(part, names)
        if names is DOW_NAMES:
            if start == 7:
                start = 0
            if end == 7:
                end = 6 if start > 0 and start <= 6 else 0
        if start > end:
            # wrap, e.g. fri-mon; walk the range
            vals = list(range(start, hi + 1, step)) + list(range(lo, end + 1, step))
        else:
            vals = list(range(start, end + 1, step))
        for v in vals:
            if names is DOW_NAMES and v == 7:
                v = 0
            if lo <= v <= hi:
                out.add(v)
    if not out:
        raise CronError(f"cron field {field!r} matches nothing")
    return sorted(out)


def parse_schedule(raw: str) -> dict:
    """Return tz, expr, fields, shorthand note, or raise CronError."""
    s = " ".join((raw or "").strip().split())
    tz = None
    m = re.match(r"^(CRON_TZ=)(\S+)\s+(.*)$", s)
    if m:
        tz = m.group(2)
        s = m.group(3).strip()
    shorthand_used = None
    expr = s
    every = None  # timedelta if @every

    low = s.lower()
    if low.startswith("@every"):
        shorthand_used = "@every"
        rest = s.split(None, 1)[1] if " " in s else ""
        every = parse_every(rest)
        expr = f"@every {rest}" if rest else "@every"
        return {
            "tz": tz,
            "expr": expr,
            "shorthand": "@every",
            "every": every,
            "minutes": None,
            "hours": None,
            "doms": None,
            "months": None,
            "dows": None,
            "dom_star": True,
            "dow_star": True,
        }
    if low in SHORTHAND or (s.split() and s.split()[0].lower() in SHORTHAND):
        token = s.split()[0].lower()
        shorthand_used = token
        expr = SHORTHAND[token]
    fields = expr.split()
    if len(fields) != 5:
        raise CronError(
            f"expected a 5-field cron (minute hour day-of-month month day-of-week), got {len(fields)} field(s)"
        )
    minutes = expand_field(fields[0], 0, 59)
    hours = expand_field(fields[1], 0, 23)
    doms = expand_field(fields[2], 1, 31)
    months = expand_field(fields[3], 1, 12, MONTH_NAMES)
    dows = expand_field(fields[4], 0, 6, DOW_NAMES)
    return {
        "tz": tz,
        "expr": expr,
        "shorthand": shorthand_used,
        "every": None,
        "minutes": minutes,
        "hours": hours,
        "doms": doms,
        "months": months,
        "dows": dows,
        "dom_star": fields[2] == "*",
        "dow_star": fields[4] == "*",
        "raw_fields": fields,
    }


def parse_every(spec: str) -> timedelta:
    spec = spec.strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d+)(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)?", spec)
    if not m:
        raise CronError(f"could not parse @every interval {spec!r}; try @every 30m or @every 4h")
    n = int(m.group(1))
    unit = m.group(2) or "m"
    if unit in {"s", "sec", "secs", "second", "seconds"}:
        return timedelta(seconds=n)
    if unit in {"m", "min", "mins", "minute", "minutes"}:
        return timedelta(minutes=n)
    if unit in {"h", "hr", "hrs", "hour", "hours"}:
        return timedelta(hours=n)
    return timedelta(days=n)


def _dow_cron(d: date) -> int:
    return (d.weekday() + 1) % 7  # Mon=1 ... Sat=6 Sun=0


def day_matches(d: date, c: dict) -> bool:
    if d.month not in c["months"]:
        return False
    dom_ok = d.day in c["doms"]
    dow_ok = _dow_cron(d) in c["dows"]
    if c["dom_star"] and c["dow_star"]:
        return True
    if c["dom_star"]:
        return dow_ok
    if c["dow_star"]:
        return dom_ok
    return dom_ok or dow_ok  # standard cron OR


def analyze_cron(c: dict) -> dict:
    """runs_per_week, min_gap_hours, weekend, overnight, hours_used."""
    if c["every"] is not None:
        interval: timedelta = c["every"]
        secs = max(interval.total_seconds(), 1)
        runs_per_week = (7 * 24 * 3600) / secs
        min_gap = secs / 3600
        # A continuous @every interval hits nights and weekends unless >= 7 days
        weekend = interval < timedelta(days=7)
        overnight = interval < timedelta(hours=11)  # will land in 10pm–7am
        return {
            "runs_per_week": runs_per_week,
            "min_gap_hours": min_gap,
            "weekend": weekend,
            "overnight": overnight,
            "hours_used": sorted(OVERNIGHT_HOURS) if overnight else [],
        }

    minutes, hours = c["minutes"], c["hours"]
    times_per_day = len(minutes) * len(hours)
    overnight_hours = {h for h in hours if h in OVERNIGHT_HOURS}
    start = date(2026, 1, 1)
    n_days = 365
    n_weekend_days = 0
    n_match_days = 0
    fires: list[datetime] = []
    for i in range(n_days + 1):  # include 2027-01-01 so year-end gaps wrap
        d = start + timedelta(days=i)
        if not day_matches(d, c):
            continue
        if i < n_days:
            n_match_days += 1
            if _dow_cron(d) in WEEKEND_DOW:
                n_weekend_days += 1
        for h in hours:
            for m in minutes:
                fires.append(datetime(d.year, d.month, d.day, h, m))
    runs_per_week = (n_match_days * times_per_day) * 7 / n_days
    min_gap = None
    fires.sort()
    for a, b in zip(fires, fires[1:]):
        gap_h = (b - a).total_seconds() / 3600.0
        if gap_h > 0 and (min_gap is None or gap_h < min_gap):
            min_gap = gap_h
    if min_gap is None:
        min_gap = 24 * 7 / max(runs_per_week, 0.0001)

    return {
        "runs_per_week": runs_per_week,
        "min_gap_hours": min_gap,
        "weekend": n_weekend_days > 0,
        "overnight": bool(overnight_hours),
        "hours_used": sorted(overnight_hours),
    }


def weekday_alt(c: dict) -> str | None:
    """Suggest a weekday-only, daytime, ≤4-hour 5-field cron when useful."""
    if c["every"] is not None or c["minutes"] is None:
        return "0 8,12,16,20 * * 1-5"
    mins = c["minutes"]
    hours = [h for h in c["hours"] if h not in OVERNIGHT_HOURS]
    # If the original hits most hours of the day, offer the standard 4x daytime cadence.
    if not hours or len(c["hours"]) >= 8:
        hours = [8, 12, 16, 20]
    # thin hours so they are at least 4 hours apart, prefer keeping first+last
    thinned = [hours[0]]
    for h in hours[1:]:
        if h - thinned[-1] >= MIN_GAP_HOURS:
            thinned.append(h)
    if hours[-1] not in thinned:
        # replace last if needed
        if hours[-1] - thinned[-1] >= MIN_GAP_HOURS:
            thinned.append(hours[-1])
        else:
            thinned[-1] = hours[-1]
    minute = mins[0] if len(mins) == 1 else 0
    def fo(vals, star_range):
        return "*" if vals == list(range(star_range[0], star_range[1] + 1)) else ",".join(str(v) for v in vals)
    # always weekday-only in the alternative when we recommend a change
    return f"{minute} {fo(thinned, (0, 23))} * * 1-5"


# ---------------------------------------------------------------------------
# Text flags
# ---------------------------------------------------------------------------
def iter_lines(text: str) -> list[str]:
    return text.splitlines() or ([""] if text == "" else [])


def flag_length(tokens: int) -> dict | None:
    if tokens >= HIGH_TOKENS:
        return {
            "severity": "high",
            "code": "long_brief_high",
            "message": (
                f"Long brief: about {fmt_int(tokens)} estimated tokens "
                f"(threshold {HIGH_TOKENS}). This is a rewrite-level length."
            ),
        }
    if tokens >= WARN_TOKENS:
        return {
            "severity": "warn",
            "code": "long_brief",
            "message": (
                f"Long brief: about {fmt_int(tokens)} estimated tokens "
                f"(warn at {WARN_TOKENS}, high at {HIGH_TOKENS})."
            ),
        }
    return None


def flag_fillers(lines: list[str]) -> tuple[list[dict], list[dict]]:
    flags, suggestions = [], []
    hits: list[tuple[int, str, str, str]] = []
    for i, line in enumerate(lines, 1):
        found: list[tuple[int, int, str, str]] = []
        for rx, pat, sug in FILLER_RES:
            for m in rx.finditer(line):
                found.append((m.start(), m.end(), m.group(0), sug))
        found.sort(key=lambda x: (-(x[1] - x[0]), x[0]))
        kept: list[tuple[int, int]] = []
        accepted: list[tuple[int, str, str]] = []
        for start, end, word, sug in found:
            if any(start < t[1] and end > t[0] for t in kept):
                continue
            kept.append((start, end))
            accepted.append((start, word, sug))
        for _start, word, sug in sorted(accepted, key=lambda x: x[0]):
            hits.append((i, word, sug, line.strip()))
    if not hits:
        return flags, suggestions
    shown = []
    for i, word, sug, _line in hits[:12]:
        shown.append(f"line {i}: '{word}' → {sug}")
        suggestions.append({
            "target": f"line {i}",
            "text": f"Line {i}: replace '{word}' with {sug}.",
        })
    extra = f" ({len(hits) - 12} more)" if len(hits) > 12 else ""
    flags.append({
        "severity": "warn",
        "code": "filler",
        "message": f"Filler phrasing in {len(hits)} place(s). " + "; ".join(shown) + extra,
    })
    return flags, suggestions


def _norm_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def flag_repeats(lines: list[str]) -> tuple[list[dict], list[dict]]:
    flags, suggestions = [], []
    # Duplicate lines (ignore very short ones unless they repeat a lot)
    buckets: dict[str, list[int]] = {}
    for i, line in enumerate(lines, 1):
        n = _norm_line(line)
        if not n:
            continue
        buckets.setdefault(n, []).append(i)
    dups = []
    for n, idxs in buckets.items():
        if len(idxs) < 2:
            continue
        if len(n) < 24 and len(idxs) < 3:
            continue
        dups.append((idxs, n))
    dups.sort(key=lambda x: (-len(x[0]), x[0][0]))

    # Near-duplicate long lines
    indexed = [(i, _norm_line(l), l) for i, l in enumerate(lines, 1) if len(_norm_line(l)) >= 40]
    near = []
    seen_pairs: set[tuple[int, int]] = set()
    for a in range(len(indexed)):
        i, ni, _ = indexed[a]
        for b in range(a + 1, len(indexed)):
            j, nj, _ = indexed[b]
            if ni == nj:
                continue
            if abs(len(ni) - len(nj)) > max(len(ni), len(nj)) * 0.3:
                continue
            if SequenceMatcher(None, ni, nj).ratio() >= 0.9:
                pair = (min(i, j), max(i, j))
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    near.append(pair)

    # Repeated sentences across the whole brief
    text = "\n".join(lines)
    sentences = [s.strip() for s in SENTENCE_RE.split(text) if len(s.strip()) >= 40]
    scount: dict[str, int] = {}
    for s in sentences:
        scount[_norm_line(s)] = scount.get(_norm_line(s), 0) + 1
    repeated_sents = [s for s, n in scount.items() if n >= 2]

    if dups or near or repeated_sents:
        parts = []
        if dups:
            bits = []
            for idxs, n in dups[:6]:
                preview = n[:60] + ("…" if len(n) > 60 else "")
                bits.append(f"lines {', '.join(str(x) for x in idxs)} ('{preview}')")
                suggestions.append({
                    "target": f"lines {', '.join(str(x) for x in idxs)}",
                    "text": (
                        f"Lines {', '.join(str(x) for x in idxs)} repeat the same text. "
                        "Keep one copy and drop the rest."
                    ),
                })
            parts.append("repeated lines: " + "; ".join(bits))
        if near:
            bits = [f"lines {i} and {j}" for i, j in near[:5]]
            parts.append("near-duplicate lines: " + ", ".join(bits))
            for i, j in near[:5]:
                suggestions.append({
                    "target": f"lines {i} and {j}",
                    "text": f"Lines {i} and {j} are almost the same. Keep one and cut the other.",
                })
        if repeated_sents:
            parts.append(f"{len(repeated_sents)} sentence(s) appear more than once")
            suggestions.append({
                "target": "repeated sentences",
                "text": "A sentence is repeated later in the brief. Say it once.",
            })
        flags.append({
            "severity": "warn",
            "code": "repeat",
            "message": "Repeated or boilerplate text. " + " | ".join(parts) + ".",
        })
    return flags, suggestions


def flag_pasted(lines: list[str]) -> tuple[list[dict], list[dict]]:
    flags, suggestions = [], []
    n = len(lines)
    # Fenced code blocks
    fences: list[tuple[int, int, str]] = []
    i = 0
    while i < n:
        if FENCE_RE.match(lines[i] or ""):
            lang = lines[i].strip().lstrip("`").strip().lower()
            j = i + 1
            while j < n and not FENCE_RE.match(lines[j] or ""):
                j += 1
            fences.append((i + 1, (j if j < n else n), lang))
            i = j + 1
            continue
        i += 1
    json_fences = [f for f in fences if f[2] in {"json", "jsonc", "yaml", "yml", "ts", "tsx", "js", "schema"}
                   or (f[2] == "" and (f[1] - f[0]) >= 8)]
    # JSON-ish runs
    json_lines = [idx for idx, line in enumerate(lines, 1) if JSONISH_RE.search(line)]
    # very long JSON-looking lines
    long_json = [
        idx for idx, line in enumerate(lines, 1)
        if len(line) >= 300 and line.lstrip()[:1] in "{["
    ]
    pasted_chars = 0
    regions: list[str] = []
    for a, b, lang in json_fences:
        pasted_chars += sum(len(lines[k - 1]) + 1 for k in range(a, b + 1) if 1 <= k <= n)
        label = lang or "code"
        regions.append(f"lines {a}–{b} ({label} fence)")
    if long_json:
        regions.append("long JSON-like line(s) " + ", ".join(f"{i}" for i in long_json[:4]))
        pasted_chars += sum(len(lines[i - 1]) for i in long_json)
    # un-fenced JSON-ish cluster of 8+
    if len(json_lines) >= 8:
        regions.append(f"{len(json_lines)} JSON- or schema-like lines ({json_lines[0]}–{json_lines[-1]})")
        pasted_chars += sum(len(lines[i - 1]) + 1 for i in json_lines)

    total_chars = sum(len(l) + 1 for l in lines) or 1
    if regions:
        share = pasted_chars / total_chars
        sev = "high" if share >= 0.35 or pasted_chars >= 2000 else "warn"
        flags.append({
            "severity": sev,
            "code": "pasted_block",
            "message": (
                "Pasted JSON, schema, or code in the brief: "
                + "; ".join(regions)
                + f". About {fmt_int(pasted_chars)} characters of it."
            ),
        })
        suggestions.append({
            "target": regions[0],
            "text": (
                f"{regions[0].capitalize()}: point to the file path instead of pasting "
                "the JSON, schema, or code in the brief."
            ),
        })

    # Long consecutive lists
    runs: list[tuple[int, int]] = []
    start = None
    for i, line in enumerate(lines, 1):
        if LIST_RE.match(line):
            if start is None:
                start = i
        else:
            if start is not None and i - start >= LONG_LIST_ITEMS:
                runs.append((start, i - 1))
            start = None
    if start is not None and (n + 1) - start >= LONG_LIST_ITEMS:
        runs.append((start, n))
    if runs:
        bits = [f"lines {a}–{b} ({b - a + 1} items)" for a, b in runs]
        flags.append({
            "severity": "warn",
            "code": "long_list",
            "message": "Very long list(s) in the brief: " + "; ".join(bits) + ".",
        })
        for a, b in runs:
            suggestions.append({
                "target": f"lines {a}–{b}",
                "text": (
                    f"Lines {a}–{b}: this list is {b - a + 1} items long. "
                    "Keep only the items the agent must act on, or point to a file."
                ),
            })
    return flags, suggestions


def flag_schedule(raw: str | None) -> tuple[list[dict], list[dict], dict | None]:
    flags, suggestions = [], []
    if not raw or not raw.strip():
        return flags, suggestions, None
    info = {
        "input": raw.strip(),
        "cron": None,
        "tz": None,
        "shorthand": None,
        "runs_per_week": None,
        "min_gap_hours": None,
        "est_tokens_per_week": None,
        "parse_error": None,
    }
    try:
        c = parse_schedule(raw)
    except (CronError, ValueError) as e:
        info["parse_error"] = str(e)
        flags.append({
            "severity": "warn",
            "code": "schedule_unparsed",
            "message": f"Could not parse schedule {raw.strip()!r}: {e}.",
        })
        return flags, suggestions, info

    info["cron"] = c["expr"]
    info["tz"] = c["tz"]
    info["shorthand"] = c["shorthand"]
    stats = analyze_cron(c)
    info["runs_per_week"] = round(stats["runs_per_week"], 2)
    info["min_gap_hours"] = None if stats["min_gap_hours"] is None else round(stats["min_gap_hours"], 2)

    if c["shorthand"]:
        flags.append({
            "severity": "warn",
            "code": "schedule_shorthand",
            "message": (
                f"Schedule uses {c['shorthand']} shorthand. "
                + (f"Equivalent 5-field cron: {c['expr']}." if c["expr"] and not str(c["expr"]).startswith("@every")
                   else "Prefer a 5-field cron so the cadence is obvious.")
            ),
        })
        if c["shorthand"] == "@every" or c["expr"].startswith("@every"):
            suggestions.append({
                "target": "schedule",
                "text": "Replace @every with a 5-field cron, for example 0 8,12,16,20 * * 1-5.",
            })
        elif c["shorthand"] in {"@hourly"}:
            suggestions.append({
                "target": "schedule",
                "text": "Replace @hourly with a 5-field cron at least 4 hours apart, for example 0 8,12,16,20 * * 1-5.",
            })
        elif c["shorthand"] in {"@daily", "@midnight"}:
            suggestions.append({
                "target": "schedule",
                "text": "Replace @daily/@midnight with a 5-field cron in daytime hours, for example 0 8 * * 1-5.",
            })
        else:
            suggestions.append({
                "target": "schedule",
                "text": f"Write the schedule as a 5-field cron ({c['expr']}) instead of {c['shorthand']}.",
            })

    too_often = stats["min_gap_hours"] is not None and stats["min_gap_hours"] < MIN_GAP_HOURS - 1e-9
    if too_often:
        gap = stats["min_gap_hours"]
        flags.append({
            "severity": "warn",
            "code": "schedule_too_frequent",
            "message": (
                f"Schedule runs more often than every {MIN_GAP_HOURS} hours "
                f"(smallest gap about {gap:.1f} hours; about {fmt_int(stats['runs_per_week'])} runs/week)."
            ),
        })
    if stats["weekend"] and stats["runs_per_week"] >= 1:
        flags.append({
            "severity": "warn",
            "code": "schedule_weekend",
            "message": "Schedule runs on Saturday and/or Sunday. Consider weekday-only (* * * * 1-5).",
        })
    if stats["overnight"]:
        hrs = ", ".join(f"{h:02d}:00" for h in stats["hours_used"]) or "overnight hours"
        flags.append({
            "severity": "warn",
            "code": "schedule_overnight",
            "message": f"Schedule runs overnight (roughly 10 PM–7 AM): {hrs}. Prefer 8 AM–8 PM.",
        })

    alt = weekday_alt(c)
    needs_alt = too_often or (stats["weekend"] and stats["runs_per_week"] >= 1) or stats["overnight"] or bool(c["shorthand"])
    if needs_alt and alt:
        # avoid suggesting the exact same expression
        current = c["expr"]
        if alt != current:
            suggestions.append({
                "target": "schedule",
                "text": (
                    f"Suggested schedule: {alt}"
                    + (f" (keep CRON_TZ={c['tz']})" if c["tz"] else "")
                    + ". Weekdays, daytime, at most every 4 hours."
                ),
            })
    return flags, suggestions, info


def verdict_for(flags: list[dict], tokens: int) -> str:
    if tokens >= HIGH_TOKENS:
        return "Rewrite"
    if any(f["severity"] == "high" for f in flags):
        return "Rewrite"
    warn_codes = {f["code"] for f in flags if f["severity"] != "info"}
    # A pasted block plus length, or many distinct issues, needs a rewrite
    if "pasted_block" in warn_codes and tokens >= WARN_TOKENS:
        return "Rewrite"
    if len(warn_codes) >= 4:
        return "Rewrite"
    if flags:
        return "Trim"
    return "OK"


def analyze(text: str, schedule: str | None) -> dict:
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = iter_lines(text)
    n_chars = len(text)
    n_words = len(text.split())
    tokens = est_tokens(n_chars)

    flags: list[dict] = []
    suggestions: list[dict] = []

    fl = flag_length(tokens)
    if fl:
        flags.append(fl)
        if fl["code"] == "long_brief_high":
            suggestions.append({
                "target": "brief",
                "text": (
                    f"This brief is about {fmt_int(tokens)} estimated tokens. "
                    "Cut it by at least half. Move standing rules to a shared file and point to the path."
                ),
            })
        else:
            suggestions.append({
                "target": "brief",
                "text": (
                    f"This brief is about {fmt_int(tokens)} estimated tokens (warn at {WARN_TOKENS}). "
                    "Cut repeated setup and keep only what this run must do."
                ),
            })

    f, s = flag_fillers(lines)
    flags.extend(f)
    suggestions.extend(s)
    f, s = flag_repeats(lines)
    flags.extend(f)
    suggestions.extend(s)
    f, s = flag_pasted(lines)
    flags.extend(f)
    suggestions.extend(s)
    f, s, sched = flag_schedule(schedule)
    flags.extend(f)
    suggestions.extend(s)

    if sched and sched.get("runs_per_week") and tokens:
        sched["est_tokens_per_week"] = int(round(tokens * sched["runs_per_week"]))

    # Dedup suggestions that share the same text
    uniq, seen = [], set()
    for sug in suggestions:
        key = sug["text"]
        if key in seen:
            continue
        seen.add(key)
        uniq.append(sug)

    return {
        "verdict": verdict_for(flags, tokens),
        "estimate": {
            "characters": n_chars,
            "words": n_words,
            "est_tokens": tokens,
            "chars_per_token": CHARS_PER_TOKEN,
            "note": "rough estimate, not real credits or billing",
        },
        "schedule": sched,
        "flags": flags,
        "suggestions": uniq,
    }


def render_human(result: dict) -> str:
    e = result["estimate"]
    out = []
    out.append("Brief checker — rough estimate, not real credits or billing")
    out.append("")
    out.append("Size")
    out.append(f"  Characters: {fmt_int(e['characters'])}")
    out.append(f"  Words: {fmt_int(e['words'])}")
    out.append(
        f"  Estimated tokens: {fmt_int(e['est_tokens'])}  "
        f"(about {e['chars_per_token']} characters per token; rough estimate, not real credits or billing)"
    )
    sch = result.get("schedule")
    if sch:
        out.append("")
        out.append("Schedule")
        label = sch.get("cron") or sch.get("input")
        if sch.get("tz"):
            label = f"CRON_TZ={sch['tz']} {label}"
        out.append(f"  {label}")
        if sch.get("parse_error"):
            out.append(f"  Could not parse: {sch['parse_error']}")
        else:
            rpw = sch.get("runs_per_week")
            out.append(f"  Estimated runs per week: {fmt_int(rpw) if rpw is not None else '—'}")
            tpw = sch.get("est_tokens_per_week")
            if tpw is not None:
                out.append(
                    f"  Estimated tokens per week: {fmt_int(tpw)}  "
                    "(brief text × runs; rough estimate, not real credits or billing)"
                )
    out.append("")
    out.append("Flags")
    if not result["flags"]:
        out.append("  None")
    else:
        for f in result["flags"]:
            out.append(f"  [{f['severity']}] {f['message']}")
    out.append("")
    out.append("Suggestions")
    if not result["suggestions"]:
        out.append("  None")
    else:
        for i, s in enumerate(result["suggestions"], 1):
            out.append(f"  {i}. {s['text']}")
    out.append("")
    out.append(f"Verdict: {result['verdict']}")
    return "\n".join(out) + "\n"


def read_input(path: str | None) -> str:
    if path:
        try:
            data = open(path, "rb").read()
        except OSError as e:
            sys.stderr.write(f"brief_checker: cannot read {path}: {e}\n")
            sys.exit(2)
        if len(data) > MAX_BYTES:
            sys.stderr.write(
                f"brief_checker: {path} is {len(data):,} bytes; max is {MAX_BYTES:,}. "
                "Trim the file or pass a shorter excerpt.\n"
            )
            sys.exit(2)
        return data.decode("utf-8", errors="replace")
    if sys.stdin.isatty():
        sys.stderr.write(
            "brief_checker: pass a file path, or pipe a brief on stdin.\n"
            "Try: python3 brief_checker.py --help\n"
        )
        sys.exit(2)
    data = sys.stdin.buffer.read()
    if len(data) > MAX_BYTES:
        sys.stderr.write(f"brief_checker: stdin is over {MAX_BYTES:,} bytes; send a shorter excerpt.\n")
        sys.exit(2)
    return data.decode("utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=(
            "Check a prompt or routine brief for size, padding, and a heavy schedule. "
            "Estimates are about 4 characters per token and are not real credits or billing."
        )
    )
    p.add_argument("path", nargs="?", help="Brief file. Omit to read stdin.")
    p.add_argument(
        "--schedule",
        metavar="CRON",
        help="5-field cron, optionally prefixed with CRON_TZ=Area/City. Also accepts @hourly, @daily, @every 30m.",
    )
    p.add_argument("--json", action="store_true", dest="as_json", help="Print machine-readable JSON.")
    args = p.parse_args(argv)
    text = read_input(args.path)
    result = analyze(text, args.schedule)
    if args.as_json:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(render_human(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
