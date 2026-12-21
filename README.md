# AlphaResearch AI — FTEC5660 Final

Evidence-driven A-share financial research, financial-statement anomaly investigation,
human-governed financial review and deterministic three-statement/DCF modelling.

> **Status:** executable course/research prototype. It is **not** a commercial audit
> product, a fraud-determination system, an investment recommendation or an automated
> trading system. A screening alert is a review candidate, not a confirmed error.
>
> **Current release documentation:** V5.2 (2026-12-21). The formal model version
> remains `three-statement-dcf-5`. V5.2 current acceptance is in §11.4; V5 results are
> retained in §11.1–§11.3, and V5/V5.1 historical records are summarized in
> [`docs/V5_DELIVERY_STATUS.md`](docs/V5_DELIVERY_STATUS.md).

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
- reviewer-governed review and an AI-review gate before formal modelling;
- deterministic three-statement forecasts, DCF and scenario/sensitivity analysis;
- reviewed-basis fundamental analysis (profitability, DuPont, liquidity, solvency,
  operating efficiency, cash-flow quality, growth, shareholder returns, ROIC/WACC
  and market valuation) with unit-aware source provenance;
- JSON/Markdown/Excel reports and persistent run history;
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
- PIT financial facts and a full 75-field statement extraction layer.
- Legacy seven-metric/Agent tools use a read-only compatibility view over the same
  statement extractor when an uploaded workspace has chunks but no old `facts` rows;
  this never writes a second facts store, and formal models still read only the
  reviewed/frozen snapshot and verified corrections.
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
- AI-assisted forecast **proposals** that require reviewer approval through the formal
  interfaces and never replace the Python calculation engine. If an acceptance Agent
  acts under explicit delegation, the decision must be labelled **Agent-Assisted
  Approval**, not human approval.
- **Offline Replay** of the committed real AI run: no key and no provider call; the
  original run id, PIT, model version, evidence, confidence, validation and approval
  status are preserved. Native archives may be complete or carry explicit limitation
  codes; uploaded/Production archives are supported and bound to their reviewed basis.
- Workspace- and review-session-scoped AI proposals: uploaded AI Assist is bound to the
  frozen reviewed snapshot, data version and a basis fingerprint; legacy global rows
  remain read-only history and are exposed only through the replay archive.
- **Traditional vs AI-Assisted Model** comparison with the same PIT, company, data
  version and forecast window; NOT_RUN / NOT_APPROVED / BLOCKED_BASE_MISMATCH are
  explicit, never fabricated.
- Assumption provenance: WACC and terminal growth are labelled analyst inputs. The WACC
  calculator supports a manual rate or a dated CAPM build with per-input source/date;
  no market-parameter dataset is bundled and the live page never calls a market-data API.
- PDF upload/index/search and manual source-backed correction workflow.
- Persistent runtime database, immutable report versions and audit events.

Not implemented or not claimed:
- OCR for arbitrary scanned PDFs;
- automatic company-name/security-code discovery from an unknown PDF (the user supplies a
  validated company identifier, and built-in names are display labels only);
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
- The bundled research database's source facts (`data/processed/research.db`) are
  read-only for research paths; uploads create a per-workspace SQLite copy under
  `data/workspaces/<uuid>/research.db`. Scoped AI proposal metadata is written to a
  separate `ai_forecast_proposals` table in the relevant workspace database; source
  filing/fact rows are not rewritten.
- Runtime runs, reports, review events, evidence, Wiki and RAG live in
  `data/processed/agent_runtime.db` (or `ALPHA_RUN_DB`).
- The default workspace comes from the browser's `alpha-workspace-v1` localStorage.
  There is no cross-workspace history leakage.
- Scoped AI proposals live in the workspace's `ai_forecast_proposals` table (or the
  reviewed session's workspace snapshot for uploaded data). The fixed demo keeps its
  immutable 2025-03-30 PIT and reads its base data from the bundled database. The old
  `ai_proposals` table is preserved read-only and is not exposed as a workspace list;
  the committed `docs/acceptance_artifacts/G_ai_proposals.json` is the offline replay
  archive.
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
10. Results are saved as an immutable report version and enter the review gate.
11. The reviewer can accept, correct, request further investigation, upload a
    supplement or stop. Only accepted data can enter the formal model. A delegated
    Agent acceptance must be labelled **Agent-Assisted Approval**, not human review.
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
- never bypasses the formal-model review gate.

This is **knowledge/planning-level self-improvement**, not DeepSeek weight training.

## 6. Financial Modelling

- Historical three statements from the original annual report; the fixed demo uses
  2023–2024 actuals at PIT `2025-03-30` and forecasts 2025–2027. The 2025 actual report
  is evaluation-only and never an input. The fixed demo PIT and forecast boundary are
  server-owned and cannot be moved by a browser parameter.
- Uploaded/Production mode follows the reviewed company and PIT: historical years come
  from annual reports visible at that PIT (for `2026-12-03`, 2023–2025), and the
  forecast years come from the actual anchor (2026–2028 for a 2025 annual anchor,
  2027–2029 for a 2026 Q3 anchor). The formal uploaded model is generated only from a
  `REVIEW_ACCEPTED`/`MODEL_GENERATED` session whose frozen snapshot still verifies.
  Company identifiers are not limited to the three built-in demo codes; missing required
  data pauses modelling instead of being filled with another company's values.
- Drivers include revenue growth, gross margin, opex ratio, CapEx ratio, tax rate,
  working-capital days, WACC and terminal growth.
- Forecast identities: assets = liabilities + equity;
  cash end = cash begin + CFO + CFI + CFF + FX.
- Historical values use the original disclosure from the PIT annual report. Later
  comparatives are compared to identify restatements but do not replace the PIT values.
- The forecast rolls cash and cash equivalents from the cash-flow statement while the
  balance sheet reports monetary funds. The difference is not assumed to be restricted
  or available cash; it is carried as an unclassified basis difference and held constant.
  The equity bridge credits cash and cash equivalents plus an explicitly flagged
  `cash_availability_ratio` share of that gap (0.5 by default, illustrative).
- Liabilities are split into operating balances, interest-bearing debt and an explicitly
  unclassified remainder. The unclassified remainder is held constant and excluded from
  operating cash flow rather than assumed to be operating.
- DCF: FCFF = EBIT×(1−tax)+D&A−CapEx−ΔNWC; explicit discounting; Gordon terminal
  value; EV→equity bridge; per-share value; Base/Bull/Bear and sensitivity.
- WACC (example 8.5%) and terminal growth (example 2.0%) remain editable **illustrative
  analyst assumptions**, not live market estimates. No risk-free rate, beta, ERP or
  cost-of-debt dataset is bundled, so no CAPM derivation is claimed.
- Dividend payout now defaults to disclosed annual-report cash dividends divided by
  consolidated net profit, and falls back to 0 only when the disclosure is missing
  (the fallback is flagged `PAYOUT_MODEL_DEFAULT`). Zero net new debt issuance and
  constant unclassified liabilities remain explicitly labelled simplifications.
  `net_debt_issue` is an absolute CNY-thousand change, not a percentage.
- EV→equity deducts non-controlling interests at disclosed book value and adds only
  explicitly extracted financial-instrument assets. Strategic long-term equity
  investments and investment property remain outside that bridge.
- The extraction layer now covers EPS/share-count/dividend notes, gross interest
  expense and income, financial-instrument assets, share capital, treasury stock and
  the non-current balance-sheet lines. Each field keeps its own unit; missing and
  disclosed zero are distinct. See [Fundamental analysis](docs/FUNDAMENTAL_ANALYSIS.md).
- Company Report formal financial performance, growth and ratio analysis use the final
  reviewed model payload; AI investigation tools expose the same reviewed periods and
  fundamentals. The peer benchmark, filing-fact error audit, full-statement layer and
  raw screening candidates remain separate and explicitly labelled.
- Every model family reports provenance (`assumption_provenance`): WACC/terminal growth
  are illustrative; working-capital days, CapEx, D&A and tax are historical-derived;
  payout is derived from disclosed cash dividends with a flagged zero fallback; net
  debt issuance is an explicit zero default; share capital is traced to the PIT
  annual-report share-capital note.
- AI execution has two separate dimensions: **Live API** (real DeepSeek, explicit paid
  confirmation, missing key ⇒ `AI_NOT_CONFIGURED`) and **Offline Replay** (the
  committed real archived run, no provider call). Data mode remains Fixed Demo or
  Uploaded. Only APPROVED + VERIFIED proposals enter a recomputation, and a provider
  failure never changes the traditional model.
- The **Traditional vs AI-Assisted Model** panel compares the same PIT, company, data
  version and forecast window, showing Revenue, Net Profit, CFO, FCFF, DCF per share,
  differences and the evidence/approval/source of every approved AI assumption. The
  comparison uses the server-side Traditional Model for that reviewed/base basis;
  temporary edits in the assumptions form are a separate what-if and are not part of
  this comparison.

## 7. Installation and Quick Start

Requirements:
- Python 3.11+ (3.12 recommended)
- pip
- Node.js 20+ only for the optional frontend/browser tests (the app itself is Python)
- Microsoft Edge or Chrome only for the optional browser acceptance script

If you downloaded the GitHub **ZIP** instead of cloning, extract it and run the same
commands from the extracted `FTEC5660-Final` folder. The local `.venv` and generated
databases are not part of the ZIP. On Windows, use a short directory path; very deep
paths can exceed Windows/SQLite path limits when a workspace database is created.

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
existing database unless `--force` is passed. The real historical AI run used for
Offline Replay is the committed
[`docs/acceptance_artifacts/G_ai_proposals.json`](docs/acceptance_artifacts/G_ai_proposals.json);
it is not generated during installation.

### Official source PDFs (not committed)

The 11 source filings (nine 2023–2025 annual reports for Midea, Gree and BYD plus
two Midea quarterly reports) are not committed. Download them from the official
CNINFO direct links recorded in [DATA_MANIFEST.md](DATA_MANIFEST.md) and verify
their size and SHA-256:

```bash
python scripts/download_source_pdfs.py
```

Files already matching the manifest are skipped; an existing mismatched file is
reported and left untouched. If an official link is unavailable or cannot be
matched to the exact version, download the report manually from the official
channel listed in `DATA_MANIFEST.md`, place it at the listed path (`data/raw/` or
`data/uploads/final/`), and verify its SHA-256. Do not bypass access restrictions.

### Reproduce without an API key (teacher ZIP checklist)

1. Install the app dependencies (`python -m pip install -r requirements-app.txt`).
2. Run `python scripts/init_demo_data.py`; the seed is restored, the legacy
   `outputs/snapshots/midea_2025_forecast.json` is preserved, and the active
   versioned snapshot (`midea_2025_forecast_three-statement-dcf-5.json`) is seeded
   or deterministically generated. Earlier versioned snapshots are retained.
3. Start the web app (`python -m uvicorn app:app --host 127.0.0.1 --port 8000`).
4. Do **not** create `.env`. On Financial Modelling the traditional fixed demo works
   offline. Set **AI execution** to **Offline Replay (no API call)** to read the real
   archived AI proposals; `AI_NOT_CONFIGURED` is the expected status for Live API.
5. View the traditional three-statement forecast, DCF, scenarios and sensitivity.
6. In Offline Replay inspect the original run id, PIT, model version, evidence,
   confidence, validation state and approval state. All three archived proposals are
   PROPOSED and must display as **not approved**.
7. Optional independent Demo approval: click **Create independent demo session**, then
   approve or reject the copied rows and click **Show AI-assisted model**. The Python
   engine recomputes; the original archive and its approval records stay unchanged.
8. Only with your own `.env` key and explicit paid confirmation can you select Live API
   and run DeepSeek. No paid call runs automatically.
9. Features that were not executed (for example Live API without a key, or browser
   acceptance not run or not passing for this revision) are reported as `NOT_RUN`,
   `NOT_APPROVED`, `AI_NOT_CONFIGURED`, `AI_REVIEW_REQUIRED` or
   `AI_REPLAY_NOT_AVAILABLE`; the UI never substitutes a fabricated result.

### New-company / Production upload (V5.2)

The Production/Uploaded path accepts any validated company identifier; the three built-in
companies are display/demo labels, not a company whitelist. This does **not** mean every
PDF or every listed company will parse or model successfully.

Before expecting a formal model for an upload:

- Use a text-based PDF (no OCR for scanned reports), within the upload limits, with
  valid annual/correction metadata and a publication date no later than the chosen PIT.
- Upload the annual report(s) needed for the case. The review session uses the latest
  three annual reports visible at that PIT by default; the forecast starts after the
  latest usable anchor.
- Ensure the consolidated statements have a uniquely detectable monetary unit
  (yuan/thousand/ten-thousand/million/100-million). Missing or conflicting units are
  blocked, not guessed.
- Ensure the extracted 75-field statement set includes the required fields for every
  reviewed year, the required debt/opex group components, and source IDs/page-level
  provenance. Missing data pauses the review.
- Supply a share count parsed from the annual report's share-capital note or a confirmed
  manual entry. Uploaded companies never inherit Midea's default share count.
- A required field that cannot be sourced from the filing may be supplied only through
  the review UI's confirmed `MANUAL_ENTRY` path with a unit, reason and reviewer; it
  must never be labelled as filing-derived data.
- Accept the reviewed data, resolve blocking issues and generate the formal model.
  With the default AI-review gate, the formal model also needs a completed DeepSeek
  investigation for the same workspace/company/PIT with verified claims and reviewer
  disposition; see §8. Live API and AI proposal calls are optional and paid. AI proposal
  approval/rejection is separate and only `APPROVED + VERIFIED` proposals affect the
  AI-Assisted model.
- The V5.2 acceptance established this workflow with BYD 002594. A fourth real company
  has not been fully accepted; `TESTCO` in the contract tests is a relabelled Midea
  fixture, not a real-company acceptance. Non-financial A-share layouts may still need
  supplement documents or confirmed manual entries.

### Optional dependencies and local helpers

Optional:
- `python -m pip install -r requirements-optional.txt` — semantic retrieval
  (downloads a model) and legacy pandas/pdfplumber scripts. Without it, retrieval
  falls back to BM25; the offline demo is unaffected.
- `python -m pip install -r requirements-graph.txt` — optional LangGraph state graph.
- `python -m pip install -r requirements.txt` — legacy research stack.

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
- Offline Replay (AI assumptions): **no API key and no provider call**. It reads the
  committed real archived run, keeps its original statuses and labels itself as
  historical, not a live call. The committed legacy archive is partial (raw model
  response, prompt, token usage and original snapshot hash were not stored) and the
  UI says so. New native archives record the run prompt/raw response, tokens,
  per-attempt budgets/finish reasons and context hash; any still-missing section
  remains a limitation code (for example, a fixed-demo original snapshot hash).
  Imported review copies can be VERIFIED only when both the archived validation and
  current revalidation are VERIFIED; replay never promotes an originally rejected
  proposal. Uploaded/Production archives can also be exported and imported, but are
  accepted only for the same company, PIT, reviewed session, data version, frozen
  snapshot and basis fingerprint.
- Live API (AI assumptions): a **real, paid DeepSeek call**. It needs explicit paid
  confirmation. In uploaded mode it is additionally bound to a `REVIEW_ACCEPTED` /
  `MODEL_GENERATED` session and its frozen snapshot; only APPROVED + VERIFIED
  proposals can enter the Python recomputation.
- AI-Assisted forecasting has its **own** output budget and does not change the
  1,250-token budget of the investigation/verifier clients. Configure it with
  `DEEPSEEK_AI_FORECAST_MAX_TOKENS` (default 16384),
  `DEEPSEEK_AI_FORECAST_RETRY_MAX_TOKENS` (default 32768) and
  `DEEPSEEK_AI_FORECAST_MAX_ATTEMPTS` (default and cap 3). Configure the budgets for
  the selected model's real maximum output length and leave clear headroom; a
  provider may have a different limit. A logical forecast task makes at most three
  model attempts. `finish_reason=length`, empty content, invalid/incomplete JSON and
  malformed structure are explicit failures, never usable proposals. A complete
  answer with no proposals is `NO_PROPOSALS`; proposals rejected by structural or
  evidence validation are `ALL_REJECTED`.
- DeepSeek investigation: paid provider calls; select `DeepSeek (live API)` in the UI.
- Check configuration with `GET /api/health` (`deepseek_configured`) or the header pill
  in the UI. A missing key surfaces `AI_NOT_CONFIGURED`; a provider failure or
  incomplete model answer is a visible error (`AI_FAILED` or a specific `AI_*` failure
  code, HTTP 502 for the synchronous endpoint), never a fake success. A complete
  answer with no proposals is not a provider failure. A failed call never changes the
  traditional model, the frozen snapshot or the archive.

Do not commit `.env`, keys, screenshots containing keys or logs with authorization
headers.

## 9. Web UI Guide

Navigation (left sidebar):
- **Home** — business entry points and status.
- **Company Investigation / Company Research** — run and inspect investigations,
  reports, tool traces, evidence and reflections.
- **Financial Modelling** — fixed/uploaded model, editable assumptions, DCF,
  WACC calculator, reviewed fundamental analysis, scenarios, sensitivity,
  AI-assisted proposals and state-aware JSON/Markdown/Excel downloads.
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
- AI assumptions: Financial Modelling → AI panel. Choose **AI execution**:
  - **Offline Replay (no API call)**: read the archived real run → optional
    **Create independent demo session** → approve/reject copied rows → **Show
    AI-assisted model**. This needs no key and never calls DeepSeek.
  - **Live API (paid)**: check the paid confirmation → **Investigate with AI** →
    review every proposal → approve/reject → **Show AI-assisted model**. Uploaded
    mode requires a selected `MODEL_READY` review dataset; the review page's latest
    session is never reused implicitly.
  - The AI-assisted model is never a substitute for the formal Traditional Model, and
    the Traditional vs AI-Assisted comparison refuses a different data basis.

## 10. Reproducible UI Experiments

Statuses: **PASS** = actually executed and verified; **PARTIAL** = part of the path
verified; **LIMITATION** = current implementation restricts the claim; **NOT_TESTED** =
not executed in this acceptance.

> **Historical acceptance notice.** The table below records the 2026-12-06/07 UI
> acceptance against an earlier V5 acceptance build. It is retained as provenance and
> was **not re-run** for the current revision. Row 10 therefore remains the historical
> PARTIAL result. V5.2 current acceptance is in §11.4: the Fixed Demo browser check is
> 11/11 and BYD has targeted real-Edge evidence; the full `ui_browser_smoke.mjs` run
> still timed out and is not counted as passed.

| ID | Experiment | Data | PIT | API | UI steps | Expected outcome | Status | Saved result |
|---|---|---|---|---|---:|---|---|---|
| 1 | Built-in offline demo | Seed DB | 2025-03-30 / 2026-12-03 | No | Investigation → Run Midea Offline Demo / Start | 0 LLM/tokens, report, evidence, stop reason | **PASS** | Runs `dac20302...`, `d13ceb46...` |
| 2 | Fixed historical forecast | 2023–2024 actuals | 2025-03-30 | No | Financial Modelling → fixed demo | 2025–2027 forecast; no 2025 actual input | **PASS** (forecast and evaluation workbook) | `docs/acceptance_artifacts/revision_5/formal_exports/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx` |
| 3 | Real PDF upload + offline investigation | Uploaded 2023–2025 PDFs | 2026-12-03 | No | Watchlist upload → Review start/investigate | Uploaded data/source ids; formal model gate | **PARTIAL** (investigation/review PASS; formal model correctly 409) | Review `frc61a9b7...`, run `c066199...` |
| 4 | DeepSeek baseline, no knowledge | Seed DB | 2026-12-03 | Yes | Investigation → DeepSeek → Start | real requests/tools/verifier | **PASS** | Run `24eb48a5...`, 10,168 tokens |
| 5 | Historical RAG reference | Seed DB + prior run | 2026-12-03 | Yes | same settings, second run | RAG retrieved and affects planning; not a fact | **PASS** | Run `99850b0f...`, 2 hints |
| 6 | Wiki approval + reuse | Seed DB + approved knowledge | 2026-12-07 | Yes | approve via UI/API → rerun | knowledge persisted and actually reused | **PASS** (API approval/reuse); UI Approve separately verified | Knowledge `6a82e5a3...`, run `af187271...` |
| 7 | Uploaded PDF + DeepSeek | Uploaded PDFs | 2026-12-03 | Yes | DeepSeek run in upload workspace | uploaded data drives the run | **PASS** | Run `ddabf85b...`, 10,126 tokens |
| 8 | Human review + formal model | Uploaded + DeepSeek | 2026-12-03 | After run | Review accept TEST_ANALYST → model | data version/PIT/source binding | **PASS** | Session `fr9af9015...`, EV 643,075,410 |
| 9 | Editable assumptions/DCF/scenarios | Seed DB | 2025-03-30/2026-12-03 | No | Recalculate, Base/Bull/Bear, invalid WACC/g, downloads | real recalculation, illegal inputs rejected | **PASS** | pytest |
| 10 | AI-assisted assumptions | Seed DB | 2025-03-30 | Yes | AI panel → confirm paid → proposals | proposals only, not applied | **PARTIAL** (3 proposals generated; approval+recalc not executed) | `docs/acceptance_artifacts/G_ai_proposals.json` |
| 11 | Quarterly supplement / correction | Q3 PDFs | PIT-dependent | No/optional | upload/index/search/attestation | old data retained; partial quarterly model | **LIMITATION** (no real correction announcement; Q4 CFF/FX partial) | historical acceptance record (not shipped) |
| 12 | History, evidence, Wiki, PDF, refresh/restart | Saved runtime | — | No | Reports/History, Evidence, Wiki, downloads | persisted audit trail; no new LLM on reopen | **PASS** | `docs/acceptance_artifacts/revision_5/` (curated V5 artifacts) |

The RAG/Wiki comparison is a real business comparison, not a strict single-variable
causal experiment: LLM sampling, cache state, PIT and the growing history all affect
the numbers. Do not attribute all token changes to RAG/Wiki.

## 11. Validation and acceptance (three-statement-dcf-5 + fundamental analysis)

Sections 11.1–11.3 preserve the V5 acceptance build (2026-12-19) and its published
artifacts. They are not the current V5.2 result. V5.2 current acceptance is in §11.4;
V5 and V5.1 historical records are summarized in
[`docs/V5_DELIVERY_STATUS.md`](docs/V5_DELIVERY_STATUS.md). V5.2-specific local
acceptance outputs are not redistributed in this repository; the committed formal
exports remain the V5 set in §11.3.

### 11.1 V5 historical acceptance automated checks

- **Full offline/free backend suite:** `python -m pytest tests -q` →
  **485 passed, 2 skipped, 1 warning** (487 collected).
  - 2 skips are optional environment-dependent tests (no paid API is involved).
- **Targeted groups run on this tree:** fundamentals/i18n/model/AI/replay group
  **106 passed**; company/review/reliability/frontend group **107 passed**;
  `test_fundamentals.py` **13 passed**; company report + agentic system **27 passed**.
- **New fundamental tests:** `tests/test_fundamentals.py` — **13 passed**, including
  DuPont reconciliation, market EV, missing-vs-zero, reviewed overrides, extraction
  units, API validation, JSON/Markdown/Excel consistency, reviewed Company Report/tools,
  and local **127.0.0.1 mock OpenAI-compatible** coverage for both JSON forecast and the
  real tool-calling investigation client path (no paid call).
- **Company Report basis:** formal periods, growth and ratio analysis use the reviewed
  model payload. The peer benchmark, filing-fact error audit, full-statement layer and
  raw screening candidates are separate and labelled.
- **Final focused regression:** **38 passed** (i18n integrity, fundamentals, frontend
  runtime and two focused regression tests).
- **Frontend static audit:** **0 findings**.
- **Frontend runtime:** offline DOM/runtime tests passed in
  `tests/test_frontend_runtime.py`.
- **Offline Replay:** automated tests assert that no provider call is made; the
  historical real archive is retained and labelled.
- **Live API / real DeepSeek for the V5 acceptance build:** **NOT_RUN**. Later V5.1
  and V5.2 acceptance runs did call the real API; see §11.4 and
  [`docs/V5_DELIVERY_STATUS.md`](docs/V5_DELIVERY_STATUS.md).
- **Independent financial recalculation:** covered in tests for the DCF/equity bridge
  and fundamental ratios (including the DCF test recomputing FCFF, terminal value,
  NCI and financial-asset bridge rows). `scripts/independent_financial_recalc.py`
  rebuilds the checks from a V5 export (see §13).
- **Clean-copy reproducibility / browser acceptance for the V5 build:** not re-run for
  this V5 acceptance build. The earlier clean-copy check is historical. Current V5.2
  target evidence is in §11.4.

The machine-readable versioned acceptance record is
[`docs/acceptance_artifacts/revision_5/acceptance_summary.json`](docs/acceptance_artifacts/revision_5/acceptance_summary.json).
It records the full-suite pass/fail counts, the reviewed Company Report basis, the
model/snapshot hashes, and the artifact hashes. The historical AI proposal archive is
retained under `docs/acceptance_artifacts/G_ai_proposals.json` and is not the default
formal result.

### 11.2 Historical acceptance evidence (2026-12-06/07 build; not re-run)

The following numbers belong to an earlier acceptance build. They are kept for
provenance and must not be read as this revision's results.

- Backend (historical): `427 passed, 5 skipped, 1 warning`.
- Frontend runtime (historical): `63/63`.
- HTTP contract checks (historical): `6/6`.
- Real Edge browser acceptance (historical): `111/111` (0 JS errors, 0 unexpected API
  errors, 0 network failures).
- Independent financial recalculation (historical record): `65 PASS / 0 FAIL`. The
  current script regenerates its checks from a V5 export (see §13).

Historical real DeepSeek runs (model `deepseek-flash`):

| Run | Tokens | Requests |
|---|---:|---:|
| Baseline `24eb48a5...` | 10,168 | 3 |
| RAG `99850b0f...` | 3,092 | 2 |
| Pre-Wiki control `b521ab6a...` | 3,111 | 2 |
| Wiki reuse `af187271...` | 3,059 | 2 |
| Uploaded PDF `ddabf85b...` | 10,126 | 3 |
| **Total** | **29,556** | **12** |

One additional historical AI-assumption call generated 3 proposals; its token usage is
marked **UNKNOWN**. No key is committed.

## 11.3 Formal V5 Exports

The seven verified Revision 5 artifacts are published under
[`docs/acceptance_artifacts/revision_5/formal_exports/`](docs/acceptance_artifacts/revision_5/formal_exports/).
Their SHA-256 values are recorded in `acceptance_summary.json`; the runtime `outputs/`
paths in the acceptance record are local and ignored by Git, so use these committed
copies for review and reproduction.

| Artifact | Contents | Bytes | SHA-256 |
|---|---|---:|---|
| `midea_2025_forecast_three-statement-dcf-5.json` | Active fixed-demo forecast snapshot. | 3,736 | `9a84ccce514dcdc917aa63140746a4b01e4a35d3cc862ebf6cb80dc8d6611560` |
| `AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx` | Fixed 2025 forecast vs later actual evaluation. | 23,761 | `9bd3fb1a347ab32ba5bc82b9cd479f68b344aca7686d0da0d253e75d642ca653` |
| `AlphaResearch_Midea_Financial_Backtest.xlsx` | Backtest, baseline, PIT audit and forward model. | 18,741 | `9e032e67713fa0bf43f19391cfd92ef78708c9995b94ec070b669b7c90abc64a` |
| `Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.xlsx` | 16-sheet formal model workbook, including `Fundamental Analysis`. | 78,011 | `8a9af6195f69b35cb68d7f5a217d5b8153ec8948449b15ea8c0076a15de5ec51` |
| `Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.json` | Formal JSON bundle: model, fundamental analysis and export metadata. | 411,098 | `49e0265d25cfb9f8b200097ca5648103846aa9b0017efb39482d0c653381030f` |
| `Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.md` | Formal Markdown report. | 41,533 | `f6956071ff9087182cc040f211cb767ce8cae4568a60f203d9113da8a49cabeb` |
| `Midea_000333_Fundamental_FixedDemo_2025-03-30.json` | Reviewed-basis fundamental analysis (10 categories, 88 metrics). | 210,864 | `ed5c398ca3e70ef3e6a4d0b6fb3b4b5596b9be12ae0aca57d3c0f22c3634548a` |

The formal exports in this directory are the authoritative published V5 set. They are
not the V5.2 BYD acceptance outputs described in §11.4. Legacy model versions and their
109.8867 CNY/share value are not current V5/V5.2 results.

Local regeneration and verification commands are in
[`docs/V5_REPRODUCTION_GUIDE.md`](docs/V5_REPRODUCTION_GUIDE.md). The committed formal
exports cover the fixed-demo model; an uploaded-mode reproduction must generate its
own export from a `REVIEW_ACCEPTED` session before running independent recalculation.
The payload scripts read the real filings/model; the workbook writer only formats
rows and does not calculate financial figures.

### 11.4 V5.2 final acceptance (2026-12-21, current)

The final local V5.2 run was performed on the pending business source; the
documentation-only corrections that followed did not change the code or test results.
It does not replace the historical V5 results in §11.1–§11.3, the V5.1 record, or the
published V5 artifact hashes.

- **Automated checks:** `python -m pytest -q tests` → **531 passed, 5 skipped,
  1 warning, 0 failed**. The five skips are the previously recorded three
  workbook-not-generated checks and two optional semantic-stack parameterisations;
  the warning is the Starlette/httpx deprecation notice. `docs/V5_DELIVERY_STATUS.md`
  preserves the V5 (485/2/1) and V5.1 (506/5/1) historical records separately.
- **Real BYD 002594 Production workflow:** three official annual reports
  (2023–2025) were uploaded through the real upload endpoint into an independent
  workspace; PIT was 2026-03-31, with history 2023–2025 and forecast 2026–2028.
  The reviewed data had **225 rows** (three years × the
  current **75 fields**), 7 non-blocking issues, 2 user-confirmed `MANUAL_ENTRY` items
  (`bonds_payable` = 0 for 2023/2024), 0 blocking issues, `COMPLETE` completeness and
  data version 3. The **225 rows, 75 fields, 49 Fixed-Demo checks and 300 BYD checks
  are different counts**; 49/300 are independent-recalculation checks, not field counts.
- **Real Agent and AI API use:** the real Agent run made 3 requests, used 4,430
  tokens, 9 tool calls and produced one supported claim (causal explanation remained
  `INSUFFICIENT`); it was not saved to Wiki. The real AI forecast made 1 request
  (3,335 input + 3,174 output = 6,509 tokens), produced 18 proposals and resulted in
  **5 approved / 13 rejected**. Total recorded paid usage was **10,939 tokens**.
  Acceptance review and AI proposal decisions were executed through the formal
  interfaces and recorded as **Agent-Assisted Approval**, not as human review.
- **Models, exports and recalculation:** Traditional three-statement checks passed;
  the AI-Assisted comparison is `OK`, historical inputs including manual provenance
  are preserved, and only approved + verified proposals affected the AI-Assisted
  model. Both models correctly report **DCF unavailable** because terminal FCFF is
  negative (`-37,500,257.894917` Traditional; `-34,912,059.363057` AI-Assisted);
  no per-share valuation is fabricated. Eight BYD formal exports (Traditional and
  AI-Assisted × JSON, English Markdown, Chinese Markdown and Excel) were generated
  and hash-verified locally. Independent recalculation passed **BYD 300/300** and
  **Fixed Demo 49/49**. Fixed Demo remains **111.1542 CNY**, history 2023–2024,
  forecast 2025–2027, with payload SHA-256
  `c409d4c49b3ed0599ae86a273d32e04a0faa2a6e8b63038ed66ca91086442460`.
- **Production Replay:** the uploaded BYD Replay archive contains 18 proposals; with
  no API key the archive and proposals remain readable. Live approved 5 proposals,
  but conservative revalidation re-approved only 2 (tax rate), while 3 live-approved
  revenue-growth copies were rejected under the existing
  `EVIDENCE_CONTRADICTORY_REUSE` rule. Replay does not reproduce the full live
  approval set; this is a documented limitation, not a gate to bypass.
- **Browser:** current-code Fixed Demo targeted browser acceptance is **11/11 PASS**;
  BYD has targeted real-Edge evidence for review, Agent claims, evidence ledger,
  AI proposal decisions, AI-Assisted comparison and DCF unavailable (English and
  Chinese). The full `ui_browser_smoke.mjs` suite still timed out and is **not**
  counted as passed.
- **Boundary:** the V5.2 acceptance did not run a fourth real company; `TESTCO` is a
  relabelled Midea contract test. Unknown units block safely, no production identity
  authentication is implemented, and PIT cannot exclude future information from LLM
  training data. V5.2-specific local acceptance outputs (including the eight BYD
  exports, screenshots and review ledgers) are not redistributed in this repository;
  the committed formal artifacts remain the V5 set in §11.3.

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
  fact_resolver.py         unified PIT fact layer (75 fields, restatements)
  review.py                review state machine, corrections, formal model gate
  supplement.py            supplement upload, pause/resume, manual attestation
  knowledge.py             Verified Wiki eligibility/reuse
  hint_rag.py              historical RAG ingest, dedupe, retrieval
  store.py                 SQLite schema/migrations, runs, reports, audit
  ai_gate.py, live_runs.py AI review gate and live-run metrics
src/finance/
  statements.py            PDF chunk extraction, 75 statement fields, share capital
  model.py                 three-statement forecast, DCF, scenarios, validation
  screening.py             deterministic anomaly/screening rules
  anchor.py, quarterly.py  PIT anchor and quarterly bridge
  completeness.py          missing-data assessment
  ai_assumptions.py        scoped proposal validation/approval, offline replay, basis binding
  ai_forecast_llm.py       paid DeepSeek assumption call (never used by offline replay)
  comparison.py            Traditional vs AI-Assisted model comparison (same-basis guard)
src/tools/                 financial/disclosure/watchlist tools
web/static/, web/templates Frontend JS/CSS and Jinja page
tests/                     pytest suite
scripts/                   seed init, acceptance, checks, workbook, independent recalculation
data/seed/                 committed demo DB seed + frozen snapshot
docs/acceptance_artifacts/ offline-replay archive + historical acceptance artifacts
docs/                      architecture, contracts and historical evidence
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

# focused offline AI scope / replay / comparison checks (no provider call)
python -m pytest -q tests/test_ai_assumptions.py tests/test_ai_scope_replay_comparison.py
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

Independent recalculation of a V5 export (offline; no server or API call):

```bash
python scripts/init_demo_data.py
python scripts/independent_financial_recalc.py
# Your own formal export:
python scripts/independent_financial_recalc.py --export path/to/export.json --out outputs/independent_recalc.json
```

The default input is the committed V5 formal JSON export. For an uploaded or newly
generated model, download the full JSON export bundle (it includes
`fundamental_analysis`) and pass it with `--export`. The script checks raw facts,
balance/cash identities, the 2023 restatement, fundamental ratios and the DCF/equity
bridge without importing `src.finance` formula helpers.

## 14. Limitations

- PDF evidence is at page/chunk/integer-literal level; no row/column or bbox
  localization. `LITERAL_MATCHED` is not complete financial verification.
- `HUMAN_VERIFIED` is not yet mapped per evidence row; counts remain 0.
- Quarterly CFF/FX are sometimes not disclosed/parseable; the composed year is
  `ATTENTION_PARTIAL_Q4_CASH_FLOWS` with a disclosed `other_assets` balancing residual
  and `quarterly_model_complete=false`.
- Wiki reuse requires `approved_at <= PIT` and `valid_as_of <= PIT`; a knowledge item
  approved after the PIT cannot be reused at that PIT.
- PIT filters only the project's visible filings/facts/approvals. It cannot remove
  future information that may have been present in a model's training data; do not
  claim that PIT control guarantees the absence of training-data leakage.
- The old global `ai_proposals` table is retained unchanged as read-only evidence; it
  is not exposed as a workspace's live list. The committed archive is the replay
  surface. This revision's new scoped table is keyed by workspace, data mode, PIT,
  execution, review session/data version and model basis.
- Offline Replay is deliberately partial: the committed archive lacks the raw model
  response, prompt, token usage and original snapshot hash. The UI lists those
  limitations and never labels the archive as a new live call.
- WACC and terminal growth remain illustrative analyst inputs; no point-in-time
  market-parameter dataset for a CAPM derivation is bundled.
- Net new debt issuance defaults to zero; dividend payout is derived from disclosed
  cash dividends and falls back to zero only when the disclosure is missing (flagged
  `PAYOUT_MODEL_DEFAULT`). `net_debt_issue` is an absolute CNY-thousand change, not a
  percentage.
- The `cash_availability_ratio` applied to the unexplained monetary-funds gap in the
  equity bridge is illustrative (0.5 in the fixed demo); the filings do not disclose
  the gap's composition. Unclassified liabilities are held flat, and NCI is deducted at
  a disclosed book-value proxy rather than a market value.
- Some historical AI-assumption calls did not expose token usage; unknown values are
  marked rather than fabricated.
- The 2026-12-06/07 acceptance runs and screenshots are historical and were not
  re-executed for this revision. The committed V5 Excel workbooks are formal Revision 5
  exports, not fresh browser acceptance. V5.2 current evidence is the Fixed Demo
  11/11 check and targeted BYD real-Edge runs; the full browser smoke still timed out
  and is not counted as passed. See §11.4 and
  [`docs/V5_DELIVERY_STATUS.md`](docs/V5_DELIVERY_STATUS.md).
- Replay revalidation is deliberately conservative. The V5.2 BYD live run approved 5
  proposals while Replay re-approved only 2; the three revenue-growth copies were
  rejected by the existing evidence-reuse rule. Do not claim exact live/Replay
  approval equality or bypass the revalidation gate.
- Unknown report units are a safe-blocking condition. The system has no dedicated
  manual "confirm unit" UI; missing or conflicting units pause modelling rather than
  guessing. The same applies to missing required fields and unparseable share counts.
- There is no production identity authentication/RBAC. Workspaces and review sessions
  are logical isolation scopes, not a security boundary.
- The V5.2 review acceptance and AI proposal decisions were performed under
  **Agent-Assisted Approval** through the existing formal interfaces. They are not
  human approvals and must not be presented as such.
- The V5.2 acceptance established the Production path with BYD 002594; it did not
  establish a fourth real company. `TESTCO` is a relabelled Midea contract test, not a
  real-company acceptance. Non-financial A-share statement layouts can still require
  supplements or confirmed manual entries.
- The BYD V5.2 base case has a genuine negative terminal FCFF, so DCF is unavailable;
  this is an economic/model result, not permission to force a positive valuation.
- Online LLM output is stochastic; RAG/Wiki comparisons are not strict causal
  experiments.
- No DeepSeek weight training; no claim of automatic model self-improvement.
- Production accepts any validated company identifier without a built-in-code whitelist;
  the three seed companies remain the demo/comparison data. The system does not discover
  a legal company name or security code from an unknown PDF, and arbitrary scanned PDFs
  are not claimed. Missing required fields or incompatible statement layouts pause the
  formal model rather than forcing an estimate.
- The project has **no license file**. Technical ability to clone/modify is not a legal
  grant to use, modify or redistribute. Add a license only after the owner decides.

## 15. Documentation

- [README_CN.md](README_CN.md) — Chinese quick start and links.
- [DATA_MANIFEST.md](DATA_MANIFEST.md) — seed, PDF hashes, official sources and V5 artifact hashes.
- [docs/V5_REPRODUCTION_GUIDE.md](docs/V5_REPRODUCTION_GUIDE.md) — independent reproduction and Report-data generation guide.
- [docs/V5_DELIVERY_STATUS.md](docs/V5_DELIVERY_STATUS.md) — V5.2 current status plus preserved V5/V5.1 historical records.
- [docs/acceptance_artifacts/revision_5/README.md](docs/acceptance_artifacts/revision_5/README.md) — V5 acceptance record and formal artifact links.
- [docs/FUNDAMENTAL_ANALYSIS.md](docs/FUNDAMENTAL_ANALYSIS.md) — reviewed-basis fundamental analysis.
- `docs/` — architecture, contracts and curated acceptance evidence, including the
  real Offline Replay archive.

## 16. License and Usage

No open-source license is included. Do not assume permission to redistribute the
code or the financial source documents. The bundled seed database contains extracted
facts/chunks from public annual reports; raw PDFs are not redistributed here. Confirm
the applicable course and data-use rules before publishing.

---

- **Course:** FTEC5660
- **Repository:** `FTEC5660-Final`
- **Release version:** V5.2 (2026-12-21)
- **Model version:** `three-statement-dcf-5`
- **Current validation:** V5.2 final local acceptance: 531 passed / 5 skipped / 1 warning / 0 failed, real BYD 002594 Production workflow, 10,939 real API tokens, 5/13 AI proposals approved/rejected under Agent-Assisted Approval, 300/300 BYD and 49/49 Fixed-Demo independent checks, 8 local BYD formal exports, Replay and targeted browser evidence; see §11.4 for scope and limitations. V5.2-specific acceptance artifacts are local-only; the committed formal artifacts remain the V5 set in `docs/acceptance_artifacts/revision_5/`.
- **Public history:** this is a curated delivery baseline for V5/V5.1/V5.2; it is not the project's original development history.
