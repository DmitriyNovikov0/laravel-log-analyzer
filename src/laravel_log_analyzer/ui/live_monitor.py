"""Live (tail -f) monitoring of opened log files."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..analytics import compute_stats, filter_entries, group_entries
from ..models import LogEntry
from ..parser import is_provisional


class LiveMonitorMixin:
    """Methods mixed into MainWindow (uses its widgets and state)."""

    def set_live_monitoring(self, enabled: bool) -> None:
        self._live_enabled = enabled
        self._sync_watcher_paths()
        if enabled:
            self._live_timer.start()
            self.live_status_label.setText("● LIVE активен ")
            self.live_status_label.setStyleSheet("color: #22c55e; font-weight: 700;")
        else:
            self._live_timer.stop()
            self.live_status_label.setText("")

    def _sync_watcher_paths(self) -> None:
        existing = self._fs_watcher.files()
        if existing:
            self._fs_watcher.removePaths(existing)
        if self._live_enabled and self._tracked_files:
            paths = [
                str(st.path) for st in self._tracked_files.values() if st.path.exists()
            ]
            if paths:
                self._fs_watcher.addPaths(paths)

    def _on_watched_file_changed(self, path_str: str) -> None:
        if not self._live_enabled:
            return
        self._poll_live_files(only_path=path_str)
        # Re-add path if editor/rotator recreated the file
        if path_str not in self._fs_watcher.files() and Path(path_str).exists():
            self._fs_watcher.addPath(path_str)

    def _poll_live_files(self, only_path: Optional[str] = None) -> None:
        if not self._live_enabled or not self._tracked_files:
            return

        new_entries: list[LogEntry] = []
        truncated_paths: set[str] = set()
        # (source_path, first line number) of provisional records being replaced
        replaced: dict[str, int] = {}

        keys = (
            [only_path]
            if only_path and only_path in self._tracked_files
            else list(self._tracked_files.keys())
        )
        for key in keys:
            state = self._tracked_files[key]
            start_line = state.next_line
            was_provisional = state.provisional
            parsed, new_offset, new_line, was_truncated = (
                self._incremental_parser.parse_incremental(
                    state.path, state.offset, state.next_line
                )
            )
            if was_truncated:
                truncated_paths.add(key)
            elif parsed and was_provisional:
                # The previously shown last record is re-read in full now.
                replaced[str(state.path)] = start_line
            state.offset = new_offset
            state.next_line = new_line
            state.provisional = is_provisional(parsed, new_line)
            if parsed:
                new_entries.extend(parsed)

        if not new_entries and not truncated_paths:
            return

        need_full_refresh = bool(truncated_paths or replaced)
        if truncated_paths:
            self._all_entries = [
                e for e in self._all_entries if e.source_path not in truncated_paths
            ]
        if replaced:
            self._all_entries = [
                e
                for e in self._all_entries
                if not (
                    e.source_path in replaced
                    and e.line_number >= replaced[e.source_path]
                )
            ]
        self._all_entries.extend(new_entries)

        known_envs = {self.env_combo.itemData(i) for i in range(self.env_combo.count())}
        known_files = {
            self.file_combo.itemData(i) for i in range(self.file_combo.count())
        }
        if any(
            (e.environment and e.environment not in known_envs)
            or (e.source_file and e.source_file not in known_files)
            for e in new_entries
        ):
            self._refresh_filter_dropdowns(preserve_selection=True)

        if need_full_refresh:
            self._apply_filters()
        else:
            self._append_live_entries(new_entries)

        if self.autoscroll_cb.isChecked() and self._filtered_entries:
            self.log_table.scrollToBottom()

    def _append_live_entries(self, new_entries: list[LogEntry]) -> None:
        """Fast path for live mode: filter only the new records and append them.

        Groups and analytics are recomputed at most every few seconds instead
        of on every poll, so a busy log no longer freezes the UI.
        """
        flt = self._current_filter()
        matched = filter_entries(new_entries, flt)
        for e in new_entries:
            self._level_totals[e.level] = self._level_totals.get(e.level, 0) + 1
        self._update_level_buttons()
        if matched:
            self._filtered_entries.extend(matched)
            self.log_model.append_entries(matched)
            self.main_tabs.setTabText(
                0, f"Журнал событий ({len(self._filtered_entries)})"
            )
            self._update_status_label()
            if not self._analytics_timer.isActive():
                self._analytics_timer.start()

    def _refresh_groups_and_analytics(self) -> None:
        groups = group_entries(self._filtered_entries)
        self.group_model.set_groups(groups)
        self.main_tabs.setTabText(1, f"Группы ошибок ({len(groups)})")
        self._update_analytics(compute_stats(self._filtered_entries))

    def _update_level_buttons(self) -> None:
        for lvl, btn in self.level_buttons.items():
            cnt = self._level_totals.get(lvl, 0)
            btn.setText(f"{lvl} ({cnt})" if cnt else lvl)

    def _update_status_label(self) -> None:
        if self._tracked_files:
            time_part = (
                f" • разбор {self._last_elapsed_ms:.0f} мс"
                if self._last_elapsed_ms > 0
                else ""
            )
            self.status_label.setText(
                f"Файлов: {len(self._tracked_files)} • "
                f"Показано: {len(self._filtered_entries)} из {len(self._all_entries)}"
                f"{time_part}"
            )
