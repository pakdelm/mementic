"""Tests for rule context-pack construction, rendering, and text utilities."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import typer.main
from typer.testing import CliRunner

from mementic.cli import app
from mementic.cli.query import query_app
from mementic.context.builder import (
    CONTEXT_PACK_DEFAULT_MAX_TOKENS,
    RuleContextPackResult,
    RuleContextPackStats,
    _rule_liveness_factor,
    build_rule_context_pack,
)
from mementic.context.render import (
    format_rule_file_history,
    format_rule_line,
    format_rule_merged_history,
)
from mementic.models import Rule
from mementic.text import estimate_tokens, slugify


class TestSlugify:
    def test_basic_slug(self) -> None:
        assert slugify("Hello World") == "hello-world"

    def test_special_characters(self) -> None:
        assert slugify("Hello! @World#") == "hello-world"

    def test_multiple_spaces(self) -> None:
        assert slugify("Hello   World") == "hello-world"

    def test_trailing_dashes(self) -> None:
        assert slugify("-hello-world-") == "hello-world"

    def test_underscores(self) -> None:
        assert slugify("hello_world") == "hello-world"

    def test_mixed_case(self) -> None:
        assert slugify("Use async for I/O") == "use-async-for-io"

    def test_empty_string(self) -> None:
        assert slugify("") == ""

    def test_only_special_chars(self) -> None:
        assert slugify("!@#$%") == ""

    def test_max_length_truncates_at_word_boundary(self) -> None:
        result = slugify(
            "capture command must run conflict detection before saving",
            max_length=40,
        )
        assert len(result) <= 40
        assert result == "capture-command-must-run-conflict"

    def test_max_length_no_truncation_when_short(self) -> None:
        result = slugify("short-title", max_length=40)
        assert result == "short-title"

    def test_max_length_single_word_exceeds_limit(self) -> None:
        result = slugify("supercalifragilisticexpialidocious", max_length=10)
        assert len(result) <= 10
        assert result == "supercalif"

    def test_max_length_none_no_truncation(self) -> None:
        long_text = "a" * 200
        result = slugify(long_text)
        assert len(result) == 200


class TestCountTokens:
    """Tests for estimate_tokens()."""

    def test_returns_integer(self) -> None:
        """estimate_tokens returns an int."""
        result = estimate_tokens("hello world")
        assert isinstance(result, int)

    def test_short_text(self) -> None:
        """A short text returns a positive token count."""
        result = estimate_tokens("hello")
        assert result > 0

    def test_empty_string(self) -> None:
        """An empty string returns 0 tokens."""
        result = estimate_tokens("")
        assert result == 0

    def test_longer_text(self) -> None:
        """A 100-character string returns a reasonable estimate."""
        result = estimate_tokens("a" * 100)
        assert result == 25

    def test_exact_quotient(self) -> None:
        """estimate_tokens uses the len(text) // 4 estimate exactly."""
        assert estimate_tokens("hello world foo") == len("hello world foo") // 4


def test_rule_context_pack_ranking_and_budget() -> None:
    assert CONTEXT_PACK_DEFAULT_MAX_TOKENS == 1000

    existing = {"src/live.py", "src/also_live.py"}
    checked_paths: list[str] = []

    def path_exists(path: str) -> bool:
        checked_paths.append(path)
        return path in existing

    # Graduated stale-scope liveness factor in [0.5, 1.0].
    assert _rule_liveness_factor([], path_exists) == 1.0
    assert _rule_liveness_factor(["src/missing.py"], None) == 1.0
    assert _rule_liveness_factor(["src/live.py"], path_exists) == 1.0
    assert _rule_liveness_factor(["src/live.py", "src/missing.py"], path_exists) == pytest.approx(
        0.75
    )
    assert _rule_liveness_factor(["src/missing.py"], path_exists) == pytest.approx(0.5)

    # Filler rules ensure positive non-clamped BM25 IDF; r_dead has a shorter doc than
    # r_half and r_live so raw BM25 (without liveness) ranks r_dead > r_half > r_live.
    filler = [
        Rule(
            id=f"r-filler-{i}",
            statement=f"Unrelated module convention {i}",
            why=f"Standard project hygiene {i}.",
            created_at="2026-01-01",
        )
        for i in range(8)
    ]
    r_live = Rule(
        id="r-live",
        statement="Use argon2id for password hashing across services",
        why="Resists GPU cracking attacks reliably.",
        scope=["src/live.py"],
        created_at="2026-01-01",
    )
    r_half = Rule(
        id="r-half",
        statement="Use argon2id for password hashing",
        why="Resists GPU cracking attacks.",
        scope=["src/live.py", "src/gone.py"],
        created_at="2026-02-01",
    )
    r_dead = Rule(
        id="r-dead",
        kind="rejected",
        statement="Use argon2id hashing",
        why="Resists cracking.",
        instead="Delegate hashing to the identity service.",
        scope=["src/gone.py"],
        created_at="2026-03-01",
    )

    # Without liveness, raw BM25 ranks r-dead ahead of r-live.
    without_liveness = build_rule_context_pack(
        [*filler, r_dead, r_half, r_live],
        keywords=["argon2id"],
        path_exists=None,
    )
    assert [rule.id for rule in without_liveness.rules] == ["r-dead", "r-half", "r-live"]

    # With liveness, graduated down-ranking flips the order to live > half > dead
    # and caches path_exists per unique scope path.
    checked_paths.clear()
    result = build_rule_context_pack(
        [*filler, r_dead, r_half, r_live],
        keywords=["argon2id"],
        path_exists=path_exists,
    )
    assert isinstance(result, RuleContextPackResult)
    assert isinstance(result.stats, RuleContextPackStats)
    assert [rule.id for rule in result.rules] == ["r-live", "r-half", "r-dead"]
    assert checked_paths.count("src/live.py") == 1
    assert checked_paths.count("src/gone.py") == 1
    assert result.stats.matched_rules == 3
    assert result.stats.shown_rules == 3
    assert "src/gone.py (missing)" in result.text
    assert "src/live.py (missing)" not in result.text
    assert "REJECTED: Use argon2id hashing" in result.text
    assert "Why: Resists cracking." in result.text
    assert "Instead: Delegate hashing to the identity service." in result.text

    # Tight token budget truncates lower-ranked rules and records honest accounting.
    line_live = format_rule_line(r_live, path_exists=path_exists)
    tight_budget = estimate_tokens(line_live)
    tight_result = build_rule_context_pack(
        [*filler, r_dead, r_half, r_live],
        max_tokens=tight_budget,
        keywords=["argon2id"],
        path_exists=path_exists,
    )
    assert [rule.id for rule in tight_result.rules] == ["r-live"]
    assert tight_result.stats.matched_rules == 3
    assert tight_result.stats.shown_rules == 1
    assert "+2 more below threshold" in tight_result.text

    # No-keywords path applies baseline score * liveness and default 1000-token budget.
    no_kw_result = build_rule_context_pack(
        [r_dead, r_half, r_live],
        path_exists=path_exists,
    )
    assert [rule.id for rule in no_kw_result.rules] == ["r-live", "r-half", "r-dead"]
    assert no_kw_result.text.startswith("## Architectural Context\n")

    # File history: empty input, recency/ID ordering, REJECTED/Why/Instead/(missing), truncation.
    empty_file_hist = format_rule_file_history("src/empty.py", [])
    assert (
        empty_file_hist
        == "## Rules for src/empty.py\nNo architectural rules found for src/empty.py."
    )

    r_tie_b = Rule(id="r-b", statement="Tie rule B", created_at="2026-02-01")
    r_tie_a = Rule(id="r-a", statement="Tie rule A", created_at="2026-02-01")
    file_hist = format_rule_file_history(
        "src/gone.py",
        [r_tie_b, r_half, r_dead, r_tie_a],
        path_exists=path_exists,
    )
    assert "REJECTED: Use argon2id hashing" in file_hist
    assert "Why: Resists cracking." in file_hist
    assert "Instead: Delegate hashing to the identity service." in file_hist
    assert "src/gone.py (missing)" in file_hist
    assert file_hist.index("#r-dead") < file_hist.index("#r-a") < file_hist.index("#r-b")

    trunc_file_hist = format_rule_file_history(
        "src/gone.py",
        [r_dead, r_half],
        path_exists=path_exists,
        max_tokens=estimate_tokens(format_rule_line(r_dead, path_exists=path_exists)),
    )
    assert "... and 1 more rules omitted (token budget)." in trunc_file_hist

    # Merged history: matched-path count desc, recency/ID tie-break, unmatched paths, truncation.
    merged_hist = format_rule_merged_history(
        ["src/live.py", "src/also_live.py", "src/other.py"],
        [
            (r_dead, ["src/live.py"]),
            (r_live, ["src/live.py", "src/also_live.py"]),
            (r_tie_b, ["src/live.py"]),
            (r_tie_a, ["src/live.py"]),
        ],
        unmatched_paths=["src/other.py"],
        path_exists=path_exists,
    )
    assert "## Files queried (3)" in merged_hist
    assert "REJECTED: Use argon2id hashing" in merged_hist
    assert (
        merged_hist.index("#r-live")
        < merged_hist.index("#r-dead")
        < merged_hist.index("#r-a")
        < merged_hist.index("#r-b")
    )
    assert "### Unmatched paths" in merged_hist
    assert "- src/other.py" in merged_hist

    first_merged_line = (
        f"{format_rule_line(r_live, path_exists=path_exists)} "
        "(matched: src/live.py, src/also_live.py)"
    )
    trunc_merged = format_rule_merged_history(
        ["src/live.py", "src/also_live.py"],
        [(r_live, ["src/live.py", "src/also_live.py"]), (r_dead, ["src/live.py"])],
        path_exists=path_exists,
        max_tokens=estimate_tokens(first_merged_line),
    )
    assert "... and 1 more rules omitted (token budget)." in trunc_merged

    empty_merged = format_rule_merged_history(
        ["src/other.py"], [], unmatched_paths=["src/other.py"]
    )
    assert "### Rules" not in empty_merged
    assert "### Unmatched paths" in empty_merged


def test_query_and_check_surface_rejected_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Query, query file/files, check, and stats surface rules and rejected entries."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("mementic.console.console._width", 160)
    runner = CliRunner()

    def _invoke(*args: str):
        return runner.invoke(app, list(args), env={"COLUMNS": "160"})

    # Initialize git repo so mementic check can inspect diffs.
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    auth_file = src_dir / "auth.py"
    auth_file.write_text("TOKEN = 'v1'\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/auth.py"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    assert _invoke("init", "--rules-only").exit_code == 0
    assert (
        _invoke(
            "add",
            "Use stateless JWT tokens for API auth",
            "--why",
            "Avoids shared session storage",
            "--scope",
            "src/auth.py",
        ).exit_code
        == 0
    )
    assert (
        _invoke(
            "reject",
            "Store auth tokens in localStorage",
            "--why",
            "Vulnerable to XSS exfiltration",
            "--instead",
            "Use HttpOnly SameSite cookies",
            "-e",
            "src/auth.py",
        ).exit_code
        == 0
    )
    assert (
        _invoke(
            "add",
            "Legacy cookie rule",
            "--why",
            "Old approach",
            "--id",
            "legacy-cookie",
        ).exit_code
        == 0
    )
    assert _invoke("deprecate", "legacy-cookie", "-r", "retired").exit_code == 0

    # 1. mementic query (both default and -c) surfaces both rule and rejected entries.
    for extra in ([], ["-c"]):
        res = _invoke("query", *extra, "auth tokens")
        assert res.exit_code == 0, res.output
        assert "Use stateless JWT tokens for API auth" in res.output
        assert "REJECTED: Store auth tokens in localStorage" in res.output
        assert "Vulnerable to XSS exfiltration" in res.output
        assert "Use HttpOnly SameSite cookies" in res.output

    # 2. mementic query file & query files surface rejected entries with Why/Instead.
    file_res = _invoke("query", "file", "src/auth.py", "-c")
    assert file_res.exit_code == 0, file_res.output
    assert "REJECTED: Store auth tokens in localStorage" in file_res.output
    assert "Why: Vulnerable to XSS exfiltration" in file_res.output
    assert "Instead: Use HttpOnly SameSite cookies" in file_res.output

    files_res = _invoke("query", "files", "src/auth.py", "-c")
    assert files_res.exit_code == 0, files_res.output
    assert "REJECTED: Store auth tokens in localStorage" in files_res.output
    assert "Instead: Use HttpOnly SameSite cookies" in files_res.output

    # 3. mementic check surfaces both active rules and rejected entries, and retires --decisions.
    auth_file.write_text("TOKEN = 'v2'\n", encoding="utf-8")
    check_res = _invoke("check")
    assert check_res.exit_code == 0, check_res.output
    assert "Use stateless JWT tokens for API auth" in check_res.output
    assert "REJECTED:" in check_res.output
    assert "Store auth tokens in localStorage" in check_res.output
    assert "Vulnerable to XSS exfiltration" in check_res.output
    assert "Use HttpOnly SameSite cookies" in check_res.output

    retired_decisions = _invoke("check", "--decisions")
    assert retired_decisions.exit_code != 0

    # 4. mementic query retires hidden aliases keywords and search (routes as free-text query).
    query_group = typer.main.get_group(query_app)
    assert "keywords" not in query_group.commands
    assert "search" not in query_group.commands

    # 5. mementic query stats reports rules, rejected, scoped_paths, and archived counts.
    stats_res = _invoke("query", "stats")
    assert stats_res.exit_code == 0, stats_res.output
    assert re.search(r"Rules\s+1\b", stats_res.output)
    assert re.search(r"Rejected\s+1\b", stats_res.output)
    assert re.search(r"Scoped paths\s+1\b", stats_res.output)
    assert re.search(r"Archived\s+1\b", stats_res.output)
