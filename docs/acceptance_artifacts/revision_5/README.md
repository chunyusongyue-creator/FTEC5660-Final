# Revision 5 acceptance record

Model: `three-statement-dcf-5` · Fixed-demo PIT: `2025-03-30` · Data basis:
`FIXED_DEMO_FROZEN_SEED` · No paid API call.

The machine-readable record is [`acceptance_summary.json`](acceptance_summary.json).
It is generated from the same reviewed model/export state as the web page.

## Artifacts

The seven verified formal artifacts are published in
[`formal_exports/`](formal_exports/) so they can be reviewed from a clean clone.
Their SHA-256 values are recorded in `acceptance_summary.json`; the runtime paths
under `outputs/` in the acceptance record are local and ignored by Git.

- Fixed-demo forecast snapshot:
  [`midea_2025_forecast_three-statement-dcf-5.json`](formal_exports/midea_2025_forecast_three-statement-dcf-5.json).
- Forecast-vs-actual workbook:
  [`AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx`](formal_exports/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx).
- Backtest workbook:
  [`AlphaResearch_Midea_Financial_Backtest.xlsx`](formal_exports/AlphaResearch_Midea_Financial_Backtest.xlsx).
- Formal 16-sheet model workbook (includes `Fundamental Analysis`):
  [`Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.xlsx`](formal_exports/Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.xlsx).
- Formal JSON and Markdown with the same context hash and fundamental analysis:
  [`Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.json`](formal_exports/Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.json),
  [`Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.md`](formal_exports/Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.md).
- Standalone reviewed-basis fundamental JSON:
  [`Midea_000333_Fundamental_FixedDemo_2025-03-30.json`](formal_exports/Midea_000333_Fundamental_FixedDemo_2025-03-30.json).

The active V5 forecast snapshot is also available under `data/seed/` for reproducible
demo initialization.

## Verification

`python -m pytest tests -q` collected 487 tests and returned
**485 passed, 2 skipped, 1 warning** in the V5 acceptance full run.

The new fundamental suite (`tests/test_fundamentals.py`, 13 tests) passed, including
a local `127.0.0.1` OpenAI-compatible mock provider for both the JSON AI forecast
path and the real tool-calling investigation client path, plus reviewed Company
Report periods/ratios and no paid API call. The frontend static audit returned 0
findings and the offline DOM runtime tests passed.

The Company Report formal periods, growth and ratio analysis use the reviewed model
payload. The peer benchmark, filing-fact error audit, full-statement layer and raw
screening candidates remain separate and are explicitly labelled.

This section records the V5 acceptance run (2026-12-19). Current delivery status and
open validation items are in
[`docs/V5_DELIVERY_STATUS.md`](../../V5_DELIVERY_STATUS.md).

## Historical evidence

The old real AI raw responses remain at
[`docs/acceptance_artifacts/G_ai_proposals.json`](../G_ai_proposals.json) with their
original hashes and execution records. They are labelled legacy/offline and are not
the default formal model or default display. The older model snapshots remain as
historical files; they do not constrain the current model.

No real paid API was called in this acceptance revision.

## Published artifact locations

The acceptance summary records the runtime paths under `outputs/`. The corresponding
verified release artifacts are published in `formal_exports/` within this directory,
retaining their original filenames and SHA-256 hashes. The old `outputs/` copies are
local runtime files and are intentionally not committed.

Historical AI responses remain legacy evidence and do not represent a new V5 live
API run.
