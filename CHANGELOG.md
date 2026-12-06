# Changes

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
