"""Main application window for Laravel Log Analyzer."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QDateTime,
    QFileSystemWatcher,
    Qt,
    QTimer,
)
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QTableView,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..analytics import filter_entries
from ..models import LOG_LEVELS, LogEntry, LogFilter, get_level_style
from ..parser import LaravelLogParser, discover_log_files
from ..remote_ssh import (
    RemoteLogFile,
    SshConfig,
)
from .ai_actions import AiActionsMixin
from .ai_dialog import load_ai_config
from .charts import HorizontalBarListWidget, TimelineChartWidget
from .detail_panel import DetailPanel
from .export_actions import ExportMixin
from .live_monitor import LiveMonitorMixin
from .ssh_actions import SshActionsMixin
from .table_model import GroupTableModel, LogTableModel
from .theme import build_stylesheet
from .widgets import KpiCard
from .workers import (
    AiExplainThread,
    LogLoaderThread,
    SshRefreshThread,
    TrackedFileState,
)


class MainWindow(
    LiveMonitorMixin, AiActionsMixin, SshActionsMixin, ExportMixin, QMainWindow
):
    """Main desktop window for Laravel Log Analyzer."""

    def __init__(self, initial_paths: Optional[Sequence[Path]] = None) -> None:
        super().__init__()
        self.setWindowTitle("Laravel Log Analyzer")
        self.resize(1380, 860)
        self.setAcceptDrops(True)

        self._dark = True
        self._all_entries: list[LogEntry] = []
        self._filtered_entries: list[LogEntry] = []
        self._tracked_files: dict[str, TrackedFileState] = {}
        self._incremental_parser = LaravelLogParser(start_id=1)
        self._loader: Optional[LogLoaderThread] = None
        self._ai_worker: Optional[AiExplainThread] = None
        self._ssh_refresh_worker: Optional[SshRefreshThread] = None
        self._active_group_key: Optional[str] = None
        self._last_elapsed_ms: float = 0.0

        # AI & SSH session state
        self._ai_config, self._ai_persist_key = load_ai_config()
        self._ai_cache: dict[str, str] = {}
        self._last_ssh_config: Optional[SshConfig] = None
        self._last_ssh_files: list[RemoteLogFile] = []

        # Live monitoring infrastructure
        self._live_enabled = False
        self._fs_watcher = QFileSystemWatcher(self)
        self._fs_watcher.fileChanged.connect(self._on_watched_file_changed)
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(1200)
        self._live_timer.timeout.connect(self._poll_live_files)

        # Debounce timer for search input
        self._level_totals: dict[str, int] = {}
        # Live mode recomputes groups/analytics at most this often
        self._analytics_timer = QTimer(self)
        self._analytics_timer.setSingleShot(True)
        self._analytics_timer.setInterval(3000)
        self._analytics_timer.timeout.connect(self._refresh_groups_and_analytics)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(160)
        self._filter_timer.timeout.connect(self._apply_filters)

        self._build_toolbar()
        self._build_central_ui()
        self._build_statusbar()
        self._bind_shortcuts()
        self._apply_theme()

        if initial_paths:
            self.load_paths(initial_paths)

    # ------------------------------------------------------------------ UI setup

    def _build_toolbar(self) -> None:
        tb = QToolBar("Главная панель")
        tb.setMovable(False)
        self.addToolBar(tb)

        self.open_files_btn = QPushButton("Открыть файл(ы)")
        self.open_files_btn.setObjectName("primaryBtn")
        self.open_files_btn.setToolTip(
            "Открыть один или несколько файлов логов (Ctrl+O)"
        )
        self.open_files_btn.clicked.connect(self.open_files_dialog)
        tb.addWidget(self.open_files_btn)

        self.open_folder_btn = QPushButton("Открыть папку")
        self.open_folder_btn.setToolTip(
            "Загрузить все .log файлы из папки storage/logs (Ctrl+Shift+O)"
        )
        self.open_folder_btn.clicked.connect(self.open_folder_dialog)
        tb.addWidget(self.open_folder_btn)

        self.ssh_btn = QPushButton("Сервер (SSH)")
        self.ssh_btn.setToolTip(
            "Подключиться по SSH/SFTP и скачать логи прямо с удалённого сервера"
        )
        self.ssh_btn.clicked.connect(self.open_ssh_dialog)
        tb.addWidget(self.ssh_btn)

        self.ssh_refresh_btn = QPushButton("Обновить SSH")
        self.ssh_refresh_btn.setToolTip(
            "Повторно скачать последние открытые логи с удалённого сервера"
        )
        self.ssh_refresh_btn.setVisible(False)
        self.ssh_refresh_btn.clicked.connect(self.refresh_ssh_logs)
        tb.addWidget(self.ssh_refresh_btn)

        tb.addSeparator()

        self.live_btn = QPushButton("Live-мониторинг")
        self.live_btn.setObjectName("liveBtn")
        self.live_btn.setCheckable(True)
        self.live_btn.setToolTip(
            "Автоматически дочитывать новые строки при обновлении файла (tail -f)"
        )
        self.live_btn.toggled.connect(self.set_live_monitoring)
        tb.addWidget(self.live_btn)

        self.autoscroll_cb = QCheckBox("Автопрокрутка")
        self.autoscroll_cb.setChecked(True)
        self.autoscroll_cb.setToolTip(
            "Прокручивать таблицу вниз при появлении новых строк в Live-режиме"
        )
        tb.addWidget(self.autoscroll_cb)

        tb.addSeparator()

        self.export_btn = QPushButton("Экспорт ▾")
        export_menu = QMenu(self)
        act_csv = QAction("Экспорт отфильтрованных в CSV…", self)
        act_csv.triggered.connect(self.export_filtered_csv)
        act_json = QAction("Экспорт отфильтрованных в JSON…", self)
        act_json.triggered.connect(self.export_filtered_json)
        export_menu.addAction(act_csv)
        export_menu.addAction(act_json)
        self.export_btn.setMenu(export_menu)
        tb.addWidget(self.export_btn)

        self.clear_btn = QPushButton("Очистить")
        self.clear_btn.clicked.connect(self.clear_all)
        tb.addWidget(self.clear_btn)

        spacer = QWidget()
        spacer.setMinimumWidth(10)
        from PySide6.QtWidgets import QSizePolicy

        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        self.ai_settings_btn = QPushButton("ИИ ⚙")
        self.ai_settings_btn.setToolTip("Настройки провайдера ИИ, модели и API-ключа")
        self.ai_settings_btn.clicked.connect(self.open_ai_settings)
        tb.addWidget(self.ai_settings_btn)

        self.theme_btn = QPushButton("Светлая тема")
        self.theme_btn.clicked.connect(self.toggle_theme)
        tb.addWidget(self.theme_btn)

    def _build_central_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        # ---- Filter panel
        filter_frame = QFrame()
        filter_frame.setObjectName("filterBar")
        f_lay = QVBoxLayout(filter_frame)
        f_lay.setContentsMargins(10, 8, 10, 8)
        f_lay.setSpacing(7)

        # Row 1: Search, regex, case, env, file, reset
        row1 = QHBoxLayout()
        row1.setSpacing(6)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Поиск по сообщению, исключению, файлу или stack trace… (Ctrl+F)"
        )
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._schedule_filter)

        self.regex_btn = QPushButton(".*")
        self.regex_btn.setCheckable(True)
        self.regex_btn.setFixedWidth(36)
        self.regex_btn.setToolTip("Режим регулярных выражений (Regex)")
        self.regex_btn.toggled.connect(self._apply_filters)

        self.case_btn = QPushButton("Aa")
        self.case_btn.setCheckable(True)
        self.case_btn.setFixedWidth(36)
        self.case_btn.setToolTip("Учитывать регистр")
        self.case_btn.toggled.connect(self._apply_filters)

        self.env_combo = QComboBox()
        self.env_combo.setMinimumWidth(135)
        self.env_combo.addItem("Все окружения", None)
        self.env_combo.currentIndexChanged.connect(self._apply_filters)

        self.file_combo = QComboBox()
        self.file_combo.setMinimumWidth(165)
        self.file_combo.addItem("Все файлы", None)
        self.file_combo.currentIndexChanged.connect(self._apply_filters)

        self.reset_filters_btn = QPushButton("Сбросить")
        self.reset_filters_btn.clicked.connect(self.reset_filters)

        row1.addWidget(self.search_input, 1)
        row1.addWidget(self.regex_btn)
        row1.addWidget(self.case_btn)
        row1.addWidget(self.env_combo)
        row1.addWidget(self.file_combo)
        row1.addWidget(self.reset_filters_btn)
        f_lay.addLayout(row1)

        # Row 2: Severity pills + Date range
        row2 = QHBoxLayout()
        row2.setSpacing(5)

        self.level_buttons: dict[str, QPushButton] = {}
        for lvl in LOG_LEVELS:
            btn = QPushButton(lvl)
            btn.setCheckable(True)
            btn.setChecked(True)
            btn.toggled.connect(self._apply_filters)
            self.level_buttons[lvl] = btn
            row2.addWidget(btn)

        self.only_errors_btn = QPushButton("Ошибки")
        self.only_errors_btn.setToolTip(
            "Оставить только EMERGENCY, ALERT, CRITICAL и ERROR"
        )
        self.only_errors_btn.clicked.connect(self._select_only_errors)
        row2.addWidget(self.only_errors_btn)

        self.all_levels_btn = QPushButton("Все")
        self.all_levels_btn.setToolTip("Включить все уровни логирования")
        self.all_levels_btn.clicked.connect(self._select_all_levels)
        row2.addWidget(self.all_levels_btn)

        row2.addStretch()

        self.date_filter_cb = QCheckBox("Период:")
        self.date_filter_cb.toggled.connect(self._on_date_filter_toggled)

        self.date_from_edit = QDateTimeEdit()
        self.date_from_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.date_from_edit.setCalendarPopup(True)
        self.date_from_edit.setEnabled(False)
        self.date_from_edit.dateTimeChanged.connect(self._schedule_filter)

        self.date_to_edit = QDateTimeEdit()
        self.date_to_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.date_to_edit.setCalendarPopup(True)
        self.date_to_edit.setEnabled(False)
        self.date_to_edit.dateTimeChanged.connect(self._schedule_filter)

        row2.addWidget(self.date_filter_cb)
        row2.addWidget(self.date_from_edit)
        row2.addWidget(QLabel("—"))
        row2.addWidget(self.date_to_edit)

        f_lay.addLayout(row2)

        # Row 3 (hidden unless filtering by a specific error group)
        self.group_chip_frame = QFrame()
        self.group_chip_frame.setVisible(False)
        gc_lay = QHBoxLayout(self.group_chip_frame)
        gc_lay.setContentsMargins(6, 2, 6, 2)
        self.group_chip_label = QLabel("")
        self.group_chip_clear_btn = QPushButton("✕ Снять фильтр группы")
        self.group_chip_clear_btn.clicked.connect(self._clear_group_filter)
        gc_lay.addWidget(self.group_chip_label, 1)
        gc_lay.addWidget(self.group_chip_clear_btn)
        f_lay.addWidget(self.group_chip_frame)

        root.addWidget(filter_frame)

        # ---- Main tabs
        self.main_tabs = QTabWidget()

        # Tab 1: Log Viewer (table + detail splitter)
        logs_tab = QWidget()
        logs_lay = QVBoxLayout(logs_tab)
        logs_lay.setContentsMargins(6, 6, 6, 6)

        self.logs_splitter = QSplitter(Qt.Orientation.Vertical)

        self.log_model = LogTableModel(self, dark=self._dark)
        self.log_table = QTableView()
        self.log_table.setModel(self.log_model)
        self.log_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.log_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.log_table.setAlternatingRowColors(True)
        self.log_table.setSortingEnabled(True)
        self.log_table.verticalHeader().setVisible(False)
        self.log_table.verticalHeader().setDefaultSectionSize(26)
        self.log_table.setWordWrap(False)

        lhdr = self.log_table.horizontalHeader()
        lhdr.setStretchLastSection(False)
        lhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        lhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        lhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        lhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        lhdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        lhdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        lhdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        self.log_table.setColumnWidth(4, 190)
        self.log_table.setColumnWidth(6, 175)

        self.log_table.selectionModel().currentRowChanged.connect(
            self._on_log_row_selected
        )

        self.detail_panel = DetailPanel(self, dark=self._dark)
        self.detail_panel.ai_explain_requested.connect(self._on_ai_explain_requested)
        self.detail_panel.ai_settings_requested.connect(self.open_ai_settings)

        self.logs_splitter.addWidget(self.log_table)
        self.logs_splitter.addWidget(self.detail_panel)
        self.logs_splitter.setSizes([420, 280])
        logs_lay.addWidget(self.logs_splitter)
        self.main_tabs.addTab(logs_tab, "Журнал событий")

        # Tab 2: Error Groups
        groups_tab = QWidget()
        g_lay = QVBoxLayout(groups_tab)
        g_lay.setContentsMargins(8, 8, 8, 8)
        g_lay.setSpacing(6)

        hint_lbl = QLabel(
            "Похожие записи автоматически объединяются (ID, UUID, даты, IP и числа нормализуются). "
            "Двойной клик по группе открывает все её записи в журнале."
        )
        hint_lbl.setStyleSheet("color: #94a3b8;")
        g_lay.addWidget(hint_lbl)

        self.group_model = GroupTableModel(self, dark=self._dark)
        self.group_table = QTableView()
        self.group_table.setModel(self.group_model)
        self.group_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.group_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.group_table.setAlternatingRowColors(True)
        self.group_table.setSortingEnabled(True)
        self.group_table.verticalHeader().setVisible(False)
        self.group_table.verticalHeader().setDefaultSectionSize(28)

        ghdr = self.group_table.horizontalHeader()
        ghdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        ghdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        ghdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        ghdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        ghdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        ghdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        ghdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.group_table.setColumnWidth(2, 180)
        self.group_table.setColumnWidth(4, 210)
        self.group_table.doubleClicked.connect(self._on_group_double_clicked)

        g_lay.addWidget(self.group_table, 1)
        self.main_tabs.addTab(groups_tab, "Группы ошибок")

        # Tab 3: Analytics & Charts
        analytics_scroll = QScrollArea()
        analytics_scroll.setWidgetResizable(True)
        analytics_scroll.setFrameShape(QFrame.Shape.NoFrame)

        analytics_content = QWidget()
        a_lay = QVBoxLayout(analytics_content)
        a_lay.setContentsMargins(10, 10, 10, 10)
        a_lay.setSpacing(12)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        self.kpi_total = KpiCard("ЗАПИСЕЙ (ФИЛЬТР)", "#6366f1")
        self.kpi_errors = KpiCard("ОШИБКИ (ERR+CRIT+ALERT)", "#ef4444")
        self.kpi_warnings = KpiCard("ПРЕДУПРЕЖДЕНИЯ", "#f59e0b")
        self.kpi_groups = KpiCard("УНИКАЛЬНЫХ ГРУПП", "#06b6d4")
        self.kpi_span = KpiCard("ПЕРИОД ЛОГОВ", "#22c55e")
        for card in (
            self.kpi_total,
            self.kpi_errors,
            self.kpi_warnings,
            self.kpi_groups,
            self.kpi_span,
        ):
            kpi_row.addWidget(card, 1)
        a_lay.addLayout(kpi_row)

        chart_card = QFrame()
        chart_card.setObjectName("card")
        cc_lay = QVBoxLayout(chart_card)
        cc_lay.setContentsMargins(12, 10, 12, 10)
        chart_title = QLabel(
            "Динамика событий по времени (наведите на столбец для деталей)"
        )
        chart_title.setStyleSheet("font-weight: 600; font-size: 13px;")
        self.timeline_chart = TimelineChartWidget(self, dark=self._dark)
        cc_lay.addWidget(chart_title)
        cc_lay.addWidget(self.timeline_chart)
        a_lay.addWidget(chart_card)

        breakdowns_row = QHBoxLayout()
        breakdowns_row.setSpacing(10)

        self.exc_breakdown = HorizontalBarListWidget(
            "Топ исключений", self, dark=self._dark
        )
        self.env_breakdown = HorizontalBarListWidget(
            "По окружениям", self, dark=self._dark
        )
        self.file_breakdown = HorizontalBarListWidget(
            "По файлам", self, dark=self._dark
        )

        for widget in (self.exc_breakdown, self.env_breakdown, self.file_breakdown):
            frame = QFrame()
            frame.setObjectName("card")
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(4, 4, 4, 4)
            fl.addWidget(widget)
            breakdowns_row.addWidget(frame, 1)

        a_lay.addLayout(breakdowns_row)
        a_lay.addStretch()

        analytics_scroll.setWidget(analytics_content)
        self.main_tabs.addTab(analytics_scroll, "Статистика и графики")

        root.addWidget(self.main_tabs, 1)
        self.setCentralWidget(central)

    def _build_statusbar(self) -> None:
        sb = QStatusBar()
        self.setStatusBar(sb)

        self.status_label = QLabel(
            "Перетащите .log файлы или папку storage/logs сюда, либо нажмите «Открыть»"
        )
        self.live_status_label = QLabel("")
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(200)
        self.progress_bar.setVisible(False)

        sb.addWidget(self.status_label, 1)
        sb.addPermanentWidget(self.live_status_label)
        sb.addPermanentWidget(self.progress_bar)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.open_files_dialog)
        QShortcut(QKeySequence("Ctrl+Shift+O"), self, activated=self.open_folder_dialog)
        QShortcut(
            QKeySequence("Ctrl+F"),
            self,
            activated=lambda: (
                self.search_input.setFocus(),
                self.search_input.selectAll(),
            ),
        )

    # ------------------------------------------------------------------ Drag & Drop

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths: list[Path] = []
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if not local:
                continue
            p = Path(local)
            if p.is_dir():
                paths.extend(discover_log_files(p))
            elif p.is_file():
                paths.append(p)
        if paths:
            self.load_paths(paths)

    # ------------------------------------------------------------------ Theme

    def toggle_theme(self) -> None:
        self._dark = not self._dark
        self.theme_btn.setText("Светлая тема" if self._dark else "Тёмная тема")
        self._apply_theme()

    def _apply_theme(self) -> None:
        self.setStyleSheet(build_stylesheet(dark=self._dark))
        self.log_model.set_dark(self._dark)
        self.group_model.set_dark(self._dark)
        self.detail_panel.set_dark(self._dark)
        self.timeline_chart.set_dark(self._dark)
        self.exc_breakdown.set_dark(self._dark)
        self.env_breakdown.set_dark(self._dark)
        self.file_breakdown.set_dark(self._dark)
        self._style_level_buttons()

    def _style_level_buttons(self) -> None:
        for lvl, btn in self.level_buttons.items():
            accent, dark_bg, light_bg = get_level_style(lvl)
            bg = dark_bg if self._dark else light_bg
            muted = "#64748b" if self._dark else "#94a3b8"
            border = "#334155" if self._dark else "#cbd5e1"
            btn.setStyleSheet(
                f"""
                QPushButton {{
                    padding: 3px 8px;
                    font-size: 11px;
                    font-weight: 700;
                    border-radius: 5px;
                    color: {muted};
                    border: 1px solid {border};
                    background-color: transparent;
                }}
                QPushButton:checked {{
                    color: {accent};
                    background-color: {bg};
                    border: 1px solid {accent};
                }}
                """
            )

    # ------------------------------------------------------------------ Loading files

    def open_files_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Выберите файлы логов Laravel",
            "",
            "Логи Laravel (*.log *.txt);;Все файлы (*.*)",
        )
        if files:
            self.load_paths([Path(f) for f in files])

    def open_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку storage/logs")
        if not folder:
            return
        found = discover_log_files(folder)
        if not found:
            QMessageBox.information(
                self,
                "Логи не найдены",
                f"В папке «{folder}» не найдено файлов с расширением .log.",
            )
            return
        self.load_paths(found)

    def load_paths(self, paths: Sequence[Path]) -> None:
        resolved_files: list[Path] = []
        seen: set[str] = set()
        for raw_p in paths:
            p = Path(raw_p)
            candidates = discover_log_files(p) if p.is_dir() else [p]
            for c in candidates:
                if c.is_file():
                    key = str(c.resolve())
                    if key not in seen:
                        seen.add(key)
                        resolved_files.append(c)

        if not resolved_files:
            return

        if self._loader is not None and self._loader.isRunning():
            self._loader.wait()

        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Загрузка {len(resolved_files)} файл(ов)…")

        self._loader = LogLoaderThread(resolved_files, start_id=1)
        self._loader.progress.connect(self._on_load_progress)
        self._loader.finished_loading.connect(self._on_load_finished)
        self._loader.failed.connect(self._on_load_failed)
        self._loader.start()

    def _on_load_progress(self, done: int, total: int) -> None:
        pct = int((done / max(1, total)) * 100)
        self.progress_bar.setValue(min(100, pct))

    def _on_load_failed(self, err: str) -> None:
        self.progress_bar.setVisible(False)
        QMessageBox.critical(self, "Ошибка чтения файла", err)
        self.status_label.setText("Ошибка при загрузке файлов")

    def _on_load_finished(
        self,
        entries: list[LogEntry],
        states: dict[str, TrackedFileState],
        next_id: int,
        elapsed_ms: float,
    ) -> None:
        self.progress_bar.setVisible(False)
        self._all_entries = entries
        self._tracked_files = states
        self._incremental_parser.reset_ids(next_id)
        self._last_elapsed_ms = elapsed_ms
        self._active_group_key = None
        self.group_chip_frame.setVisible(False)

        self._sync_watcher_paths()
        self._refresh_filter_dropdowns()
        self._init_date_bounds()
        self._apply_filters()

        if self._filtered_entries:
            self.log_table.selectRow(0)
        else:
            self.detail_panel.clear()

    def clear_all(self) -> None:
        self.set_live_monitoring(False)
        self.live_btn.setChecked(False)
        self._all_entries = []
        self._filtered_entries = []
        self._tracked_files = {}
        self._incremental_parser.reset_ids(1)
        self._active_group_key = None
        self.group_chip_frame.setVisible(False)
        self._sync_watcher_paths()
        self._refresh_filter_dropdowns()
        self.detail_panel.clear()
        self._apply_filters()
        self.status_label.setText("Журнал очищен")

    # ------------------------------------------------------------------ Filtering & Views

    def _refresh_filter_dropdowns(self, preserve_selection: bool = False) -> None:
        cur_env = self.env_combo.currentData() if preserve_selection else None
        cur_file = self.file_combo.currentData() if preserve_selection else None

        envs = sorted({e.environment for e in self._all_entries if e.environment})
        files = sorted({e.source_file for e in self._all_entries if e.source_file})

        self.env_combo.blockSignals(True)
        self.env_combo.clear()
        self.env_combo.addItem("Все окружения", None)
        for env in envs:
            self.env_combo.addItem(env, env)
        if cur_env is not None:
            idx = self.env_combo.findData(cur_env)
            if idx != -1:
                self.env_combo.setCurrentIndex(idx)
        self.env_combo.blockSignals(False)

        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        self.file_combo.addItem("Все файлы", None)
        for fn in files:
            self.file_combo.addItem(fn, fn)
        if cur_file is not None:
            idx = self.file_combo.findData(cur_file)
            if idx != -1:
                self.file_combo.setCurrentIndex(idx)
        self.file_combo.blockSignals(False)

    def _init_date_bounds(self) -> None:
        timestamps = [e.timestamp for e in self._all_entries if e.timestamp is not None]
        if not timestamps:
            return
        dt_min = min(timestamps)
        dt_max = max(timestamps)
        self.date_from_edit.blockSignals(True)
        self.date_to_edit.blockSignals(True)
        self.date_from_edit.setDateTime(QDateTime(dt_min))
        self.date_to_edit.setDateTime(QDateTime(dt_max))
        self.date_from_edit.blockSignals(False)
        self.date_to_edit.blockSignals(False)

    def _on_date_filter_toggled(self, checked: bool) -> None:
        self.date_from_edit.setEnabled(checked)
        self.date_to_edit.setEnabled(checked)
        self._apply_filters()

    def _select_only_errors(self) -> None:
        err_set = {"EMERGENCY", "ALERT", "CRITICAL", "ERROR"}
        for lvl, btn in self.level_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(lvl in err_set)
            btn.blockSignals(False)
        self._apply_filters()

    def _select_all_levels(self) -> None:
        for btn in self.level_buttons.values():
            btn.blockSignals(True)
            btn.setChecked(True)
            btn.blockSignals(False)
        self._apply_filters()

    def reset_filters(self) -> None:
        self.search_input.clear()
        self.regex_btn.setChecked(False)
        self.case_btn.setChecked(False)
        self.env_combo.setCurrentIndex(0)
        self.file_combo.setCurrentIndex(0)
        self.date_filter_cb.setChecked(False)
        self._active_group_key = None
        self.group_chip_frame.setVisible(False)
        self._select_all_levels()

    def _clear_group_filter(self) -> None:
        self._active_group_key = None
        self.group_chip_frame.setVisible(False)
        self._apply_filters()

    def _schedule_filter(self) -> None:
        self._filter_timer.start()

    def _current_filter(self) -> LogFilter:
        active_levels = {
            lvl for lvl, btn in self.level_buttons.items() if btn.isChecked()
        }
        date_from: Optional[datetime] = None
        date_to: Optional[datetime] = None
        if self.date_filter_cb.isChecked():
            date_from = self.date_from_edit.dateTime().toPython()
            date_to = self.date_to_edit.dateTime().toPython()

        return LogFilter(
            levels=active_levels,
            environment=self.env_combo.currentData(),
            source_file=self.file_combo.currentData(),
            date_from=date_from,
            date_to=date_to,
            search_text=self.search_input.text(),
            use_regex=self.regex_btn.isChecked(),
            case_sensitive=self.case_btn.isChecked(),
            group_key=self._active_group_key,
        )

    def _apply_filters(self) -> None:
        flt = self._current_filter()

        # Validate regex for visual feedback
        regex_invalid = False
        if flt.use_regex and flt.search_text.strip():
            try:
                re.compile(flt.search_text.strip())
            except re.error:
                regex_invalid = True
        self.search_input.setProperty("invalid", regex_invalid)
        self.search_input.style().unpolish(self.search_input)
        self.search_input.style().polish(self.search_input)

        self._filtered_entries = filter_entries(self._all_entries, flt)
        self.log_model.set_entries(self._filtered_entries)

        # Update level pill counts based on ALL loaded entries so user always sees total per level
        self._level_totals = {lvl: 0 for lvl in LOG_LEVELS}
        for e in self._all_entries:
            self._level_totals[e.level] = self._level_totals.get(e.level, 0) + 1
        self._update_level_buttons()

        self.main_tabs.setTabText(0, f"Журнал событий ({len(self._filtered_entries)})")
        self._analytics_timer.stop()
        self._refresh_groups_and_analytics()
        self._update_status_label()

    def _update_analytics(self, stats) -> None:
        err_total = (
            stats.by_level.get("EMERGENCY", 0)
            + stats.by_level.get("ALERT", 0)
            + stats.by_level.get("CRITICAL", 0)
            + stats.by_level.get("ERROR", 0)
        )
        err_pct = (err_total / stats.total * 100.0) if stats.total else 0.0
        self.kpi_total.set_value(
            str(stats.total), f"из {len(self._all_entries)} загруженных"
        )
        self.kpi_errors.set_value(str(err_total), f"{err_pct:.1f}% от выборки")
        self.kpi_warnings.set_value(
            str(stats.by_level.get("WARNING", 0)),
            f"INFO: {stats.by_level.get('INFO', 0)} • DEBUG: {stats.by_level.get('DEBUG', 0)}",
        )
        self.kpi_groups.set_value(str(stats.unique_groups), "уникальных сигнатур")

        if stats.first_seen and stats.last_seen:
            span = stats.last_seen - stats.first_seen
            hours = span.total_seconds() / 3600.0
            span_str = f"{hours:.1f} ч" if hours < 48 else f"{span.days} дн"
            self.kpi_span.set_value(
                span_str,
                f"{stats.first_seen.strftime('%d.%m %H:%M')} — {stats.last_seen.strftime('%d.%m %H:%M')}",
            )
        else:
            self.kpi_span.set_value("—", "нет данных")

        self.timeline_chart.set_buckets(stats.time_buckets)

        self.exc_breakdown.set_items(
            [
                (cls.rsplit("\\", 1)[-1], cnt, "#ef4444")
                for cls, cnt in stats.by_exception
            ]
        )
        self.env_breakdown.set_items(
            [(env, cnt, "#6366f1") for env, cnt in stats.by_env.items()]
        )
        self.file_breakdown.set_items(
            [(fn, cnt, "#06b6d4") for fn, cnt in stats.by_file.items()]
        )

    def _on_log_row_selected(self, current, _previous) -> None:
        if not current.isValid():
            self.detail_panel.clear()
            return
        entry = self.log_model.entry_at(current.row())
        self.detail_panel.set_entry(entry)
        if entry is not None:
            cached = self._ai_cache.get(entry.group_key)
            if cached:
                self.detail_panel.set_ai_result(cached, from_cache=True)
            else:
                self.detail_panel.reset_ai_placeholder()

    def _on_group_double_clicked(self, index) -> None:
        grp = self.group_model.group_at(index.row())
        if grp is None:
            return
        self._active_group_key = grp.key
        short_msg = grp.sample_message[:110]
        self.group_chip_label.setText(
            f"Фильтр по группе [{grp.level}] ({grp.count} шт.): {short_msg}"
        )
        self.group_chip_frame.setVisible(True)
        self._apply_filters()
        self.main_tabs.setCurrentIndex(0)
        if self._filtered_entries:
            self.log_table.selectRow(0)
