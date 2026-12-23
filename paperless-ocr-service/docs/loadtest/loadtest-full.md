## Load test: profile `full`

| scenario | clients | requests | ok | unexpected | p50 s | p95 s | max s | req/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| steady: 4 clients, tiny image | 4 | 36 | 36 | 0 | 0.26 | 0.39 | 0.39 | 15.20 |
| overload: 16 clients on 2 workers | 16 | 72 | 72 | 0 | 1.11 | 1.44 | 1.47 | 13.31 |
| mixed documents, 6 clients | 6 | 36 | 36 | 0 | 1.15 | 2.02 | 2.17 | 4.58 |
| heavy: 3-page A4 scans, 6 clients | 6 | 18 | 18 | 0 | 20.89 | 28.03 | 28.11 | 0.28 |
| hostile traffic beside real work | 12 | 48 | 48 | 0 | 0.08 | 0.98 | 0.99 | 26.70 |

Health probes during load (limit 3 s, the container's own check):

| during | probes | failed | p50 s | p95 s | max s |
| --- | --- | --- | --- | --- | --- |
| overload: 16 clients on 2 workers | 11 | 0 | 0.02 | 0.02 | 0.02 |
| mixed documents, 6 clients | 16 | 0 | 0.02 | 0.05 | 0.05 |
| heavy: 3-page A4 scans, 6 clients | 123 | 0 | 0.02 | 0.07 | 0.08 |
| hostile traffic beside real work | 4 | 0 | 0.02 | 0.02 | 0.02 |

Metrics cross-check: 210 requests sent, 210 counted by the service (consistent).

**Verdict: PASS**
