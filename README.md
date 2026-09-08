# model-retirement-check

A GitHub Action that fails your build when an AI model your repo pins is
already retired, or shuts down within the next N days.

A model ID in a config file is a dependency with an expiry date, and nothing in
the toolchain treats it as one. `pip` warns you about a yanked package. Nothing
warns you that `gpt-4o` stops answering on a Thursday in October — you find out
from a 404 in production.

```yaml
- uses: joelp22-maker/model-retirement-check@v1
  with:
    days: 60
```

That is the whole setup. It scans the repo for model IDs it recognises, looks
each one up, and exits non-zero if anything is inside the window.

## What it checks against

[referencesource.org's AI model deprecation and retirement dataset][ds] — 367
records covering OpenAI, Anthropic, Google Vertex AI, Azure / Microsoft
Foundry, AWS Bedrock, Cohere and Mistral. Every record carries the provider's
own lifecycle page and a verbatim quote of the row the date was read from, so
when the Action fails your build you can click through and see the sentence it
is acting on.

The dataset is re-checked on a schedule and every page shows its last-checked
date. The Action prints the dataset's `last_verified` on every run, because a
build failure you cannot date is a build failure you will ignore.

[ds]: https://referencesource.org/ai-model-deprecation-and-retirement/

## Output

```
model-retirement-check — 367 records, dataset last verified 2026-09-01
scanned . for 389 known model IDs

RETIRING WITHIN 60 DAYS (1):
  gpt-4o                             2026-10-01  in 23 days  [Microsoft Azure / Foundry]
      https://referencesource.org/ai-model-deprecation-and-retirement/2024-05-13-gpt-4o/
      also: 2027-04-14 — OpenAI
      pinned in: src/llm.py, config/models.yaml

::error::1 pinned model(s) retired or retiring within 60 days
```

It also writes a short summary to the job summary panel.

## Inputs

| input | default | what it does |
|---|---|---|
| `days` | `60` | fail when a pin retires within this many days |
| `models` | — | explicit comma/newline separated IDs; skips the scan |
| `path` | `.` | directory to scan |
| `glob` | — | comma separated globs, replacing the defaults |
| `provider` | — | restrict to one operator's dates, e.g. `OpenAI` |
| `data-url` | the dataset | override only to pin a mirror |
| `on-error` | `warn` | `warn` or `fail` when the dataset can't be fetched |

## Three decisions worth knowing about

**One model ID often has several dates.** `gpt-4o` is served by OpenAI and by
Azure on different schedules, and some operators publish a row per version
against a name you pin unversioned. The Action does not pick a winner: it
reports every date and decides the exit code on the **soonest one still in the
future**, because that is the first day something breaks. Set `provider` when
you know where you run and want only that operator's schedule.

**A hedged date never fails a build.** Anthropic publishes "Not sooner than
September 1, 2027" for some models — a floor, not a schedule. Anything that is
not exactly one calendar date is listed separately and never counted. Turning a
provider's deliberate hedge into a red build would be putting words in their
mouth.

**A network failure warns, it does not fail.** A check that breaks builds for
unrelated reasons gets deleted from the workflow, and then you have no check at
all. Set `on-error: fail` if you would rather block.

## Substring matching, and why the scan is narrow

`gpt-4o` is a substring of `gpt-4o-mini`. Matching naively would report the
wrong retirement for the wrong model, which is worse than not checking, because
you would act on it. Every match must have a non-identifier character on both
sides, so `gpt-4o-mini` and `gpt-4o-2024-05-13` are never read as pins of
`gpt-4o`. AWS Bedrock IDs like `ai21.jamba-1-5-large-v1:0` are matched whole.

The default scan covers source files and config formats, not prose — a README
mentioning a model name is not a pin. It skips `node_modules`, `vendor`,
`.venv`, `dist`, `build` and friends, and any file over 2 MB.

If your repo *contains* a model catalogue as data, the default `**/*.json` will
find every ID in it. Narrow with `glob`, or use `models` and be exact.

## Requirements

Python 3.8+ on the runner, which every `ubuntu-*`, `macos-*` and
`windows-*` image has. No dependencies, no network beyond one GET of the
dataset, no token.

## Tests

```bash
python3 test_check.py
```

27 tests, standard library, no network — the dataset is stubbed over `file://`.
The substring cases are the ones that matter and they are covered explicitly.

The suite is mutation-tested rather than merely green: deleting the trailing
lookaround, dropping the non-breaking-hyphen fold, or removing the sort keys
each turn it red. That last one is not hypothetical — two operators publishing
the same date for one ID crashed the first version, and no test caught it until
it was run against the real data.

## Licence

MIT. The dataset it reads is separately licensed; each record cites and links
its source, which is the point of it.
