# Verification record (2026-12-03)

| Check | Outcome | Meaning |
|---|---|---|
| New integration tests | 20/20 pass | Deterministic tools, PIT, verifier, five reflections, HITL, curation guard, API, export, fake model protocol |
| Original Member 1 dependency-light unit tests | 3/3 pass | Original engine and disclosure unit checks |
| Shipped PDF data count | 9 filings, 126 facts, 5868 source chunks | Populated SQLite, not empty stubs |
| Literal amount check | 126/126 linked chunk contains extracted amount literal | Does NOT prove correct accounting row, scope or manual audit |
| Reproducible fixed rules | 27 evaluations, six alerts | No fabricated fraud findings or model metrics |
| Real browser render (mock network transport) | 4 KPI cards, 3 peer rows, 2 SVG charts, 5 reflection cards; zero JS errors | Browser UI and integration with actual TestClient JSON payloads were exercised |
| Actual DeepSeek paid API | NOT RUN | No user API key; model code uses official current Chat Completion/function tool call contract |
| Native LangGraph SQLite checkpoints | NOT RUN HERE | Dependency unavailable in sandbox; optional LangGraph graph implemented; pure-Python finite-state fallback tested |
| 30 human-labelled evaluation cases | NOT COMPLETED | Case manifest includes 27 real, non-labelled rule evaluations plus 3 synthetic specifications; labels remain null |
| A–F ablations + 30% time saving | NOT CLAIMED | Requires model calls, matched budgets, independently labelled data and a user study |
| Original correction announcements | NOT SUPPLIED | New upload + source search + manual fact registration exist; requires real filings |

Run manually:

```bash
python -m pytest -q tests/test_agentic_system.py tests/test_engine.py tests/test_disclosure.py
python evaluation/run_benchmarks.py
node --check web/static/app.js
```

The original claimed 39 Member 1 tests could not all be re-run in this container because `jieba`, `rank-bm25` and `sentence-transformers` could not be downloaded. Install the original `requirements.txt` to rerun them.
