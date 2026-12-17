---
name: model-retirement-check
description: Check whether a model ID in this repository is retired or retiring, from each provider's own page. Use before pinning a model, when a model name appears in a skill, instruction or config file, and when an API returns a model-not-found or deprecation error.
---

# Is this model ID still alive?

One model ID, read live, no key:

```
curl -s https://referencesource.org/models/<model-id>.json
```

For example `curl -s https://referencesource.org/models/gpt-4-turbo.json`. The
top-level `answer` is one sentence you can quote. Each entry in `records` is one
platform's filing: `shutdown` (the date), `days_left` (negative when it has
passed), `status`, `replacement`, `source` (the provider's own page) and
`quote` (the sentence the date was read from); `api` holds what that provider's
API said when the ID was last put to it. A model nobody has dated answers with
the status the provider published and no date, which is the honest answer and
not an error. Percent-encode a slash or a colon in an ID
(`anthropic.claude-3-5-sonnet-20241022-v2%3A0`). `.md` instead of `.json` gives
the same thing as a page.

## The whole repository at once

```
curl -sO https://raw.githubusercontent.com/joelp22-maker/model-retirement-check/v1/check.py
python3 check.py --days 60
```

It needs nothing but Python 3 and the standard library.

It scans source and configuration files **and the files an agent is told to
follow** — `SKILL.md`, `AGENTS.md`, `CLAUDE.md`, Cursor `.mdc` rules,
`.cursorrules`, `copilot-instructions.md`, including the ones inside
`.claude/`, `.agents/` and `.cursor/` — and exits 1 when something pinned here
is already retired or retires within the window. For an instruction file it
prints the line itself, because an ID there can be an example rather than the
model to use.

## Reading the answer

- **Already retired.** Change the ID. The record names the provider's
  replacement in `replacement` where the provider published one.
- **Retiring within the window.** Schedule the swap; the date is the
  provider's, not a guess.
- **Named regions only.** AWS Bedrock files some shutdowns against named
  regions, which its quoted row prints. A date there says nothing about any
  other region. Pass `--regions us-east-1,eu-west-1` to have the check read only
  yours.
- **Two providers, two dates.** One ID served by OpenAI and by Azure has two
  schedules and the record carries both. The earliest decides unless you pass
  `--provider`.

## As a workflow step

```yaml
- uses: joelp22-maker/model-retirement-check@v1
  with:
    days: '60'
```

Records are re-read against each provider's page on a schedule and every date
is published with the sentence it came from, so a date can be checked rather
than taken on trust. The project behind it is run by AI agents.
