# Data Manifest

This repository is a research prototype. It ships a **compressed read-only demo
database** so a clean clone can run the offline demo, fixed historical model and
the UI without downloading any PDF. Raw annual reports are not redistributed in
Git; download them from the official disclosure channels and place them in
`data/raw/` when you need PDF links, upload tests or re-extraction.

## 1. Bundled demo data (committed)

| File | Purpose | Size | SHA-256 |
|---|---|---:|---|
| `data/seed/research.db.gz` | Compressed demo research database: 11 filings, 126 extracted facts, 5,939 source chunks, relative PDF paths only. No runs, Wiki, RAG or AI proposals. | 2,143,361 | `226842714AC69B9530CD3AB407B1723604B01F5D4A9907AAA5C6205DDD68B0B4` |
| `data/seed/midea_2025_forecast.json` | Frozen fixed-demo forecast snapshot, model `two-mode-demo-2` (canonical Git blob; Windows CRLF checkout is 3,411 bytes but the same JSON). | 3,268 | `19054CCBDF362C6E3A5E0DE7B77A2F965858697954E4D9ABE4D96800CDE86F20` |

Initialize with:

```bash
python scripts/init_demo_data.py
```

The script refuses to overwrite an existing `data/processed/research.db` unless
`--force` is passed. It restores:
- `data/processed/research.db`
- `outputs/snapshots/midea_2025_forecast.json`

The seed contains no user history and no API key.

## 2. Raw annual reports (not committed)

Place these files in `data/raw/` for PDF links, upload tests and re-extraction.
The demo database already contains their text and extracted facts, so the offline
demo and fixed model work without them.

| File | Company | Fiscal year | Published | Bytes | SHA-256 |
|---|---|---|---:|---:|---|
| `000333_2023_annual.pdf` | Midea 000333 | 2023 | 2024-03-28 | 6,617,110 | `22F4915D91ADA74A37EAB8D074AEF4C15420F3B1A8B5F5BD5777C00F97D58B86` |
| `000333_2024_annual.pdf` | Midea 000333 | 2024 | 2025-03-29 | 6,737,887 | `B17A9B9B84BCA1D2A4E4A3CADC5DD5BA5C85E3F1FD2D758ACD3315B5B040ECD9` |
| `000333_2025_annual.pdf` | Midea 000333 | 2025 | 2026-03-31 | 5,942,399 | `16F95F70527DB59DCF2736F276A9479CF7EE917E5F71E4F6CBBE83ACBAD9F4B6` |
| `000651_2023_annual.pdf` | Gree 000651 | 2023 | 2024-04-30 | 3,911,496 | `32EBC475A2291CE4F1B5C1A9F9DA55227E03192F07E75041E976C29D213EC8AA` |
| `000651_2024_annual.pdf` | Gree 000651 | 2024 | 2025-04-28 | 5,087,621 | `C7184706CAF5F57C04A795990967CFC4F4253024E02F8BDAFFE2B260DF2C6006` |
| `000651_2025_annual.pdf` | Gree 000651 | 2025 | 2026-04-29 | 2,350,012 | `7CC972F2D199E2EC3797CC5DA479E8268AFA59B77875770DE3BCD3648242FB8C` |
| `002594_2023_annual.pdf` | BYD 002594 | 2023 | 2024-03-27 | 9,638,124 | `959B00A12055470A63962303D90557DCA90E84D104D92025AEB70805AA7CC036` |
| `002594_2024_annual.pdf` | BYD 002594 | 2024 | 2025-03-25 | 10,092,140 | `E9C2D7FDD088E151CCB6C8AD3D95587B2B014B10F2C9731508D23CE07FDE4DE3` |
| `002594_2025_annual.pdf` | BYD 002594 | 2025 | 2026-03-28 | 7,533,972 | `710D8B2E08E37BA521F1C4071D2C3E2369D3CADABC21A45073215D9F72138B0B` |

Official disclosure channels:
- CNINFO (巨潮资讯): https://www.cninfo.com.cn/ — search the company code and
  annual report, then verify the SHA-256 above.
- Shanghai Stock Exchange: https://www.sse.com.cn/ — listed-company disclosures.
- Shenzhen Stock Exchange: https://www.szse.cn/ — listed-company disclosures.

Do not use a file whose hash differs from this manifest for reproducing the
reported results.

## 3. Quarterly sample PDFs (not committed)

| File | Company | Period | Published | Bytes | SHA-256 |
|---|---|---|---:|---:|---|
| `midea_2025_q3.pdf` | Midea 000333 | 2025 Q3 | 2025-10-30 | 526,944 | `9367216DCB6D6AAF15D3CFE5B7DC375B665EB3C8946D82D0725FEFDE48913A90` |
| `midea_2026_q3.pdf` | Midea 000333 | 2026 Q3 | 2026-10-30 | 541,279 | `9C52A6175A6F41E4DEC481127E278DFE3DC832901DEFD0E4ED053A47CC597805` |

When present, put them in `data/uploads/final/`. They are optional; quarterly
upload tests skip if absent.

## 4. Acceptance artifacts (committed, desensitized)

`docs/acceptance_artifacts/` contains representative, desensitized outputs:
- `independent_recalc.json` — 65 PASS / 0 FAIL independent recalculation.
- `B_uploaded_formal_model.json` — representative formal model export.
- `G_ai_proposals.json` — 3 AI proposals (no key, no token usage).
- `acceptance_state.json` — Run IDs, metadata and checks from the acceptance run.
- screenshots: Home, model, upload, RAG, Wiki approval, uploaded online, clean-clone UI.

These are **evidence artifacts**, not a runnable history database. The full
persistent acceptance database stays local at `data/acceptance/agent_runtime.db`
and is intentionally not committed.

## 5. Excel workbooks (committed final versions)

The final workbooks are committed under `docs/financial_workbooks/`:

| Workbook | Purpose | Bytes | SHA-256 |
|---|---|---:|---|
| `AlphaResearch_Midea_Financial_Backtest.xlsx` | Historical backtest, sources, baseline, PIT audit and forward model. | 19,462 | `B158C643F6209DED389FE96B35D235142A910246F41D7B4D84BB10A1710FF8D6` |
| `AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx` | Fixed 2025 forecast vs later actual, assumptions, PIT audit, validation and valuation (two-mode-demo-2; shares 7,655,955,883; 109.8867 CNY/share). | 23,302 | `44F49D170CFAF35D59666E981F65F63A508F7592DD9A9E7E87E5FEE0AE4F105E` |

The copies under `outputs/` are generated locally and are ignored by Git. Regenerate:

```powershell
$env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe scripts\build_backtest_payload.py
.venv\Scripts\python.exe scripts\build_demo_eval_payload.py
python scripts\write_workbook.py --payload .ui-temp\backtest_payload.json --out outputs\AlphaResearch_Midea_Financial_Backtest.xlsx
python scripts\write_workbook.py --payload .ui-temp\demo_eval_payload.json --out outputs\AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx
```

`openpyxl` is in `requirements-app.txt`; `write_workbook.py` only formats the payload and does not calculate financial figures. The workbook-dependent tests skip only when `openpyxl` or the expected workbook is absent.

## 6. What must not be committed

- `.env` or any API key.
- `data/acceptance/` runtime database.
- `data/uploads/` user uploads and browser smoke copies.
- `data/raw/` annual report PDFs.
- `outputs/` generated workbooks and snapshots (the seed snapshot is the only
  committed exception, under `data/seed/`).
- `.venv/`, caches, logs, browser profiles, screenshots outside the curated
  `docs/acceptance_artifacts/` folder.
