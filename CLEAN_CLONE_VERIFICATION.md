# Clean Clone Verification

Date: 2026-12-07
Repository: `FTEC5660-Final`
Frozen business code: `fec6eb6`
Clean-package commit used for checkout: `e8fca0b` plus the delivery files prepared in this pass (README/data/workbooks/clean-clone guide).

## 1. File integrity of the clean checkout

- `git checkout-index -a --prefix=../.clean-clone/` produced **197/197 tracked files** from `e8fca0b`.
- `git archive` + Windows `tar` was also tested. It failed on two Chinese-named tracked files
  (`QUICKSTART_中文.md`, `UPGRADE_GUIDE_中文.md`) with `Invalid empty pathname`; this is a
  Windows tar filename-encoding issue, not a source-code issue. `checkout-index` was used
  for the clean checkout instead.
- The refreshed clean working tree excluding generated data contains **201 delivery files**
  (197 tracked plus the 5 new delivery files prepared in this pass; generated `data/processed` outputs excluded).
- The clean checkout contained:
  - no `data/processed/research.db`
  - no `.env`
  - no `data/raw/`
  - no `data/acceptance/`
  - no `.venv`
  - no browser profile, caches or duplicate PDFs.

## 2. Fresh virtual environment

Created with system Python:

```text
Python 3.12.10
pip 25.0.1
<repo>\.clean-clone\.venv\Scripts\python.exe
```

The venv was created successfully, but `ensurepip` initially reported a non-zero exit under
the confined shell; the interpreter and pip metadata were present and usable.

## 3. Fresh dependency installation result: BLOCKED by external TLS/network

A bounded official-PyPI install was attempted, without disabling certificate verification:

```text
python -m pip install --no-cache-dir --disable-pip-version-check \
  --retries 0 --timeout 15 --index-url https://pypi.org/simple --no-deps fastapi
```

Exact error:

```text
ERROR: Could not install packages due to an OSError:
HTTPSConnectionPool(host='files.pythonhosted.org', port=443):
Max retries exceeded with url: /packages/47/8b/384714796410f3b953ecd5487ba70d0df8ee5dd9021dd9165e598f962e16/fastapi-0.165.2-py3-none-any.whl.metadata
(Caused by SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1010)')))
```

Diagnostics:
- `https://pypi.org/simple/fastapi/` returned HTTP 200.
- The wheel URL on `files.pythonhosted.org` could be downloaded with `curl` (HTTP 200,
  160,295 bytes), so DNS/network reachability is not the whole story.
- No `HTTP_PROXY`, `HTTPS_PROXY`, `PIP_INDEX_URL`, `SSL_CERT_FILE` or
  `REQUESTS_CA_BUNDLE` was configured.
- SSL verification was **not** disabled and no proxy was introduced.
- Retrying was bounded; no unlimited installer loop was left running.

Conclusion: **fresh PyPI dependency installation is blocked by this machine's Python
TLS/`files.pythonhosted.org` behaviour**, not by the repository's dependency list.

## 4. Local-package fallback used for the runtime check

To verify the source itself, the clean venv was populated from the already-verified local
environment (200.5 MB site-packages) plus `openpyxl 3.1.5` and `et_xmlfile 2.0.0` from the
system Python. This is a **local package cache copy**, not a fresh PyPI installation.

```text
python -m pip check
No broken requirements found.

import fastapi, uvicorn, pymupdf, openpyxl, openai, jieba, rank_bm25
deps ok
```

This fallback is explicitly **not** claimed as a fresh dependency install.

## 5. Runtime verification from the clean checkout

Using only the clean checkout source + restored seed + clean venv:

1. `python scripts/init_demo_data.py`
   - `filings=11 facts=126 chunks=5939 ai_proposals=0`
   - research DB and frozen snapshot restored.
2. `uvicorn app:app --host 127.0.0.1 --port 8050`
   - `/api/health`: `{"status":"ok","filings":11,...,"deepseek_configured":false}`
3. Offline investigation API:
   - HTTP 202, Run `6ec0adac76d14fc79fe7572b22044a6c`
   - status `PENDING_HUMAN_REVIEW`, 1 natural round of a 3-round budget
   - JSON export 437,836 bytes; Markdown export 19,903 bytes
4. Fixed historical model:
   - `history_years=[2023,2024]`
   - `forecast_years=[2025,2026,2027]`
   - value per share `109.8867 CNY`
   - no 2025 actual report in the forecast input
5. Real Edge/CDP page:
   - title `AlphaResearch AI — Financial Investigation`
   - 11 navigation entries
   - offline demo run appeared in history with `Awaiting analyst review`
   - Financial Modelling opened the fixed range `2023–2024 → 2025–2027`
   - **0 JavaScript errors** in the clean-checkout page session
   - screenshot: `docs/acceptance_artifacts/clean_clone_home.png`

## 6. Status

| Check | Result |
|---|---|
| Clean checkout file integrity | **CLEAN_CHECKOUT_FILE_INTEGRITY_PASS** |
| Clean checkout runtime (seed + offline demo + fixed model + downloads + Edge) | **CLEAN_CHECKOUT_RUNTIME_PASS** |
| Fresh PyPI dependency install | **FRESH_DEPENDENCY_INSTALL_BLOCKED** (external Python SSL/network to `files.pythonhosted.org`) |
| Original-environment backend pytest | 427 passed / 5 skipped / 1 warning (previous verified run) |
| Original-environment real Edge | 111/111 PASS (previous verified run) |
| Original-environment independent recalc | 65 PASS / 0 FAIL |

The clean checkout was not used to run the 427-test suite again, and no paid DeepSeek call
was made from it. The business code was not changed.

## 7. What a new user should do

On a machine with normal PyPI TLS access:

```powershell
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git
cd FTEC5660-Final
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
python scripts/init_demo_data.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

On this specific machine, the dependency install may require a working PyPI mirror or a
repaired Python TLS path. That is an environment issue, not a repository change.
