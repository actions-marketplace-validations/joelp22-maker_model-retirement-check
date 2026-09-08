#!/usr/bin/env python3
"""Tests for check.py. Stdlib only; run with `python3 test_check.py`.

These are here because the substring cases are the ones that would ship a
wrong answer silently. A build that fails on the wrong model is worse than one
that never checks, because the second kind gets fixed.
"""

import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check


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
]
TODAY = "2026-09-08"


def pins(text, records=None):
    idx = check.index_models(records or RECORDS)
    return check.find_pins(text, check.pin_matcher(set(idx)))


class TestParseDate(unittest.TestCase):
    def test_iso(self):
        self.assertEqual(check.parse_date("2026-10-01"),
                         datetime.date(2026, 10, 1))

    def test_non_breaking_hyphen_is_folded(self):
        # OpenAI prints the date with U+2011 so it does not wrap. Seven models
        # were invisible to the calendar for exactly this reason.
        self.assertEqual(check.parse_date("2026\u201103\u201126"),
                         datetime.date(2026, 3, 26))
        self.assertEqual(check.parse_date("2026\u201003\u201026"),
                         datetime.date(2026, 3, 26))

    def test_hedged_date_is_not_a_date(self):
        self.assertIsNone(check.parse_date("Not sooner than September 1, 2027"))
        self.assertIsNone(check.parse_date(""))
        self.assertIsNone(check.parse_date(None))

    def test_impossible_date_is_rejected(self):
        self.assertIsNone(check.parse_date("2026-02-31"))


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
        return check.main(["--data-url", self.url, "--today", TODAY] + list(extra))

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

    def test_two_operators_same_date_in_the_past(self):
        self.assertEqual(self.run_check("--models", "twinned-model",
                                        "--today", "2027-01-01", "--days", "1"), 1)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
