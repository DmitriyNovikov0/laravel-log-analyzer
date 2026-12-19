"""High-performance Qt table models for logs and deduplicated error groups."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QFont

from ..models import LEVEL_PRIORITY, ErrorGroup, LogEntry, get_level_style


class LogTableModel(QAbstractTableModel):
    """Virtualized table model supporting 100k+ Laravel log entries smoothly."""

    HEADERS = (
        "#",
        "Время",
        "Уровень",
        "Окружение",
        "Исключение",
        "Сообщение",
        "Файл",
    )

    def __init__(self, parent=None, dark: bool = True) -> None:
        super().__init__(parent)
        self._entries: list[LogEntry] = []
        self._dark = dark
        self._mono_font = QFont("Cascadia Code", 9)
        self._mono_font.setStyleHint(QFont.StyleHint.Monospace)
        self._bold_font = QFont()
        self._bold_font.setBold(True)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        if self._entries:
            top_left = self.index(0, 0)
            bottom_right = self.index(len(self._entries) - 1, len(self.HEADERS) - 1)
            self.dataChanged.emit(top_left, bottom_right)

    def set_entries(self, entries: Sequence[LogEntry]) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self.endResetModel()

    def append_entries(self, entries: Sequence[LogEntry]) -> None:
        """Append rows without resetting the model (keeps selection and scroll)."""
        if not entries:
            return
        first = len(self._entries)
        self.beginInsertRows(QModelIndex(), first, first + len(entries) - 1)
        self._entries.extend(entries)
        self.endInsertRows()

    def entry_at(self, row: int) -> Optional[LogEntry]:
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if 0 <= section < len(self.HEADERS):
                return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        if row < 0 or row >= len(self._entries):
            return None
        entry = self._entries[row]

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return entry.id
            if col == 1:
                if entry.timestamp is not None:
                    return entry.timestamp.strftime("%Y-%m-%d %H:%M:%S")
                return entry.timestamp_raw
            if col == 2:
                return entry.level
            if col == 3:
                return entry.environment
            if col == 4:
                if entry.exception_class:
                    return entry.exception_class.rsplit("\\", 1)[-1]
                return ""
            if col == 5:
                first_line = entry.message.splitlines()[0] if entry.message else ""
                return first_line[:220]
            if col == 6:
                return f"{entry.source_file}:{entry.line_number}"

        elif role == Qt.ItemDataRole.ToolTipRole:
            if col == 4 and entry.exception_class:
                return entry.exception_class
            if col == 5:
                return entry.message[:600]
            if col == 6:
                return f"{entry.source_path}:{entry.line_number}"

        elif role == Qt.ItemDataRole.ForegroundRole:
            if col == 2:
                accent, _, _ = get_level_style(entry.level)
                return QBrush(QColor(accent))
            if col == 4 and entry.exception_class:
                return QBrush(QColor("#f472b6" if self._dark else "#be185d"))
            if col in (0, 6):
                return QBrush(QColor("#94a3b8" if self._dark else "#64748b"))

        elif role == Qt.ItemDataRole.BackgroundRole:
            if col == 2:
                _, dark_bg, light_bg = get_level_style(entry.level)
                return QBrush(QColor(dark_bg if self._dark else light_bg))

        elif role == Qt.ItemDataRole.FontRole:
            if col == 2:
                return self._bold_font
            if col in (0, 1):
                return self._mono_font

        elif role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (0, 2, 3):
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        reverse = order == Qt.SortOrder.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        if column == 0:
            self._entries.sort(key=lambda e: e.id, reverse=reverse)
        elif column == 1:
            self._entries.sort(
                key=lambda e: e.timestamp or datetime.min, reverse=reverse
            )
        elif column == 2:
            self._entries.sort(
                key=lambda e: LEVEL_PRIORITY.get(e.level, 99), reverse=reverse
            )
        elif column == 3:
            self._entries.sort(key=lambda e: e.environment.lower(), reverse=reverse)
        elif column == 4:
            self._entries.sort(key=lambda e: e.exception_class.lower(), reverse=reverse)
        elif column == 5:
            self._entries.sort(key=lambda e: e.message.lower(), reverse=reverse)
        elif column == 6:
            self._entries.sort(
                key=lambda e: (e.source_file.lower(), e.line_number), reverse=reverse
            )
        self.layoutChanged.emit()


class GroupTableModel(QAbstractTableModel):
    """Table model for deduplicated recurring error groups."""

    HEADERS = (
        "Кол-во",
        "Уровень",
        "Исключение",
        "Сообщение (шаблон)",
        "Локация",
        "Первое появление",
        "Последнее появление",
    )

    def __init__(self, parent=None, dark: bool = True) -> None:
        super().__init__(parent)
        self._groups: list[ErrorGroup] = []
        self._dark = dark
        self._bold_font = QFont()
        self._bold_font.setBold(True)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        if self._groups:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._groups) - 1, len(self.HEADERS) - 1),
            )

    def set_groups(self, groups: Sequence[ErrorGroup]) -> None:
        self.beginResetModel()
        self._groups = list(groups)
        self.endResetModel()

    def group_at(self, row: int) -> Optional[ErrorGroup]:
        if 0 <= row < len(self._groups):
            return self._groups[row]
        return None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._groups)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if 0 <= section < len(self.HEADERS):
                return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        if row < 0 or row >= len(self._groups):
            return None
        g = self._groups[row]

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return g.count
            if col == 1:
                return g.level
            if col == 2:
                return g.exception_class.rsplit("\\", 1)[-1] if g.exception_class else "—"
            if col == 3:
                return g.sample_message[:200]
            if col == 4:
                return g.file_location or "—"
            if col == 5:
                return g.first_seen.strftime("%Y-%m-%d %H:%M:%S") if g.first_seen else "—"
            if col == 6:
                return g.last_seen.strftime("%Y-%m-%d %H:%M:%S") if g.last_seen else "—"

        elif role == Qt.ItemDataRole.ToolTipRole:
            return (
                f"Повторений: {g.count}\n"
                f"Окружения: {', '.join(g.environments) or '—'}\n"
                f"Файлы: {', '.join(g.source_files) or '—'}\n"
                f"Двойной клик — отфильтровать журнал по этой группе"
            )

        elif role == Qt.ItemDataRole.ForegroundRole:
            if col == 1:
                accent, _, _ = get_level_style(g.level)
                return QBrush(QColor(accent))
            if col == 0:
                return QBrush(QColor("#818cf8" if self._dark else "#4f46e5"))

        elif role == Qt.ItemDataRole.BackgroundRole:
            if col == 1:
                _, dark_bg, light_bg = get_level_style(g.level)
                return QBrush(QColor(dark_bg if self._dark else light_bg))

        elif role == Qt.ItemDataRole.FontRole:
            if col in (0, 1):
                return self._bold_font

        elif role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (0, 1):
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.DescendingOrder) -> None:
        reverse = order == Qt.SortOrder.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        if column == 0:
            self._groups.sort(key=lambda g: g.count, reverse=reverse)
        elif column == 1:
            self._groups.sort(
                key=lambda g: LEVEL_PRIORITY.get(g.level, 99), reverse=reverse
            )
        elif column == 2:
            self._groups.sort(key=lambda g: g.exception_class.lower(), reverse=reverse)
        elif column == 3:
            self._groups.sort(key=lambda g: g.sample_message.lower(), reverse=reverse)
        elif column == 4:
            self._groups.sort(key=lambda g: g.file_location.lower(), reverse=reverse)
        elif column == 5:
            self._groups.sort(
                key=lambda g: g.first_seen or datetime.min, reverse=reverse
            )
        elif column == 6:
            self._groups.sort(
                key=lambda g: g.last_seen or datetime.min, reverse=reverse
            )
        self.layoutChanged.emit()
