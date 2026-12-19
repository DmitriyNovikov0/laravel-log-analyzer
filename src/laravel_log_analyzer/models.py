"""Core data models for Laravel Log Analyzer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

LOG_LEVELS: tuple[str, ...] = (
    "EMERGENCY",
    "ALERT",
    "CRITICAL",
    "ERROR",
    "WARNING",
    "NOTICE",
    "INFO",
    "DEBUG",
)

LEVEL_PRIORITY: dict[str, int] = {lvl: idx for idx, lvl in enumerate(LOG_LEVELS)}

# (accent hex, dark bg tint, light bg tint)
LEVEL_STYLES: dict[str, tuple[str, str, str]] = {
    "EMERGENCY": ("#ff3b5c", "#3b121c", "#ffe4e8"),
    "ALERT": ("#ff5c5c", "#3a1619", "#ffe8e6"),
    "CRITICAL": ("#f43f5e", "#381420", "#ffe4ec"),
    "ERROR": ("#ef4444", "#36171a", "#fee2e2"),
    "WARNING": ("#f59e0b", "#352610", "#fef3c7"),
    "NOTICE": ("#06b6d4", "#102d35", "#cffafe"),
    "INFO": ("#3b82f6", "#132640", "#dbeafe"),
    "DEBUG": ("#94a3b8", "#1f2937", "#f1f5f9"),
}


def get_level_style(level: str) -> tuple[str, str, str]:
    return LEVEL_STYLES.get(level.upper(), ("#94a3b8", "#1f2937", "#f1f5f9"))


@dataclass(slots=True)
class StackFrame:
    index: int
    file: str
    line: Optional[int]
    call: str
    is_vendor: bool
    raw: str


@dataclass(slots=True)
class LogEntry:
    id: int
    timestamp: Optional[datetime]
    timestamp_raw: str
    environment: str
    level: str
    message: str
    exception_class: str = ""
    file_location: str = ""
    context: Optional[Any] = None
    context_raw: str = ""
    stack_trace_raw: str = ""
    raw: str = ""
    source_file: str = ""
    source_path: str = ""
    line_number: int = 1
    group_key: str = ""
    # Frames are parsed lazily on first access: most entries are never opened
    # in the detail panel, and eager parsing dominated load time and memory.
    _frames: Optional[list[StackFrame]] = field(default=None, repr=False, compare=False)

    @property
    def stack_trace(self) -> list[StackFrame]:
        if self._frames is None:
            if self.stack_trace_raw:
                from .parser import parse_stack_trace  # local import: avoid cycle

                self._frames = parse_stack_trace(self.stack_trace_raw)
            else:
                self._frames = []
        return self._frames

    @stack_trace.setter
    def stack_trace(self, frames: list[StackFrame]) -> None:
        self._frames = list(frames)


@dataclass(slots=True)
class ErrorGroup:
    key: str
    level: str
    exception_class: str
    sample_message: str
    file_location: str
    count: int
    first_seen: Optional[datetime]
    last_seen: Optional[datetime]
    environments: list[str]
    source_files: list[str]
    entry_ids: list[int]


@dataclass(slots=True)
class TimeBucket:
    start: datetime
    label: str
    counts: dict[str, int]
    total: int


@dataclass(slots=True)
class LogStats:
    total: int
    by_level: dict[str, int]
    by_env: dict[str, int]
    by_file: dict[str, int]
    by_exception: list[tuple[str, int]]
    time_buckets: list[TimeBucket]
    first_seen: Optional[datetime]
    last_seen: Optional[datetime]
    unique_groups: int


@dataclass
class LogFilter:
    levels: set[str] = field(default_factory=lambda: set(LOG_LEVELS))
    environment: Optional[str] = None
    source_file: Optional[str] = None
    date_from: Optional[datetime] = None
    date_to: Optional[datetime] = None
    search_text: str = ""
    use_regex: bool = False
    case_sensitive: bool = False
    group_key: Optional[str] = None
