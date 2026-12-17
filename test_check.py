#!/usr/bin/env python3
"""Tests for check.py. Stdlib only; run with `python3 test_check.py`.

These are here because the substring cases are the ones that would ship a
wrong answer silently. A build that fails on the wrong model is worse than one
that never checks, because the second kind gets fixed.
"""

import contextlib
import datetime
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check


# NO TEST HERE MAY REACH THE INTERNET, and this is what holds that line rather
# than a promise in a README. Since 1.1.0 the default run asks the live record
# to confirm each deciding date, so a test that forgot `--check-url` would call
# the real service from every machine that runs the suite, under the name of a
# stranger using the Action. Every request the checker makes goes through
# `check._open`; this stands in it and lets through a file and this machine's
# own loopback and nothing else. It raises AssertionError on purpose: the
# checker forgives network errors by design, and this must not be forgiven.
_REAL_OPEN = check._open


def _guarded_open(req, timeout):
    url = req.full_url
    host = urllib.parse.urlparse(url).hostname or ""
    if not (url.startswith("file://") or host == "127.0.0.1"):
        raise AssertionError("a test tried to reach the network: " + url)
    return _REAL_OPEN(req, timeout)


check._open = _guarded_open


RECORDS = [
    {"model_id": "gpt-4o", "model_version": "2024-05-13",
     "provider": "Microsoft Azure / Foundry", "shutdown_date": "2026-10-01",
     "url": "https://example.invalid/a/"},
    {"model_id": "gpt-4o", "model_version": "",
     "provider": "OpenAI", "shutdown_date": "2027-04-14",
     "url": "https://example.invalid/b/"},
    {"model_id": "gpt-4o-mini", "model_version": "",
     "provider": "OpenAI", "shutdown_date": "2028-01-01",
     "url": "https://example.invalid/c/"},
    {"model_id": "claude-fable-5-1", "model_version": "",
     "provider": "Anthropic", "shutdown_date": "Not sooner than September 1, 2027",
     "url": "https://example.invalid/d/"},
    {"model_id": "ai21.jamba-1-5-large-v1:0", "model_version": "",
     "provider": "AWS Bedrock", "shutdown_date": "2026-11-26",
     "url": "https://example.invalid/e/"},
    {"model_id": "gpt-4-0314", "model_version": "",
     "provider": "OpenAI", "shutdown_date": "2026\u201103\u201126",
     "url": "https://example.invalid/f/"},
    # Two operators, one ID, the SAME date. Found in the real data on
    # 2026-09-08: without an explicit sort key this crashes comparing dicts.
    {"model_id": "twinned-model", "model_version": "",
     "provider": "OpenAI", "shutdown_date": "2026-12-01",
     "url": "https://example.invalid/g/"},
    {"model_id": "twinned-model", "model_version": "",
     "provider": "Microsoft Azure / Foundry", "shutdown_date": "2026-12-01",
     "url": "https://example.invalid/h/"},
    # ONE operator, one ID, three dated version snapshots, two of which carry
    # the same date. This is the real shape of Azure's gpt-4o on 2026-09-09:
    # it printed the identical "also:" line twice, which reads as a bug on the
    # one feature that distinguishes this Action.
    {"model_id": "doubled-model", "model_version": "2024-05-13",
     "provider": "Microsoft Azure / Foundry", "shutdown_date": "2026-10-01",
     "url": "https://example.invalid/i/"},
    {"model_id": "doubled-model", "model_version": "2024-08-06",
     "provider": "Microsoft Azure / Foundry", "shutdown_date": "2027-04-14",
     "url": "https://example.invalid/j/"},
    {"model_id": "doubled-model", "model_version": "2024-11-20",
     "provider": "Microsoft Azure / Foundry", "shutdown_date": "2027-04-14",
     "url": "https://example.invalid/k/"},
    # A provider that prints a numeric date on a page with a stated order.
    # Before the date repair this was reported as "the provider hedged", and
    # the build passed. It is a plain shutdown date and must fail.
    {"model_id": "groq-dated-model", "model_version": "",
     "provider": "Groq", "shutdown_date": "10/02/25",
     "source": "https://console.groq.com/docs/deprecations",
     "url": "https://example.invalid/l/"},
    # The same shape from a page with no stated order. Not a hedge, not a
    # date: a form this code cannot read, which must be said out loud.
    {"model_id": "mystery-format-model", "model_version": "",
     "provider": "Someone New", "shutdown_date": "5/31/2026",
     "source": "https://newprovider.invalid/deprecations",
     "url": "https://example.invalid/m/"},
]
TODAY = "2026-09-08"


def pins(text, records=None):
    idx = check.index_models(records or RECORDS)
    return check.find_pins(text, check.pin_matcher(set(idx)))


GROQ = "https://console.groq.com/docs/deprecations"
MISTRAL = "https://docs.mistral.ai/getting-started/models/models_overview/"


class TestReadDate(unittest.TestCase):
    """The five spellings eleven lifecycle pages actually use, and the hedges.

    Counted against the live data.json on 2026-09-09: reading only YYYY-MM-DD
    left 253 of 494 records reported as "the provider hedged or has not said"
    when the provider had published a plain calendar date. Every case below is
    a form taken from that data, not an invented one.
    """

    def date(self, value, source=""):
        d, status = check.read_date(value, source)
        self.assertEqual(status, check.DATED, repr(value))
        return d

    def test_iso(self):
        self.assertEqual(self.date("2026-10-01"), datetime.date(2026, 10, 1))

    def test_non_breaking_hyphen_is_folded(self):
        # OpenAI prints the date with U+2011 so it does not wrap. Seven models
        # were invisible to the calendar for exactly this reason.
        self.assertEqual(self.date("2026\u201103\u201126"),
                         datetime.date(2026, 3, 26))
        self.assertEqual(self.date("2026\u201003\u201026"),
                         datetime.date(2026, 3, 26))

    def test_month_written_as_a_word(self):
        # Google, Anthropic, AWS Bedrock and half of OpenAI. No locale reads
        # these two ways, so they are accepted from any page.
        self.assertEqual(self.date("October 23, 2026"), datetime.date(2026, 10, 23))
        self.assertEqual(self.date("Jan 20, 2027"), datetime.date(2027, 1, 20))
        self.assertEqual(self.date("Dec 1, 2026"), datetime.date(2026, 12, 1))

    def test_ordinal_suffix(self):
        # Cohere prints "April 4th, 2026" and nobody else does.
        self.assertEqual(self.date("April 4th, 2026"), datetime.date(2026, 4, 4))

    def test_day_before_a_month_written_as_a_word(self):
        # IBM watsonx.ai, 19 records on 2026-11-16, none of them read before.
        self.assertEqual(self.date("8 August 2026"), datetime.date(2026, 8, 8))
        self.assertEqual(self.date("12 January 2027"), datetime.date(2027, 1, 12))
        self.assertEqual(self.date("1st Sept 2026"), datetime.date(2026, 9, 1))

    def test_a_day_first_date_with_a_qualifier_is_still_a_hedge(self):
        self.assertEqual(check.read_date("Not before 8 August 2026"),
                         (None, check.HEDGED))
        self.assertEqual(check.read_date("31 February 2026")[1], check.UNREADABLE)

    def test_sambanova_is_month_first(self):
        samba = "https://docs.sambanova.ai/docs/en/models/deprecations.md"
        # 6/9 is the ambiguous one; the page prints it under "June 9, 2026".
        self.assertEqual(self.date("6/9/2026", samba), datetime.date(2026, 6, 9))
        self.assertEqual(self.date("4/14/2025", samba), datetime.date(2025, 4, 14))
        # and the same digits from a page with no stated order are still not guessed
        self.assertEqual(check.read_date("6/9/2026", "https://elsewhere.invalid/x"),
                         (None, check.UNREADABLE))

    def test_groq_is_month_first_with_a_two_digit_year(self):
        # Every numeric date on Groq's page sits under a prose heading spelling
        # the same date out: "04/14/25" under "April 14, 2025".
        self.assertEqual(self.date("04/14/25", GROQ), datetime.date(2025, 4, 14))

    def test_groq_date_that_is_ambiguous_on_its_face(self):
        # 1/6/25 could be either way round, so 14>12 reasoning cannot settle
        # it. The page can: its heading and our own source_quote both read
        # "January 6, 2025". This is the case a permissive parser gets wrong
        # eleven months out, and it is the reason the order is stated per page.
        self.assertEqual(self.date("1/6/25", GROQ), datetime.date(2025, 1, 6))
        self.assertEqual(self.date("10/02/25", GROQ), datetime.date(2025, 10, 2))

    def test_mistral_is_month_first_with_a_four_digit_year(self):
        self.assertEqual(self.date("11/30/2025", MISTRAL),
                         datetime.date(2025, 11, 30))
        self.assertEqual(self.date("6/6/2025", MISTRAL), datetime.date(2025, 6, 6))

    def hedged(self, value, source=""):
        d, status = check.read_date(value, source)
        self.assertIsNone(d)
        self.assertEqual(status, check.HEDGED, repr(value))

    def test_a_qualified_date_is_a_hedge_and_stays_unread(self):
        # A floor is not a schedule and must never fail a build. The rule is
        # that anything alphanumeric left over is a qualifier we do not get to
        # drop — which covers both shapes without listing them.
        self.hedged("Not sooner than September 1, 2027")
        self.hedged("No sooner than May 20, 2028")
        self.hedged("May 28, 2027 or later")
        self.hedged("November 17, 2026 or later")

    def unstated(self, value, source=""):
        self.assertEqual(check.read_date(value, source),
                         (None, check.UNSTATED))

    def test_no_date_at_all(self):
        self.unstated("")
        self.unstated(None)
        self.unstated("No shutdown date announced")
        self.unstated("No retirement date announced")

    def unreadable(self, value, source=""):
        d, status = check.read_date(value, source)
        self.assertIsNone(d)
        self.assertEqual(status, check.UNREADABLE, repr(value))

    def test_numeric_from_a_page_with_no_stated_order_is_never_guessed(self):
        # THE bug, in one line. A form we cannot read is not a provider hedge,
        # and reporting it as one is how 253 published dates went missing in
        # silence. A new page printing slash dates gets read by nobody until
        # somebody checks which way round they are.
        self.unreadable("5/31/2026", "https://newprovider.invalid/x")
        self.unreadable("04/14/25", "")

    def test_a_page_that_changes_field_order_is_not_silently_swapped(self):
        # If Mistral ever prints 22/05/2026, the stated rule makes it month 22,
        # which is not a date. The right answer is to say so, not to notice it
        # cannot be a month and quietly read it the other way — that is exactly
        # the guess that fails a build on the wrong day.
        self.unreadable("22/05/2026", MISTRAL)

    def test_an_impossible_date_is_reported_not_dropped(self):
        self.unreadable("2026-02-31")

    def test_a_form_nobody_publishes(self):
        self.unreadable("Q3 2026")


class TestPinMatching(unittest.TestCase):
    def test_plain_pin(self):
        self.assertEqual(pins('MODEL = "gpt-4o"'), {"gpt-4o"})

    def test_longer_id_wins(self):
        # The whole point. A repo pinning gpt-4o-mini must not be told about
        # gpt-4o's earlier retirement.
        self.assertEqual(pins('MODEL = "gpt-4o-mini"'), {"gpt-4o-mini"})

    def test_versioned_pin_does_not_read_as_the_bare_id(self):
        self.assertEqual(pins('model: gpt-4o-2024-05-13'), {"gpt-4o-2024-05-13"})

    def test_colon_version_is_not_split(self):
        self.assertEqual(pins('id = "ai21.jamba-1-5-large-v1:0"'),
                         {"ai21.jamba-1-5-large-v1:0"})

    def test_unknown_model_is_not_a_pin(self):
        self.assertEqual(pins('MODEL = "gpt-9-turbo"'), set())

    def test_prefix_of_an_unknown_model_is_not_a_pin(self):
        # `gpt-4o-supersonic` is not in the dataset; reporting gpt-4o here
        # would be a false failure.
        self.assertEqual(pins('MODEL = "gpt-4o-supersonic"'), set())

    def test_several_pins_in_one_file(self):
        self.assertEqual(pins('a="gpt-4o"\nb="gpt-4o-mini"'),
                         {"gpt-4o", "gpt-4o-mini"})


class TestIndex(unittest.TestCase):
    def test_version_forms_are_indexed(self):
        idx = check.index_models(RECORDS)
        self.assertIn("gpt-4o-2024-05-13", idx)
        self.assertIn("gpt-4o:2024-05-13", idx)

    def test_one_id_can_carry_two_providers(self):
        self.assertEqual(len(check.index_models(RECORDS)["gpt-4o"]), 2)

    def test_provider_filter(self):
        idx = check.index_models(RECORDS, providers=["OpenAI"])
        self.assertEqual(len(idx["gpt-4o"]), 1)
        self.assertEqual(idx["gpt-4o"][0]["provider"], "OpenAI")


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.data = os.path.join(self.dir, "data.json")
        with open(self.data, "w") as fh:
            json.dump({"records": RECORDS, "last_verified": "2026-09-01",
                       "url": "https://example.invalid/"}, fh)
        self.url = "file://" + self.data
        self.repo = os.path.join(self.dir, "repo")
        os.makedirs(self.repo)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_check(self, *extra):
        # These tests are about what the DOWNLOADED dataset decides, so the
        # live confirmation is off. TestLiveConfirmation turns it on.
        return check.main(["--data-url", self.url, "--today", TODAY,
                           "--check-url", "off"] + list(extra))

    def write(self, name, text):
        with open(os.path.join(self.repo, name), "w") as fh:
            fh.write(text)

    def test_soon_fails(self):
        # 2026-10-01 is 23 days after 2026-09-08.
        self.write("app.py", 'MODEL = "gpt-4o"\n')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "60"), 1)

    def test_same_pin_passes_with_a_shorter_window(self):
        self.write("app.py", 'MODEL = "gpt-4o"\n')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "10"), 0)

    def test_provider_filter_changes_the_verdict(self):
        # Pinned at OpenAI, whose date is 2027-04-14, not Azure's 2026-10-01.
        self.write("app.py", 'MODEL = "gpt-4o"\n')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "60",
                                        "--provider", "OpenAI"), 0)

    def test_distant_pin_passes(self):
        self.write("app.py", 'MODEL = "gpt-4o-mini"\n')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "60"), 0)

    def test_already_retired_fails(self):
        # gpt-4-0314's date is in the past and written with U+2011.
        self.write("app.py", 'MODEL = "gpt-4-0314"\n')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "1"), 1)

    def test_hedged_date_never_fails(self):
        self.write("app.py", 'MODEL = "claude-fable-5-1"\n')
        self.assertEqual(self.run_check("--path", self.repo,
                                        "--days", "100000"), 0)

    def test_prose_in_a_readme_is_not_scanned(self):
        self.write("README.md", "We used to run gpt-4o here.\n")
        self.assertEqual(self.run_check("--path", self.repo, "--days", "60"), 0)

    def test_skipped_directories(self):
        os.makedirs(os.path.join(self.repo, "node_modules"))
        with open(os.path.join(self.repo, "node_modules", "x.js"), "w") as fh:
            fh.write('const m = "gpt-4o";')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "60"), 0)

    def test_two_operators_same_date_does_not_crash(self):
        self.write("app.py", 'MODEL = "twinned-model"\n')
        self.assertEqual(self.run_check("--path", self.repo, "--days", "365"), 1)

    def capture(self, *extra):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.run_check(*extra)
        return buf.getvalue()

    def test_one_operator_repeating_a_date_prints_one_also_line(self):
        out = self.capture("--models", "doubled-model", "--days", "60")
        also = [l.strip() for l in out.splitlines() if "also:" in l]
        self.assertEqual(also, ["also: 2027-04-14 — Microsoft Azure / Foundry"])

    def test_two_operators_sharing_a_date_still_print_both(self):
        # The dedupe must not eat this one: same date, different operators is
        # a real disagreement and the reason the "also:" lines exist.
        out = self.capture("--models", "twinned-model",
                           "--today", "2027-01-01", "--days", "1")
        also = [l.strip() for l in out.splitlines() if "also:" in l]
        self.assertEqual(len(also), 1)
        headline = [l for l in out.splitlines() if "twinned-model" in l][0]
        other = "OpenAI" if "OpenAI" in also[0] else "Microsoft Azure / Foundry"
        self.assertNotIn(other, headline)

    def test_two_operators_same_date_in_the_past(self):
        self.assertEqual(self.run_check("--models", "twinned-model",
                                        "--today", "2027-01-01", "--days", "1"), 1)

    def test_a_numeric_date_fails_the_build(self):
        # Groq's 10/02/25 is 2025-10-02, long past 2026-09-08. Against the
        # code before this repair the same call returned 0 and printed the
        # model under "the provider hedged or has not said".
        self.assertEqual(self.run_check("--models", "groq-dated-model",
                                        "--days", "1"), 1)
        out = self.capture("--models", "groq-dated-model", "--days", "1")
        self.assertIn("ALREADY RETIRED", out)
        self.assertIn("2025-10-02", out)
        self.assertNotIn("hedged or has not said", out)

    def test_an_unreadable_date_is_reported_as_our_bug_not_their_hedge(self):
        out = self.capture("--models", "mystery-format-model", "--days", "365")
        self.assertIn("could not read", out)
        self.assertIn("::warning::", out)
        # It must not be filed with the hedges, which is where it used to go.
        hedges = out.split("hedged or has not said")
        self.assertNotIn("mystery-format-model", hedges[-1].split("could not read")[0])

    def test_an_unreadable_date_does_not_fail_the_build(self):
        # We cannot read it, so we do not know that anything is wrong. Failing
        # here would teach people to delete the step.
        self.assertEqual(self.run_check("--models", "mystery-format-model",
                                        "--days", "365"), 0)

    def test_models_input_skips_the_scan(self):
        self.assertEqual(self.run_check("--models", "gpt-4o", "--days", "60"), 1)
        self.assertEqual(self.run_check("--models", "gpt-4o-mini", "--days", "60"), 0)

    def test_unfetchable_dataset_warns_by_default(self):
        self.assertEqual(check.main(["--data-url", "file:///nope/nope.json",
                                     "--models", "gpt-4o"]), 0)

    def test_unfetchable_dataset_can_be_made_fatal(self):
        self.assertEqual(check.main(["--data-url", "file:///nope/nope.json",
                                     "--models", "gpt-4o",
                                     "--on-error", "fail"]), 1)


class TestGlobNarrowing(unittest.TestCase):
    """`--glob` is the escape hatch the docs offer for a false positive.

    Nothing here was covered before 2026-10-12, which is how a glob naming a
    directory came to scan the whole repo instead. The Action's own `self` CI
    job passed `glob: examples/**` and then failed on model IDs in
    `README.md` and `check.py`.
    """

    def test_a_directory_glob_excludes_a_file_outside_it(self):
        self.assertTrue(check._glob_hit("examples/workflow.yml",
                                        "workflow.yml", "examples/**"))
        self.assertFalse(check._glob_hit("README.md", "README.md",
                                         "examples/**"))
        self.assertFalse(check._glob_hit("check.py", "check.py",
                                         "examples/**"))

    def test_a_directory_glob_with_an_extension_still_scopes(self):
        self.assertTrue(check._glob_hit("src/foo.py", "foo.py", "src/*.py"))
        self.assertFalse(check._glob_hit("other/foo.py", "foo.py", "src/*.py"))

    def test_a_bare_pattern_still_reaches_into_subdirectories(self):
        # fnmatch's * crosses /, so the path test alone already does this.
        self.assertTrue(check._glob_hit("a/b/c.yml", "c.yml", "*.yml"))
        self.assertFalse(check._glob_hit("README.md", "README.md", "*.yml"))

    def test_a_bare_literal_filename_is_the_fallbacks_only_job(self):
        # No wildcard, so the path test cannot reach it in a subdirectory.
        # This is why the fallback exists and must not simply be deleted.
        self.assertTrue(check._glob_hit("deploy/config.yaml", "config.yaml",
                                        "config.yaml"))


class TestScanRepoHonoursGlobs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, rel, text):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def test_a_directory_glob_scans_only_that_directory(self):
        self.write("examples/workflow.yml", 'model: "gpt-4o"\n')
        self.write("README.md", 'MODEL = "gpt-4o-mini"\n')
        hits = check.scan_repo(self.dir, ["examples/**"],
                               {"gpt-4o", "gpt-4o-mini"})
        self.assertEqual(hits, {"gpt-4o": ["examples/workflow.yml"]})


# ---------------------------------------------------------------------------
# The live confirmation (1.1.0): every date that decides a run is asked of the
# live record before it is believed.
# ---------------------------------------------------------------------------

LIVE_RECORDS = [
    {"id": "old-model", "model_id": "old-model", "provider": "OpenAI",
     "shutdown_date": "2026-03-26",
     "url": "https://example.invalid/old-model/",
     "source": "https://provider.invalid/deprecations",
     "source_quote": "| 2026-03-26 | `old-model` |\n   `new-model` |"},
    {"id": "soon-model", "model_id": "soon-model", "provider": "Anthropic",
     "shutdown_date": "October 1, 2026",
     "url": "https://example.invalid/soon-model/",
     "source": "https://provider.invalid/lifecycle",
     "source_quote": "soon-model retires on October 1, 2026."},
    {"id": "far-model", "model_id": "far-model", "provider": "Cohere",
     "shutdown_date": "2028-01-01",
     "url": "https://example.invalid/far-model/",
     "source": "https://provider.invalid/far",
     "source_quote": "far-model: 2028-01-01"},
    # One record, two names a repo can pin: the bare ID and the versioned one.
    {"id": "twin-row", "model_id": "twin", "model_version": "2024-05-13",
     "provider": "Microsoft Azure / Foundry", "shutdown_date": "2026-09-20",
     "url": "https://example.invalid/twin/",
     "source": "https://provider.invalid/twin",
     "source_quote": "twin 2024-05-13 retires 2026-09-20"},
    {"model_id": "no-id-model", "provider": "Mistral AI",
     "shutdown_date": "2026-09-10", "url": "https://example.invalid/no-id/"},
]


class _Live(http.server.BaseHTTPRequestHandler):
    """A stand-in for referencesource.org: the dataset, and /api/check.

    It answers the way functions/api/check.js does for the one question this
    Action asks (`field=shutdown_date` against a record id): `matches_record`
    when the claim is what the record states, `differs` with the stored value
    when it is not, `not_found` when the record is gone."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        srv = self.server
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        srv.seen.append({"path": url.path, "q": q,
                         "ua": self.headers.get("User-Agent", "")})
        if url.path == "/data.json":
            return self._send(200, json.dumps({"records": srv.download,
                                               "last_verified": "2026-09-01"}))
        if srv.mode == "html":
            return self._send(200, "<html>a captive portal</html>")
        if srv.mode == "500":
            return self._send(500, "{}")
        if srv.mode == "error":
            return self._send(200, json.dumps({"ok": False, "error": "No dataset"}))
        rec = srv.live.get(q.get("id"))
        if rec is None:
            return self._send(200, json.dumps({"ok": False, "verdict": "not_found"}))
        agrees = q.get("claim") == rec["shutdown_date"]
        return self._send(200, json.dumps({
            "ok": agrees, "verdict": "matches_record" if agrees else "differs",
            "in_source_quote": q.get("claim", "") in rec.get("source_quote", ""),
            "stored_values": {"shutdown_date": rec["shutdown_date"]},
            "record": {"id": rec["id"], "url": rec.get("url"),
                       "source": rec.get("source"),
                       "source_quote": rec.get("source_quote")}}))

    def _send(self, status, body):
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TestLiveConfirmation(unittest.TestCase):
    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Live)
        self.srv.daemon_threads = True
        self.srv.seen, self.srv.mode = [], "ok"
        self.srv.download = json.loads(json.dumps(LIVE_RECORDS))
        self.srv.live = dict((r["id"], dict(r)) for r in LIVE_RECORDS if r.get("id"))
        threading.Thread(target=self.srv.serve_forever,
                         kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.base = "http://127.0.0.1:{0}".format(self.srv.server_address[1])
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for k in ("GITHUB_REPOSITORY_ID", "GITHUB_REPOSITORY",
                  "MODEL_RETIREMENT_CHECK_SELFTEST", "GITHUB_STEP_SUMMARY"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()
        self.srv.shutdown()
        self.srv.server_close()

    def run_check(self, models, *extra, **kw):
        """(exit code, everything printed). Today is 2026-09-08."""
        out = io.StringIO()
        args = ["--data-url", self.base + "/data.json", "--today", TODAY,
                "--models", models]
        if kw.get("check", True):
            args += ["--check-url", self.base + "/api/check"]
        with contextlib.redirect_stdout(out):
            rc = check.main(args + list(extra))
        return rc, out.getvalue()

    def asked(self):
        return [s for s in self.srv.seen if s["path"] == "/api/check"]

    # ---- the ordinary case: the live record agrees ----

    def test_a_failing_date_is_confirmed_and_its_source_is_printed(self):
        rc, out = self.run_check("old-model")
        self.assertEqual(rc, 1)
        self.assertIn("ALREADY RETIRED (1)", out)
        self.assertIn("provider's page: https://provider.invalid/deprecations", out)
        # the provider's sentence, on one line however the page wrapped it
        self.assertIn('it says: "| 2026-03-26 | `old-model` | `new-model` |"', out)
        self.assertIn("live record: confirmed just now", out)
        self.assertIn("1 of 1 deciding date(s) confirmed", out)

    def test_the_question_is_the_records_own_date_against_its_own_id(self):
        self.run_check("soon-model")
        (call,) = self.asked()
        self.assertEqual(call["q"], {"dataset": "ai-model-deprecation-and-retirement",
                                     "id": "soon-model", "field": "shutdown_date",
                                     "claim": "October 1, 2026"})

    def test_a_passing_run_confirms_the_date_it_relied_on(self):
        rc, out = self.run_check("far-model")
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.asked()), 1)
        self.assertRegex(out, r"far-model\s+2028-01-01\s+\[Cohere\]\s+confirmed live")

    def test_one_record_behind_two_pins_is_asked_about_once(self):
        rc, out = self.run_check("twin,twin-2024-05-13")
        self.assertEqual(rc, 1)
        self.assertIn("RETIRING WITHIN 60 DAYS (2)", out)
        self.assertEqual(len(self.asked()), 1)

    def test_a_record_with_no_id_is_not_asked_about_and_still_decides(self):
        rc, out = self.run_check("no-id-model")
        self.assertEqual(rc, 1)
        self.assertEqual(self.asked(), [])
        self.assertIn("live record: not confirmed, the downloaded record carries "
                      "no id", out)

    # ---- the case the confirmation exists for ----

    def test_a_date_the_live_record_no_longer_states_fails_nobody(self):
        # The download is a stale copy: it still says March, and the record
        # was corrected to 2027 since.
        self.srv.live["old-model"]["shutdown_date"] = "2027-03-26"
        rc, out = self.run_check("old-model")
        self.assertEqual(rc, 0)
        self.assertNotIn("ALREADY RETIRED", out)
        self.assertIn("NOT COUNTED (1)", out)
        self.assertIn("downloaded 2026-03-26; it now states '2027-03-26'", out)
        self.assertIn("::warning::model-retirement-check left 1 model(s) out", out)

    def test_it_only_spares_the_row_that_changed(self):
        self.srv.live["old-model"]["shutdown_date"] = "2027-03-26"
        rc, out = self.run_check("old-model,soon-model")
        self.assertEqual(rc, 1)
        self.assertIn("NOT COUNTED (1)", out)
        self.assertIn("RETIRING WITHIN 60 DAYS (1)", out)
        self.assertIn("::error::1 pinned model(s)", out)

    def test_a_withdrawn_record_fails_nobody(self):
        del self.srv.live["old-model"]
        rc, out = self.run_check("old-model")
        self.assertEqual(rc, 0)
        self.assertIn("it holds no such record now", out)

    def test_the_same_day_respelled_is_still_the_same_day(self):
        # A provider reformatting its table has not moved a retirement.
        self.srv.live["old-model"]["shutdown_date"] = "March 26, 2026"
        rc, out = self.run_check("old-model")
        self.assertEqual(rc, 1)
        self.assertIn("live record: confirmed just now", out)
        self.assertNotIn("NOT COUNTED", out)

    def test_a_date_trusted_to_be_far_away_is_reported_when_it_moved(self):
        self.srv.live["far-model"]["shutdown_date"] = "2026-09-30"
        rc, out = self.run_check("far-model")
        self.assertEqual(rc, 0)
        self.assertIn("NOT COUNTED (1)", out)
        self.assertNotIn("OK — nothing pinned here retires", out.split("NOT COUNTED")[0])
        self.assertIn("::warning::", out)

    # ---- silence is not an answer ----

    def assert_verdict_stands(self, out, rc):
        self.assertEqual(rc, 1)
        self.assertIn("ALREADY RETIRED (1)", out)
        self.assertIn("live record: not confirmed", out)
        self.assertIn("this date is from the downloaded dataset", out)
        self.assertNotIn("NOT COUNTED", out)

    def test_a_page_of_html_changes_nothing(self):
        self.srv.mode = "html"
        rc, out = self.run_check("old-model")
        self.assert_verdict_stands(out, rc)

    def test_a_server_error_changes_nothing(self):
        self.srv.mode = "500"
        rc, out = self.run_check("old-model")
        self.assert_verdict_stands(out, rc)

    def test_an_error_payload_changes_nothing(self):
        self.srv.mode = "error"
        rc, out = self.run_check("old-model")
        self.assert_verdict_stands(out, rc)

    def test_after_one_unanswered_request_nothing_more_is_asked(self):
        self.srv.mode = "500"
        rc, out = self.run_check("old-model,soon-model,far-model")
        self.assertEqual(rc, 1)
        self.assertEqual(len(self.asked()), 1)
        self.assertIn("stopped answering earlier in this run", out)

    def test_a_dead_address_changes_nothing(self):
        rc, out = self.run_check("old-model", "--check-url",
                                 "http://127.0.0.1:9/api/check", check=False)
        self.assert_verdict_stands(out, rc)

    def test_a_dataset_past_its_own_use_by_date_says_so(self):
        d = tempfile.mkdtemp()
        try:
            for stale, expect in (("2026-09-01", True), ("2026-12-01", False), ("", False)):
                path = os.path.join(d, "data.json")
                with open(path, "w") as fh:
                    json.dump({"records": LIVE_RECORDS, "last_verified": "2026-08-01",
                               "stale_after": stale}, fh)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = check.main(["--data-url", "file://" + path, "--today", TODAY,
                                     "--models", "far-model", "--check-url", "off"])
                self.assertEqual(rc, 0)       # a banner, never a verdict
                self.assertEqual("says it is stale after 2026-09-01" in out.getvalue(),
                                 expect, stale)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_off_asks_nothing_and_still_prints_the_source(self):
        rc, out = self.run_check("old-model", "--check-url", "off", check=False)
        self.assertEqual(rc, 1)
        self.assertEqual(self.asked(), [])
        self.assertNotIn("live record:", out)
        self.assertIn("provider's page: https://provider.invalid/deprecations", out)

    def test_a_run_confirms_twenty_dates_and_says_which_it_did_not(self):
        many = []
        for i in range(25):
            many.append({"id": "bulk-{0}".format(i), "model_id": "bulk-{0}".format(i),
                         "provider": "OpenAI", "shutdown_date": "2026-01-01",
                         "url": "https://example.invalid/b/",
                         "source": "https://provider.invalid/b",
                         "source_quote": "2026-01-01"})
        self.srv.download = many
        self.srv.live = dict((r["id"], r) for r in many)
        rc, out = self.run_check(",".join(r["model_id"] for r in many))
        self.assertEqual(rc, 1)
        self.assertEqual(len(self.asked()), check.MAX_CONFIRM)
        self.assertEqual(out.count("live record: confirmed just now"), 20)
        self.assertEqual(out.count("this run confirms the first 20 dates"), 5)
        self.assertIn("20 of 25 deciding date(s) confirmed", out)

    def test_the_dates_that_fail_the_build_are_asked_first(self):
        far = []
        for i in range(25):
            far.append({"id": "far-{0}".format(i), "model_id": "far-{0}".format(i),
                        "provider": "OpenAI", "shutdown_date": "2029-01-01",
                        "url": "https://example.invalid/f/"})
        self.srv.download = far + [LIVE_RECORDS[0]]
        self.srv.live = dict((r["id"], r) for r in self.srv.download)
        self.run_check(",".join(r["model_id"] for r in self.srv.download))
        self.assertEqual(self.asked()[0]["q"]["id"], "old-model")

    # ---- what a run says about itself ----

    UA = re.compile(r"^model-retirement-check/\d+\.\d+\.\d+ "
                    r"\(\+https://github\.com/joelp22-maker/model-retirement-check"
                    r"(; caller=[0-9a-f]{4})?\)$")

    def test_both_kinds_of_request_carry_the_same_name(self):
        self.run_check("old-model")
        names = set(s["ua"] for s in self.srv.seen)
        self.assertEqual(len(self.srv.seen), 2)
        self.assertEqual(len(names), 1)
        self.assertRegex(names.pop(), self.UA)

    def test_outside_github_there_is_no_caller_bucket(self):
        self.run_check("old-model")
        self.assertNotIn("caller=", self.srv.seen[0]["ua"])

    def test_the_caller_bucket_is_sixteen_bits_of_a_hash_and_names_nothing(self):
        os.environ["GITHUB_REPOSITORY_ID"] = "987654321"
        os.environ["GITHUB_REPOSITORY"] = "acme-corp/secret-payments"
        rc, out = self.run_check("old-model")
        ua = self.srv.seen[0]["ua"]
        want = hashlib.sha256(b"model-retirement-check:987654321").hexdigest()[:4]
        self.assertRegex(ua, self.UA)
        self.assertTrue(ua.endswith("; caller=" + want + ")"), ua)
        for s in self.srv.seen:
            sent = s["ua"] + json.dumps(s["q"]) + s["path"]
            for secret in ("987654321", "acme", "secret-payments"):
                self.assertNotIn(secret, sent)
        # and the run tells the person reading the log what it sent
        self.assertIn("this run names itself to referencesource.org as: " + ua, out)
        self.assertIn("`caller-id: off` drops it", out)

    def test_a_run_that_finds_nothing_still_says_what_it_sent(self):
        os.environ["GITHUB_REPOSITORY_ID"] = "987654321"
        empty = tempfile.mkdtemp()
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = check.main(["--data-url", self.base + "/data.json",
                                 "--check-url", self.base + "/api/check",
                                 "--today", TODAY, "--path", empty])
        finally:
            shutil.rmtree(empty, ignore_errors=True)
        self.assertEqual(rc, 0)
        self.assertIn("no pinned model IDs", out.getvalue())
        self.assertEqual([s["path"] for s in self.srv.seen], ["/data.json"])
        self.assertIn("this run names itself to referencesource.org as: "
                      + self.srv.seen[0]["ua"], out.getvalue())

    def test_two_repositories_are_two_callers_and_one_is_one(self):
        a = check.caller_bucket({"GITHUB_REPOSITORY_ID": "1"})
        b = check.caller_bucket({"GITHUB_REPOSITORY_ID": "2"})
        self.assertNotEqual(a, b)
        self.assertEqual(a, check.caller_bucket({"GITHUB_REPOSITORY_ID": "1"}))

    def test_caller_id_off_sends_no_bucket(self):
        os.environ["GITHUB_REPOSITORY_ID"] = "987654321"
        rc, out = self.run_check("old-model", "--caller-id", "off")
        for s in self.srv.seen:
            self.assertNotIn("caller=", s["ua"])
        self.assertNotIn("caller-id: off", out)

    def test_our_own_ci_does_not_pass_as_a_caller(self):
        os.environ["GITHUB_REPOSITORY_ID"] = "987654321"
        os.environ["MODEL_RETIREMENT_CHECK_SELFTEST"] = "1"
        self.run_check("old-model")
        for s in self.srv.seen:
            self.assertTrue(s["ua"].startswith("referencesource-action-selftest/"), s["ua"])
            self.assertNotIn("caller=", s["ua"])

    def test_the_version_in_the_name_is_the_version_file(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "VERSION")) as fh:
            self.assertEqual(check.VERSION, fh.read().strip())
        self.assertRegex(check.VERSION, r"^[1-9]\d*\.\d+\.\d+$")

    def test_nothing_else_is_sent(self):
        # The dataset download and one question per deciding date. No third
        # kind of request, and no parameter beyond the four the question needs.
        self.run_check("old-model,soon-model,far-model")
        self.assertEqual(sorted(set(s["path"] for s in self.srv.seen)),
                         ["/api/check", "/data.json"])
        for s in self.asked():
            self.assertEqual(sorted(s["q"]), ["claim", "dataset", "field", "id"])


class TestAProviderRowThatNamesSeveralIds(unittest.TestCase):
    """OpenAI's row names the bare id and the dated id in one cell. We index
    the record under the dated id, so until 1.2.0 a workflow pinning `gpt-5`
    was told there was no OpenAI record and passed five days before the
    shutdown. The cell is the boundary: the replacement model is in its own
    column and must never inherit the deprecated model's date."""

    ROW = ("| **Dec 11, 2026** | `gpt-5`, `gpt-5-2025-08-07` | Deprecated | "
           "`gpt-6.2-sol` | Jun 11, 2026 |")

    def test_the_bare_id_in_the_same_cell_is_claimed(self):
        self.assertEqual(
            check.row_ids(self.ROW, "gpt-5-2025-08-07", "gpt-6.2-sol"),
            ["gpt-5"])

    def test_the_replacement_is_never_claimed(self):
        for rep in ("gpt-6.2-sol", "", "something else"):
            self.assertNotIn(
                "gpt-6.2-sol",
                check.row_ids(self.ROW, "gpt-5-2025-08-07", rep))

    def test_an_id_in_another_cell_is_never_claimed(self):
        self.assertEqual(
            check.row_ids("| Oct 1 | `ada` | Deprecated | `babbage-002` |",
                          "ada", "babbage-002"), [])

    def test_prose_claims_nothing(self):
        self.assertEqual(
            check.row_ids("* `gemini-2.0-flash` * June 1, 2026 * "
                          "`gemini-3.6-flash`", "gemini-2.0-flash",
                          "gemini-3.6-flash"), [])

    def test_an_escaped_pipe_does_not_cut_the_cell(self):
        self.assertEqual(
            sorted(check.row_ids(
                r"| Oct 23 | `gpt-4-0613` \| `gpt-4`, `gpt-4-completions` "
                r"| `gpt-5.6-sol` |", "gpt-4-0613", "gpt-5.6-sol")),
            ["gpt-4", "gpt-4-completions"])

    def test_the_index_answers_the_bare_id_with_the_providers_row(self):
        idx = check.index_models([{
            "model_id": "gpt-5-2025-08-07", "provider": "OpenAI",
            "shutdown_date": "Dec 11, 2026",
            "replacement_model": "gpt-6.2-sol", "source_quote": self.ROW,
        }])
        self.assertIn("gpt-5", idx)
        self.assertEqual(idx["gpt-5"][0]["shutdown_date"], "Dec 11, 2026")
        self.assertNotIn("gpt-6.2-sol", idx)

    def test_a_bare_id_already_held_keeps_both_dates(self):
        """Azure files `gpt-5` under that name with a 2027 date. The bare id
        has to carry both, and the run decides on the nearest."""
        idx = check.index_models([
            {"model_id": "gpt-5", "provider": "Microsoft Azure / Foundry",
             "shutdown_date": "2027-02-09",
             "source_quote": "| gpt-5 | 2025-08-07 | GA | 2027-02-09 | — |"},
            {"model_id": "gpt-5-2025-08-07", "provider": "OpenAI",
             "shutdown_date": "Dec 11, 2026",
             "replacement_model": "gpt-6.2-sol", "source_quote": self.ROW},
        ])
        self.assertEqual(len(idx["gpt-5"]), 2)
        self.assertEqual({r["provider"] for r in idx["gpt-5"]},
                         {"Microsoft Azure / Foundry", "OpenAI"})


class TestTheSuiteCannotReachTheInternet(unittest.TestCase):
    def test_a_real_address_is_refused_loudly(self):
        with self.assertRaises(AssertionError):
            check.main(["--data-url", "https://referencesource.org/x.json"])

    def test_the_default_confirmation_address_is_refused_too(self):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "data.json")
            with open(path, "w") as fh:
                json.dump({"records": LIVE_RECORDS}, fh)
            with self.assertRaises(AssertionError):
                with contextlib.redirect_stdout(io.StringIO()):
                    check.main(["--data-url", "file://" + path, "--today", TODAY,
                                "--models", "old-model"])
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestFoldedRecord(unittest.TestCase):
    """Two providers, one record: the second provider's coming date is read.

    The dataset files Azure's and OpenAI's rows for `gpt-4.1-mini` as one
    record, Azure's leading and OpenAI's under `disagreements`. Up to 1.2.0
    only the lead was read, so a workflow on OpenAI's API was told 14 April
    2027 and passed five weeks before OpenAI's own 14 January.
    """

    AZ = "https://learn.microsoft.com/schedule"
    OA = "https://developers.openai.com/api/docs/deprecations.md"

    def folded(self, lead_date="2027-04-14", other_date="Jan 14, 2027"):
        row = "| **Jan 14, 2027** | GPT-4.1 mini (`gpt-4.1-mini-2025-04-14`) | Deprecated | `gpt-6-luna` | Oct 14, 2026 |"
        return [
            {"provider": "OpenAI", "model_id": "gpt-4.1-mini-2025-04-14",
             "shutdown_date": "Jan 14, 2027", "id": "gpt-4-1-mini-2025-04-14",
             "source": self.OA, "source_quote": row},
            {"provider": "Microsoft Azure / Foundry", "model_id": "gpt-4.1-mini",
             "shutdown_date": lead_date, "id": "gpt-4-1-mini",
             "url": "https://referencesource.org/x/gpt-4-1-mini/",
             "source": self.AZ, "source_quote": "| gpt-4.1-mini | 2027-04-14 |",
             "also_reported": [{"field": "replacement_model", "value": "gpt-6-luna",
                                "source": self.OA}],
             "disagreements": [{"field": "shutdown_date", "versions": [
                 {"value": lead_date, "source": self.AZ, "source_quote": "az"},
                 {"value": other_date, "source": self.OA, "source_quote": row}]}]},
        ]

    def run_main(self, records, *extra):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "data.json")
            with open(path, "w") as fh:
                json.dump({"records": records}, fh)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = check.main(["--data-url", "file://" + path, "--today",
                                 "2026-12-07", "--check-url", "off",
                                 "--models", "gpt-4.1-mini"] + list(extra))
            return rc, out.getvalue()
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_second_providers_earlier_date_decides(self):
        rc, out = self.run_main(self.folded(), "--days", "60")
        self.assertEqual(rc, 1)
        self.assertIn("2027-01-14  in 38 days  [OpenAI]", out)
        self.assertIn("also: 2027-04-14 — Microsoft Azure / Foundry", out)
        self.assertIn("GPT-4.1 mini (`gpt-4.1-mini-2025-04-14`)", out)
        # The count printed is the dataset's, not the unfolded list's.
        self.assertIn("2 records", out)

    def test_provider_filter_still_limits(self):
        rc, out = self.run_main(self.folded(), "--days", "60",
                                "--provider", "azure")
        self.assertEqual(rc, 0)
        self.assertNotIn("[OpenAI]", out)

    def test_a_past_second_date_is_not_read(self):
        recs = self.folded(other_date="Sep 1, 2026")
        got = check.unfold(recs, datetime.date(2026, 12, 7))
        self.assertEqual(len(got), len(recs))

    def test_a_hedged_lead_is_left_alone(self):
        recs = self.folded(lead_date="Not sooner than February 5, 2027")
        got = check.unfold(recs, datetime.date(2026, 12, 7))
        self.assertEqual(len(got), len(recs))

    def test_folded_date_is_not_put_to_the_live_check(self):
        got = check.unfold(self.folded(), datetime.date(2026, 12, 7))
        extra = [r for r in got if r.get("_folded")]
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0]["provider"], "OpenAI")
        self.assertEqual(extra[0]["replacement_model"], "gpt-6-luna")
        with mock.patch.object(check, "confirm_live") as asked:
            d = tempfile.mkdtemp()
            try:
                path = os.path.join(d, "data.json")
                with open(path, "w") as fh:
                    json.dump({"records": self.folded()}, fh)
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    check.main(["--data-url", "file://" + path, "--today",
                                "2026-12-07", "--models", "gpt-4.1-mini",
                                "--check-url", "http://127.0.0.1:9/api/check"])
            finally:
                shutil.rmtree(d, ignore_errors=True)
            asked.assert_not_called()
            self.assertIn("second provider's date", out.getvalue())


# ---------------------------------------------------------------------------
# 1.3.0: the files an AI agent is told to follow.
# ---------------------------------------------------------------------------


class TestAgentInstructionFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, rel, text):
        path = os.path.join(self.dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def test_a_skill_file_inside_a_dot_directory_is_scanned(self):
        # The whole point: `.claude` was skipped as a dot directory, so no
        # release before 1.3.0 could see a skill file even when asked to.
        self.write(os.path.join(".claude", "skills", "a", "SKILL.md"),
                   'model: "gpt-4o"\n')
        hits = check.scan_repo(self.dir, check.DEFAULT_GLOBS, {"gpt-4o"})
        self.assertEqual(hits, {"gpt-4o": [
            os.path.join(".claude", "skills", "a", "SKILL.md")]})

    def test_the_other_instruction_shapes_are_scanned(self):
        self.write("CLAUDE.md", "Use gpt-4o here.\n")
        self.write("AGENTS.md", "Summariser: gpt-4o\n")
        self.write(os.path.join(".cursor", "rules", "m.mdc"), "gpt-4o\n")
        self.write(".cursorrules", "gpt-4o\n")
        self.write(os.path.join(".github", "copilot-instructions.md"),
                   "gpt-4o\n")
        hits = check.scan_repo(self.dir, check.DEFAULT_GLOBS, {"gpt-4o"})
        self.assertEqual(len(hits["gpt-4o"]), 5, hits)

    def test_a_readme_is_still_not_scanned(self):
        # Prose about model names is not a pin, which is why the instruction
        # files are named one by one instead of adding `**/*.md`.
        self.write("README.md", "We used to use gpt-4o.\n")
        self.assertEqual(check.scan_repo(self.dir, check.DEFAULT_GLOBS,
                                         {"gpt-4o"}), {})

    def test_the_line_is_captured_for_an_instruction_file_only(self):
        self.write(os.path.join(".claude", "skills", "a", "SKILL.md"),
                   "# A\n\nConfigure: gpt-4o\n")
        self.write(os.path.join("src", "app.py"), 'M = "gpt-4o"\n')
        lines = {}
        check.scan_repo(self.dir, check.DEFAULT_GLOBS, {"gpt-4o"},
                        lines_out=lines)
        self.assertEqual([(n, t) for _rel, n, t in lines["gpt-4o"]],
                         [(3, "Configure: gpt-4o")])

    def test_an_id_at_the_end_of_a_sentence_is_a_pin(self):
        self.write("AGENTS.md", "Summarising agent: use gpt-4-turbo.\n")
        hits = check.scan_repo(self.dir, check.DEFAULT_GLOBS, {"gpt-4-turbo"})
        self.assertEqual(sorted(hits), ["gpt-4-turbo"])

    def test_a_dot_before_an_identifier_character_still_blocks(self):
        m = check.pin_matcher({"gpt-4o"})
        self.assertFalse(m.search('require("gpt-4o.json")'))
        self.assertFalse(m.search("openai.gpt-4o-mini"))
        self.assertTrue(m.search("Use gpt-4o."))
        self.assertTrue(m.search('model: "gpt-4o"'))


class TestRegionScopedShutdowns(unittest.TestCase):
    """A Bedrock row covering three regions is not a retirement everywhere."""

    REC = {"id": "r", "model_id": "mdl-v1:0", "provider": "AWS Bedrock",
           "shutdown_date": "2026-11-13",
           "regions": "ap-northeast-2, ap-south-1, ap-southeast-1",
           "url": "https://example.invalid/r/",
           "source": "https://example.invalid/legacy",
           "source_quote": "mdl-v1:0 | ap-northeast-2 | November 13, 2026"}

    def run_main(self, extra):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "data.json")
            with open(path, "w") as fh:
                json.dump({"records": [self.REC]}, fh)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = check.main(["--data-url", "file://" + path, "--today",
                                   "2026-12-17", "--models", "mdl-v1:0",
                                   "--check-url", "off"] + extra)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        return code, out.getvalue()

    def test_the_regions_are_named_in_the_row(self):
        code, out = self.run_main([])
        self.assertEqual(code, 1)
        self.assertIn("AWS Bedrock, 3 named regions", out)
        self.assertIn("ap-northeast-2", out)

    def test_a_region_you_do_not_use_decides_nothing(self):
        code, out = self.run_main(["--regions", "us-east-1"])
        self.assertIn("Published for other regions only", out)
        head = out.split("Published for other regions only")[0]
        self.assertNotIn("ALREADY RETIRED", head)
        self.assertEqual(code, 0)

    def test_a_region_you_do_use_still_fails_the_build(self):
        code, out = self.run_main(["--regions", "us-east-1,ap-south-1"])
        self.assertIn("ALREADY RETIRED", out)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
