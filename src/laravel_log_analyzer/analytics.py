"""Filtering, error deduplication/grouping, and time-series analytics."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta

from .models import (
    LEVEL_PRIORITY,
    LOG_LEVELS,
    ErrorGroup,
    LogEntry,
    LogFilter,
    LogStats,
    TimeBucket,
)


def filter_entries(entries: Sequence[LogEntry], flt: LogFilter) -> list[LogEntry]:
    """Filter log entries according to active LogFilter criteria."""
    levels = flt.levels
    env = flt.environment
    src = flt.source_file
    date_from = flt.date_from
    date_to = flt.date_to
    group_key = flt.group_key
    search = flt.search_text.strip()

    regex: re.Pattern[str] | None = None
    if search:
        flags = 0 if flt.case_sensitive else re.IGNORECASE
        if flt.use_regex:
            try:
                regex = re.compile(search, flags)
            except re.error:
                # Invalid regex -> return empty cleanly (UI highlights invalid regex)
                return []
        elif not flt.case_sensitive:
            # Case-insensitive substring search via an escaped regex: avoids
            # building lowercased copies of every (often huge) raw record.
            regex = re.compile(re.escape(search), flags)

    result: list[LogEntry] = []
    all_levels_selected = len(levels) == len(LOG_LEVELS)

    for e in entries:
        if not all_levels_selected and e.level not in levels:
            continue
        if env and e.environment != env:
            continue
        if src and e.source_file != src:
            continue
        if group_key and e.group_key != group_key:
            continue
        if date_from is not None:
            if e.timestamp is None or e.timestamp < date_from:
                continue
        if date_to is not None:
            if e.timestamp is None or e.timestamp > date_to:
                continue
        if search:
            if regex is not None:
                rs = regex.search
                if not (
                    rs(e.message)
                    or (e.exception_class and rs(e.exception_class))
                    or (e.file_location and rs(e.file_location))
                    or (e.raw and rs(e.raw))
                ):
                    continue
            elif (
                search not in e.message
                and search not in e.exception_class
                and search not in e.file_location
                and search not in e.raw
            ):
                continue
        result.append(e)
    return result


def group_entries(entries: Sequence[LogEntry]) -> list[ErrorGroup]:
    """Group entries by normalized signature, sorted by count desc then severity."""
    buckets: dict[str, list[LogEntry]] = defaultdict(list)
    for e in entries:
        buckets[e.group_key].append(e)

    groups: list[ErrorGroup] = []
    for key, items in buckets.items():
        first_item = items[0]
        timestamps = [i.timestamp for i in items if i.timestamp is not None]
        first_seen = min(timestamps) if timestamps else None
        last_seen = max(timestamps) if timestamps else None
        envs = sorted({i.environment for i in items if i.environment})
        files = sorted({i.source_file for i in items if i.source_file})
        groups.append(
            ErrorGroup(
                key=key,
                level=first_item.level,
                exception_class=first_item.exception_class,
                sample_message=first_item.message.splitlines()[0] if first_item.message else "",
                file_location=first_item.file_location,
                count=len(items),
                first_seen=first_seen,
                last_seen=last_seen,
                environments=envs,
                source_files=files,
                entry_ids=[i.id for i in items],
            )
        )

    groups.sort(
        key=lambda g: (-g.count, LEVEL_PRIORITY.get(g.level, 99), g.sample_message)
    )
    return groups


def _choose_bucket_step(span: timedelta) -> tuple[timedelta, str]:
    total_sec = span.total_seconds()
    if total_sec <= 3600:  # <= 1 hour -> 5-minute buckets (or 1-min if <= 15m)
        if total_sec <= 900:
            return timedelta(minutes=1), "%H:%M"
        return timedelta(minutes=5), "%H:%M"
    if total_sec <= 6 * 3600:  # <= 6 hours -> 15-min buckets
        return timedelta(minutes=15), "%H:%M"
    if total_sec <= 48 * 3600:  # <= 2 days -> hourly buckets
        return timedelta(hours=1), "%d.%m %H:00"
    if total_sec <= 14 * 86400:  # <= 2 weeks -> 6-hour buckets
        return timedelta(hours=6), "%d.%m %H:00"
    return timedelta(days=1), "%d.%m.%Y"


def _floor_datetime(dt: datetime, step: timedelta) -> datetime:
    sec = int(step.total_seconds())
    if sec >= 86400:
        return dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if sec >= 3600:
        hours = sec // 3600
        return dt.replace(hour=(dt.hour // hours) * hours, minute=0, second=0, microsecond=0)
    mins = max(1, sec // 60)
    return dt.replace(minute=(dt.minute // mins) * mins, second=0, microsecond=0)


def compute_stats(entries: Sequence[LogEntry], max_buckets: int = 60) -> LogStats:
    """Compute summary KPIs and time-bucketed severity counts."""
    by_level: dict[str, int] = {lvl: 0 for lvl in LOG_LEVELS}
    by_env: Counter[str] = Counter()
    by_file: Counter[str] = Counter()
    by_exc: Counter[str] = Counter()
    unique_keys: set[str] = set()

    timestamps: list[datetime] = []
    for e in entries:
        by_level[e.level] = by_level.get(e.level, 0) + 1
        if e.environment:
            by_env[e.environment] += 1
        if e.source_file:
            by_file[e.source_file] += 1
        if e.exception_class:
            by_exc[e.exception_class] += 1
        unique_keys.add(e.group_key)
        if e.timestamp is not None:
            timestamps.append(e.timestamp)

    first_seen = min(timestamps) if timestamps else None
    last_seen = max(timestamps) if timestamps else None

    time_buckets: list[TimeBucket] = []
    if first_seen is not None and last_seen is not None:
        span = last_seen - first_seen
        step, fmt = _choose_bucket_step(span)
        start_b = _floor_datetime(first_seen, step)
        end_b = _floor_datetime(last_seen, step)

        # Ensure bucket count doesn't explode on sparse multi-year logs
        num_buckets = int((end_b - start_b).total_seconds() // step.total_seconds()) + 1
        if num_buckets > max_buckets:
            # Increase step dynamically
            needed_sec = max(60, int(span.total_seconds() / max_buckets) + 1)
            step = timedelta(seconds=needed_sec)
            fmt = "%d.%m %H:%M" if span.days < 30 else "%d.%m.%y"
            start_b = first_seen.replace(second=0, microsecond=0)

        bucket_map: dict[datetime, dict[str, int]] = {}
        step_sec = step.total_seconds()

        # Pre-populate continuous timeline if reasonable size
        if num_buckets <= max_buckets:
            cur = start_b
            while cur <= end_b:
                bucket_map[cur] = {}
                cur += step

        for e in entries:
            if e.timestamp is None:
                continue
            if num_buckets <= max_buckets:
                b_start = _floor_datetime(e.timestamp, step)
            else:
                idx = int((e.timestamp - start_b).total_seconds() // step_sec)
                b_start = start_b + timedelta(seconds=idx * step_sec)
            counts = bucket_map.setdefault(b_start, {})
            counts[e.level] = counts.get(e.level, 0) + 1

        for b_start in sorted(bucket_map.keys()):
            counts = bucket_map[b_start]
            time_buckets.append(
                TimeBucket(
                    start=b_start,
                    label=b_start.strftime(fmt),
                    counts=counts,
                    total=sum(counts.values()),
                )
            )

    return LogStats(
        total=len(entries),
        by_level=by_level,
        by_env=dict(by_env.most_common()),
        by_file=dict(by_file.most_common()),
        by_exception=by_exc.most_common(15),
        time_buckets=time_buckets,
        first_seen=first_seen,
        last_seen=last_seen,
        unique_groups=len(unique_keys),
    )
