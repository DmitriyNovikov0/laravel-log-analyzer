"""Detailed inspector panel for a selected Laravel log entry."""

from __future__ import annotations

import json
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..models import LogEntry, get_level_style
from .syntax_highlighter import JsonHighlighter, StackTraceHighlighter


class DetailPanel(QWidget):
    """Tabbed inspector showing Overview, Stack Trace, JSON Context, Raw Log, and AI Analysis."""

    ai_explain_requested = Signal(object, bool)  # (LogEntry, force_refresh)
    ai_settings_requested = Signal()

    def __init__(self, parent=None, dark: bool = True) -> None:
        super().__init__(parent)
        self._dark = dark
        self._entry: Optional[LogEntry] = None
        self._ai_markdown: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # Header summary bar
        header = QFrame()
        header.setObjectName("detailHeader")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(10, 6, 10, 6)
        h_lay.setSpacing(10)

        self.level_badge = QLabel("—")
        self.level_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.level_badge.setMinimumWidth(86)

        self.meta_label = QLabel("Выберите запись в таблице для просмотра деталей")
        self.meta_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.ai_explain_btn = QPushButton("Объяснить (ИИ)")
        self.ai_explain_btn.setObjectName("primaryBtn")
        self.ai_explain_btn.setEnabled(False)
        self.ai_explain_btn.setToolTip(
            "Отправить выбранную ошибку в ИИ для объяснения причины и вариантов исправления"
        )
        self.ai_explain_btn.clicked.connect(self._request_ai_explain)

        self.copy_btn = QPushButton("Копировать")
        self.copy_btn.setToolTip("Скопировать содержимое текущей вкладки в буфер обмена")
        self.copy_btn.clicked.connect(self._copy_current_tab)

        h_lay.addWidget(self.level_badge)
        h_lay.addWidget(self.meta_label, 1)
        h_lay.addWidget(self.ai_explain_btn)
        h_lay.addWidget(self.copy_btn)
        root.addWidget(header)

        # Tabs
        self.tabs = QTabWidget()

        # Tab 1: Overview
        ov_widget = QWidget()
        ov_lay = QVBoxLayout(ov_widget)
        ov_lay.setContentsMargins(8, 8, 8, 8)
        ov_lay.setSpacing(6)

        self.exc_info_label = QLabel("")
        self.exc_info_label.setWordWrap(True)
        self.exc_info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        ov_lay.addWidget(self.exc_info_label)

        self.overview_text = QPlainTextEdit()
        self.overview_text.setReadOnly(True)
        ov_lay.addWidget(self.overview_text, 1)
        self.tabs.addTab(ov_widget, "Обзор")

        # Tab 2: Stack Trace
        st_widget = QWidget()
        st_lay = QVBoxLayout(st_widget)
        st_lay.setContentsMargins(8, 8, 8, 8)
        st_lay.setSpacing(6)

        st_bar = QHBoxLayout()
        self.hide_vendor_cb = QCheckBox("Скрыть vendor/ и внутренние фреймы")
        self.hide_vendor_cb.toggled.connect(self._refresh_stack_trace)
        self.stack_count_label = QLabel("")
        st_bar.addWidget(self.hide_vendor_cb)
        st_bar.addStretch()
        st_bar.addWidget(self.stack_count_label)
        st_lay.addLayout(st_bar)

        st_split = QSplitter(Qt.Orientation.Vertical)
        self.frames_table = QTableWidget(0, 4)
        self.frames_table.setHorizontalHeaderLabels(["#", "Файл", "Строка", "Вызов"])
        self.frames_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.frames_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.frames_table.verticalHeader().setVisible(False)
        self.frames_table.setAlternatingRowColors(True)
        hdr = self.frames_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        self.stack_text = QPlainTextEdit()
        self.stack_text.setReadOnly(True)
        self._stack_hl = StackTraceHighlighter(self.stack_text.document(), dark=self._dark)

        st_split.addWidget(self.frames_table)
        st_split.addWidget(self.stack_text)
        st_split.setSizes([180, 140])
        st_lay.addWidget(st_split, 1)
        self.tabs.addTab(st_widget, "Stack Trace")

        # Tab 3: JSON Context
        json_widget = QWidget()
        json_lay = QVBoxLayout(json_widget)
        json_lay.setContentsMargins(8, 8, 8, 8)
        self.json_text = QPlainTextEdit()
        self.json_text.setReadOnly(True)
        self._json_hl = JsonHighlighter(self.json_text.document(), dark=self._dark)
        json_lay.addWidget(self.json_text)
        self.tabs.addTab(json_widget, "JSON Контекст")

        # Tab 4: Raw
        raw_widget = QWidget()
        raw_lay = QVBoxLayout(raw_widget)
        raw_lay.setContentsMargins(8, 8, 8, 8)
        self.raw_text = QPlainTextEdit()
        self.raw_text.setReadOnly(True)
        raw_lay.addWidget(self.raw_text)
        self.tabs.addTab(raw_widget, "Сырой текст")

        # Tab 5: AI Analysis
        ai_widget = QWidget()
        ai_lay = QVBoxLayout(ai_widget)
        ai_lay.setContentsMargins(8, 8, 8, 8)
        ai_lay.setSpacing(6)

        ai_bar = QHBoxLayout()
        self.ai_status_label = QLabel(
            "Нажмите «Объяснить (ИИ)», чтобы получить разбор ошибки и варианты фикса."
        )
        self.ai_status_label.setStyleSheet("color: #94a3b8;")
        self.ai_retry_btn = QPushButton("Повторить анализ")
        self.ai_retry_btn.setEnabled(False)
        self.ai_retry_btn.clicked.connect(self._request_ai_refresh)
        self.ai_cfg_btn = QPushButton("Настройки ИИ")
        self.ai_cfg_btn.clicked.connect(self.ai_settings_requested.emit)
        ai_bar.addWidget(self.ai_status_label, 1)
        ai_bar.addWidget(self.ai_retry_btn)
        ai_bar.addWidget(self.ai_cfg_btn)
        ai_lay.addLayout(ai_bar)

        self.ai_browser = QTextBrowser()
        self.ai_browser.setOpenExternalLinks(True)
        ai_lay.addWidget(self.ai_browser, 1)
        self.tabs.addTab(ai_widget, "ИИ-анализ")

        root.addWidget(self.tabs, 1)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self._json_hl.set_dark(dark)
        self._stack_hl.set_dark(dark)
        if self._entry is not None:
            self.set_entry(self._entry)

    def clear(self) -> None:
        self._entry = None
        self._ai_markdown = ""
        self.ai_explain_btn.setEnabled(False)
        self.ai_retry_btn.setEnabled(False)
        self.level_badge.setText("—")
        self.level_badge.setStyleSheet("")
        self.meta_label.setText("Выберите запись в таблице для просмотра деталей")
        self.exc_info_label.setText("")
        self.overview_text.clear()
        self.frames_table.setRowCount(0)
        self.stack_text.clear()
        self.stack_count_label.setText("")
        self.json_text.clear()
        self.raw_text.clear()
        self.ai_browser.clear()
        self.ai_status_label.setText(
            "Выберите запись и нажмите «Объяснить (ИИ)» для разбора."
        )
        self.tabs.setTabText(4, "ИИ-анализ")

    def set_entry(self, entry: Optional[LogEntry]) -> None:
        if entry is None:
            self.clear()
            return
        self._entry = entry
        self.ai_explain_btn.setEnabled(True)
        self.ai_retry_btn.setEnabled(True)

        accent, dark_bg, light_bg = get_level_style(entry.level)
        bg = dark_bg if self._dark else light_bg
        self.level_badge.setText(entry.level)
        self.level_badge.setStyleSheet(
            f"background-color: {bg}; color: {accent}; border: 1px solid {accent}; "
            f"border-radius: 5px; padding: 3px 8px; font-weight: 700;"
        )

        ts_str = (
            entry.timestamp.strftime("%Y-%m-%d %H:%M:%S")
            if entry.timestamp
            else entry.timestamp_raw
        )
        self.meta_label.setText(
            f"<b>{ts_str}</b> &nbsp;|&nbsp; env: <b>{entry.environment}</b> "
            f"&nbsp;|&nbsp; {entry.source_file}:{entry.line_number}"
        )

        # Overview
        info_parts: list[str] = []
        if entry.exception_class:
            info_parts.append(f"<b>Исключение:</b> {entry.exception_class}")
        if entry.file_location:
            info_parts.append(f"<b>Локация:</b> {entry.file_location}")
        if entry.stack_trace:
            app_frames = sum(1 for f in entry.stack_trace if not f.is_vendor)
            info_parts.append(
                f"<b>Stack frames:</b> {len(entry.stack_trace)} (приложение: {app_frames})"
            )
        self.exc_info_label.setText(" &nbsp;&nbsp;•&nbsp;&nbsp; ".join(info_parts))
        self.exc_info_label.setVisible(bool(info_parts))
        self.overview_text.setPlainText(entry.message)

        # Stack Trace
        self._refresh_stack_trace()
        st_count = len(entry.stack_trace)
        self.tabs.setTabText(1, f"Stack Trace ({st_count})" if st_count else "Stack Trace")

        # JSON Context
        if entry.context is not None:
            # Show context cleanly; shorten giant multiline exception trace inside JSON view
            # while keeping full JSON copyable
            try:
                formatted = json.dumps(entry.context, ensure_ascii=False, indent=2)
            except (TypeError, ValueError):
                formatted = entry.context_raw or str(entry.context)
            self.json_text.setPlainText(formatted)
            self.tabs.setTabText(2, "JSON Контекст ●")
        elif entry.context_raw:
            self.json_text.setPlainText(entry.context_raw)
            self.tabs.setTabText(2, "JSON Контекст")
        else:
            self.json_text.setPlainText("// JSON-контекст отсутствует для этой записи")
            self.tabs.setTabText(2, "JSON Контекст")

        # Raw
        self.raw_text.setPlainText(entry.raw)

    def _refresh_stack_trace(self) -> None:
        entry = self._entry
        self.frames_table.setRowCount(0)
        if entry is None or (not entry.stack_trace and not entry.stack_trace_raw):
            self.stack_text.setPlainText("// Stack trace отсутствует")
            self.stack_count_label.setText("")
            return

        hide_vendor = self.hide_vendor_cb.isChecked()
        frames = [f for f in entry.stack_trace if not (hide_vendor and f.is_vendor)]

        self.frames_table.setRowCount(len(frames))
        vendor_fg = QBrush(QColor("#64748b" if self._dark else "#94a3b8"))
        app_fg = QBrush(QColor("#fbbf24" if self._dark else "#b45309"))

        for row, f in enumerate(frames):
            it_idx = QTableWidgetItem(f"#{f.index}")
            it_idx.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_file = QTableWidgetItem(f.file)
            it_line = QTableWidgetItem(str(f.line) if f.line is not None else "—")
            it_line.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_call = QTableWidgetItem(f.call)

            if f.is_vendor:
                for it in (it_idx, it_file, it_line, it_call):
                    it.setForeground(vendor_fg)
            else:
                it_file.setForeground(app_fg)

            self.frames_table.setItem(row, 0, it_idx)
            self.frames_table.setItem(row, 1, it_file)
            self.frames_table.setItem(row, 2, it_line)
            self.frames_table.setItem(row, 3, it_call)

        self.stack_count_label.setText(
            f"Показано фреймов: {len(frames)} из {len(entry.stack_trace)}"
        )

        if hide_vendor and frames:
            self.stack_text.setPlainText("\n".join(f.raw for f in frames))
        else:
            self.stack_text.setPlainText(entry.stack_trace_raw)

    def _request_ai_explain(self) -> None:
        if self._entry is not None:
            self.ai_explain_requested.emit(self._entry, False)

    def _request_ai_refresh(self) -> None:
        if self._entry is not None:
            self.ai_explain_requested.emit(self._entry, True)

    def set_ai_loading(self, model_name: str) -> None:
        self.ai_explain_btn.setEnabled(False)
        self.ai_retry_btn.setEnabled(False)
        self.ai_status_label.setText(f"Анализ ошибки через {model_name}…")
        self.ai_status_label.setStyleSheet("color: #6366f1; font-weight: 600;")
        self.ai_browser.setPlainText("Отправка запроса в ИИ, пожалуйста подождите…")
        self.tabs.setCurrentIndex(4)

    def set_ai_result(self, markdown_text: str, from_cache: bool = False) -> None:
        self._ai_markdown = markdown_text
        self.ai_explain_btn.setEnabled(self._entry is not None)
        self.ai_retry_btn.setEnabled(self._entry is not None)
        badge = " (из кэша сессии)" if from_cache else ""
        self.ai_status_label.setText(f"Готово{badge}")
        self.ai_status_label.setStyleSheet("color: #22c55e; font-weight: 600;")
        self.ai_browser.setMarkdown(markdown_text)
        self.tabs.setTabText(4, "ИИ-анализ ●")

    def set_ai_error(self, message: str) -> None:
        self.ai_explain_btn.setEnabled(self._entry is not None)
        self.ai_retry_btn.setEnabled(self._entry is not None)
        self.ai_status_label.setText("Ошибка запроса к ИИ")
        self.ai_status_label.setStyleSheet("color: #ef4444; font-weight: 600;")
        self.ai_browser.setPlainText(message)
        self.tabs.setCurrentIndex(4)

    def reset_ai_placeholder(self) -> None:
        self._ai_markdown = ""
        self.ai_browser.clear()
        self.ai_status_label.setText(
            "Нажмите «Объяснить (ИИ)», чтобы получить разбор этой записи."
        )
        self.ai_status_label.setStyleSheet("color: #94a3b8;")
        self.tabs.setTabText(4, "ИИ-анализ")

    def _copy_current_tab(self) -> None:
        idx = self.tabs.currentIndex()
        if idx == 0:
            text = self.overview_text.toPlainText()
        elif idx == 1:
            text = self.stack_text.toPlainText()
        elif idx == 2:
            text = self.json_text.toPlainText()
        elif idx == 3:
            text = self.raw_text.toPlainText()
        else:
            text = self._ai_markdown or self.ai_browser.toPlainText()
        if text:
            QGuiApplication.clipboard().setText(text)
