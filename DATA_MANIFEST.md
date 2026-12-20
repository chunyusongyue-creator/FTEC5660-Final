# Data Manifest

This repository is a research prototype. It ships a **compressed read-only demo
database** so a clean clone can run the offline demo, fixed historical model and
the UI without downloading any PDF. The 11 raw filings are not redistributed in
Git. Download them from the official CNINFO links below with
`python scripts/download_source_pdfs.py` when you need PDF links, upload tests or
re-extraction. If a link is unavailable, use the manual fallback and do not bypass
access restrictions.

Current model version: `three-statement-dcf-5` · fixed-demo PIT: `2025-03-30` ·
history years: 2023, 2024 · forecast years: 2025, 2026, 2027.

## 1. Bundled demo data (committed)

| File | Purpose | Size | SHA-256 |
|---|---|---:|---|
| `data/seed/research.db.gz` | Compressed demo research database: 11 filings, 126 extracted facts, 5,939 source chunks, relative PDF paths only. No runs, Wiki, RAG or AI proposals. | 2,143,361 | `226842714ac69b9530cd3ab407b1723604b01f5d4a9907aaa5c6205ddd68b0b4` |
| `data/seed/midea_2025_forecast_three-statement-dcf-5.json` | **Current V5** fixed-demo forecast snapshot (`three-statement-dcf-5`). | 3,736 | `9a84ccce514dcdc917aa63140746a4b01e4a35d3cc862ebf6cb80dc8d6611560` |
| `data/seed/midea_2025_forecast.json` | **Legacy/Historical** snapshot (`two-mode-demo-2`), retained only for backward compatibility. It is not the current formal model or default display. | 3,268 | `19054ccbdf362c6e3a5e0de7b77a2f965858697954e4d9abe4d96800cde86f20` |

Initialize with:

```bash
python scripts/init_demo_data.py
```

The script refuses to overwrite an existing `data/processed/research.db` unless
`--force` is passed. It restores:
- `data/processed/research.db`
- `outputs/snapshots/midea_2025_forecast.json` (legacy compatibility snapshot)
- `outputs/snapshots/midea_2025_forecast_three-statement-dcf-5.json` (current V5 snapshot)

The seed contains no user history and no API key. The legacy snapshot is kept only
because compatibility paths still read it; new reproductions must use the current V5
snapshot and formal exports.

## 2. Raw annual reports (official downloads; not committed)

Run the verified downloader:

```bash
python scripts/download_source_pdfs.py
```

It downloads the 11 files below into `data/raw/` and `data/uploads/final/`,
checks byte size and SHA-256, skips files that already match, and reports an
existing mismatch without overwriting it. The demo database already contains their
text and extracted facts, so the offline demo and fixed model work without them.

| File | Company | Fiscal year | Published | Bytes | SHA-256 | Official PDF |
|---|---|---|---:|---:|---|---|
| `000333_2023_annual.pdf` | Midea 000333 | 2023 | 2024-03-28 | 6,617,110 | `22f4915d91ada74a37eab8d074aef4c15420f3b1a8b5f5bd5777c00f97d58b86` | [CNINFO](https://static.cninfo.com.cn/finalpage/2024-03-28/1219429374.PDF) |
| `000333_2024_annual.pdf` | Midea 000333 | 2024 | 2025-03-29 | 6,737,887 | `b17a9b9b84bca1d2a4e4a3cadc5dd5ba5c85e3f1fd2d758acd3315b5b040ecd9` | [CNINFO](https://static.cninfo.com.cn/finalpage/2025-03-29/1222951181.PDF) |
| `000333_2025_annual.pdf` | Midea 000333 | 2025 | 2026-03-31 | 5,942,399 | `16f95f70527db59dcf2736f276a9479cf7ee917e5f71e4f6cbbe83acbad9f4b6` | [CNINFO](https://static.cninfo.com.cn/finalpage/2026-03-31/1225065145.PDF) |
| `000651_2023_annual.pdf` | Gree 000651 | 2023 | 2024-04-30 | 3,911,496 | `32ebc475a2291ce4f1b5c1a9f9da55227e03192f07e75041e976c29d213ec8aa` | [CNINFO](https://static.cninfo.com.cn/finalpage/2024-04-30/1219928418.PDF) |
| `000651_2024_annual.pdf` | Gree 000651 | 2024 | 2025-04-28 | 5,087,621 | `c7184706caf5f57c04a795990967cfc4f4253024e02f8bdaffe2b260df2c6006` | [CNINFO](https://static.cninfo.com.cn/finalpage/2025-04-28/1223330631.PDF) |
| `000651_2025_annual.pdf` | Gree 000651 | 2025 | 2026-04-29 | 2,350,012 | `7cc972f2d199e2ec3797cc5da479e8268afa59b77875770de3bcd3648242fb8c` | [CNINFO](https://static.cninfo.com.cn/finalpage/2026-04-29/1225250396.PDF) |
| `002594_2023_annual.pdf` | BYD 002594 | 2023 | 2024-03-27 | 9,638,124 | `959b00a12055470a63962303d90557dca90e84d104d92025aeb70805aa7cc036` | [CNINFO](https://static.cninfo.com.cn/finalpage/2024-03-27/1219412018.PDF) |
| `002594_2024_annual.pdf` | BYD 002594 | 2024 | 2025-03-25 | 10,092,140 | `e9c2d7fdd088e151ccb6c8ad3d95587b2b014b10f2c9731508d23ce07fde4de3` | [CNINFO](https://static.cninfo.com.cn/finalpage/2025-03-25/1222881496.PDF) |
| `002594_2025_annual.pdf` | BYD 002594 | 2025 | 2026-03-28 | 7,533,972 | `710d8b2e08e37ba521f1c4071d2c3e2369d3cadabc21a45073215d9f72138b0b` | [CNINFO](https://static.cninfo.com.cn/finalpage/2026-03-28/1225045351.PDF) |

The links are the official CNINFO disclosure pages for the listed company, report
period and publication date. They are the direct PDFs used to verify the byte
sizes above. If CNINFO blocks or removes a link, manually locate the same report
through the official channels below and verify the SHA-256 before use.

Official disclosure channels:
- CNINFO (巨潮资讯): https://www.cninfo.com.cn/ — search the company code and
  annual report, then verify the SHA-256 above.
- Shanghai Stock Exchange: https://www.sse.com.cn/ — listed-company disclosures.
- Shenzhen Stock Exchange: https://www.szse.cn/ — listed-company disclosures.

Do not use a file whose hash differs from this manifest for reproducing the
reported results. The 2025 annual report is published after the fixed Demo PIT and
is used only as evaluation data, never as fixed-Demo model input.

## 3. Quarterly sample PDFs (official downloads; not committed)

| File | Company | Period | Published | Bytes | SHA-256 | Official PDF |
|---|---|---|---:|---:|---|---|
| `midea_2025_q3.pdf` | Midea 000333 | 2025 Q3 | 2025-10-30 | 526,944 | `9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90` | [CNINFO](https://static.cninfo.com.cn/finalpage/2025-10-30/1224767336.PDF) |
| `midea_2026_q3.pdf` | Midea 000333 | 2026 Q3 | 2026-10-30 | 541,279 | `9c52a6175a6f41e4dec481127e278dfe3dc832901defd0e4ed053a47cc597805` | [CNINFO](https://static.cninfo.com.cn/finalpage/2026-10-30/1225645132.PDF) |

When present, put them in `data/uploads/final/`. They are optional; quarterly
upload tests skip if absent. If a direct link is unavailable, manually download
the matching report from the official CNINFO channel above and verify the hash;
do not bypass access restrictions.

## 4. Acceptance artifacts (committed)

The current V5 acceptance record is:
- `docs/acceptance_artifacts/revision_5/acceptance_summary.json` — model version,
  snapshot/artifact SHA-256 values, key results, fundamental metric count and the
  recorded 487-test acceptance result.
- `docs/acceptance_artifacts/revision_5/README.md` — human-readable notes and links.
- `docs/acceptance_artifacts/revision_5/formal_exports/` — the seven verified formal
  artifacts listed in §5.

Legacy evidence:
- `docs/acceptance_artifacts/G_ai_proposals.json` (3,401 bytes; SHA-256
  `92ee5b4bc80d76fd6e88cb90d1e800812c518b270019d14f8b2ca75ab3ce6379`) — the real
  archived AI run used by **Offline Replay**. It is partial (no raw model response,
  prompt, token usage or original snapshot hash), is labelled Legacy/Historical, and
  is not a new V5 live API result.

Older acceptance outputs are not part of the public delivery. The corresponding checks
are regenerated by the scripts described in `docs/V5_REPRODUCTION_GUIDE.md`. The full
persistent acceptance database stays local at `data/acceptance/agent_runtime.db` and
is intentionally not committed. These files are **evidence artifacts**, not a runnable
history database.

## 5. V5 formal exports (committed)

All seven artifacts are under
`docs/acceptance_artifacts/revision_5/formal_exports/` and their hashes match
`acceptance_summary.json`:

| Artifact | Purpose | Bytes | SHA-256 |
|---|---|---:|---|
| `midea_2025_forecast_three-statement-dcf-5.json` | Fixed-demo forecast snapshot (`three-statement-dcf-5`) | 3,736 | `9a84ccce514dcdc917aa63140746a4b01e4a35d3cc862ebf6cb80dc8d6611560` |
| `AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx` | Fixed 2025 forecast vs later actual evaluation | 23,761 | `9bd3fb1a347ab32ba5bc82b9cd479f68b344aca7686d0da0d253e75d642ca653` |
| `AlphaResearch_Midea_Financial_Backtest.xlsx` | Annual/Q3 backtest, baseline, PIT audit, forward model | 18,741 | `9e032e67713fa0bf43f19391cfd92ef78708c9995b94ec070b669b7c90abc64a` |
| `Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.xlsx` | 16-sheet formal model workbook, including `Fundamental Analysis` | 78,011 | `8a9af6195f69b35cb68d7f5a217d5b8153ec8948449b15ea8c0076a15de5ec51` |
| `Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.json` | Formal JSON bundle: model, fundamental analysis and export metadata | 411,098 | `49e0265d25cfb9f8b200097ca5648103846aa9b0017efb39482d0c653381030f` |
| `Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.md` | Formal Markdown report | 41,533 | `f6956071ff9087182cc040f211cb767ce8cae4568a60f203d9113da8a49cabeb` |
| `Midea_000333_Fundamental_FixedDemo_2025-03-30.json` | Standalone reviewed-basis fundamental analysis (10 categories, 88 metrics) | 210,864 | `ed5c398ca3e70ef3e6a4d0b6fb3b4b5596b9be12ae0aca57d3c0f22c3634548a` |

The runtime paths in the acceptance summary are under `outputs/`, which is ignored
by Git. Use the committed `formal_exports/` copies for review and reproduction; they
are the authoritative V5 artifact set.

## 6. What must not be committed

- `.env` or any API key.
- `data/acceptance/` runtime database, exports, logs and browser profiles.
- `data/uploads/` user uploads and browser smoke copies.
- `data/workspaces/` per-workspace databases and uploads.
- `data/raw/` annual report PDFs.
- `outputs/` generated workbooks and snapshots (the seed snapshots are the only
  committed exceptions, under `data/seed/`).
- `.venv/`, caches, logs, browser profiles, screenshots outside the curated
  `docs/acceptance_artifacts/` folder.

## 7. Regeneration and ordering

1. `python scripts/init_demo_data.py` — restores the seed database and snapshots.
2. Start the app (`python -m uvicorn app:app --host 127.0.0.1 --port 8000`) when an
   experiment needs the UI or API.
3. Generate new experimental outputs locally.
4. For the independent financial recalculation, first export the current formal model
   as JSON, then run:

```bash
python scripts/independent_financial_recalc.py --export path/to/export.json
```

The V5 script reads the JSON export bundle offline, does not import `src.finance`
formula helpers, and writes `data/acceptance/exports/independent_recalc.json` by
default. The complete ordered workflow is in
[`docs/V5_REPRODUCTION_GUIDE.md`](docs/V5_REPRODUCTION_GUIDE.md).
