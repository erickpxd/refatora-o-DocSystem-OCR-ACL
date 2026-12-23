## Load test: profile `ratelimit`

| scenario | clients | requests | ok | unexpected | p50 s | p95 s | max s | req/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rate limit under concurrency | 20 | 40 | 40 | 0 | 0.08 | 1.24 | 1.36 | 28.85 |

Metrics cross-check: 41 requests sent, 41 counted by the service (consistent).

**Verdict: PASS**
