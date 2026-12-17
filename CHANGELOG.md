# Changes

## 1.3.0 (2026-12-17)

- **It now reads the files an AI agent is told to follow.** `SKILL.md`,
  `AGENTS.md`, `AGENT.md`, `CLAUDE.md`, `GEMINI.md`, Cursor `.mdc` rules,
  `.cursorrules`, `.clinerules`, `.windsurfrules` and
  `copilot-instructions.md` are in the default scan, and the scan now walks
  the dot directories those files live in (`.claude/`, `.agents/`, `.cursor/`,
  `.gemini/`, `.codex/`, `.opencode/`, `.windsurf/`, `.kilocode/`, `.roo/`),
  which it never did before — so up to 1.2.1 even `--glob "**/*.md"` found
  nothing inside `.claude/skills/`. A model ID written in one of these is the
  model a coding agent will use. On 17 December 2026 GitHub's code search
  found one retired Claude ID in 2,214 `SKILL.md` files, 665 `CLAUDE.md`, 392
  `AGENTS.md`, 74 Cursor rule files and 51 `copilot-instructions.md`.
- **For those files the run prints the line itself**, with its number, under
  the file it was found in. An ID in an instruction file is sometimes an
  example, a provider's own output, or the "before" half of a migration note,
  so the maintainer should see the line and judge. Ordinary source files are
  unchanged: the file name only.
- **A model ID at the end of a sentence is now a pin.** `use gpt-4-turbo.`
  was missed by every earlier release, because a following `.` was read as the
  start of a longer identifier. A dot blocks a match only where an identifier
  character follows it, so `gpt-4o.json` and `openai.gpt-4o` are still not
  pins. This matters most in prose, which is what the new files are.
- **A shutdown published for named regions says so.** AWS Bedrock's legacy
  table files some shutdowns against particular regions. Up to 1.2.1 one of
  those printed as a plain retirement:
  `anthropic.claude-3-5-sonnet-20241022-v2:0` came back as ALREADY RETIRED on
  the strength of a row covering ap-northeast-2, ap-south-1 and
  ap-southeast-1, telling a reader in us-east-1 that a model they can still
  call is gone. The row now prints `[AWS Bedrock, 3 named regions]` with the
  regions named above the quoted sentence.
- **New input `regions:`** — the regions you deploy in. With it set, a date
  published for regions you did not name decides nothing: those rows are
  listed under "Published for other regions only" instead of failing the
  build. Without it every region-scoped date still counts, because a run that
  is not told which regions you use cannot know.
- A ready-made skill for maintainers is in `skill/model-retirement-check/`:
  drop it into `.claude/skills/` or `.agents/skills/` and an agent can read
  one ID's dates with `curl -s
  https://referencesource.org/models/<model-id>.json`.

## 1.2.1 (2026-12-07)

- **If your workflow calls OpenAI's own API with `gpt-4o-mini`, `gpt-4.1` or
  `gpt-4.1-mini`: every earlier release told you 14 April 2027, which is
  Microsoft's date for Azure. OpenAI switches all three off on its own API on
  14 January 2027, and this release says so.** Where two providers publish a
  row for one model id, the dataset files them as one record: the first
  provider's date leads and the other's is listed beside it as a
  disagreement. Up to 1.2.0 only the leading date was read. From 1.2.1 a
  second provider's date that is still to come is read as well, printed under
  that provider's name with its own page and sentence, and the earliest
  decides, as it always has between separate records. On the dataset of 7
  December 2026 this moves 13 ids to an earlier date, five of them inside a
  60-day window: the three above, `claude-opus-4-5` (22 January, Google's
  partner-model schedule) and `mistral-large-2512` (12 January, IBM
  watsonx.ai), plus `gpt-oss-120b` on Together AI (9 December). `provider:`
  still limits a run to the platforms you use.
- **What it still does not read, on purpose.** A second provider's date that
  has already passed (reading those would call a model retired everywhere on
  the strength of one platform's row), and any second date on a record whose
  first provider gave no plain date. Both pass as they did before.
- A date read this way is not put to the live check, which answers for the
  record's first provider; the run says so on that line.
- The bare `gpt-4o`, `gpt-4o-mini`, `gpt-4.1` and `gpt-4.1-mini` are now in
  the dataset as OpenAI records in their own right. OpenAI's row prints only
  the dated snapshots; its model page gives the bare id and its API returns
  the same shutdown date for it.

## 1.2.0 (2026-12-06)

- **A provider row that names several model ids is now an answer under each of
  them. Upgrade if you pin `gpt-5`, `gpt-5-mini`, `gpt-5-nano`, `gpt-5-pro`,
  `o3` or `o3-pro`: every earlier release passed your build, and OpenAI
  switches all six off on its own API on 11 December 2026.** OpenAI's
  deprecations table puts the bare id and the dated id in one cell —
  `` | **Dec 11, 2026** | `gpt-5`, `gpt-5-2025-08-07` | Deprecated | ... | `` —
  and the dataset files that row under the dated id. So a workflow pinning
  `gpt-5` matched only Microsoft's Azure row, which says 2027. The id that was
  answered for was the one almost nobody writes. The cell is the boundary, so
  the replacement model, which sits in its own column, is never given the
  deprecated model's date. 18 records gained ids this way, all OpenAI's; it is
  the only provider of the 24 in the dataset that packs ids into one cell.
- **Each row prints `referencesource.org/models/<the id you pinned>/`**, the
  one address that answers for that id with the days left counted on the day
  you read it. The record link above it is one provider's filing under its own
  id, which — as the change above shows — is not always the id in your file.

## 1.1.0 (2026-11-16)

- **Every date that decides a run is confirmed against the live record before
  it is believed.** One small request per date to
  `https://referencesource.org/api/check`, at most 20 a run, the dates that
  would fail the build first. A date the live record no longer states is
  reported and not counted, so a stale copy of the dataset cannot fail a build.
  If the check cannot be reached, the downloaded date stands and the run says
  so. `check-url: off` skips it.
- **Each row prints the provider's own page and the sentence the date was read
  from**, not only a link to our page about it.
- **Reads two more date spellings.** `8 August 2026` (IBM watsonx.ai, 19
  models) and SambaNova's month-first `6/9/2026` (16 models). Both were
  reported as "a date this check could not read" before; every dated record in
  the dataset is now read.
- **Says when the dataset is past its own stale-after date.**
- **Says what it sends.** Requests carry
  `model-retirement-check/<version> (+this repository; caller=<4 hex>)`. The
  `caller` value is 16 bits of a hash of the repository's numeric id, shared by
  thousands of repositories, there so distinct users can be counted without
  being identified. `caller-id: off` removes it. Every run prints the exact
  string it sent.
- `v1` now points at this release. Until this release `v1` still named the
  first commit of 2026-09-08, which understood only `YYYY-MM-DD` dates and
  whose `glob` input matched every file.

## 1.0.0 (2026-09-08)

- First release: scan a repository for pinned model IDs and fail the build when
  one is retired or retires within `days`.
