"""Background QThread workers used by the main window."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QThread,
    Signal,
)

from ..ai_analyzer import AiConfig, explain_log_entry
from ..models import LogEntry
from ..parser import LaravelLogParser, is_provisional
from ..remote_ssh import (
    RemoteLogFile,
    SshConfig,
    UnknownHostKeyError,
    download_remote_logs,
)


@dataclass
class TrackedFileState:
    path: Path
    offset: int
    next_line: int
    # True when the last loaded record of this file may still be incomplete and
    # will be re-read from `offset` (its old copy must then be replaced).
    provisional: bool = False


class LogLoaderThread(QThread):
    """Background worker to parse one or more log files without blocking the UI."""

    progress = Signal(int, int)
    finished_loading = Signal(
        list, dict, int, float
    )  # entries, states, next_id, elapsed_ms
    failed = Signal(str)

    def __init__(self, paths: Sequence[Path], start_id: int = 1) -> None:
        super().__init__()
        self._paths = [Path(p) for p in paths]
        self._start_id = start_id

    def run(self) -> None:
        t0 = time.perf_counter()
        parser = LaravelLogParser(start_id=self._start_id)
        all_entries: list[LogEntry] = []
        states: dict[str, TrackedFileState] = {}

        total_bytes = sum(p.stat().st_size for p in self._paths if p.exists())
        processed_bytes = 0

        try:
            for p in self._paths:
                if not p.exists() or not p.is_file():
                    continue
                size = p.stat().st_size

                def on_prog(
                    done: int, _total: int, base: int = processed_bytes
                ) -> None:
                    self.progress.emit(base + done, max(1, total_bytes))

                entries, end_offset, next_line = parser.parse_file(
                    p, progress_cb=on_prog
                )
                all_entries.extend(entries)
                resolved = str(p.resolve())
                states[resolved] = TrackedFileState(
                    path=p.resolve(),
                    offset=end_offset,
                    next_line=next_line,
                    provisional=is_provisional(entries, next_line),
                )
                processed_bytes += size
                self.progress.emit(processed_bytes, max(1, total_bytes))

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.finished_loading.emit(all_entries, states, parser.next_id, elapsed_ms)
        except Exception as exc:  # pragma: no cover - defensive UI error guard
            self.failed.emit(str(exc))


class AiExplainThread(QThread):
    """Background worker for LLM error explanation."""

    finished_explain = Signal(str, str)  # (group_key, markdown_text)
    failed = Signal(str)

    def __init__(self, entry: LogEntry, config: AiConfig) -> None:
        super().__init__()
        self._entry = entry
        self._config = config

    def run(self) -> None:
        try:
            text = explain_log_entry(self._entry, self._config)
            self.finished_explain.emit(self._entry.group_key, text)
        except Exception as exc:
            self.failed.emit(str(exc))


class SshRefreshThread(QThread):
    """Background worker to re-download the last opened remote logs over SSH/SFTP."""

    finished_download = Signal(list)
    failed = Signal(str)
    host_key_unknown = Signal(object)  # UnknownHostKeyError

    def __init__(
        self,
        cfg: SshConfig,
        files: list[RemoteLogFile],
        dest_dir: Path,
    ) -> None:
        super().__init__()
        self._cfg = cfg
        self._files = files
        self._dest_dir = dest_dir

    def run(self) -> None:
        try:
            paths = download_remote_logs(self._cfg, self._files, self._dest_dir)
            self.finished_download.emit(paths)
        except UnknownHostKeyError as exc:
            self.host_key_unknown.emit(exc)
        except Exception as exc:
            self.failed.emit(str(exc))
