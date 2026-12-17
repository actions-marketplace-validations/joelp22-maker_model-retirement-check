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

**Every operator spells its dates differently, and the dataset keeps the
spelling.** That is deliberate — the value on our page is the value on theirs,
so a reader can check it — and it means this has to read `2026-10-01`,
`October 23, 2026`, `Jan 20, 2027`, `April 4th, 2026` and `04/14/25`. It also
means three outcomes have to stay apart: a date, a date the provider hedged
("Not sooner than September 1, 2027" is a floor, not a schedule, and must never
fail a build), and a form this code cannot read — which is a defect here and is
reported as one. See `read_date`.

**Every date that decides the build is asked for twice.** The dataset is one
download, and a download can be a mirror, a cache or a minute old. So before a
date turns a build red, or is trusted to keep it green, the live record is
asked whether it still states that date (`/api/check`, one small request per
date, at most twenty a run). The answer carries the provider's own page and
the sentence the date was read from, and both are printed under the row. If
the live record no longer states the date, the row is reported and NOT
counted: failing somebody's build on a date we have since corrected is the
one mistake this tool cannot afford. If the live check cannot be reached, the
downloaded date stands and the run says so. See `confirm_live`.

**What a run sends, all of it:** two kinds of request to referencesource.org,
the dataset download and those confirmations. Each carries a user agent naming
this Action and its version and, on GitHub Actions, a four-character `caller`
bucket. The bucket is the first 16 bits of a hash of the repository's numeric
id: 65,536 possible values, so every value is shared by thousands of repositories
and none of them can be worked back to one. It exists so that
"how many different repositories use this" has an answer. No repository name,
file path, model list or token is sent, and `--caller-id off` drops the
bucket. See `user_agent`.
"""

import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

DATASET = "ai-model-deprecation-and-retirement"
ORIGIN = "https://referencesource.org"
DATA_URL = "https://referencesource.org/" + DATASET + "/data.json"
CHECK_URL = "https://referencesource.org/api/check"
REPO_URL = "https://github.com/joelp22-maker/model-retirement-check"
NAME = "model-retirement-check"


def _version():
    """The release this file belongs to, from the VERSION file beside it.

    One place, because two would drift: the publisher tags the repository from
    that file and the user agent is read from it here."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "VERSION"), encoding="utf-8") as fh:
            v = fh.read().strip()
    except OSError:
        v = ""
    return v if re.match(r"^\d+\.\d+\.\d+$", v) else "0.0.0"


VERSION = _version()

# How many dates one run confirms against the live record. A repository that
# holds a model catalogue as data can pin hundreds of IDs, and a CI step that
# makes hundreds of requests is a bad neighbour and a slow build. The rows
# that decide the exit code are asked first, so the cap only ever leaves out
# dates that are comfortably far away.
MAX_CONFIRM = 20
CONFIRM_TIMEOUT = 10

# What the live record said about a date this run downloaded.
CONFIRMED = "confirmed"    # the live record states this date
CHANGED = "changed"        # the live record states something else, or is gone
UNCHECKED = "unchecked"    # nobody could be asked; the downloaded date stands


def caller_bucket(env=None):
    """Four hex characters that stand for "one repository", and for no repository.

    The first 16 bits of SHA-256 over the repository's numeric id. 65,536
    values across every repository on GitHub means each value is shared by
    thousands of them, so the bucket cannot be worked back to a
    repository even by somebody who hashes every id there is. That is the
    point of cutting it this short: a longer hash would be an identifier with
    extra steps. What it can do is tell five callers from one, which is the
    only question it is here to answer.

    Empty outside GitHub Actions, where there is no repository id to hash."""
    env = os.environ if env is None else env
    rid = str(env.get("GITHUB_REPOSITORY_ID") or "").strip()
    if not rid:
        return ""
    return hashlib.sha256((NAME + ":" + rid).encode("utf-8")).hexdigest()[:4]


def user_agent(caller_id="auto", env=None):
    """The name every request from this run carries.

    `model-retirement-check/<version> (+<this repository>; caller=<bucket>)`.
    The bucket is left off when `caller_id` is "off" and when there is no
    repository id.

    This Action's own repository runs it on every push to test it, and those
    runs are not anybody using it. Its workflow sets
    MODEL_RETIREMENT_CHECK_SELFTEST, and a run that carries it says so in its
    name instead of passing as a caller."""
    env = os.environ if env is None else env
    if str(env.get("MODEL_RETIREMENT_CHECK_SELFTEST") or "").strip():
        return "referencesource-action-selftest/{0} (+{1})".format(VERSION, REPO_URL)
    bucket = caller_bucket(env) if caller_id != "off" else ""
    return "{0}/{1} (+{2}{3})".format(
        NAME, VERSION, REPO_URL, "; caller=" + bucket if bucket else "")


UA = user_agent()

# The files an AI agent is told to follow. A model ID written here is read by
# a coding agent as the model to use, so it is a pin in everything but file
# extension — and until 1.3.0 this check could not see one. Named one by one
# rather than as `**/*.md`, because prose in a README mentions model names
# constantly and none of those are pins. Counts of files carrying one retired
# Claude ID on 17 December 2026, from GitHub's code search: SKILL.md 2,214,
# CLAUDE.md 665, AGENTS.md 392, Cursor `.mdc` rules 74,
# copilot-instructions.md 51, .cursorrules 41.
INSTRUCTION_GLOBS = [
    "**/SKILL.md", "**/AGENTS.md", "**/AGENT.md", "**/CLAUDE.md",
    "**/GEMINI.md", "**/*.mdc", "**/.cursorrules", "**/.clinerules",
    "**/.windsurfrules", "**/copilot-instructions.md",
]
# A dot directory is skipped by default (it is somebody's cache or tooling),
# but the skills and rules an agent reads live in exactly such a directory:
# `.claude/skills/<name>/SKILL.md`, `.agents/skills/`, `.cursor/rules/*.mdc`.
# Skipping them is why 1.2.1 found nothing even when handed `--glob "**/*.md"`.
DOT_DIRS_READ = {
    ".github", ".claude", ".agents", ".cursor", ".gemini", ".codex",
    ".opencode", ".windsurf", ".clinerules", ".kilocode", ".roo",
}
# Files a model ID is normally pinned in. Deliberately not "everything": prose
# in a README mentions model names constantly and none of those are pins.
DEFAULT_GLOBS = [
    "**/*.py", "**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx", "**/*.go",
    "**/*.rb", "**/*.rs", "**/*.java", "**/*.cs", "**/*.php",
    "**/*.json", "**/*.yaml", "**/*.yml", "**/*.toml", "**/*.ini",
    "**/*.env", "**/.env.example",
] + INSTRUCTION_GLOBS
SKIP_DIRS = {
    ".git", "node_modules", "vendor", "venv", ".venv", "dist", "build",
    "target", "__pycache__", ".mypy_cache", ".pytest_cache", ".next",
    "site-packages", ".terraform",
}
# A model ID is letters, digits, dots, dashes, underscores and colons (AWS
# Bedrock's `ai21.jamba-1-5-large-v1:0`), so one of those either side of a
# match means it is a fragment of something longer rather than a pin.
MAX_BYTES = 2 * 1024 * 1024        # don't read a lockfile or a bundled blob


def _open(req, timeout):
    """The one place this file touches the network, so a test can stand in it."""
    return urllib.request.urlopen(req, timeout=timeout)


def load_dataset(url, timeout=30, ua=None):
    req = urllib.request.Request(url, headers={"User-Agent": ua or UA,
                                               "Accept": "application/json"})
    with _open(req, timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def confirm_live(rec, check_url, ua=None, timeout=CONFIRM_TIMEOUT):
    """Ask the live record whether it still states this record's shutdown date.

    Returns (status, info). status is CONFIRMED, CHANGED or UNCHECKED; info is
    a dict with whatever the answer carried: `source` and `quote` (the
    provider's page and the sentence the date was read from), `in_quote`
    (whether the date as written is inside that sentence), `live` (what the
    live record states, when it is not what was asked) and `why` (one line,
    when nothing could be confirmed).

    The claim sent is the record's own `shutdown_date`, character for
    character as downloaded, against the record's own id. So the only ways to
    get anything but an agreement are the ones worth knowing about: the
    download was stale, or the record was corrected or withdrawn in between.

    Three answers are an agreement or the lack of one, and everything else is
    silence. A timeout, a 500, a page of HTML where JSON should be: none of
    those says anything about a model, so none of them may change a verdict.

    A live record that states the SAME DAY in different words is an
    agreement. The dataset keeps each provider's spelling, and a provider that
    reformats `2026-10-01` as `October 1, 2026` has not moved a retirement."""
    rid = str(rec.get("id") or "").strip()
    claim = str(rec.get("shutdown_date") or "").strip()
    if not rid or not claim:
        return UNCHECKED, {"why": "the downloaded record carries no id to ask about"}
    url = check_url + ("&" if "?" in check_url else "?") + urllib.parse.urlencode(
        {"dataset": DATASET, "id": rid, "field": "shutdown_date", "claim": claim})
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua or UA,
                                                   "Accept": "application/json"})
        with _open(req, timeout) as r:
            p = json.loads(r.read().decode("utf-8"))
        if not isinstance(p, dict):
            raise ValueError("the answer was not a JSON object")
    except (urllib.error.URLError, ValueError, OSError) as e:
        if hasattr(e, "close"):
            e.close()              # an HTTP error holds its response open
        return UNCHECKED, {"why": "the live check did not answer ({0})".format(
            str(e)[:120]), "unreachable": True}

    live_rec = p.get("record") if isinstance(p.get("record"), dict) else {}
    info = {"source": live_rec.get("source") or "",
            "quote": live_rec.get("source_quote") or "",
            "in_quote": p.get("in_source_quote") is True}
    verdict = p.get("verdict")
    if verdict == "matches_record":
        return CONFIRMED, info
    stored = p.get("stored_values") if isinstance(p.get("stored_values"), dict) else {}
    live = stored.get("shutdown_date")
    if verdict in ("differs", "matches_quote"):
        mine = read_date(claim, rec.get("source"))
        theirs = read_date(live, live_rec.get("source") or rec.get("source"))
        if mine[1] == DATED and theirs[1] == DATED and mine[0] == theirs[0]:
            return CONFIRMED, info
        info["live"] = live
        return CHANGED, info
    if verdict == "not_found":
        info["live"] = None
        info["why"] = "the live site no longer holds this record"
        return CHANGED, info
    return UNCHECKED, {"why": "the live check could not answer ({0})".format(
        str(p.get("error") or p.get("detail") or verdict or "no verdict")[:120])}


def one_line(text, limit=300):
    """A quote on one line of a build log: whitespace collapsed, a long one cut and marked."""
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[:limit].rstrip() + " ...(cut)"


MONTHS = {}
for _i, _name in enumerate(["january", "february", "march", "april", "may",
                            "june", "july", "august", "september", "october",
                            "november", "december"], 1):
    MONTHS[_name] = _i
    MONTHS[_name[:3]] = _i
MONTHS["sept"] = 9

# Two spellings of a date carry their own field order and cannot be misread:
# `2026-10-01`, and any month written as a word. Both are accepted from any
# page, because there is no locale in which they mean something else.
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_NAMED = re.compile(
    r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) +
    r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)
# The same, day first: IBM prints `8 August 2026`. A month written as a word
# still says which number is the day, so this too is read from any page. It
# was not read at all until 1.1.0, and all 19 of IBM watsonx.ai's dated models
# were being reported as "a date this check could not read".
_NAMED_DMY = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" +
    "|".join(sorted(MONTHS, key=len, reverse=True)) +
    r")\.?,?\s+(\d{4})\b", re.I)

# `04/14/25` does not. It is April 14th to an American page and nothing at all
# to a European one, and guessing wrong fails somebody's build on the wrong
# day — so the order is not inferred per value, it is stated per page, and
# only pages listed here have their numeric dates read at all. A page that
# starts printing them and is not on this list is reported as unreadable,
# loudly, rather than guessed.
#
# Both entries were established against the pages themselves on 2026-09-09,
# not from the convenient accident that a day number happens to exceed 12:
#
#   console.groq.com — every deprecation table sits under a prose heading that
#   states the same date in words. 35 of the 37 numeric dates on the page match
#   their heading exactly under M/D/YY ("03/05/26" under "March 5, 2026",
#   "10/02/25" under "October 2, 2025", "06/06/25" under "June 6, 2025"). The
#   two that differ are the one section whose heading is an announcement date
#   (October 18, 2024) above a table of October 28th shutdowns — a different
#   day, still month-first.
#
#   docs.mistral.ai — no date is written in words anywhere on the page, but
#   every row prints a deprecation date and a retirement date. Read M/D/Y, all
#   43 rows are real calendar dates and no model retires before it is
#   deprecated. Read D/M/Y, 42 of the 43 contain a month like 22 or 31.
#
#   docs.sambanova.ai — read 2026-11-16. Every table of numeric dates sits
#   under a heading that gives the same day in words, and the ambiguous ones
#   are covered: `6/9/2026` under "June 9, 2026", `3/9/2026` under "March 9,
#   2026", `4/6/2026` under "April 6, 2026", `10/1/2026` under "October 1,
#   2026". Of the 16 SambaNova dates in the dataset that day, 10 (`4/14/2025`,
#   `6/25/2025`, `5/18/2026`, `6/19/2025`) cannot be day-first at all.
#
# A two-digit year means 20YY. Groq is the only page that prints one.
NUMERIC_DATE_ORDER = {
    "console.groq.com": "MDY",
    "docs.mistral.ai": "MDY",
    "docs.sambanova.ai": "MDY",
}
_NUMERIC = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b")

# What a shutdown_date turned out to be.
DATED = "dated"            # one plain calendar date, and we read it
HEDGED = "hedged"          # a date the provider qualified: not a commitment
UNSTATED = "unstated"      # the provider says there is no date yet
UNREADABLE = "unreadable"  # a form this code does not know. Our bug, not theirs


def read_date(value, source=""):
    """(date, status) for a published shutdown date. status is one of the four above.

    The dataset transcribes each provider's own printed form on purpose — the
    value on the page is what a reader can check — so this has to cope with
    `2026-10-01`, `October 23, 2026`, `Jan 20, 2027`, `April 4th, 2026` and
    `04/14/25`, which are the five spellings eleven lifecycle pages use between
    them.

    Two distinctions matter more than the parsing:

    **A hedge is not a date and must never fail a build.** Anthropic's "Not
    sooner than September 1, 2027" is a promise about a floor and Google's
    "May 28, 2027 or later" is the same shape. Both are found here, and both
    are refused: if anything with a letter or a digit in it survives outside
    the date, the provider qualified the date and we do not get to drop the
    qualifier. So is "No shutdown date announced", which is a provider saying
    so plainly.

    **A form we cannot read is not a hedge.** Treating the two as one thing is
    the bug this function exists to fix: it reported "the provider hedged or
    has not said" for 253 of 494 live records that carried a plain date,
    which made an eight-operator checker into an Azure-and-half-of-OpenAI one
    and did it silently. Anything unrecognised now comes back as UNREADABLE and
    is printed as a defect here, so the next page that changes its format is
    visible instead of quiet.

    U+2010 and U+2011 fold to a plain hyphen first: OpenAI prints `2026-03-26`
    with a non-breaking hyphen so the date does not wrap, we transcribe it as
    printed, and without the fold seven models are invisible.
    """
    s = str(value or "").replace("\u2010", "-").replace("\u2011", "-").strip()
    if not s:
        return None, UNSTATED

    order = NUMERIC_DATE_ORDER.get(_host(source))
    for rx in (_ISO, _NAMED, _NAMED_DMY, _NUMERIC if order else None):
        if rx is None:
            continue
        m = rx.search(s)
        if not m:
            continue
        d = _to_date(m, rx, order)
        if d is None:
            continue
        rest = s[:m.start()] + s[m.end():]
        # Any surviving word or number is a qualifier we are not entitled to
        # drop — "Not sooner than", "or later". Stray punctuation is not.
        if any(c.isalnum() for c in rest):
            return None, HEDGED
        return d, DATED

    # "No shutdown date announced" is the provider answering the question.
    # `5/31/2026` from a page with no stated order is us failing to read it.
    return None, UNSTATED if not any(c.isdigit() for c in s) else UNREADABLE


def _host(url):
    try:
        return urllib.parse.urlparse(str(url or "")).netloc.lower()
    except ValueError:
        return ""


def _to_date(m, rx, order):
    try:
        if rx is _ISO:
            y, mo, da = (int(g) for g in m.groups())
        elif rx is _NAMED:
            mo, da, y = MONTHS[m.group(1).lower()], int(m.group(2)), int(m.group(3))
        elif rx is _NAMED_DMY:
            da, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
        else:
            a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            mo, da = (a, b) if order == "MDY" else (b, a)
            if y < 100:
                y += 2000
        return datetime.date(y, mo, da)
    except (ValueError, KeyError):
        # An impossible date is not a date. A page that starts printing 22/05
        # where it printed 05/22 lands here and is reported, not guessed.
        return None


def model_home(model_id):
    """The one address that answers for an id, with today's date.

    Served by a function, so the whole id goes in one path segment
    percent-encoded -- which is what makes the slashes in
    `meta-llama/Llama-3.3-70B-Instruct`, the colon in a Bedrock id and the `@`
    in a Vertex id work.
    """
    return "{0}/models/{1}/".format(
        ORIGIN, urllib.parse.quote(str(model_id or ""), safe=""))


_CELL_SPLIT = re.compile(r"(?<!\\)\|")


def row_ids(quote, model_id, replacement=""):
    """The other ids the provider's own row names for *this* model.

    OpenAI's deprecations table puts the bare id and the dated id in one cell:
    `| **Dec 11, 2026** | `gpt-5`, `gpt-5-2025-08-07` | Deprecated | ... |`.
    The dataset files that row under the dated id, so without this a workflow
    pinning `gpt-5` -- the id almost everybody writes -- saw no OpenAI record
    and passed five days before OpenAI switched it off.

    Only ids in the *same cell* as this record's own id count: the replacement
    model sits in its own column and is a different model with a different
    fate. A quote that is prose rather than a table row gives nothing, because
    there is no cell to bound the claim with.

    The same rule, worded the same way, is in the registry behind
    referencesource.org/models/ and in both model-pin-check packages; the
    studio's gate is ops/model-row-ids-selftest.py.
    """
    q = quote or ""
    if "|" not in q or not model_id:
        return []
    for cell in _CELL_SPLIT.split(q.strip().strip("|")):
        ids = re.findall(r"`([^`]+)`", cell)
        if model_id not in ids:
            continue
        rep = (replacement or "").strip()
        return [i for i in dict.fromkeys(ids) if i != model_id and i != rep]
    return []


FOLDED_WHY = ("this is the second provider's date on a record that holds two "
              "providers' rows, and the live check answers for the first")


def unfold(records, today):
    """Give a second provider's coming date on a folded record a record of its
    own.

    When two providers publish a row for the same model id and neither prints
    a version, the dataset files them as ONE record: the first provider's
    values lead and the other's sit under `disagreements`, with the source and
    the sentence. `gpt-4.1-mini` is the case that mattered: Microsoft's Azure
    row (14 April 2027) leads and OpenAI's own (14 January 2027) is the
    disagreement, so up to 1.2.0 a workflow calling OpenAI's API with
    `gpt-4.1-mini` was told April and passed. A date is a date on one
    platform; this reads the other one too.

    ONLY A DATE STILL TO COME is read this way. Measured on the dataset of 7
    Dec 2026: 178 second-provider dates on folded records, 123 of them already
    past. Reading those would call `claude-opus-4-6` ALREADY RETIRED on the
    strength of GitHub Copilot's row and turn red every build that pins it on
    Anthropic's API; 21 ids would flip that way. A past date on a second
    platform is still not read, as before, and the CHANGELOG says so. Nor is a
    second date on a record whose first provider gave no plain date (11 ids):
    that id passed before and still does.

    The second record carries the second source's date, sentence and page.
    Its provider is the one every other record from that page carries, or the
    page's host when no other record cites it. It is marked `_folded`, and the
    live check is not asked about it: that check answers for a record id, and
    this id's answer is the first provider's.
    """
    by_source = {}
    for r in records:
        src, prov = r.get("source") or "", r.get("provider") or ""
        if src and prov:
            c = by_source.setdefault(src, {})
            c[prov] = c.get(prov, 0) + 1
    out = []
    for r in records:
        out.append(r)
        lead = (str(r.get("shutdown_date") or "").strip(), r.get("source") or "")
        # A lead record whose provider hedged ("Not sooner than ...") is left
        # as it is: giving it another platform's date would be a new kind of
        # alarm, where swapping one platform's date for an earlier one is not.
        if read_date(lead[0], lead[1])[1] != DATED:
            continue
        for dis in r.get("disagreements") or []:
            if dis.get("field") != "shutdown_date":
                continue
            for v in dis.get("versions") or []:
                val, src = str(v.get("value") or "").strip(), v.get("source") or ""
                if not val or not src or src == lead[1]:
                    continue
                d, status = read_date(val, src)
                if status != DATED or d <= today:
                    continue
                provs = by_source.get(src) or {}
                also = dict((a.get("field"), a.get("value"))
                            for a in r.get("also_reported") or []
                            if a.get("source") == src)
                out.append({
                    "model_id": r.get("model_id"),
                    "provider": (max(provs, key=provs.get) if provs
                                 else _host(src) or "?"),
                    "shutdown_date": val,
                    "replacement_model": also.get("replacement_model") or "",
                    "id": r.get("id"),
                    "url": r.get("url"),
                    "source": src,
                    "source_quote": v.get("source_quote") or "",
                    "_folded": True,
                })
    return out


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
        # Every other id the provider's own row names for this same model.
        keys.update(row_ids(rec.get("source_quote"), mid,
                            rec.get("replacement_model")))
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

    One exception to the trailing class, added in 1.3.0 for the agent
    instruction files: a full stop at the end of a sentence. `use gpt-4-turbo.`
    is a pin and every release up to 1.2.1 missed it, because a following `.`
    was read as the start of a longer identifier. A dot now blocks a match only
    where an identifier character follows it, so `gpt-4o.json` and
    `openai.gpt-4o` are still not pins while the sentence is. Prose is where
    this matters, but the rule is the same everywhere: no file format holds a
    model id ending in a dot.
    """
    if not names:
        return None
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(r"(?<![A-Za-z0-9._:\-])(?:" + alt +
                      r")(?![A-Za-z0-9_:\-])(?!\.[A-Za-z0-9_:\-])")


def find_pins(text, matcher):
    """Every model name pinned in `text`."""
    return set(matcher.findall(text)) if matcher else set()


def _glob_hit(rel, fn, g):
    """Does one `--glob` value select the file at `rel` (basename `fn`)?

    Three cases, because `fnmatch` has no notion of a path separator and so
    gets two of them wrong on its own.

    `**/` means *zero or more* directories, which is why every entry in
    `DEFAULT_GLOBS` is written `**/*.py`. `fnmatch` reads `**` as plain `*`
    and still insists on the literal `/`, so `**/*.py` would miss `app.py` in
    the repo root — the commonest file in the commonest repo. Strip the prefix
    and test again to let the "zero" case through.

    A glob naming a directory is a path and only the path test may answer for
    it. This is the one that shipped broken: the previous code fell back to
    `fnmatch(basename, g.split("/")[-1])`, and `examples/**` reduced to its
    last segment is `**`, which matches every basename in the repo. The
    narrowing was silently a no-op, so `--glob` scanned everything. That is
    why this Action's own `self` CI job has failed on every push since
    2026-09-08, reporting pins in `README.md` and `check.py` while asking for
    `examples/**`.

    A glob with no `/` at all keeps the basename fallback, and that is the
    only thing the fallback was ever needed for: `--glob config.yaml` has no
    wildcard, so the path test cannot reach `deploy/config.yaml`.
    """
    if g.startswith("**/"):
        return fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(rel, g[3:])
    if "/" in g:
        return fnmatch.fnmatch(rel, g)
    return fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(fn, g)


def regions_of(rec):
    """The regions a record's date is published for, as the record wrote them.

    Empty for every record that is not region-scoped, which is most of them:
    only AWS Bedrock's legacy table files a shutdown against named regions.
    """
    return str(rec.get("regions") or "").strip()


def region_list(rec):
    return [r.strip().lower() for r in re.split(r"[,;]", regions_of(rec))
            if r.strip()]


def provider_label(rec):
    """`AWS Bedrock` or `AWS Bedrock, 3 named regions` — the column header."""
    p = rec.get("provider") or "?"
    n = len(region_list(rec))
    return "{0}, {1} named region{2}".format(p, n, "" if n == 1 else "s") if n else p


def is_instruction_file(rel, fn):
    """Is this one of the files an AI agent is told to follow?

    A model ID in one of these is not always a pin: it can be an example, the
    "before" half of a migration note, or output a tool printed. So the run
    prints the line itself for these files and lets the maintainer judge.
    """
    return any(_glob_hit(rel, fn, g) for g in INSTRUCTION_GLOBS)


def instruction_lines(text, name, limit=3):
    """The lines of an instruction file where `name` is written, as (no, text)."""
    matcher = pin_matcher({name})
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if matcher.search(line):
            out.append((n, line.strip()))
            if len(out) >= limit:
                break
    return out


def scan_repo(root, globs, names, lines_out=None):
    """{model name: [file, ...]} for every name pinned somewhere under root.

    `lines_out`, when given, is filled with
    {model name: [(file, line number, the line), ...]} for the agent
    instruction files only, so the run can print what the file actually says.
    """
    matcher = pin_matcher(names)
    hits = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS
                       and (not d.startswith(".") or d in DOT_DIRS_READ)]
        for fn in filenames:
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root)
            if not any(_glob_hit(rel, fn, g) for g in globs):
                continue
            try:
                if os.path.getsize(path) > MAX_BYTES:
                    continue
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            found = find_pins(text, matcher)
            for name in found:
                hits.setdefault(name, []).append(rel)
            if lines_out is not None and found and is_instruction_file(rel, fn):
                for name in found:
                    for n, line in instruction_lines(text, name):
                        lines_out.setdefault(name, []).append((rel, n, line))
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
    ap.add_argument("--regions", default="",
                    help="comma separated cloud regions you deploy in; a date "
                         "published for named regions only is then read for "
                         "yours alone")
    ap.add_argument("--data-url", default=DATA_URL)
    ap.add_argument("--on-error", choices=["warn", "fail"], default="warn",
                    help="what to do when the dataset cannot be fetched")
    ap.add_argument("--check-url", default=CHECK_URL,
                    help="where each deciding date is confirmed against the "
                         "live record; 'off' skips the confirmation")
    ap.add_argument("--caller-id", default="auto",
                    help="'auto' adds a four-character bucket of the repository "
                         "id to the user agent; 'off' sends none")
    ap.add_argument("--today", default="", help="override today's date (testing)")
    args = ap.parse_args(argv)

    today = read_date(args.today)[0] or datetime.date.today()
    providers = [p.strip() for p in args.provider.split(",") if p.strip()]
    my_regions = set(r.strip().lower() for r in args.regions.split(",")
                     if r.strip())
    caller_id = "off" if args.caller_id.strip().lower() in (
        "off", "none", "false", "no", "0") else "auto"
    ua = user_agent(caller_id)
    check_url = args.check_url.strip()
    if check_url.lower() in ("", "off", "none", "false", "no", "0"):
        check_url = ""

    # Said before the first request and on every path out of this function:
    # a run that finds nothing to check, or cannot read the dataset, has
    # still sent this name, and the person reading the log is owed it.
    print("this run names itself to referencesource.org as: {0}".format(ua))
    if "caller=" in ua:
        print("  (caller is a 1-in-65,536 bucket shared by thousands of "
              "repositories, not yours by name; `caller-id: off` drops it)")

    try:
        data = load_dataset(args.data_url, ua=ua)
    except (urllib.error.URLError, ValueError, OSError) as e:
        # A flaky network is not a retiring model. Failing the build here would
        # teach people to delete the step, which costs more than it saves.
        msg = "could not read {0}: {1}".format(args.data_url, e)
        print("::{0}::model-retirement-check {1}".format(
            "error" if args.on_error == "fail" else "warning", msg))
        return 1 if args.on_error == "fail" else 0

    filed = data.get("records") or []
    records = unfold(filed, today)
    idx = index_models(records, providers or None)
    print("model-retirement-check — {0} records, dataset last verified {1}".format(
        len(filed), data.get("last_verified") or "?"))
    # The dataset carries its own use-by date and every page of it shows a
    # banner once that has passed. A build log is a page too.
    stale = read_date(data.get("stale_after"))[0]
    past_use_by = bool(stale and stale < today)
    if past_use_by:
        print("note: this dataset says it is stale after {0}, and that has "
              "passed. Its dates were last re-read against the providers' "
              "pages on {1}; a date announced since may be missing.".format(
                  stale.isoformat(), data.get("last_verified") or "?"))

    said_in = {}
    if args.models.strip():
        wanted = [m.strip() for m in re.split(r"[,\n]", args.models) if m.strip()]
        hits = dict((m, ["(--models input)"]) for m in wanted)
    else:
        globs = ([g.strip() for g in args.glob.split(",") if g.strip()]
                 or DEFAULT_GLOBS)
        hits = scan_repo(args.path, globs, set(idx), lines_out=said_in)
        print("scanned {0} for {1} known model IDs".format(args.path, len(idx)))

    if not hits:
        print("no pinned model IDs from the dataset found. Nothing to check.")
        return 0

    retired, soon, later, undated, unreadable, unknown = [], [], [], [], [], []
    elsewhere = []
    for name in sorted(hits):
        recs = idx.get(name)
        if not recs:
            unknown.append(name)
            continue
        dated = []
        for rec in recs:
            # A date published for named regions only, when the run has been
            # told which regions this repository deploys in, decides nothing
            # for the others. Without `--regions` every such date still counts
            # and is printed with its regions, because a run that is not told
            # cannot know.
            if my_regions and region_list(rec) and not (
                    set(region_list(rec)) & my_regions):
                elsewhere.append((name, rec))
                continue
            d, status = read_date(rec.get("shutdown_date"), rec.get("source"))
            if status == DATED:
                dated.append((d, rec))
            elif status == UNREADABLE:
                unreadable.append((name, rec))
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

    # ---- ask the live record about every date that decides this run ----
    #
    # Order is the point of the cap: the dates that turn the build red first,
    # then the ones inside the window, then the ones being trusted to be far
    # away. One record can decide for two names (`gpt-4o` and
    # `gpt-4o-2024-05-13` are the same row), so answers are kept by record and
    # a record is asked about once. After the first request that gets no
    # answer at all, nothing more is asked: twenty timeouts in a row is three
    # minutes of somebody's build spent learning what the first one said.
    live, asked, gave_up = {}, 0, ""
    if check_url:
        for rows in (retired, soon, later):
            for _name, (_d, rec), _dated, _files in rows:
                key = id(rec)
                if key in live:
                    continue
                if rec.get("_folded"):
                    live[key] = (UNCHECKED, {"why": FOLDED_WHY})
                elif gave_up:
                    live[key] = (UNCHECKED, {"why": gave_up})
                elif asked >= MAX_CONFIRM:
                    live[key] = (UNCHECKED, {"why": "this run confirms the first "
                                             "{0} dates and this was not one of "
                                             "them".format(MAX_CONFIRM)})
                else:
                    asked += 1
                    live[key] = confirm_live(rec, check_url, ua)
                    if live[key][1].get("unreachable"):
                        gave_up = ("the live check stopped answering earlier in "
                                   "this run, so this date was not asked about")

    def status_of(rec):
        return live.get(id(rec), (None, {}))

    # A row whose date the live record no longer states is taken out of
    # whichever list it was in. It is printed under its own heading and it
    # decides nothing.
    changed = []
    for rows in (retired, soon, later):
        for row in list(rows):
            if status_of(row[1][1])[0] == CHANGED:
                rows.remove(row)
                changed.append(row)
    confirmed = sum(1 for st, _i in live.values() if st == CONFIRMED)

    def evidence(rec):
        """The provider's page, its sentence, and what the live record said."""
        st, info = status_of(rec)
        source = info.get("source") or rec.get("source") or ""
        quote = info.get("quote") or rec.get("source_quote") or ""
        if source:
            print("      provider's page: {0}".format(source))
        if quote:
            print("      it says: \"{0}\"".format(one_line(quote)))
        if st == CONFIRMED:
            print("      live record: confirmed just now{0}".format(
                "" if info.get("in_quote") else
                " (the date is spelled differently in the sentence above)"))
        elif st == UNCHECKED:
            print("      live record: not confirmed, {0}; this date is from the "
                  "downloaded dataset".format(info.get("why") or "no answer"))

    def show(rows):
        for name, (d, rec), dated, files in rows:
            days = (d - today).days
            print("  {0:<34} {1}  {2}  [{3}]".format(
                name, d.isoformat(),
                "{0} days ago".format(-days) if days < 0
                else "in {0} days".format(days),
                provider_label(rec)))
            print("      {0}".format(rec.get("url") or ""))
            # A shutdown that applies to named regions only is not a shutdown
            # everywhere, and until 1.3.0 this run printed one as though it
            # were: a Bedrock row covering three Asia-Pacific regions put
            # `anthropic.claude-3-5-sonnet-20241022-v2:0` under ALREADY
            # RETIRED for a reader in us-east-1, where it still answers.
            if regions_of(rec):
                print("      regions: this date is published for {0} only — "
                      "other regions are not covered by the sentence "
                      "below".format(regions_of(rec)))
            # The one address that answers for the id this repo actually
            # pinned, with the days left counted on the day it is read. The
            # record page above is one provider's filing under its own id,
            # which is not the id in the file when a provider's row names
            # several -- so a reader following the link above alone could land
            # on a page titled with an id they never wrote.
            print("      today's date for this id: {0}".format(
                model_home(name)))
            evidence(rec)
            if len(dated) > 1:
                # Dedupe on the line we are about to print, not on the record.
                # One operator can list the same ID as several dated version
                # snapshots (Azure prints gpt-4o three times), and two of those
                # can carry one date — which printed the same "also:" line
                # twice. Seeded with the headline so a second record restating
                # it does not come back as an "also".
                seen = {(d, rec.get("provider") or "?")}
                for dd, rr in sorted(dated, key=lambda x: x[0]):
                    line = (dd, rr.get("provider") or "?")
                    if rr is not rec and line not in seen:
                        seen.add(line)
                        print("      also: {0} — {1}".format(
                            dd.isoformat(), line[1]))
            print("      pinned in: {0}".format(", ".join(sorted(set(files))[:6])))
            # For a file an agent is told to follow, the line itself, because
            # the ID there can be an example or the "before" half of a
            # migration note rather than the model the agent is to use.
            for rel, n, line in sorted(set(said_in.get(name, [])))[:3]:
                print("      {0}:{1}: {2}".format(rel, n, one_line(line)[:120]))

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
            print("  {0:<34} {1}  [{2}]{3}".format(
                name, d.isoformat(), provider_label(rec),
                "  confirmed live" if status_of(rec)[0] == CONFIRMED else ""))
    if elsewhere:
        print("\nPublished for other regions only ({0}) — not read, because "
              "`regions:` names where you deploy:".format(len(elsewhere)))
        for name, rec in elsewhere:
            print("  {0:<34} {1}  in {2}  [{3}]".format(
                name, rec.get("shutdown_date") or "?", regions_of(rec),
                rec.get("provider") or "?"))
            print("      {0}".format(rec.get("url") or ""))
    if changed:
        # Not a retirement and not a pass: two of our own answers disagree.
        # The download said one thing and the live record says another, which
        # means the download was stale or the record was corrected since. The
        # row is shown with both and counted as neither.
        print("\nNOT COUNTED ({0}) — the live record no longer states the date "
              "this run downloaded:".format(len(changed)))
        for name, (d, rec), _dated, _f in changed:
            info = status_of(rec)[1]
            now_says = ("it holds no such record now" if info.get("live") is None
                        else "it now states {0!r}".format(info.get("live")))
            print("  {0:<34} downloaded {1}; {2}  [{3}]".format(
                name, d.isoformat(), now_says, rec.get("provider") or "?"))
            print("      {0}".format(rec.get("url") or ""))
        print("::warning::model-retirement-check left {0} model(s) out of the "
              "verdict: the live record no longer states the downloaded date. "
              "Run again; if it persists the dataset URL is a stale copy".format(
                  len(changed)))
    if undated:
        print("\nNo plain shutdown date published ({0}) — the provider hedged or "
              "has not said:".format(len(undated)))
        for name, rec in undated[:20]:
            print("  {0:<34} {1!r}  [{2}]".format(
                name, rec.get("shutdown_date"), rec.get("provider") or "?"))
    if unreadable:
        # Deliberately not filed with the hedges. A hedge is the provider
        # declining to commit; this is a date they published and this code
        # could not read, which is a defect here — and the one that has to be
        # noisy, because its symptom is otherwise an absence.
        print("\nPublished dates this check could not read ({0}) — a bug in "
              "model-retirement-check, not a provider hedge. Please report "
              "these:".format(len(unreadable)))
        for name, rec in unreadable[:20]:
            print("  {0:<34} {1!r}  [{2}]  {3}".format(
                name, rec.get("shutdown_date"), rec.get("provider") or "?",
                rec.get("source") or ""))
        print("::warning::model-retirement-check could not read {0} published "
              "shutdown date(s); those models were not checked".format(
                  len(unreadable)))
    if unknown:
        print("\nAsked about, not in the dataset ({0}): {1}".format(
            len(unknown), ", ".join(unknown[:20])))

    if check_url:
        print("\n{0} of {1} deciding date(s) confirmed against the live record at "
              "{2}".format(confirmed, len(live), check_url))

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write("### model-retirement-check\n\n"
                         "{0} already retired, {1} retiring within {2} days, "
                         "{3} dated further out.\n\n"
                         "Dates from [referencesource.org]({4}), last verified {5}."
                         "{6}\n"
                         .format(len(retired), len(soon), args.days, len(later),
                                 data.get("url") or DATA_URL,
                                 data.get("last_verified") or "?",
                                 (" {0} of {1} deciding date(s) confirmed against "
                                  "the live record.".format(confirmed, len(live))
                                  if check_url else "") +
                                 (" The dataset is past its own stale-after "
                                  "date, {0}.".format(stale.isoformat())
                                  if past_use_by else "")))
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
