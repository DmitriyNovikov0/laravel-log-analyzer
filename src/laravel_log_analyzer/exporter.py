"""Export filtered Laravel log entries to CSV or JSON."""

from __future__ import annotations

import csv
import json
from collections.abc import Sequence
from pathlib import Path

from .models import LogEntry


def export_csv(entries: Sequence[LogEntry], output_path: str | Path) -> int:
    """Export entries to UTF-8 (with BOM for Excel on Windows) CSV file."""
    path = Path(output_path)
    fieldnames = [
        "id",
        "timestamp",
        "environment",
        "level",
        "exception_class",
        "file_location",
        "message",
        "context",
        "source_file",
        "line_number",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for e in entries:
            writer.writerow(
                {
                    "id": e.id,
                    "timestamp": e.timestamp_raw,
                    "environment": e.environment,
                    "level": e.level,
                    "exception_class": e.exception_class,
                    "file_location": e.file_location,
                    "message": e.message,
                    "context": (
                        json.dumps(e.context, ensure_ascii=False)
                        if e.context is not None
                        else e.context_raw
                    ),
                    "source_file": e.source_file,
                    "line_number": e.line_number,
                }
            )
    return len(entries)


def export_json(entries: Sequence[LogEntry], output_path: str | Path) -> int:
    """Export entries to pretty-printed UTF-8 JSON file."""
    path = Path(output_path)
    payload = [
        {
            "id": e.id,
            "timestamp": e.timestamp_raw,
            "environment": e.environment,
            "level": e.level,
            "exception_class": e.exception_class,
            "file_location": e.file_location,
            "message": e.message,
            "context": e.context if e.context is not None else e.context_raw,
            "stack_trace": [
                {
                    "index": f.index,
                    "file": f.file,
                    "line": f.line,
                    "call": f.call,
                    "is_vendor": f.is_vendor,
                }
                for f in e.stack_trace
            ],
            "source_file": e.source_file,
            "line_number": e.line_number,
        }
        for e in entries
    ]
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return len(entries)
