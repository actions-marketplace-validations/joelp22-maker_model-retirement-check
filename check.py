#!/usr/bin/env python3
"""Fail a build when a model it pins is close to being switched off.

The whole idea: a model ID in a config file is a dependency with an expiry
date, and nothing in the toolchain treats it like one. `pip` will tell you a
package is yanked; nothing tells you `gpt-4o` stops answering on a Thursday in
October. This reads the dates off referencesource.org's AI model retirement
dataset and turns them into an ordinary CI failure, early enough to be a chore
rather than an incident.

Standard library only, Python 3.8+, because it runs on whatever the runner has.

Three things worth knowing about how it decides:

**Substring matches are the trap.** `gpt-4o` is inside `gpt-4o-mini`, and
naive matching would report the wrong retirement for the wrong model. Every
scan matches the longest ID that fits at a position and requires a non-ID
character on both sides, so `gpt-4o-mini` never reads as a pin of `gpt-4o`.

**One ID can have several dates.** The same name is served by more than one
operator (`gpt-4o` at OpenAI and at Azure, on different schedules) and some
operators publish per-version rows against a name you pin unversioned. We do
not pick a winner: every date is reported and the *soonest one still in the
future* is the one that decides the exit code, because that is the first day
something breaks. `--provider` narrows it when you know where you run.

**A date that has already passed is not a warning.** It is reported at the top
as already retired, separately from the countdown, because the failure it
describes is present tense.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request

DATA_URL = "https://referencesource.org/ai-model-deprecation-and-retirement/data.json"
UA = "model-retirement-check/1.0 (+https://referencesource.org)"

# Files a model ID is normally pinned in. Deliberately not "everything": prose
# in a README mentions model names constantly and none of those are pins.
DEFAULT_GLOBS = [
    "**/*.py", "**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx", "**/*.go",
    "**/*.rb", "**/*.rs", "**/*.java", "**/*.cs", "**/*.php",
    "**/*.json", "**/*.yaml", "**/*.yml", "**/*.toml", "**/*.ini",
    "**/*.env", "**/.env.example",
]
SKIP_DIRS = {
    ".git", "node_modules", "vendor", "venv", ".venv", "dist", "build",
    "target", "__pycache__", ".mypy_cache", ".pytest_cache", ".next",
    "site-packages", ".terraform",
}
# A model ID is letters, digits, dots, dashes, underscores and colons (AWS
# Bedrock's `ai21.jamba-1-5-large-v1:0`), so one of those either side of a
# match means it is a fragment of something longer rather than a pin.
MAX_BYTES = 2 * 1024 * 1024        # don't read a lockfile or a bundled blob


def load_dataset(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def parse_date(s):
    """A shutdown date as a date, or None when the source did not state one plainly.

    Providers publish hedged dates on purpose — Anthropic's "Not sooner than
    September 1, 2027" is a promise about a floor, not a scheduled shutdown —
    and a hedge must not become a build failure. Anything that is not exactly
    one calendar date is skipped and reported separately.

    U+2010 and U+2011 are folded to a plain hyphen first: OpenAI's page prints
    `2026-03-26` with a non-breaking hyphen so the date does not wrap, we
    transcribe it as printed, and without this fold seven models are invisible.
    """
    s = str(s or "").strip().replace("\u2010", "-").replace("\u2011", "-")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def index_models(records, providers=None):
    """{model id or id-version: [record, ...]} — the names a repo might pin."""
    idx = {}
    for rec in records:
        mid = (rec.get("model_id") or "").strip()
        if not mid:
            continue
        prov = rec.get("provider") or ""
        if providers and not any(p.lower() in prov.lower() for p in providers):
            continue
        keys = {mid}
        ver = (rec.get("model_version") or "").strip()
        if ver:
            keys.add("{0}-{1}".format(mid, ver))     # gpt-4o-2024-05-13
            keys.add("{0}:{1}".format(mid, ver))
        for k in keys:
            idx.setdefault(k, []).append(rec)
    return idx


def pin_matcher(names):
    """One regex that finds any of `names` where it stands as a whole identifier.

    The lookarounds are the mechanism: a match with an identifier character
    glued to either end is rejected, so `gpt-4o` cannot read out of
    `gpt-4o-mini` or `gpt-4o-2024-05-13` as a bare pin. Longest-match then
    falls out of ordinary backtracking — `gpt-4o` fails its lookahead at that
    position and the engine tries the next alternative.

    The longest-first ordering is therefore belt and braces, not the mechanism.
    Mutation-tested 2026-09-08: reversing it leaves all 25 tests green, while
    deleting the trailing lookahead fails one. Keep the ordering (it costs
    nothing and makes a first-match engine behave the obvious way) but do not
    weaken the lookarounds believing the sort is holding the line.
    """
    if not names:
        return None
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(r"(?<![A-Za-z0-9._:\-])(?:" + alt +
                      r")(?![A-Za-z0-9._:\-])")


def find_pins(text, matcher):
    """Every model name pinned in `text`."""
    return set(matcher.findall(text)) if matcher else set()


def scan_repo(root, globs, names):
    """{model name: [file, ...]} for every name pinned somewhere under root."""
    import fnmatch
    matcher = pin_matcher(names)
    hits = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS
                       and (not d.startswith(".") or d == ".github")]
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root)
            if not any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(fn, g.split("/")[-1])
                       for g in globs):
                continue
            try:
                if os.path.getsize(path) > MAX_BYTES:
                    continue
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            for name in find_pins(text, matcher):
                hits.setdefault(name, []).append(rel)
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=60,
                    help="fail when a pinned model retires within this many days")
    ap.add_argument("--models", default="",
                    help="comma/newline separated model IDs; skips the repo scan")
    ap.add_argument("--path", default=".", help="repo root to scan")
    ap.add_argument("--glob", default="",
                    help="comma separated globs to scan instead of the defaults")
    ap.add_argument("--provider", default="",
                    help="comma separated provider substrings to limit dates to")
    ap.add_argument("--data-url", default=DATA_URL)
    ap.add_argument("--on-error", choices=["warn", "fail"], default="warn",
                    help="what to do when the dataset cannot be fetched")
    ap.add_argument("--today", default="", help="override today's date (testing)")
    args = ap.parse_args(argv)

    today = parse_date(args.today) or datetime.date.today()
    providers = [p.strip() for p in args.provider.split(",") if p.strip()]

    try:
        data = load_dataset(args.data_url)
    except (urllib.error.URLError, ValueError, OSError) as e:
        # A flaky network is not a retiring model. Failing the build here would
        # teach people to delete the step, which costs more than it saves.
        msg = "could not read {0}: {1}".format(args.data_url, e)
        print("::{0}::model-retirement-check {1}".format(
            "error" if args.on_error == "fail" else "warning", msg))
        return 1 if args.on_error == "fail" else 0

    records = data.get("records") or []
    idx = index_models(records, providers or None)
    print("model-retirement-check — {0} records, dataset last verified {1}".format(
        len(records), data.get("last_verified") or "?"))

    if args.models.strip():
        wanted = [m.strip() for m in re.split(r"[,\n]", args.models) if m.strip()]
        hits = dict((m, ["(--models input)"]) for m in wanted)
    else:
        globs = ([g.strip() for g in args.glob.split(",") if g.strip()]
                 or DEFAULT_GLOBS)
        hits = scan_repo(args.path, globs, set(idx))
        print("scanned {0} for {1} known model IDs".format(args.path, len(idx)))

    if not hits:
        print("no pinned model IDs from the dataset found. Nothing to check.")
        return 0

    retired, soon, later, undated, unknown = [], [], [], [], []
    for name in sorted(hits):
        recs = idx.get(name)
        if not recs:
            unknown.append(name)
            continue
        dated = []
        for rec in recs:
            d = parse_date(rec.get("shutdown_date"))
            if d:
                dated.append((d, rec))
            else:
                undated.append((name, rec))
        if not dated:
            continue
        past = [x for x in dated if x[0] <= today]
        # key= matters: two operators can publish the SAME date for one ID,
        # and a bare sort then falls through to comparing the dicts.
        future = sorted([x for x in dated if x[0] > today], key=lambda x: x[0])
        if past:
            retired.append((name, sorted(past, key=lambda x: x[0])[0],
                            dated, hits[name]))
        elif future:
            d, rec = future[0]
            bucket = soon if (d - today).days <= args.days else later
            bucket.append((name, (d, rec), dated, hits[name]))

    def show(rows):
        for name, (d, rec), dated, files in rows:
            days = (d - today).days
            print("  {0:<34} {1}  {2}  [{3}]".format(
                name, d.isoformat(),
                "{0} days ago".format(-days) if days < 0
                else "in {0} days".format(days),
                rec.get("provider") or "?"))
            print("      {0}".format(rec.get("url") or ""))
            if len(dated) > 1:
                for dd, rr in sorted(dated, key=lambda x: x[0]):
                    if rr is not rec:
                        print("      also: {0} — {1}".format(
                            dd.isoformat(), rr.get("provider") or "?"))
            print("      pinned in: {0}".format(", ".join(sorted(set(files))[:6])))

    if retired:
        print("\nALREADY RETIRED ({0}):".format(len(retired)))
        show(retired)
    if soon:
        print("\nRETIRING WITHIN {0} DAYS ({1}):".format(args.days, len(soon)))
        show(soon)
    if later:
        print("\nDated, but further out than {0} days ({1}):".format(
            args.days, len(later)))
        for name, (d, rec), _dated, _f in later:
            print("  {0:<34} {1}  [{2}]".format(
                name, d.isoformat(), rec.get("provider") or "?"))
    if undated:
        print("\nNo plain shutdown date published ({0}) — the provider hedged or "
              "has not said:".format(len(undated)))
        for name, rec in undated[:20]:
            print("  {0:<34} {1!r}".format(name, rec.get("shutdown_date")))
    if unknown:
        print("\nAsked about, not in the dataset ({0}): {1}".format(
            len(unknown), ", ".join(unknown[:20])))

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write("### model-retirement-check\n\n"
                         "{0} already retired, {1} retiring within {2} days, "
                         "{3} dated further out.\n\n"
                         "Dates from [referencesource.org]({4}), last verified {5}.\n"
                         .format(len(retired), len(soon), args.days, len(later),
                                 data.get("url") or DATA_URL,
                                 data.get("last_verified") or "?"))
        except OSError:
            pass

    if retired or soon:
        print("\n::error::{0} pinned model(s) retired or retiring within {1} days"
              .format(len(retired) + len(soon), args.days))
        return 1
    print("\nOK — nothing pinned here retires within {0} days.".format(args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
