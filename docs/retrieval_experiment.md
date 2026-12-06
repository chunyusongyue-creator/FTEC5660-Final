# Retrieval Optimization Experiment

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

- data/processed/retrieval_benchmark.json
- data/processed/reranker_benchmark.json
- scripts/benchmark_retrieval.py
- scripts/benchmark_reranker.py
