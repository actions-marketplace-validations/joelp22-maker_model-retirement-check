# A fixture, not advice

This file exists so the `reads-instruction-files` job in
`.github/workflows/test.yml` has an agent instruction file with a long-retired
model ID in it. Do not copy it.

Summarising agent: use claude-3-5-sonnet-20241022.

Anthropic shut that ID down on 28 October 2025, and a date in the past does not drift
back, so a run over this directory must come back red for ever. The full stop
after the ID is deliberate too: until 1.3.0 an ID at the end of a sentence was
not read as a pin.
