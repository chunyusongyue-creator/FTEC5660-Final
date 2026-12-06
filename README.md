# AlphaResearch AI — FTEC5660 Final

Evidence-driven A-share financial research, financial-statement anomaly investigation,
human-governed financial review and deterministic three-statement/DCF modelling.

> **Status:** executable course/research prototype. It is **not** a commercial audit
> product, a fraud-determination system, an investment recommendation or an automated
> trading system. A screening alert is a review candidate, not a confirmed error.

## 1. Project Overview

AlphaResearch AI addresses a practical research problem: annual reports are long,
accounting comparatives change across disclosure versions, and an LLM answer alone is
not evidence. The project combines:

- deterministic PDF text/fact extraction and point-in-time (PIT) filtering;
- cross-disclosure-version comparison and restatement handling;
- deterministic financial anomaly screening;
- Planner → Investigator → Independent Verifier → Reflection agent workflow;
- a tool allowlist, tool cache and information-gain-based early stopping;
- an evidence registry with source filing, page and text provenance;
- historical RAG as untrusted investigation guidance;
- a human-approved Verified Wiki;
- human review and an AI-review gate before formal modelling;
- deterministic three-statement forecasts, DCF and scenario/sensitivity analysis;
- JSON/Markdown reports and persistent run history;
- a bilingual English/Chinese web UI.

The LLM proposes plans and forecast assumptions. **Python is the only engine that
calculates formal financial figures.**

## 2. Key Contributions

Implemented and covered by tests:

- Planner, Investigator, Independent Verifier and Reflection modules.
- User-selected maximum investigation rounds; the loop stops early when no new
  executable investigation path remains.
- Tool calling with argument/context allowlists, source-signature-aware deduplication
  and cache-hit accounting that never counts a cache hit as new evidence.
- PIT financial facts and a full 49-field statement extraction layer.
- Original vs restated values preserved separately; no silent overwrite.
- Balance-sheet, cash-roll-forward and reported-CFO checks with PASS/FAIL/NOT_TESTABLE.
- Financial ratios: ROA, ROE (parent basis), margins, leverage, current/quick ratio,
  receivable/inventory/payable turnover and days, CCC, FCF and CapEx/revenue.
- Numeric verification and causal verification are separate fields; a numeric match
  never proves a business cause.
- Evidence Gate and explicit evidence levels (`PAGE_LOCATED`, `CHUNK_LOCATED`,
  `LITERAL_MATCHED`; `CONTEXT_VERIFIED`/`HUMAN_VERIFIED` are not claimed without the
  corresponding checks).
- Historical RAG content-level deduplication with all source run ids retained; RAG
  never enters `supporting_evidence` and has `ground_truth_allowed=false`,
  `numeric_verification_allowed=false`.
- Human-approved Wiki with PIT, company, fiscal-year, scope and data-version checks;
  partial coverage continues investigating the remaining gaps.
- Human review state machine with reviewer, data version, source fingerprint, PIT and
  snapshot binding; AI Gate blocks offline runs from formal modelling.
- Deterministic forecasts, DCF, Base/Bull/Bear, sensitivity and editable assumptions.
- AI-assisted forecast **proposals** that require human approval and never replace the
  Python calculation engine.
- PDF upload/index/search and manual source-backed correction workflow.
- Persistent runtime database, immutable report versions and audit events.

Not implemented or not claimed:
- OCR for arbitrary scanned PDFs;
- arbitrary listed-company support beyond the configured companies;
- row/column-level PDF bounding boxes;
- LLM weight training or automatic fine-tuning.

## 3. System Architecture

```mermaid
flowchart TD
  UI[Web UI: HTML/CSS/JS] --> API[FastAPI app.py]
  API --> FACTS[Financial fact layer<br/>statements.py + fact_resolver.py]
  API --> WF[Agent workflow<br/>workflow.py + planner.py]
  WF --> TOOLS[Tool registry<br/>tools.py + cache.py]
  WF --> VER[Independent verifier<br/>verifier.py]
  WF --> REF[Reflection / early stop<br/>reflection.py]
  WF --> EVID[Evidence registry<br/>evidence.py]
  WF --> RAG[Historical RAG<br/>hint_rag.py]
  WF --> WIKI[Verified Wiki<br/>knowledge.py + store.py]
  API --> REVIEW[Human review<br/>review.py + supplement.py]
  REVIEW --> MODEL[Deterministic model<br/>finance/model.py]
  MODEL --> REPORT[Reports / exports]
  REVIEW --> RUNTIME[(Runtime SQLite<br/>runs, reports, events, Wiki, RAG)]
  EVID --> RUNTIME
  WIKI --> RUNTIME
  RAG --> WF
  WIKI --> WF
```

Data boundaries:
- The bundled research database (`data/processed/research.db`) is read-only for
  research paths. Uploads create a per-workspace SQLite copy under
  `data/workspaces/<uuid>/research.db`.
- Runtime runs, reports, review events, evidence, Wiki and RAG live in
  `data/processed/agent_runtime.db` (or `ALPHA_RUN_DB`).
- The default workspace comes from the browser's `alpha-workspace-v1` localStorage.
  There is no cross-workspace history leakage.
- `app.py` calls `store.init()` at startup; the review schema has a backward-compatible
  column migration guarded against concurrent browser requests.

## 4. Agent Workflow

The actual order is:

1. The user selects company, fiscal year, PIT and data source.
2. The app resolves visible filings and extracts/screens financial facts.
3. Approved Wiki is looked up with PIT/applicability checks.
4. Historical RAG hints are retrieved (untrusted; workspace/PIT scoped).
5. The Planner proposes hypotheses/tasks. In live mode the LLM participates; offline
   mode is deterministic and is labelled as such.
6. The Investigator executes allowlisted tools; cache hits and duplicate calls are
   recorded but are not new evidence.
7. The Independent Verifier re-queries the source database, recomputes numbers and
   separates numeric from causal status.
8. Reflection compares evidence/status/hypothesis changes and decides whether another
   round can add value; otherwise it stops with a recorded reason.
9. Evidence Gate records promotion/decision checks.
10. Results are saved as an immutable report version and enter human review.
11. Human review can accept, correct, request further investigation, upload a
    supplement or stop. Only accepted data can enter the formal model.
12. A deterministic three-statement model, DCF and scenarios are generated.
13. Eligible claims can be approved into the Verified Wiki; other investigation
    results remain untrusted RAG hints.

## 5. Knowledge-Level Self-Improvement

**Historical RAG** is a reference memory, not a fact store:
- persists investigation patterns, missing-evidence notes and suggested checks;
- content-deduplicated at read time while retaining all `source_run_ids`;
- can change the next Planner's hypotheses, tool choice and query order;
- cannot authorize a number or a causal conclusion;
- `ground_truth_allowed=false`, `numeric_verification_allowed=false`.

**Human-approved Wiki** is trusted, applicable knowledge:
- requires an explicit approval event for a verified claim and this version's
  `INVESTIGATE` gate decision;
- stores source run/claim, signature, approval time and `valid_as_of`;
- is reusable only when company, fiscal year, PIT, accounting scope, data version and
  source signature match;
- full coverage can reduce redundant investigation; partial coverage must continue
  investigating the remaining gaps;
- never bypasses formal-model human review.

This is **knowledge/planning-level self-improvement**, not DeepSeek weight training.

## 6. Financial Modelling

- Historical three statements from the original annual report; the fixed demo uses
  2023–2024 actuals at PIT `2025-03-30` and forecasts 2025–2027. The 2025 actual report
  is evaluation-only.
- Uploaded/current mode uses the PIT-selected actuals (for `2026-12-03`, 2023–2025
  actuals and 2026–2028 forecast, subject to the real anchor).
- Drivers include revenue growth, gross margin, opex ratio, CapEx ratio, tax rate,
  working-capital days, WACC and terminal growth.
- Forecast identities: assets = liabilities + equity;
  cash end = cash begin + CFO + CFI + CFF + FX.
- DCF: FCFF = EBIT×(1−tax)+D&A−CapEx−ΔNWC; explicit discounting; Gordon terminal
  value; EV→equity bridge; per-share value; Base/Bull/Bear and sensitivity.
- Zero dividends, constant debt and constant unclassified liabilities are explicitly
  labelled model simplifications, not accounting facts.
- AI assumptions are proposals only and require approval; the Python model recalculates.

## 7. Installation and Quick Start

Requirements:
- Python 3.11+ (3.12 recommended)
- pip
- Node.js 20+ only for the optional frontend/browser tests (the app itself is Python)
- Microsoft Edge or Chrome only for the optional browser acceptance script

### Windows

```powershell
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git FTEC5660-Final
cd FTEC5660-Final
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
python scripts/init_demo_data.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** (API docs: `/docs`).

### macOS / Linux

```bash
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git FTEC5660-Final
cd FTEC5660-Final
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
python scripts/init_demo_data.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

The seed initialization creates `data/processed/research.db` from
`data/seed/research.db.gz` and the frozen demo snapshot. It refuses to overwrite an
existing database unless `--force` is passed.

Optional:
- `python -m pip install -r requirements-optional.txt` — semantic retrieval
  (downloads a model) and legacy pandas/pdfplumber scripts. Without it, retrieval
  falls back to BM25; the offline demo is unaffected.
- `python -m pip install -r requirements-graph.txt` — optional LangGraph state graph.
- `python -m pip install -r requirements.txt` — original member-1 research stack.

Start/install helpers:
- `INSTALL_AND_START_WINDOWS.bat` — creates `.venv`, installs, initializes the seed,
  verifies imports and starts the app.
- `start_windows.bat` / `start_unix.sh` — start the app (initializes the seed if
  missing).
- `scripts/start_acceptance.ps1` — persistent acceptance demo environment, only if
  the corresponding local acceptance database exists; ordinary users should use the
  normal app start above.

Port already in use: use `--port 8010` and open `http://127.0.0.1:8010`.
Stop with `Ctrl+C`. Force-refresh with `Ctrl+F5` after a restart. Confirm the new code
by checking the process command line and `/api/health`; do not reuse an old uvicorn
process.

## 8. DeepSeek Configuration and Cost

Copy `.env.example` to `.env` and set your own key:

```dotenv
DEEPSEEK_API_KEY=your_api_key_here
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

The app reads `.env` at startup and never sends the key to the browser.

- Offline Demo: **no API key, no network, 0 tokens**.
- DeepSeek investigation: paid provider calls; select `DeepSeek (live API)` in the UI.
- AI forecast assumptions: a separate paid call; proposals require approval.
- Check configuration with `GET /api/health` (`deepseek_configured`) or the header pill
  in the UI. A missing key surfaces `AI_NOT_CONFIGURED`; a provider failure is a visible
  error (`AI_FAILED`, HTTP 502 for the synchronous endpoint), never a fake success.

Do not commit `.env`, keys, screenshots containing keys or logs with authorization
headers.

## 9. Web UI Guide

Navigation (left sidebar):
- **Home** — business entry points and status.
- **Company Investigation / Company Research** — run and inspect investigations,
  reports, tool traces, evidence and reflections.
- **Financial Modelling** — fixed/uploaded model, editable assumptions, DCF,
  scenarios, sensitivity, AI-assisted proposals and downloads.
- **Human-Governed Financial Review** — extraction/screening, investigation, human
  decision and formal model gate.
- **Evidence Ledger** — source-linked facts, evidence levels and PDF links.
- **Reports & History** — saved runs, versions, JSON/CSV/Markdown downloads.
- **Verified Wiki** — human-approved reusable knowledge.
- **Knowledge Base** — facts, procedures, episodes, health, trace, RAG and retrieval.
- **Filing Watchlist & Uploads** — upload/index PDFs and manual correction attestations.
- **Financial Overview / Experiments** — cross-company overview and evaluation views.

Typical operations:
- Offline demo: Company Investigation → **Run Midea Offline Demo**.
- Custom offline run: set company/year/PIT/mode/rounds → **Start Investigation**.
- Fixed model: Financial Modelling → fixed demo → view/download.
- Upload: Watchlist & Uploads → choose PDF, year, publication date, type → **Upload & Index PDF**.
- Review: Financial Review → **Start Review Session** → **Investigate Anomalies** →
  reviewer/confirmations → **Accept Data & Generate Analysis** → **Generate Formal Model**.
- AI assumptions: Financial Modelling → AI panel → paid confirmation → investigate;
  proposals are not applied automatically.

## 10. Reproducible UI Experiments

Statuses: **PASS** = actually executed and verified; **PARTIAL** = part of the path
verified; **LIMITATION** = current implementation restricts the claim; **NOT_TESTED** =
not executed in this acceptance.

| ID | Experiment | Data | PIT | API | UI steps | Expected outcome | Status | Saved result |
|---|---|---|---|---|---:|---|---|---|
| 1 | Built-in offline demo | Seed DB | 2025-03-30 / 2026-12-03 | No | Investigation → Run Midea Offline Demo / Start | 0 LLM/tokens, report, evidence, stop reason | **PASS** | Runs `dac20302...`, `d13ceb46...` |
| 2 | Fixed historical forecast | 2023–2024 actuals | 2025-03-30 | No | Financial Modelling → fixed demo | 2025–2027 forecast; no 2025 actual input | **PASS** (forecast and evaluation workbook) | `docs/financial_workbooks/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx` |
| 3 | Real PDF upload + offline investigation | Uploaded 2023–2025 PDFs | 2026-12-03 | No | Watchlist upload → Review start/investigate | Uploaded data/source ids; formal model gate | **PARTIAL** (investigation/review PASS; formal model correctly 409) | Review `frc61a9b7...`, run `c066199...` |
| 4 | DeepSeek baseline, no knowledge | Seed DB | 2026-12-03 | Yes | Investigation → DeepSeek → Start | real requests/tools/verifier | **PASS** | Run `24eb48a5...`, 10,168 tokens |
| 5 | Historical RAG reference | Seed DB + prior run | 2026-12-03 | Yes | same settings, second run | RAG retrieved and affects planning; not a fact | **PASS** | Run `99850b0f...`, 2 hints |
| 6 | Wiki approval + reuse | Seed DB + approved knowledge | 2026-12-07 | Yes | approve via UI/API → rerun | knowledge persisted and actually reused | **PASS** (API approval/reuse); UI Approve separately verified | Knowledge `6a82e5a3...`, run `af187271...` |
| 7 | Uploaded PDF + DeepSeek | Uploaded PDFs | 2026-12-03 | Yes | DeepSeek run in upload workspace | uploaded data drives the run | **PASS** | Run `ddabf85b...`, 10,126 tokens |
| 8 | Human review + formal model | Uploaded + DeepSeek | 2026-12-03 | After run | Review accept TEST_ANALYST → model | data version/PIT/source binding | **PASS** | Session `fr9af9015...`, EV 643,075,410 |
| 9 | Editable assumptions/DCF/scenarios | Seed DB | 2025-03-30/2026-12-03 | No | Recalculate, Base/Bull/Bear, invalid WACC/g, downloads | real recalculation, illegal inputs rejected | **PASS** | `FINAL_BUSINESS_ACCEPTANCE.md`, pytest |
| 10 | AI-assisted assumptions | Seed DB | 2025-03-30 | Yes | AI panel → confirm paid → proposals | proposals only, not applied | **PARTIAL** (3 proposals generated; approval+recalc not executed) | `docs/acceptance_artifacts/G_ai_proposals.json` |
| 11 | Quarterly supplement / correction | Q3 PDFs | PIT-dependent | No/optional | upload/index/search/attestation | old data retained; partial quarterly model | **LIMITATION** (no real correction announcement; Q4 CFF/FX partial) | `FINAL_BUSINESS_ACCEPTANCE.md` |
| 12 | History, evidence, Wiki, PDF, refresh/restart | Saved runtime | — | No | Reports/History, Evidence, Wiki, downloads | persisted audit trail; no new LLM on reopen | **PASS** | `docs/acceptance_artifacts/` |

The RAG/Wiki comparison is a real business comparison, not a strict single-variable
causal experiment: LLM sampling, cache state, PIT and the growing history all affect
the numbers. Do not attribute all token changes to RAG/Wiki.

## 11. Experimental Results
Backend:
- `python -m pytest -q tests`: **427 passed, 5 skipped, 1 warning**.
  - 3 skips: `openpyxl` not installed in the acceptance venv.
  - 2 skips: optional `sentence-transformers`/BGE stack not installed; BM25 fallback
    is covered by `tests/test_retrieval_degradation.py`.
- Frontend runtime: **63/63**.
- HTTP contract checks: **6/6**.
- Real Edge browser acceptance: **111/111**, 0 JS errors, 0 unexpected API errors,
  0 network failures.
- Independent financial recalculation: **65 PASS / 0 FAIL**
  (`docs/acceptance_artifacts/independent_recalc.json`).

Real DeepSeek runs (model `deepseek-flash`):

| Run | Tokens | Requests |
|---|---:|---:|
| Baseline `24eb48a5...` | 10,168 | 3 |
| RAG `99850b0f...` | 3,092 | 2 |
| Pre-Wiki control `b521ab6a...` | 3,111 | 2 |
| Wiki reuse `af187271...` | 3,059 | 2 |
| Uploaded PDF `ddabf85b...` | 10,126 | 3 |
| **Total** | **29,556** | **12** |

One additional AI-assumption call generated 3 proposals; its token usage is not
exposed by the current UI/API and is marked **UNKNOWN**. No key is committed.

## 11.1 Financial Workbooks (committed deliverables)

Two real Excel workbooks are included under `docs/financial_workbooks/`:

| Workbook | Contents | SHA-256 |
|---|---|---|
| [`AlphaResearch_Midea_Financial_Backtest.xlsx`](docs/financial_workbooks/AlphaResearch_Midea_Financial_Backtest.xlsx) | Historical backtest: data sources, annual/Q3 backtest, baseline comparison, PIT audit, assumptions, forward forecast and validation. | `B158C643F6209DED389FE96B35D235142A910246F41D7B4D84BB10A1710FF8D6` |
| [`AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx`](docs/financial_workbooks/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx) | Fixed 2025 forecast vs later actual, PIT audit, assumptions, model validation and valuation (model `two-mode-demo-2`, shares 7,655,955,883, value 109.8867 CNY/share). | `44F49D170CFAF35D59666E981F65F63A508F7592DD9A9E7E87E5FEE0AE4F105E` |

Regenerate from the seeded database (no DeepSeek call):

```powershell
# Windows PowerShell, from the repository root
$env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe scripts\build_backtest_payload.py
.venv\Scripts\python.exe scripts\build_demo_eval_payload.py
python scripts\write_workbook.py --payload .ui-temp\backtest_payload.json --out outputs\AlphaResearch_Midea_Financial_Backtest.xlsx
python scripts\write_workbook.py --payload .ui-temp\demo_eval_payload.json --out outputs\AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx
```

On macOS/Linux use `PYTHONPATH=. python ...` and forward slashes. The payload scripts read the real filings/model; the writer only formats rows and does not calculate financial figures.

## 12. Repository Structure

```text
app.py                     FastAPI routes, HTML, upload/download and review endpoints
run.py                     legacy ingest/search CLI
src/agentic/
  workflow.py              Planner→Investigator→Verifier→Reflection orchestration
  planner.py               hypothesis/task planning and RAG/Wiki context
  tools.py, cache.py       allowlisted tools, cache and trace
  verifier.py              independent numeric/causal verification
  reflection.py            information gain and early-stop decisions
  evidence.py              evidence registry and evidence statistics
  reconciliation.py        restatement/reconciliation engine
  company_report.py        full company report + reconcile + narrative
  fact_resolver.py         unified PIT fact layer (49 fields, restatements)
  review.py                review state machine, corrections, formal model gate
  supplement.py            supplement upload, pause/resume, manual attestation
  knowledge.py             Verified Wiki eligibility/reuse
  hint_rag.py              historical RAG ingest, dedupe, retrieval
  store.py                 SQLite schema/migrations, runs, reports, audit
  ai_gate.py, live_runs.py AI review gate and live-run metrics
src/finance/
  statements.py            PDF chunk extraction, 49 statement fields, share capital
  model.py                 three-statement forecast, DCF, scenarios, validation
  screening.py             deterministic anomaly/screening rules
  anchor.py, quarterly.py  PIT anchor and quarterly bridge
  completeness.py          missing-data assessment
  ai_assumptions.py        proposal validation/approval/storage
  ai_forecast_llm.py       paid DeepSeek assumption call
src/tools/                 financial/disclosure/watchlist tools
web/static/, web/templates Frontend JS/CSS and Jinja page
tests/                     pytest suite
scripts/                   acceptance, checks, workbook and independent recalculation
data/seed/                 committed demo DB seed + frozen snapshot
docs/                      architecture/contracts and curated acceptance artifacts
requirements-app.txt       core app dependencies (includes openpyxl)
requirements-optional.txt  optional semantic/research extras
```

Where to modify:
- Agent planning: `src/agentic/workflow.py`, `planner.py`, `schemas.py`.
- Tool calls/cache: `src/agentic/tools.py`, `cache.py`.
- Reflection/stopping: `src/agentic/reflection.py`.
- RAG: `src/agentic/hint_rag.py`, `src/agentic/retrieval.py`.
- Wiki: `src/agentic/knowledge.py`, `store.py`, `app.py`.
- Evidence/Gate: `src/agentic/evidence.py`, `verifier.py`, `ai_gate.py`.
- Fact extraction/PIT: `src/finance/statements.py`, `src/agentic/fact_resolver.py`.
- Financial formulas/DCF: `src/finance/model.py`, `screening.py`.
- Human review: `src/agentic/review.py`, `supplement.py`, `web/static/review.js`.
- API: `app.py`.
- UI/i18n: `web/static/*.js`, `web/templates/index.html`.
- Tests: `tests/`.

## 13. Testing

No API key required:

```bash
python -m pytest -q tests
python scripts/check_frontend.py
node scripts/test_http_expectations.mjs
node scripts/frontend_runtime_check.mjs
```

Browser acceptance (needs Edge/Chrome; starts an isolated server; no paid API):

```bash
node scripts/ui_browser_smoke.mjs
```

Real DeepSeek business acceptance is optional and **incurs cost**:

```bash
python -m pytest -q tests/test_ai_assumptions.py   # mocked/provider-failure paths, no cost
node scripts/business_acceptance.mjs <stage>       # paid stages; requires .env and local acceptance DB
```

Independent recalculation of the saved acceptance export (requires the local
acceptance artifacts/server, not a clean-clone requirement):

```bash
python scripts/independent_financial_recalc.py
```

## 14. Limitations

- PDF evidence is at page/chunk/integer-literal level; no row/column or bbox
  localization. `LITERAL_MATCHED` is not complete financial verification.
- `HUMAN_VERIFIED` is not yet mapped per evidence row; counts remain 0.
- Quarterly CFF/FX are sometimes not disclosed/parseable; the composed year is
  `ATTENTION_PARTIAL_Q4_CASH_FLOWS` with a disclosed `other_assets` balancing residual
  and `quarterly_model_complete=false`.
- Wiki reuse requires `approved_at <= PIT` and `valid_as_of <= PIT`; a knowledge item
  approved after the PIT cannot be reused at that PIT.
- AI proposals are stored in the global `ai_proposals` table, not a workspace table;
  this is a known isolation limitation.
- Some AI-assumption calls do not expose token usage.
- Online LLM output is stochastic; RAG/Wiki comparisons are not strict causal
  experiments.
- No DeepSeek weight training; no claim of automatic model self-improvement.
- Supported companies/formats are those in the seed/manifest (Midea 000333 primarily;
  Gree 000651 and BYD 002594 for comparison). Arbitrary listed companies or arbitrary
  scanned PDFs are not claimed.
- The project has **no license file**. Technical ability to clone/modify is not a legal
  grant to use, modify or redistribute. Add a license only after the owner decides.

## 15. Documentation

- [README_CN.md](README_CN.md) — Chinese quick start and links.
- [DATA_MANIFEST.md](DATA_MANIFEST.md) — seed, PDF hashes, official sources, workbook hashes.
- [CLEAN_CLONE_VERIFICATION.md](CLEAN_CLONE_VERIFICATION.md) — clean-checkout reproduction result.
- `docs/financial_workbooks/` — two real, final-version Excel workbooks.
- [FINAL_BUSINESS_ACCEPTANCE.md](FINAL_BUSINESS_ACCEPTANCE.md) — real business acceptance.
- [FINAL_BUSINESS_ACCEPTANCE.json](FINAL_BUSINESS_ACCEPTANCE.json) — machine-readable.
- [RAG_WIKI_COMPARISON.md](RAG_WIKI_COMPARISON.md) — three-stage comparison.
- [DEMO_AND_USER_GUIDE_CN.md](DEMO_AND_USER_GUIDE_CN.md) — Chinese UI manual.
- [QUICK_DEMO_GUIDE_CN.md](QUICK_DEMO_GUIDE_CN.md) — Chinese 5–10 minute demo.
- [RELEASE_BACKEND_AUDIT.md](RELEASE_BACKEND_AUDIT.md) — backend hardening audit.
- [FINAL_ACCEPTANCE.md](FINAL_ACCEPTANCE.md) — final acceptance summary.
- `docs/` — architecture, contracts and curated acceptance artifacts.
- `CLEAN_CLONE_VERIFICATION.md` — clean-clone reproduction result.

## 16. License and Usage

No open-source license is included. Do not assume permission to redistribute the
code or the financial source documents. The bundled seed database contains extracted
facts/chunks from public annual reports; raw PDFs are not redistributed here. Confirm
the applicable course and data-use rules before publishing.

---

**Course:** FTEC5660  
**Repository:** `FTEC5660-Final`  
**Frozen business code:** `fec6eb6`  
**Final business acceptance docs:** `2ef9237`
