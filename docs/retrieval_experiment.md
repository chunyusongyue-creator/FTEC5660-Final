# Retrieval Optimization Experiment

> **Historical experiment.** These measurements come from an earlier retrieval
> benchmark, not from V5 model validation. The generated JSON outputs are not
> committed; regenerate them locally when the Report needs fresh numbers.

## Results

| Method | Hit@1 | Hit@5 | MRR@5 | Page Hit@5 | Latency |
|---|---:|---:|---:|---:|---:|
| BM25 | 0.00% | 48.15% | 0.1617 | 48.15% | 314.5ms |
| Hybrid | 3.70% | 48.15% | 0.1691 | 70.37% | 328.5ms |
| Scoped Hybrid | 48.15% | 100.00% | 0.7068 | 100.00% | 16.7ms |
| Scoped Hybrid + Reranker | 22.22% | 74.07% | 0.4056 | 100.00% | 982.0ms |

## Decision

Retain Scoped Hybrid as the production retrieval method.

The BGE reranker reduced exact evidence retrieval accuracy
and increased average latency by approximately 58.8 times.

## Limitations

- 27 financial retrieval queries per method.
- Ground truth derived from extracted financial facts.
- Scoped retrieval and ground truth share metadata.
- Latency reflects warmed retrieval, not end-to-end agent latency.
- Independent human-labelled evaluation remains necessary.
- BM25 and Hybrid results are from an earlier benchmark run.
- The reason for reranker degradation requires further analysis.

## Artifacts

The two result files are generated locally and are not part of the committed V5
delivery:

- `data/processed/retrieval_benchmark.json` — produced by
  `python scripts/benchmark_retrieval.py`.
- `data/processed/reranker_benchmark.json` — produced by
  `python scripts/benchmark_reranker.py`. This script imports
  `sentence_transformers` and loads `BAAI/bge-reranker-base`; it is optional and may
  require downloading the model.
- `scripts/benchmark_retrieval.py`
- `scripts/benchmark_reranker.py`

The retrieval benchmark embeds its own query set and runs against the seeded
research database. It is a research experiment, not a strict V5 product validation.
