# Reviewed-basis fundamental analysis and extraction

This revision adds a deterministic fundamental-analysis layer while keeping the existing
review, RAG, Wiki, AI proposal, Offline Replay and approval architecture. Python is still
the only engine that computes a reported financial figure.

## 1. Data basis

The analysis reads the **final reviewed model payload** (`model.run`), not the raw
`facts` table. Verified review corrections and the exact PIT/workspace snapshot flow
through the same payload as the forecast, WACC, DCF and exports. The analysis covers
only actual history years (`history_years`); a Q4/current-year anchor estimate is not
silently mixed into the historical ratios.

The extracted fields retain period, unit, source filing, page, source chunk, publication
date, accounting basis, review status, correction status and missing status. New field
categories include:

- EPS, weighted/diluted share counts, dividend-plan share base, cash dividends and
  total cash dividends;
- share capital, treasury stock and per-10-share dividends;
- gross interest expense and interest income from the finance-income note (segment
  `利息收入/利息支出` lines are never used as a substitute);
- trading/derivative/financial-instrument assets, other equity investments and other
  non-current financial assets;
- prepayments, other receivables, contract assets, non-current assets/liabilities,
  debt investments and other debt investments.

Units are per field (`CNY`, `CNY_thousand`, `CNY_per_share`, `CNY_per_10_shares`,
`thousand_shares`, `shares`, `ratio`, `multiple`, `days`). A missing line and a
disclosed zero are different states. Optional lines that a company does not report
(for example `debt_investments`) remain in `missing`/`missing_anywhere` but do not block
the model-required-field readiness flag.

## 2. Model changes

- **Dividend payout**: default = disclosed cash dividends / consolidated net profit.
  A missing disclosure falls back to 0 and emits `PAYOUT_MODEL_DEFAULT`. The model
  applies the ratio to consolidated net profit; NCI dividends are not separately
  attributed. A historical payout ratio is labelled `HISTORICAL_DERIVED`; an approved
  AI change is labelled `AI_APPROVED_ASSUMPTION`.
- **NCI**: deducted in the EV→equity bridge at disclosed book value
  (total equity less parent-attributable equity), never assumed to be zero.
- **Non-operating financial assets**: explicitly extracted financial-instrument lines
  are added to the EV→equity bridge. Strategic long-term equity investments and
  investment property are deliberately excluded and disclosed.
- **Extraction units**: each field carries its own unit; the accounting unit for the
  model statements remains CNY thousand.
- **WACC**: manual or dated CAPM, with per-input source and date, bilingual warnings and
  limitations. The extracted gross interest expense is a historical effective cost,
  never a market cost of debt or a substitute for net finance income.

## 3. Metric categories

All formulas, definitions, source fields and statuses are returned by the backend in
English and Chinese:

| Category | Examples |
|---|---|
| Profitability | gross/operating/EBIT/EBITDA/net margin, ROA, parent ROE, ROIC, ROCE, NOPAT |
| DuPont | parent net margin, asset turnover, parent equity multiplier, reconciled ROE product |
| Liquidity | current, quick (approximate), cash ratios |
| Solvency | total liabilities/assets, interest-bearing debt/equity, interest coverage, net debt/EBITDA |
| Operating efficiency | asset/receivables/inventory/payables turnover, DSO, DIO, DPO, CCC |
| Cash-flow quality | CFO/net profit, CFO/revenue, CFO−CapEx FCF, FCFF, FCFE, margin and CapEx/D&A ratios |
| Growth | year-over-year growth for key lines and EPS; CAGR only with at least two periods |
| Shareholder returns | EPS, book value/share, cash dividends, parent and consolidated payout, retention |
| Value creation | historical ROIC, current model WACC, economic spread, EVA |
| Market valuation | share price, market cap, market EV, P/E, P/B, P/S, EV/Revenue, EV/EBIT, EV/EBITDA, yields |

Average-balance metrics require the previous visible year. Negative/zero equity,
negative EBITDA or zero/negative profit produce N/A where the ratio would be
misleading. FCF (CFO−CapEx) and FCFF (NOPAT + D&A − CapEx − ΔNWC) are distinct and
labelled separately.

## 4. Market inputs

Market inputs are optional user entries: share price, price date, shares outstanding
and equity market value. No external market-data API is called. Missing inputs produce
N/A multiples, not fabricated values. The market enterprise value is:

`market cap + interest-bearing debt + NCI − eligible cash − non-operating financial assets`

This is distinct from the DCF enterprise value. The market multiples use the latest
historical year in the payload. A user-provided share price requires a date. The API
rejects non-positive/non-finite inputs.

## 5. API and UI

- `POST /api/model/000333/fundamentals` recomputes the analysis from the exact current
  page state (Traditional, AI-assisted or What-if) with the page's WACC and optional
  market inputs. `expected_context_hash` prevents stale page state.
- The Financial Modelling page now has a **Fundamental Analysis** panel: key KPI cards,
  trend charts, DuPont, ROIC/WACC, expandable category tables, formula/definition
  panels, source fields and a statement-input table. Market inputs are editable and
  preserved across language switches; they are sent to the backend and included in
  exports.
- The page, JSON, Markdown and Excel use the same backend analysis. The Excel workbook
  includes a `Fundamental Analysis` sheet in addition to the existing sheets.
- Company Report formal financial performance, growth, ratio analysis and the
  reviewed-basis block use the final reviewed model payload. Investigation tools expose
  the same base (`get_fundamental_analysis` and a reviewed summary/periods in
  `get_company_profile`). The peer benchmark, filing-fact error audit, full-statement
  layer and screening candidates remain separate and explicitly labelled.
- The AI forecast prompt receives a compact reviewed-basis fundamental summary. Every
  AI proposal still requires approval and emits no real provider call in offline tests.
  Verified review-session corrections are passed into the investigation context.

## 6. Verification

Offline verification includes:

- `tests/test_fundamentals.py` — formulas, DuPont identity, market EV,
  missing-vs-zero, reviewed corrections, extraction units, API validation, exports,
  Company Report/tool integration, local mock HTTP coverage for the JSON AI forecast
  path and the real tool-calling investigation client path, and UI wiring;
- `tests/test_financial_model.py`, `test_review_pipeline.py`,
  `test_p0_financial_reliability.py` — independent DCF and equity-bridge recomputation;
- `tests/test_ai_scope_replay_comparison.py` — archive/replay scope and approval gates;
- `tests/test_i18n_integrity.py`, `test_frontend_runtime.py` — bilingual key parity and
  frontend runtime.

No test calls a paid API. The local mock provider is `127.0.0.1` only.

## 7. Deliberate limitations

- Market inputs are illustrative user data; the bundled system has no live market feed.
- Strategic long-term equity investments and investment property are not added to the
  equity bridge.
- Historical EVA applies the current model WACC to historical NOPAT; it is not a
  historical cost-of-capital reconstruction.
- The model's payout ratio is applied to consolidated net profit; NCI dividends are not
  separately attributed.
- The filing-fact error audit, full-statement evidence layer, peer benchmark and raw
  screening candidates are not overwritten by the reviewed analysis; they stay in
  separate, explicitly labelled sections so original-filing provenance is preserved.
