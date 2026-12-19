"""High-performance Laravel / Monolog log parser with incremental tail support."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Optional

from .models import LOG_LEVELS, LogEntry, StackFrame

# Standard Laravel / Monolog entry header:
# [2026-04-12 14:23:01] production.ERROR: Message ...
# [2026-04-12T14:23:01.123456+00:00] local.INFO: Message ...
HEADER_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?)\]\s+"
    r"(?P<env>[A-Za-z0-9_.\-]+?)\.(?P<level>[A-Za-z]+):\s*(?P<body>.*)$"
)

# Stack frame lines:
# #0 /var/www/app/Http/Controllers/UserController.php(42): App\Models\User::findOrFail(99)
# #12 [internal function]: Closure->__invoke()
# #18 {main}
STACK_FRAME_RE = re.compile(
    r"^#(?P<idx>\d+)\s+(?:"
    r"(?P<file>.+?)\((?P<line>\d+)\):\s*(?P<call>.*)"
    r"|(?P<special>\[internal function\]):\s*(?P<special_call>.*)"
    r"|(?P<main>\{main\})"
    r"|(?P<other>.*)"
    r")$"
)

# Exception class & location in Laravel formatted context:
# [object] (Illuminate\Database\QueryException(code: 42S02): SQLSTATE... at /var/www/html/vendor/...:829)
OBJECT_EXC_RE = re.compile(
    r"\[object\]\s*\((?P<cls>[A-Za-z0-9_\\]+)(?:\(code:\s*[^)]*\))?:.*?at\s+(?P<loc>[^\r\n)]+?:\d+)\)",
    re.DOTALL,
)
OBJECT_EXC_SIMPLE_RE = re.compile(
    r"\[object\]\s*\((?P<cls>[A-Za-z0-9_\\]+)(?:\(code:\s*[^)]*\))?:"
)
INLINE_EXC_RE = re.compile(
    r"\b(?P<cls>(?:[A-Z][A-Za-z0-9_]*\\)+[A-Za-z0-9_]*(?:Exception|Error|Throwable))\b"
)
IN_FILE_LINE_RE = re.compile(
    r"(?:\bin\s+|\bat\s+)(?P<file>(?:[A-Za-z]:\\|/)[^\s:()\"']+?\.php)(?::|\s+on\s+line\s+)(?P<line>\d+)"
)

# Normalization patterns for grouping recurring errors
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
ISO_DATE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?\b"
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
HEX_RE = re.compile(r"\b(?:0x)?[0-9a-fA-F]{16,}\b")
NUM_RE = re.compile(r"\b\d+\b")
WS_RE = re.compile(r"\s+")

KNOWN_LEVELS = set(LOG_LEVELS)


def parse_timestamp(ts_str: str) -> Optional[datetime]:
    """Parse common Laravel / ISO8601 timestamp formats into naive local datetime."""
    if not ts_str:
        return None
    s = ts_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        # Keep naive datetime for consistent comparisons across mixed log files
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:26], fmt)
        except ValueError:
            continue
    return None


def _is_vendor_path(file_path: str) -> bool:
    norm = file_path.replace("\\", "/").lower()
    return "/vendor/" in norm or norm.startswith("vendor/")


def parse_stack_trace(trace_text: str) -> list[StackFrame]:
    """Parse Laravel/PHP stack trace lines into structured StackFrame objects."""
    frames: list[StackFrame] = []
    if not trace_text:
        return frames
    for raw_line in trace_text.splitlines():
        line = raw_line.strip()
        if not line.startswith("#"):
            continue
        m = STACK_FRAME_RE.match(line)
        if not m:
            continue
        idx = int(m.group("idx"))
        if m.group("file") is not None:
            fpath = m.group("file").strip()
            lineno = int(m.group("line"))
            call = m.group("call").strip()
            frames.append(
                StackFrame(
                    index=idx,
                    file=fpath,
                    line=lineno,
                    call=call,
                    is_vendor=_is_vendor_path(fpath),
                    raw=line,
                )
            )
        elif m.group("special") is not None:
            frames.append(
                StackFrame(
                    index=idx,
                    file="[internal function]",
                    line=None,
                    call=(m.group("special_call") or "").strip(),
                    is_vendor=True,
                    raw=line,
                )
            )
        elif m.group("main") is not None:
            frames.append(
                StackFrame(
                    index=idx,
                    file="{main}",
                    line=None,
                    call="{main}",
                    is_vendor=False,
                    raw=line,
                )
            )
        else:
            other = (m.group("other") or "").strip()
            frames.append(
                StackFrame(
                    index=idx,
                    file=other,
                    line=None,
                    call="",
                    is_vendor=_is_vendor_path(other),
                    raw=line,
                )
            )
    return frames


def compute_group_key(level: str, exception_class: str, message: str) -> str:
    """Compute a normalized fingerprint to group recurring identical errors."""
    head = message.splitlines()[0] if message else ""
    normalized = UUID_RE.sub("<UUID>", head)
    normalized = ISO_DATE_RE.sub("<DATE>", normalized)
    normalized = EMAIL_RE.sub("<EMAIL>", normalized)
    normalized = IP_RE.sub("<IP>", normalized)
    normalized = HEX_RE.sub("<HEX>", normalized)
    normalized = NUM_RE.sub("<N>", normalized)
    normalized = WS_RE.sub(" ", normalized).strip()[:240]
    return f"{level}|{exception_class}|{normalized}"


def _extract_trailing_json(text: str) -> tuple[str, Optional[object], str]:
    """
    Attempt to extract a trailing JSON object `{...}` or array `[...]` from a Laravel log body.
    Returns (message_without_json, parsed_json_or_none, raw_json_str).
    """
    stripped = text.rstrip()
    if not stripped:
        return text, None, ""

    # Common Laravel case: body ends with `}` or `]` (sometimes followed by `[]` for Monolog extra)
    # Strip trailing empty Monolog extra ` []` first if present
    work = stripped
    if work.endswith(" []") and work[:-3].rstrip().endswith("}"):
        work = work[:-3].rstrip()

    if not (work.endswith("}") or work.endswith("]")):
        return text, None, ""

    closing = work[-1]
    opening = "{" if closing == "}" else "["

    # Scan candidate opening positions starting from the first line (where Monolog puts context)
    # or from matching brace depths backwards.
    # For performance on huge stack traces, search for ` {"` or ` {` on the first line first,
    # then fall back to balanced scan from the end.
    first_nl = work.find("\n")
    first_line = work if first_nl == -1 else work[:first_nl]

    candidates: list[int] = []
    if opening == "{":
        # Look for ` {` or start-of-string `{` on first line
        pos = first_line.find("{")
        while pos != -1:
            if pos == 0 or first_line[pos - 1].isspace():
                candidates.append(pos)
            pos = first_line.find("{", pos + 1)
    else:
        pos = first_line.rfind("[")
        if pos != -1 and (pos == 0 or first_line[pos - 1].isspace()):
            candidates.append(pos)

    for idx in candidates:
        chunk = work[idx:]
        try:
            parsed = json.loads(chunk, strict=False)
            if isinstance(parsed, (dict, list)):
                msg = work[:idx].rstrip()
                return msg, parsed, chunk
        except json.JSONDecodeError:
            continue

    # Fallback: try last line if it's standalone JSON
    last_nl = work.rfind("\n")
    if last_nl != -1:
        tail = work[last_nl + 1 :].strip()
        if (tail.startswith("{") and tail.endswith("}")) or (
            tail.startswith("[") and tail.endswith("]")
        ):
            try:
                parsed = json.loads(tail, strict=False)
                if isinstance(parsed, (dict, list)):
                    return work[:last_nl].rstrip(), parsed, tail
            except json.JSONDecodeError:
                pass

    return text, None, ""


def _extract_stack_from_text(text: str) -> tuple[str, str]:
    """Split a text block into (before_stack, stack_trace_text) if a stack trace is present."""
    if not text:
        return text, ""

    marker = "[stacktrace]"
    idx = text.find(marker)
    if idx != -1:
        before = text[:idx].rstrip()
        trace = text[idx + len(marker) :].strip()
        # Trim trailing closing quote/brace if pulled from raw unparsed context
        return before, trace

    # Also detect standalone `Stack trace:` header or consecutive `#0 ` lines
    m = re.search(r"(?m)^(?:Stack trace:\s*\r?\n|#0\s+)", text)
    if m:
        before = text[: m.start()].rstrip()
        trace = text[m.start() :].strip()
        if trace.startswith("Stack trace:"):
            trace = trace[len("Stack trace:") :].strip()
        return before, trace

    return text, ""


def _build_entry(
    entry_id: int,
    ts_raw: str,
    env: str,
    level: str,
    body: str,
    raw: str,
    source_file: str,
    source_path: str,
    line_number: int,
) -> LogEntry:
    level_upper = level.upper()
    if level_upper not in KNOWN_LEVELS:
        level_upper = "INFO"

    ts = parse_timestamp(ts_raw)
    msg_part, context_obj, context_raw = _extract_trailing_json(body)

    stack_raw = ""
    exception_class = ""
    file_location = ""

    # 1. Inspect parsed JSON context for Laravel's `"exception"` field
    if isinstance(context_obj, dict):
        exc_val = context_obj.get("exception")
        if isinstance(exc_val, str) and exc_val:
            exc_text = exc_val.replace("\\n", "\n") if "\n" not in exc_val and "\\n" in exc_val else exc_val
            m_obj = OBJECT_EXC_RE.search(exc_text)
            if m_obj:
                exception_class = m_obj.group("cls")
                file_location = m_obj.group("loc").strip()
            else:
                m_simple = OBJECT_EXC_SIMPLE_RE.search(exc_text)
                if m_simple:
                    exception_class = m_simple.group("cls")
            _, exc_trace = _extract_stack_from_text(exc_text)
            if exc_trace:
                stack_raw = exc_trace

    # 2. If stack trace wasn't inside JSON context, look in the message body
    if not stack_raw:
        cleaned_msg, found_trace = _extract_stack_from_text(msg_part)
        if found_trace:
            msg_part = cleaned_msg
            stack_raw = found_trace

    # Also check raw body for exception metadata if still missing
    search_blob = body
    if not exception_class:
        m_obj = OBJECT_EXC_SIMPLE_RE.search(search_blob)
        if m_obj:
            exception_class = m_obj.group("cls")
        else:
            m_inline = INLINE_EXC_RE.search(msg_part)
            if m_inline:
                exception_class = m_inline.group("cls")

    if not file_location:
        m_obj = OBJECT_EXC_RE.search(search_blob)
        if m_obj:
            file_location = m_obj.group("loc").strip()
        else:
            m_in = IN_FILE_LINE_RE.search(msg_part)
            if m_in:
                file_location = f"{m_in.group('file')}:{m_in.group('line')}"

    # Frames are parsed lazily (see LogEntry.stack_trace); only parse here when
    # we need them to derive a file location.
    frames: Optional[list[StackFrame]] = None
    if not file_location and stack_raw:
        frames = parse_stack_trace(stack_raw)

    # Fall back to first non-vendor stack frame for file_location if still empty
    if not file_location and frames:
        app_frame = next((f for f in frames if not f.is_vendor and f.line is not None), None)
        chosen = app_frame or next((f for f in frames if f.line is not None), None)
        if chosen is not None:
            file_location = f"{chosen.file}:{chosen.line}"

    clean_message = msg_part.strip() or body.splitlines()[0].strip() if body else ""
    group_key = compute_group_key(level_upper, exception_class, clean_message)

    return LogEntry(
        id=entry_id,
        timestamp=ts,
        timestamp_raw=ts_raw,
        environment=env,
        level=level_upper,
        message=clean_message,
        exception_class=exception_class,
        file_location=file_location,
        context=context_obj,
        # The parsed object is the source of truth; keeping the raw JSON too
        # would duplicate the (often huge) exception text in memory.
        context_raw="" if context_obj is not None else context_raw,
        stack_trace_raw=stack_raw,
        _frames=frames,
        raw=raw.rstrip("\r\n"),
        source_file=source_file,
        source_path=source_path,
        line_number=line_number,
        group_key=group_key,
    )


def _try_parse_json_line(
    line: str,
    entry_id: int,
    source_file: str,
    source_path: str,
    line_number: int,
) -> Optional[LogEntry]:
    """Support Monolog JsonFormatter single-line JSON log records."""
    s = line.strip()
    if not (s.startswith("{") and s.endswith("}")):
        return None
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "message" not in obj:
        return None
    if not any(k in obj for k in ("level_name", "level", "datetime", "channel")):
        return None

    ts_val = obj.get("datetime", "")
    if isinstance(ts_val, dict):
        ts_raw = str(ts_val.get("date", ""))
    else:
        ts_raw = str(ts_val or "")

    level = str(obj.get("level_name") or obj.get("level") or "INFO").upper()
    env = str(obj.get("channel") or obj.get("env") or "app")
    message = str(obj.get("message") or "")
    context_obj = obj.get("context")
    extra_obj = obj.get("extra")
    merged_ctx: Optional[object] = context_obj
    if isinstance(context_obj, dict) and isinstance(extra_obj, dict) and extra_obj:
        merged_ctx = {**context_obj, "_extra": extra_obj}

    context_raw = json.dumps(merged_ctx, ensure_ascii=False) if merged_ctx is not None else ""
    body = f"{message} {context_raw}".strip() if context_raw else message

    return _build_entry(
        entry_id=entry_id,
        ts_raw=ts_raw,
        env=env,
        level=level,
        body=body,
        raw=s,
        source_file=source_file,
        source_path=source_path,
        line_number=line_number,
    )


# A record is "settled" (safe to emit even if it is the last one in the file)
# once the file has not been written to for this many seconds.
SETTLE_SECONDS = 1.5

# Progress callbacks are throttled to roughly every N bytes read.
_PROGRESS_STEP_BYTES = 1 << 20


class LaravelLogParser:
    """Stateful parser supporting full-file, multi-file, and incremental tail parsing."""

    def __init__(self, start_id: int = 1) -> None:
        self._next_id = start_id

    @property
    def next_id(self) -> int:
        return self._next_id

    def reset_ids(self, start_id: int = 1) -> None:
        self._next_id = start_id

    def parse_text(
        self,
        text: str,
        source_file: str = "memory.log",
        source_path: str = "",
        start_line: int = 1,
    ) -> list[LogEntry]:
        lines = ((0, ln) for ln in text.splitlines(keepends=True))
        entries, _ = self._parse_lines(
            lines,
            source_file=source_file,
            source_path=source_path,
            start_line=start_line,
        )
        return entries

    def parse_file(
        self,
        path: str | Path,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        rewind_if_active: bool = True,
    ) -> tuple[list[LogEntry], int, int]:
        """
        Parse an entire log file, streaming it line by line (the file is never
        fully loaded into memory).

        Returns (entries, end_byte_offset, end_line_number). If the file is still
        being written to (modified within SETTLE_SECONDS), the last record is
        provisional: it is returned, but the offset/line point at its header so a
        later `parse_incremental` call re-reads it complete. Callers detect this
        with `is_provisional(entries, end_line)` and replace the old copy.
        """
        p = Path(path)
        file_size = p.stat().st_size if p.exists() else 0
        rewind_last = rewind_if_active and _recently_modified(p)
        reader = _LineReader(0, progress_cb, file_size)
        with p.open("rb") as fh:
            entries, pending = self._parse_lines(
                reader.iter(fh),
                source_file=p.name,
                source_path=str(p.resolve()),
                start_line=1,
                rewind_last=rewind_last,
            )
        reader.report_done()
        if pending is not None:
            return entries, pending[0], pending[1]
        return entries, reader.offset, 1 + reader.count

    def parse_incremental(
        self,
        path: str | Path,
        offset: int,
        start_line: int = 1,
    ) -> tuple[list[LogEntry], int, int, bool]:
        """
        Read newly appended data from `offset`.
        Returns (new_entries, new_offset, new_line_number, was_truncated).

        While the file is still being written to, the last record of the chunk is
        provisional (its stack-trace lines may not have been flushed yet): the
        returned offset points at its header, so it is re-read in full on the
        next call instead of losing continuation lines. The caller must drop
        previously loaded entries of this file with line_number >= start_line
        when the previous call was provisional (see `is_provisional`).
        """
        p = Path(path)
        if not p.exists():
            return [], offset, start_line, False

        current_size = p.stat().st_size
        was_truncated = False
        if current_size < offset:
            # File was truncated or rotated
            offset = 0
            start_line = 1
            was_truncated = True

        if current_size == offset:
            return [], offset, start_line, was_truncated

        rewind_last = _recently_modified(p)
        reader = _LineReader(offset, skip_partial_tail=True)
        with p.open("rb") as fh:
            fh.seek(offset)
            entries, pending = self._parse_lines(
                reader.iter(fh),
                source_file=p.name,
                source_path=str(p.resolve()),
                start_line=start_line,
                rewind_last=rewind_last,
            )
        if pending is not None:
            return entries, pending[0], pending[1], was_truncated
        return entries, reader.offset, start_line + reader.count, was_truncated

    def _parse_lines(
        self,
        lines: Iterable[tuple[int, str]],
        source_file: str,
        source_path: str,
        start_line: int,
        rewind_last: bool = False,
    ) -> tuple[list[LogEntry], Optional[tuple[int, int]]]:
        """
        Parse (byte_offset, line) pairs into entries.

        Returns (entries, pending). With `rewind_last=True` the final header-based
        record is still emitted, but marked *provisional*: `pending` is
        (byte_offset, line_number) of its header line so the caller can rewind
        there and re-read the record once it is complete. Otherwise None.
        """
        entries: list[LogEntry] = []

        cur_ts: Optional[str] = None
        cur_env: str = ""
        cur_level: str = ""
        cur_body_parts: list[str] = []
        cur_raw_parts: list[str] = []
        cur_line_no: int = start_line
        cur_offset: int = 0

        def flush() -> None:
            nonlocal cur_ts, cur_body_parts, cur_raw_parts
            if cur_ts is None:
                return
            entry_id = self._next_id
            self._next_id += 1
            entries.append(
                _build_entry(
                    entry_id=entry_id,
                    ts_raw=cur_ts,
                    env=cur_env,
                    level=cur_level,
                    body="".join(cur_body_parts),
                    raw="".join(cur_raw_parts),
                    source_file=source_file,
                    source_path=source_path,
                    line_number=cur_line_no,
                )
            )
            cur_ts = None
            cur_body_parts = []
            cur_raw_parts = []

        header_match = HEADER_RE.match
        line_no = start_line
        for byte_offset, raw_line in lines:
            stripped_nl = raw_line.rstrip("\r\n")
            # Cheap prefilter: headers always start with "[" followed by a digit.
            m = (
                header_match(stripped_nl)
                if stripped_nl[:1] == "[" and stripped_nl[1:2].isdigit()
                else None
            )
            if m:
                flush()
                cur_ts = m.group("ts")
                cur_env = m.group("env")
                cur_level = m.group("level")
                cur_body_parts = [m.group("body")]
                cur_raw_parts = [raw_line]
                cur_line_no = line_no
                cur_offset = byte_offset
            else:
                # Check if this is a standalone Monolog JSON log line
                if stripped_nl.startswith("{") and stripped_nl.endswith("}"):
                    json_entry = _try_parse_json_line(
                        stripped_nl,
                        entry_id=self._next_id + (1 if cur_ts is not None else 0),
                        source_file=source_file,
                        source_path=source_path,
                        line_number=line_no,
                    )
                    if json_entry is not None:
                        flush()
                        self._next_id += 1
                        entries.append(json_entry)
                        line_no += 1
                        continue

                if cur_ts is not None:
                    cur_body_parts.append("\n" + stripped_nl)
                    cur_raw_parts.append(raw_line)
            line_no += 1

        pending: Optional[tuple[int, int]] = None
        if rewind_last and cur_ts is not None:
            pending = (cur_offset, cur_line_no)
        flush()
        return entries, pending


def is_provisional(entries: Sequence[LogEntry], next_line: int) -> bool:
    """True if the last entry will be re-read (and replaced) by the next poll."""
    return bool(entries) and entries[-1].line_number == next_line


def _recently_modified(p: Path) -> bool:
    try:
        return (time.time() - p.stat().st_mtime) < SETTLE_SECONDS
    except OSError:
        return False


class _LineReader:
    """Iterate a binary file as decoded lines, tracking byte offsets and progress."""

    def __init__(
        self,
        base_offset: int,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        total: int = 0,
        skip_partial_tail: bool = False,
    ) -> None:
        self.offset = base_offset  # offset just after the last consumed line
        self.count = 0  # number of consumed lines
        self._base = base_offset
        self._progress_cb = progress_cb
        self._total = total
        self._skip_partial_tail = skip_partial_tail

    def iter(self, fh: BinaryIO) -> Iterator[tuple[int, str]]:
        next_report = self._base + _PROGRESS_STEP_BYTES
        for line in fh:
            # A final line without "\n" may still be mid-write: leave it for the
            # next poll (unless it is huge and clearly a complete single line).
            if (
                self._skip_partial_tail
                and not line.endswith(b"\n")
                and len(line) < 65536
            ):
                break
            start = self.offset
            self.offset += len(line)
            self.count += 1
            yield start, line.decode("utf-8", errors="replace")
            if self._progress_cb is not None and self.offset >= next_report:
                self._progress_cb(self.offset - self._base, max(self._total, self.offset))
                next_report = self.offset + _PROGRESS_STEP_BYTES

    def report_done(self) -> None:
        if self._progress_cb is not None:
            done = self.offset - self._base
            self._progress_cb(done, max(self._total, done))


def discover_log_files(folder: str | Path) -> list[Path]:
    """Find all .log files inside a folder (e.g., storage/logs), sorted newest first."""
    p = Path(folder)
    if not p.is_dir():
        return []
    files = [
        f
        for f in p.rglob("*")
        if f.is_file() and (f.suffix.lower() == ".log" or ".log." in f.name.lower())
    ]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return files
