# Changes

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
