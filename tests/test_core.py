"""Unit tests for Laravel/Monolog log parser, analytics, and exporter."""

from __future__ import annotations

import csv
import json
import os
import time
from datetime import datetime
from pathlib import Path

from laravel_log_analyzer import parser as parser_mod
from laravel_log_analyzer.analytics import compute_stats, filter_entries, group_entries
from laravel_log_analyzer.exporter import export_csv, export_json
from laravel_log_analyzer.models import LogFilter
from laravel_log_analyzer.parser import LaravelLogParser, discover_log_files, is_provisional

REAL_LARAVEL_SAMPLE = (
    '[2026-04-12 10:15:01] production.ERROR: SQLSTATE[42S02]: Table not found '
    '{"userId":42,"exception":"[object] (Illuminate\\\\Database\\\\QueryException(code: 42S02): '
    'Table not found at /var/www/app/Repositories/OrderRepository.php:142)\n'
    '[stacktrace]\n'
    '#0 /var/www/vendor/laravel/framework/src/Illuminate/Database/Connection.php(760): Connection->run()\n'
    '#1 /var/www/app/Repositories/OrderRepository.php(142): Builder->get()\n'
    '#2 {main}"}\n'
    '[2026-04-12 10:16:05] production.ERROR: SQLSTATE[42S02]: Table not found '
    '{"userId":99,"exception":"[object] (Illuminate\\\\Database\\\\QueryException(code: 42S02): '
    'Table not found at /var/www/app/Repositories/OrderRepository.php:142)\n'
    '[stacktrace]\n'
    '#0 /var/www/app/Repositories/OrderRepository.php(142): Builder->get()\n'
    '#1 {main}"}\n'
    '[2026-04-12 10:20:00] local.INFO: Order #12345 processed {"order_id": 12345, "ok": true}\n'
    '{"message":"Webhook delivered","context":{"attempt":2},"level":200,"level_name":"INFO",'
    '"channel":"staging","datetime":"2026-04-12T10:25:00+00:00","extra":{"worker":"w1"}}\n'
)


def test_parse_multiline_laravel_and_json_lines() -> None:
    parser = LaravelLogParser()
    entries = parser.parse_text(REAL_LARAVEL_SAMPLE, source_file="laravel.log")
    assert len(entries) == 4

    first = entries[0]
    assert first.level == "ERROR"
    assert first.environment == "production"
    assert first.timestamp == datetime(2026, 4, 12, 10, 15, 1)
    assert first.exception_class == r"Illuminate\Database\QueryException"
    assert first.file_location == "/var/www/app/Repositories/OrderRepository.php:142"
    assert isinstance(first.context, dict)
    assert first.context["userId"] == 42
    assert len(first.stack_trace) == 3
    assert first.stack_trace[0].is_vendor is True
    assert first.stack_trace[1].is_vendor is False
    assert first.stack_trace[1].line == 142

    json_entry = entries[3]
    assert json_entry.environment == "staging"
    assert json_entry.level == "INFO"
    assert json_entry.message == "Webhook delivered"
    assert isinstance(json_entry.context, dict)
    assert json_entry.context["attempt"] == 2
    assert json_entry.context["_extra"]["worker"] == "w1"


def _age(path: Path, seconds: float = 10.0) -> None:
    """Pretend the file was last written `seconds` ago (it is "settled")."""
    past = time.time() - seconds
    os.utime(path, (past, past))


def test_incremental_parsing_and_truncation(tmp_path: Path) -> None:
    log_file = tmp_path / "laravel.log"
    log_file.write_text(
        "[2026-04-12 12:00:00] local.INFO: First message\n", encoding="utf-8"
    )
    _age(log_file)
    parser = LaravelLogParser()
    entries, offset, next_line = parser.parse_file(log_file)
    assert len(entries) == 1
    assert next_line == 2

    with log_file.open("a", encoding="utf-8") as fh:
        fh.write("[2026-04-12 12:01:00] local.WARNING: Second message\n")
    _age(log_file)

    new_entries, offset2, next_line2, truncated = parser.parse_incremental(
        log_file, offset, next_line
    )
    assert not truncated
    assert len(new_entries) == 1
    assert new_entries[0].level == "WARNING"
    assert new_entries[0].line_number == 2
    assert offset2 > offset
    assert next_line2 == 3

    # Simulate log rotation / truncation
    log_file.write_text(
        "[2026-04-12 13:00:00] local.ERROR: Rotated\n", encoding="utf-8"
    )
    rot_entries, _, _, truncated2 = parser.parse_incremental(
        log_file, offset2, next_line2
    )
    assert truncated2 is True
    assert len(rot_entries) == 1
    assert rot_entries[0].message == "Rotated"


def test_filtering_grouping_analytics_and_export(tmp_path: Path) -> None:
    parser = LaravelLogParser()
    entries = parser.parse_text(REAL_LARAVEL_SAMPLE, source_file="laravel.log")

    # Grouping merges the two identical QueryException entries
    groups = group_entries(entries)
    assert len(groups) == 3
    assert groups[0].count == 2
    assert groups[0].level == "ERROR"

    # Filtering by regex & level
    flt = LogFilter(levels={"ERROR"}, search_text=r"SQLSTATE\[\d+S\d+\]", use_regex=True)
    filtered = filter_entries(entries, flt)
    assert len(filtered) == 2

    # Invalid regex returns empty list safely
    bad_flt = LogFilter(search_text="[unclosed", use_regex=True)
    assert filter_entries(entries, bad_flt) == []

    # Analytics
    stats = compute_stats(entries)
    assert stats.total == 4
    assert stats.by_level["ERROR"] == 2
    assert stats.by_level["INFO"] == 2
    assert stats.unique_groups == 3
    assert len(stats.time_buckets) >= 1

    # Export CSV & JSON
    csv_path = tmp_path / "out.csv"
    json_path = tmp_path / "out.json"
    assert export_csv(filtered, csv_path) == 2
    assert export_json(filtered, json_path) == 2

    with csv_path.open("r", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert rows[0]["level"] == "ERROR"

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(data) == 2
    assert data[0]["exception_class"] == r"Illuminate\Database\QueryException"


def test_discover_log_files(tmp_path: Path) -> None:
    (tmp_path / "laravel.log").write_text("a", encoding="utf-8")
    (tmp_path / "laravel-2026-04-12.log").write_text("b", encoding="utf-8")
    (tmp_path / "readme.txt").write_text("c", encoding="utf-8")
    found = discover_log_files(tmp_path)
    assert {p.name for p in found} == {"laravel.log", "laravel-2026-04-12.log"}


def test_live_record_split_across_polls_is_not_lost(tmp_path: Path) -> None:
    """Regression: stack-trace lines written after a poll used to be dropped."""
    log_file = tmp_path / "laravel.log"
    log_file.write_text(
        "[2026-04-12 12:00:00] local.INFO: Boot\n", encoding="utf-8"
    )
    _age(log_file)
    parser = LaravelLogParser()
    entries, offset, next_line = parser.parse_file(log_file)
    assert len(entries) == 1 and not is_provisional(entries, next_line)

    # Laravel has written the header and the first frame only (file is "hot").
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(
            "[2026-04-12 12:00:01] local.ERROR: Boom\n"
            "#0 /var/www/app/A.php(10): a()\n"
        )
    part, offset2, line2, _ = parser.parse_incremental(log_file, offset, next_line)
    assert len(part) == 1 and len(part[0].stack_trace) == 1
    assert is_provisional(part, line2)  # shown now, re-read later
    assert line2 == part[0].line_number == 2

    # The rest of the trace arrives; the file then goes quiet.
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write("#1 /var/www/app/B.php(20): b()\n#2 {main}\n")
    _age(log_file)
    full, offset3, line3, _ = parser.parse_incremental(log_file, offset2, line2)
    assert len(full) == 1
    assert full[0].line_number == 2
    assert [f.index for f in full[0].stack_trace] == [0, 1, 2]
    assert not is_provisional(full, line3)
    assert line3 == 6 and offset3 == log_file.stat().st_size


def test_partial_last_line_is_not_consumed(tmp_path: Path) -> None:
    log_file = tmp_path / "laravel.log"
    log_file.write_bytes(b"[2026-04-12 12:00:00] local.INFO: A\n[2026-04-12 12:00:01] local.IN")
    _age(log_file)
    parser = LaravelLogParser()
    entries, offset, line, _ = parser.parse_incremental(log_file, 0, 1)
    assert [e.message for e in entries] == ["A"]
    assert offset == len(b"[2026-04-12 12:00:00] local.INFO: A\n") and line == 2


def test_progress_reports_real_bytes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(parser_mod, "_PROGRESS_STEP_BYTES", 100)
    log_file = tmp_path / "big.log"
    log_file.write_text(
        "".join(f"[2026-04-12 12:00:{i % 60:02d}] local.INFO: line {i}\n" for i in range(200)),
        encoding="utf-8",
    )
    calls: list[tuple[int, int]] = []
    LaravelLogParser().parse_file(log_file, progress_cb=lambda d, t: calls.append((d, t)))
    size = log_file.stat().st_size
    assert len(calls) > 10
    assert all(a <= b for (a, _), (b, _) in zip(calls, calls[1:], strict=False))
    assert calls[-1] == (size, size)


def test_case_insensitive_search_matches_like_before() -> None:
    entries = LaravelLogParser().parse_text(REAL_LARAVEL_SAMPLE)
    flt = LogFilter(search_text="table NOT found")
    assert len(filter_entries(entries, flt)) == 2
    flt = LogFilter(search_text="[42s02]")  # regex metacharacters are literal
    assert len(filter_entries(entries, flt)) == 2
    flt = LogFilter(search_text="table NOT found", case_sensitive=True)
    assert filter_entries(entries, flt) == []
