# Query latency: before and after FTS5

Measured with [`benchmarks/bench_query.py`](../benchmarks/bench_query.py), which
generates a deterministic fixture corpus (fixed seed, Zipf-like word
frequencies) and times `SqliteSearchRepository.search` directly, so engine cost
is isolated from HTTP overhead.

- Corpus: 5,000 documents, about 120 words of content each, plus title, tag,
  correspondent and document type.
- 30 timed runs per query after one warm-up run, `limit=10`.
- Environment: AMD Ryzen 7 5700G, Python 3.15.2, SQLite 3.53.4, local SSD.
  Absolute numbers depend on the machine; compare the columns, not the digits.

```bash
PYTHONPATH=src python benchmarks/bench_query.py --docs 5000 --runs 30
```

## Results (p50, milliseconds)

"Before" is commit `9f6071c` (`str.count()` over a full table scan). "After" is
FTS5 with BM25 ranking, highlight ranges and `matched_fields`.

| query | matches before | matches after | p50 before | p50 after | p95 before | p95 after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| common term | 4993 | 4993 | 73.20 | 49.89 | 79.72 | 60.45 |
| rare term | 31 | 31 | 55.36 | 6.29 | 60.54 | 6.38 |
| multi-term (3 terms) | 4896 | 4896 | 82.05 | 49.35 | 88.09 | 55.77 |
| title only | 50 | 50 | 33.76 | 1.16 | 40.08 | 1.21 |
| accented term (`industria`) | 0 | 1241 | 54.99 | 16.65 | 56.80 | 18.11 |
| with tag filter | 752 | 752 | 42.62 | 37.99 | 47.62 | 40.98 |
| **overall p50** | | | **55.17** | **27.32** | | |

## Reading the numbers

- **Selective queries** (rare term, title only) went from a full scan of every
  row to an inverted-index lookup: roughly 9x and 29x faster at p50.
- **Queries matching almost the whole corpus** (common term, three terms) are
  about 1.5x faster. FTS5 returns the candidate rows quickly, but the adapter
  still loads each matching row, applies the filters and sorts in Python, so
  cost grows with the number of matches, not with `limit`.
- **Filtered queries** barely change for the same reason: filters run on the
  candidate set in Python.
- The accented query is not a like-for-like comparison. Before, `industria`
  never matched `Indústria` (0 results); now it does (1,241), which is the
  intended accent-insensitive behavior.
- Matching moved from substring to token prefix (see
  [ADR 0001](adr/0001-search-engine-fts5.md)), so match counts for other
  queries can differ on real data; on this fixture they are identical.

## Next step if the corpus grows

Push the structured filters, the `ORDER BY` and `LIMIT/OFFSET` into the SQL
query so only one page of rows is materialized. This stays inside the SQLite
adapter and does not touch the repository port.
