"""Benchmark cold Markdown rule load + transient ``:memory:`` FTS5 query latency.

Measures end-to-end read latency for :class:`mementic.store.RuleStore` and
:func:`mementic.context.build_rule_context_pack` at 40, 200, and 500 plain-text
rule files in a temporary directory.

Disk-cache policy cutoff:
    Reintroduce a persistent on-disk search cache only if cold file load +
    transient ``:memory:`` FTS5 query latency exceeds **>50ms at 200 rules**.

Usage:
    python scripts/bench_rules_store.py
    python scripts/bench_rules_store.py --counts 40 200 500 --iterations 5
"""

from __future__ import annotations

import argparse
import statistics
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mementic.context import build_rule_context_pack
from mementic.models import Rule
from mementic.store import RuleStore

DEFAULT_COUNTS: tuple[int, ...] = (40, 200, 500)
DEFAULT_ITERATIONS: int = 5
DEFAULT_QUERY: str = "authentication token caching"
DISK_CACHE_CUTOFF_MS: float = 50.0
DISK_CACHE_CUTOFF_RULES: int = 200

_TOPICS: tuple[tuple[str, str, str], ...] = (
    (
        "authentication token caching",
        "Verify JWT authentication tokens against the signing key without mutating disk cache.",
        "Prevents stale token acceptance while keeping read paths stateless.",
    ),
    (
        "cli startup latency",
        "Import heavy presentation libraries lazily inside command handlers.",
        "Keeps --help and --version startup fast for interactive developer shells.",
    ),
    (
        "database schema hygiene",
        "Use parameterized SQL statements for all query inputs.",
        "Prevents injection bugs and keeps query plans reusable.",
    ),
    (
        "worktree path isolation",
        "Resolve project rules strictly from the current working directory.",
        "Prevents sibling repositories or parent directories from leaking rules.",
    ),
    (
        "api error contracts",
        "Return structured domain errors with actionable remediation hints.",
        "Helps callers distinguish user input mistakes from internal failures.",
    ),
)


@dataclass(frozen=True, kw_only=True)
class BenchmarkRow:
    """Timing summary for one synthetic rule-count benchmark point.

    Attributes:
        rule_count: Number of active Markdown rule files seeded on disk.
        iterations: Number of timed cold load + query iterations.
        load_ms: Median cold ``RuleStore.list_rules()`` latency in milliseconds.
        query_ms: Median transient ``:memory:`` FTS5 query latency in milliseconds.
        total_ms: Median combined load + query latency in milliseconds.
        matched_rules: Number of rules matched by the benchmark query.
    """

    rule_count: int
    iterations: int
    load_ms: float
    query_ms: float
    total_ms: float
    matched_rules: int


def _seed_rules(store: RuleStore, count: int) -> None:
    """Populate ``store`` with ``count`` realistic active rule files."""
    for idx in range(count):
        _topic, statement_tpl, why_tpl = _TOPICS[idx % len(_TOPICS)]
        is_rejected = idx % 5 == 0
        rule = Rule(
            id=f"bench-rule-{idx:04d}",
            kind="rejected" if is_rejected else "rule",
            statement=f"{statement_tpl} (variant {idx})",
            why=f"{why_tpl} Context note {idx}.",
            instead=f"Use explicit helper pattern #{idx}." if is_rejected else "",
            created_at=f"2026-12-{(idx % 28) + 1:02d}",
            scope=[f"src/module_{idx % 20}/service_{idx % 7}.py"],
        )
        store.write_rule(rule)


def run_benchmark(
    counts: Sequence[int] = DEFAULT_COUNTS,
    iterations: int = DEFAULT_ITERATIONS,
    *,
    query: str = DEFAULT_QUERY,
) -> list[BenchmarkRow]:
    """Measure cold Markdown load and ``:memory:`` FTS5 query latency.

    Args:
        counts: Rule file counts to benchmark (default ``(40, 200, 500)``).
        iterations: Timed iterations per rule count (default ``5``).
        query: Search query terms passed to :func:`build_rule_context_pack`.

    Returns:
        A list of :class:`BenchmarkRow` results in the order of ``counts``.

    Raises:
        ValueError: If ``iterations < 1`` or any count is negative.
    """
    if iterations < 1:
        raise ValueError(f"iterations must be >= 1, got {iterations}")
    query_terms = query.split()
    rows: list[BenchmarkRow] = []

    for count in counts:
        if count < 0:
            raise ValueError(f"rule count must be >= 0, got {count}")
        with tempfile.TemporaryDirectory(prefix="mementic-bench-") as tmp_name:
            base = Path(tmp_name)
            r_dir = base / ".mementic" / "rules"
            a_dir = base / ".mementic" / "archive"
            _seed_rules(RuleStore(r_dir, a_dir), count)

            load_samples: list[float] = []
            query_samples: list[float] = []
            total_samples: list[float] = []
            matched = 0

            for _ in range(iterations):
                t0 = time.perf_counter()
                rules = RuleStore(r_dir, a_dir).list_rules(archived=False)
                t1 = time.perf_counter()
                pack = build_rule_context_pack(rules, keywords=query_terms)
                t2 = time.perf_counter()

                load_ms = (t1 - t0) * 1000.0
                query_ms = (t2 - t1) * 1000.0
                load_samples.append(load_ms)
                query_samples.append(query_ms)
                total_samples.append(load_ms + query_ms)
                matched = pack.stats.matched_rules

            rows.append(
                BenchmarkRow(
                    rule_count=count,
                    iterations=iterations,
                    load_ms=statistics.median(load_samples),
                    query_ms=statistics.median(query_samples),
                    total_ms=statistics.median(total_samples),
                    matched_rules=matched,
                )
            )
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    """Parse CLI arguments, run the benchmark, and print a timing report."""
    parser = argparse.ArgumentParser(
        description=(
            "Benchmark cold Markdown rule loading + transient :memory: FTS5 query latency."
        )
    )
    parser.add_argument(
        "--counts",
        nargs="+",
        type=int,
        default=list(DEFAULT_COUNTS),
        help="Rule file counts to benchmark (default: 40 200 500).",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=DEFAULT_ITERATIONS,
        help=f"Timed iterations per rule count (default: {DEFAULT_ITERATIONS}).",
    )
    parser.add_argument(
        "--query",
        default=DEFAULT_QUERY,
        help=f"Query string for FTS5 benchmark (default: {DEFAULT_QUERY!r}).",
    )
    args = parser.parse_args(argv)

    rows = run_benchmark(counts=args.counts, iterations=args.iterations, query=args.query)

    print(
        f"Mementic plain-text RuleStore benchmark "
        f"(median of {args.iterations} cold iteration(s), query={args.query!r})"
    )
    print(
        f"{'Rules':>7}  {'Load (ms)':>10}  {'Query (ms)':>10}  {'Total (ms)':>10}  {'Matched':>7}"
    )
    print(f"{'-' * 7}  {'-' * 10}  {'-' * 10}  {'-' * 10}  {'-' * 7}")
    for row in rows:
        print(
            f"{row.rule_count:>7d}  {row.load_ms:>10.2f}  {row.query_ms:>10.2f}  "
            f"{row.total_ms:>10.2f}  {row.matched_rules:>7d}"
        )

    print()
    print(
        f"Disk-cache cutoff: reintroduce a persistent disk cache only if total latency "
        f"exceeds >{DISK_CACHE_CUTOFF_MS:.0f}ms at {DISK_CACHE_CUTOFF_RULES} rules."
    )
    for row in rows:
        if row.rule_count == DISK_CACHE_CUTOFF_RULES:
            status = "PASS" if row.total_ms <= DISK_CACHE_CUTOFF_MS else "EXCEEDS CUTOFF"
            print(
                f"Cutoff check ({DISK_CACHE_CUTOFF_RULES} rules): "
                f"{status} ({row.total_ms:.2f}ms vs {DISK_CACHE_CUTOFF_MS:.0f}ms cutoff)"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
