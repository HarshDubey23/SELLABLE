# File-backed audit append benchmark (#105)

Run from the repository root (Python 3.11 or newer; no third-party dependencies):

```sh
python scripts/benchmark_audit_append.py --entries 8000 --samples 25
```

Add `--require-limit` to return a nonzero exit status when the median ratio
exceeds 2x. This is a manual measurement, not a timing-sensitive unit test.

Each sample starts with a fresh temporary file containing exactly 0 or 8,000
synthetic, valid audit entries. The benchmark verifies the whole log before
timing a single warm append, verifies the resulting chain afterward, and
reports the median of 25 independent samples per size. Seeding and verification
are outside the timed section. It never writes to the user's real SELLABLE
home or invokes any payment or merchant tools. Each sample selects its temporary
store via `store.use_home()`, so neither the caller's store context nor the
process environment is changed.

## Measured results

Linux x86_64, CPython 3.12.16, local temporary filesystem. The 8,000-entry
seed is 1,742,890 bytes (approximately 1.74 MB). The same benchmark script
was run against both revisions; the script was copied into a temporary
checkout of the upstream revision for comparison.

| Revision | 0 entries median (ms) | 8,000 entries median (ms) | Ratio |
| --- | ---: | ---: | ---: |
| PR head `5d2826d12cf411b4e175d5270ecec722cfbe679c` | 0.1033 | 2.3776 | 23.02x |
| Upstream main `2902c21dff034a78164f76ba75ff44e2d7a495e5` | 0.1312 | 96.6083 | 736.41x |

At 8,000 entries, the PR revision was approximately 40.6x faster than that
upstream revision on this run. However, **the 2x acceptance target was not
met**. These measurements do not substantiate the earlier 1.61x claim for
the current digest-based implementation.

After syncing with main at `6eaa707` and switching the benchmark to
`store.use_home()`, a new 25-sample run on the same Linux/Python configuration
measured 0.1146 ms at 0 entries and 2.0403 ms at 8,000 entries (17.80x).
The seed size was unchanged. The updated run also does not meet 2x; the
earlier comparison above remains tied to its measured revisions.

A warm append avoids reparsing and individually rehashing all historical
entries, but still reads and computes a SHA-256 digest over the whole file.
This is linear in bytes and is intentional: equal file sizes and metadata
alone cannot prove that the history is unchanged on coarse-timestamp
filesystems. The Windows timestamp and coarse-clock regression tests remain
in place. Meeting a constant-cost target while preserving detection of
arbitrary historical edits requires a different integrity/storage design;
this measurement is not a reason to disable the byte check. Per the maintainer's
review, this PR retains the measured improvement and leaves #105 open for the
2x target; it does not claim constant-time appends.
