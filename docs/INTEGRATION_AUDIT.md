# Integration audit vs 11 Questions / Self-Improving Multi-Agent Proposal

## Member 1's supplied work (reused, not fabricated)

**Present:** 9 original annual PDFs across Midea/Gree/BYD 2023–2025; SQLite DB of 9 filings, 126 financial facts and 5,868 chunks; original source IDs and page numbers; date-aware retrieval; anomaly rule calculations; original disclosure-version comparison and watchlist tools; internal benchmark outputs; originally documented 39 Member 1 test successes.

**Unfinished at handoff:** no actual separate multi-agent loop; no real DeepSeek calls; no analyst-approved method memory; no full evidence-ledger/UI/report lifecycle; no human-review version persistence; no official source URLs in manifest; no primary correction announcements in ZIP; no independent human-checked extraction; no 30 human-labelled cases; no final A–F controlled evaluation.

## Member 2 additions: files & acceptance signals

| Requirement | Implementation | Executable verification | Limits |
|---|---|---|---|
| True multi Agent | `src/agentic/workflow.py` with 3 logical actor nodes and separate permissions | offline full-cycle tests | DeepSeek live calls cannot be verified without user's API key |
| DeepSeek planning | `model.py` calls JSON `ChatCompletion` | schema + key checks | API connection untested in current offline runner |
| Dynamic tool calling | `model.py` loops tool calls and matches `tool_call_id`; `tools.py` locks arguments | whitelist + fake model tests | model provider may change API compatibility |
| Independent verifier | fresh `finance.py` DB/PIT queries; original page raw literal checks; counter-source search | real DB 126/126 source literal check, test corrupt hint | raw literal existence does not prove correct row or scope |
| 5 reflections | 5 graph cycles, structured records `reflections` | five round test | without anomalies there is nothing to reflect on |
| PIT | all queries have SQL cutoff, server-locked `company/as_of` | future-leak unit test | publication timestamps inherited from Member 1 metadata |
| Long-term memory | approved methods only with valid-from date, no copied figures | approval + past cutoff tests | human approval itself is not fact verification |
| HITL | reject one claim_id, retain old V1, produce V2 | idempotent challenge test | on live network failure a pending review requires operator handling |
| LangGraph checkpoint | native graph + `SqliteSaver` if optional dependency installed | fallback FSM exercised here | native installation/execution not confirmed in sandbox |
| Error logging | `tool_traces`, `reflections`, `human_reviews`, `reports` | DB log assertions | not an enterprise observability stack |

## Member 3 additions

FastAPI routes in `app.py` and responsive single-page UI in `web/` implement cross-company charts, ratio KPI cards, independent claim states, evidence ledger, PDF source-page navigation, evidence graph API, 5-round reflection inspection, V1/V2 review and diff, JSON/CSV/Markdown exports, threshold-only What-if simulation, watchlist scan and PDF upload validation. No external JS CDN.

**PDF upload limitation:** manifests/indexes/embedded text are created for added PDFs; production fact extraction and correction announcements still need human approval and structured fact registration. The uploader intentionally does not hallucinate new facts from a generic announcement.

## Compliance with scientific distinction

* `SUPPORTED` describes independently re-checked numeric patterns only, NOT fraud or legal conclusions.
* The system does not produce financial recommendations, model confidence probabilities or invented measurements.
* Six specified experiment groups A-F remain a protocol; no fabricated benchmark numbers.
* The original proposal itself states 30% time saving is an untested target.

## Testing performed here

* Newly added `tests/test_agentic_system.py`: **20 passed**, including live original DB, cutoff leakage, 126 raw literal matches, 5 reflections, V1/V2 idempotence, API, simulation and PDF source access.
* `node --check web/static/app.js`: syntax passed.
* Browser rendered with Chromium using an explicitly mocked in-page API transport backed by actual `TestClient` responses: four KPI cards, three peer rows, two SVG charts, no JavaScript page errors. Screenshots are previews, not evidence of remote deployment.
* Missing network prevents installation of optional LangGraph and testing DeepSeek paid API credentials. No claims of having run those modes.
