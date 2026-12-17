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
each one up, and exits non-zero if anything is inside the window. Every row it
prints carries the provider's own page and the sentence on it that states the
date, so a red build can be checked by clicking once.

Source and configuration files, **and the files an AI agent is told to
follow**: `SKILL.md`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, Cursor `.mdc`
rules, `.cursorrules`, `copilot-instructions.md`, including the ones inside
`.claude/`, `.agents/` and `.cursor/`. A model ID written there is the model a
coding agent will use. For those files the run prints the line itself, with its
number, because an ID in an instruction file is sometimes an example rather
than a pin and the maintainer is the one who can tell.

**One ID, without the Action**, from a script or from an agent's own skill:

```
curl -s https://referencesource.org/models/gpt-4-turbo.json
```

No key. The `answer` field is one sentence; each entry in `records` is one
platform's `shutdown` date with the provider's page and the sentence it was
read from. A ready-made skill wrapping that call is in
[skill/model-retirement-check/](skill/model-retirement-check/SKILL.md) — drop
it into `.claude/skills/` or `.agents/skills/`.

`@v1` follows releases of version 1. Pin `@v1.3.0` if you would rather choose
when to move; [CHANGELOG.md](CHANGELOG.md) says what each release changed.

A red build tells you when you next push. To be told when a date is published,
moved or withdrawn whether or not anyone pushes, watch the releases of
[ai-model-shutdown-alerts](https://github.com/joelp22-maker/ai-model-shutdown-alerts)
(one a week, from GitHub, no sign-up) or subscribe to your provider's issue
there.

## What it checks against

[referencesource.org's AI model deprecation and retirement dataset][ds]: 1,050
records as of 2026-11-16, from 24 published schedules of 20 operators. OpenAI,
Anthropic, Azure / Microsoft Foundry, AWS Bedrock, Google (Vertex AI, the
Gemini Developer API, and the Agent Platform's open-model and partner-model
pages), Cohere, Mistral, Groq, Cerebras, xAI, DeepSeek, Moonshot AI, Together
AI, SambaNova, IBM watsonx.ai, Oracle, Databricks, Nebius, Alibaba Cloud and
GitHub Copilot. Every record carries the provider's own lifecycle page and a
verbatim quote of the row the date was read from. The Action prints the live
record count on every run, so you never have to trust the number in a README.

The dataset is re-checked on a schedule and every page shows its last-checked
date. The Action prints the dataset's `last_verified` on every run, because a
build failure you cannot date is a build failure you will ignore. If the
dataset is past its own stale-after date the run says that too, in the log and
in the job summary.

It is a compilation, not an authority. The authority is the provider's page,
which is why each row links it and quotes it.

[ds]: https://referencesource.org/ai-model-deprecation-and-retirement/

## Output

What a run printed on 2026-12-06 for a repo pinning five models in two files
(`--check-url off`, so there are no live-confirmation lines):

```
this run names itself to referencesource.org as: model-retirement-check/1.2.1 (+https://github.com/joelp22-maker/model-retirement-check)
model-retirement-check — 1080 records, dataset last verified 2026-10-12
scanned . for 1108 known model IDs

ALREADY RETIRED (3):
  claude-3-7-sonnet-20250219         2026-02-19  290 days ago  [Anthropic]
      https://referencesource.org/ai-model-deprecation-and-retirement/claude-3-7-sonnet-20250219/
      today's date for this id: https://referencesource.org/models/claude-3-7-sonnet-20250219/
      provider's page: https://platform.claude.com/docs/en/about-claude/model-deprecations.md
      it says: "| February 19, 2026 | `claude-3-7-sonnet-20250219` | `claude-sonnet-5-5` |"
      pinned in: src/agent.py
  gemini-2.5-flash                   2026-10-20  47 days ago  [Google (Vertex AI)]
      https://referencesource.org/ai-model-deprecation-and-retirement/gemini-2-5-flash/
      today's date for this id: https://referencesource.org/models/gemini-2.5-flash/
      provider's page: https://cloud.google.com/vertex-ai/generative-ai/docs/learn/model-versioning
      it says: "gemini-2.5-flash | June 17, 2025 | October 20, 2026 | gemini-3.8-flash or gemini-3.5-flash-lite |"
      pinned in: config/models.yml
  o3-mini                            2026-10-23  44 days ago  [OpenAI]
      https://referencesource.org/ai-model-deprecation-and-retirement/o3-mini-2025-01-31/
      today's date for this id: https://referencesource.org/models/o3-mini/
      provider's page: https://developers.openai.com/api/docs/deprecations.md
      it says: "| October 23, 2026 | `o3-mini-2025-01-31` \| `o3-mini` | `gpt-5.6-sol` |"
      also: 2026-11-19 — Microsoft Azure / Foundry
      pinned in: config/models.yml

RETIRING WITHIN 60 DAYS (1):
  gpt-5                              2026-12-11  in 5 days  [OpenAI]
      https://referencesource.org/ai-model-deprecation-and-retirement/gpt-5-2025-08-07/
      today's date for this id: https://referencesource.org/models/gpt-5/
      provider's page: https://developers.openai.com/api/docs/deprecations.md
      it says: "| **Dec 11, 2026** | `gpt-5`, `gpt-5-2025-08-07` | Deprecated | `gpt-6.2-sol` | Jun 11, 2026 |"
      also: 2027-02-09 — Microsoft Azure / Foundry
      pinned in: src/agent.py

Dated, but further out than 60 days (1):
  text-embedding-3-small             2028-02-09  [Microsoft Azure / Foundry]

::error::4 pinned model(s) retired or retiring within 60 days
```

The `gpt-5` row is the reason 1.2.0 exists. OpenAI's table names the bare id
and the dated id in one cell, and the dataset files that row under
`gpt-5-2025-08-07`; before 1.2.0 the scan matched `gpt-5` only against
Microsoft's Azure row, which says 2027, and the build passed. A record now
answers under every id in its own cell of the provider's row. The replacement
model is in a different cell, so it never inherits the date.

That run was made from a laptop, so the name on its first line carries no
`caller` value; on GitHub Actions it ends `; caller=3fa9)` or similar. See
[What it sends](#what-it-sends).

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
| `check-url` | `https://referencesource.org/api/check` | where deciding dates are confirmed; `off` skips it |
| `caller-id` | `auto` | `off` sends no caller bucket (see below) |

## What it sends

Two kinds of request, both to referencesource.org, and nothing else:

1. **One download of the dataset** (`data-url`).
2. **One small request per date that decides the run**, at most 20, to
   `check-url`. Each asks one question: does record *X* still state shutdown
   date *Y*? The parameters are the dataset's name, the record's id, the word
   `shutdown_date` and the date. Not your repository, not your file paths, not
   the list of models you pin beyond the ids being asked about.

Both carry this user agent:

```
model-retirement-check/1.2.1 (+https://github.com/joelp22-maker/model-retirement-check; caller=3fa9)
```

`caller` is there so we can tell five repositories using this from one
repository running it five times, which is the only usage figure an Action's
author can get: GitHub publishes no install count. It is the first four hex
characters of SHA-256 over your repository's numeric id. Four characters is
65,536 possible values across every repository on GitHub, so each value is
shared by thousands of repositories and cannot be worked back to yours, by us
or by anyone. It is not sent outside GitHub Actions.

Set `caller-id: off` and it is gone. Set `check-url: off` and the second kind
of request is never made. Every run prints the exact user agent it sent, so
you do not have to take this section's word for it. No token is used and no
cookie is set. The service is automated; nobody reads individual requests.

## Three decisions worth knowing about

**One model ID often has several dates.** `gpt-4o` is served by OpenAI and by
Azure on different schedules, and some operators publish a row per version
against a name you pin unversioned. The Action does not pick a winner: it
reports every date and decides the exit code on the **soonest one still in the
future**, because that is the first day something breaks. Set `provider` when
you know where you run and want only that operator's schedule.

**A hedged date never fails a build, and a date we cannot read says so.**
Anthropic publishes "Not sooner than September 1, 2027" for some models, and
Google publishes "May 28, 2027 or later" — floors, not schedules. Those are
listed separately and never counted, because turning a provider's deliberate
hedge into a red build is putting words in their mouth.

Every operator spells its dates differently and the dataset keeps the spelling,
so the Action reads `2026-10-01`, `October 23, 2026`, `Jan 20, 2027`,
`April 4th, 2026`, `8 August 2026` and `04/14/25`. Numeric dates like that last one are the only
risky ones — `05/04/26` is two different days depending on who printed it — so
the field order is not guessed per value, it is recorded per page against
evidence from that page, and a page not on the list has its numeric dates
reported as unreadable rather than assumed. "Unreadable" is deliberately a
separate heading from "hedged": one is a bug here, the other is the provider's
position, and reporting the first as the second is how a checker goes quiet
without anyone noticing.

**A network failure warns, it does not fail.** A check that breaks builds for
unrelated reasons gets deleted from the workflow, and then you have no check at
all. Set `on-error: fail` if you would rather block.

**A date is asked for twice before it decides anything.** The dataset is one
download, and a download can be a mirror, a cache, or a minute old. So each
date that would fail the build, and each one being trusted to keep it green, is
put to the live record: does it still state this date? When it does, the row
says `live record: confirmed just now`. When it does not, the row moves under
`NOT COUNTED` with both dates and a warning, and it neither fails the build
nor passes it. Failing your build on a date we have since corrected is the one
mistake this tool cannot afford. When the live check cannot be reached at all,
the downloaded date stands, the row says so, and nothing else changes: silence
is not an answer. A provider that respells the same day (`2026-10-01` becoming
`October 1, 2026`) has not moved a retirement, and that counts as confirmed.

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
`windows-*` image has. No dependencies and no token. The network use is the
two kinds of request under [What it sends](#what-it-sends).

## Tests

```bash
python3 test_check.py
```

79 tests, standard library. None of them reaches the internet, and that is
enforced rather than promised: every request the checker makes goes through
one function, and the suite replaces it with one that refuses anything but a
file or this machine's own loopback, where a small stand-in for the live check
runs. The substring cases are the ones that matter and they are covered
explicitly.

The suite is mutation-tested rather than merely green: deleting the trailing
lookaround, dropping the non-breaking-hyphen fold, or removing the sort keys
each turn it red. That last one is not hypothetical — two operators publishing
the same date for one ID crashed the first version, and no test caught it until
it was run against the real data.

Neither was the date reading. Until 2026-09-09 the Action understood only
`YYYY-MM-DD`, and reported the other 253 of 494 published dates as provider
hedges — an eight-operator claim backed by an Azure-and-half-of-OpenAI checker,
failing silently, which is the worst direction for this tool to fail in. Every
date test names a form taken from the live data, and the end-to-end tests for
it were run against the previous version first to confirm they go red.

## Licence

MIT. The dataset it reads is separately licensed; each record cites and links
its source, which is the point of it.
