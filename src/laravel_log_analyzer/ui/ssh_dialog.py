"""Dialog for browsing and downloading Laravel logs over SSH/SFTP."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..remote_ssh import (
    RemoteLogFile,
    SshConfig,
    UnknownHostKeyError,
    download_remote_logs,
    list_remote_logs,
    trust_host_key,
)
from .session_temp import ssh_download_dir


def confirm_and_trust_host_key(parent, err: UnknownHostKeyError) -> bool:
    """Ask the user to verify a new server's fingerprint; remember it on "Yes"."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("Новый SSH-сервер")
    box.setText(
        f"Вы подключаетесь к <b>{err.host}:{err.port}</b> впервые.<br><br>"
        f"Отпечаток ключа сервера ({err.key_type}):<br>"
        f"<code>{err.fingerprint}</code><br><br>"
        "Сверьте его с отпечатком на сервере, например командой<br>"
        "<code>ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code><br><br>"
        "Доверять этому серверу?"
    )
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    box.setStandardButtons(
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    )
    box.setDefaultButton(QMessageBox.StandardButton.No)
    if box.exec() != QMessageBox.StandardButton.Yes:
        return False
    try:
        trust_host_key(err.host, err.port, err.key)
    except OSError as exc:
        QMessageBox.warning(parent, "SSH", f"Не удалось сохранить ключ сервера: {exc}")
        return False
    return True


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} Б"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} КБ"
    return f"{num_bytes / (1024 * 1024):.2f} МБ"


class _SshListThread(QThread):
    loaded = Signal(list)
    failed = Signal(str)
    host_key_unknown = Signal(object)  # UnknownHostKeyError

    def __init__(self, cfg: SshConfig) -> None:
        super().__init__()
        self._cfg = cfg

    def run(self) -> None:
        try:
            files = list_remote_logs(self._cfg)
            self.loaded.emit(files)
        except UnknownHostKeyError as exc:
            self.host_key_unknown.emit(exc)
        except Exception as exc:
            self.failed.emit(str(exc))


class _SshDownloadThread(QThread):
    progress = Signal(int, int, str)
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
            paths = download_remote_logs(
                self._cfg,
                self._files,
                self._dest_dir,
                progress_cb=lambda done, total, name: self.progress.emit(done, total, name),
            )
            self.finished_download.emit(paths)
        except UnknownHostKeyError as exc:
            self.host_key_unknown.emit(exc)
        except Exception as exc:
            self.failed.emit(str(exc))


class SshConnectDialog(QDialog):
    """Connects to a remote server over SSH/SFTP, lists Laravel logs, and downloads selected ones."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Загрузка логов с сервера (SSH / SFTP)")
        self.resize(680, 540)

        self._remote_files: list[RemoteLogFile] = []
        self._list_worker: Optional[_SshListThread] = None
        self._dl_worker: Optional[_SshDownloadThread] = None

        self.downloaded_paths: list[Path] = []
        self.last_config: Optional[SshConfig] = None
        self.selected_remote_files: list[RemoteLogFile] = []

        self._build_ui()
        self._load_saved_fields()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(7)

        host_row = QHBoxLayout()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("192.168.1.10 или server.example.com")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(22)
        self.port_spin.setFixedWidth(85)
        host_row.addWidget(self.host_edit, 1)
        host_row.addWidget(QLabel("Порт:"))
        host_row.addWidget(self.port_spin)

        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("ubuntu / root / www-data")

        self.auth_combo = QComboBox()
        self.auth_combo.addItem("Пароль", "password")
        self.auth_combo.addItem("Приватный SSH-ключ", "key")
        self.auth_combo.currentIndexChanged.connect(self._update_auth_visibility)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Пароль (не сохраняется на диск)")

        key_row = QHBoxLayout()
        self.key_path_edit = QLineEdit()
        self.key_path_edit.setPlaceholderText("C:\\Users\\...\\.ssh\\id_ed25519")
        self.browse_key_btn = QPushButton("Обзор…")
        self.browse_key_btn.clicked.connect(self._browse_key)
        key_row.addWidget(self.key_path_edit, 1)
        key_row.addWidget(self.browse_key_btn)

        self.passphrase_edit = QLineEdit()
        self.passphrase_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.passphrase_edit.setPlaceholderText("Passphrase ключа (если задана)")

        self.remote_path_edit = QLineEdit("/var/www/html/storage/logs")
        self.remote_path_edit.setPlaceholderText("/var/www/html/storage/logs")

        tail_row = QHBoxLayout()
        self.tail_mb_spin = QSpinBox()
        self.tail_mb_spin.setRange(0, 500)
        self.tail_mb_spin.setValue(5)
        self.tail_mb_spin.setSuffix(" МБ")
        self.tail_mb_spin.setSpecialValueText("Весь файл")
        tail_hint = QLabel("Ограничивает скачивание конца больших production-логов")
        tail_hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        tail_row.addWidget(self.tail_mb_spin)
        tail_row.addWidget(tail_hint, 1)

        form.addRow("Хост:", host_row)
        form.addRow("Пользователь:", self.user_edit)
        form.addRow("Авторизация:", self.auth_combo)
        self.password_label = QLabel("Пароль:")
        form.addRow(self.password_label, self.password_edit)

        self.key_label = QLabel("SSH-ключ:")
        self.key_container = key_row
        form.addRow(self.key_label, key_row)

        self.passphrase_label = QLabel("Passphrase:")
        form.addRow(self.passphrase_label, self.passphrase_edit)

        form.addRow("Путь к логам:", self.remote_path_edit)
        form.addRow("Лимит файла:", tail_row)
        root.addLayout(form)

        # Connect button row
        conn_row = QHBoxLayout()
        self.connect_btn = QPushButton("Подключиться и показать файлы")
        self.connect_btn.setObjectName("primaryBtn")
        self.connect_btn.clicked.connect(self._fetch_file_list)
        self.status_lbl = QLabel("Укажите параметры сервера и нажмите «Подключиться»")
        self.status_lbl.setStyleSheet("color: #94a3b8;")
        conn_row.addWidget(self.connect_btn)
        conn_row.addWidget(self.status_lbl, 1)
        root.addLayout(conn_row)

        # Панель массового выбора файлов над таблицей («Выбрать все» / «Снять все»)
        selection_row = QHBoxLayout()
        selection_row.setSpacing(6)

        # Кнопка «Выбрать все» — отмечает галочкой все строки в таблице
        self.select_all_btn = QPushButton("Выбрать все")
        self.select_all_btn.setEnabled(False)  # Неактивна, пока список файлов пуст
        self.select_all_btn.clicked.connect(lambda: self._set_all_files_checked(True))

        # Кнопка «Снять все» — снимает галочки со всех строк в таблице
        self.deselect_all_btn = QPushButton("Снять все")
        self.deselect_all_btn.setEnabled(False)  # Неактивна, пока список файлов пуст
        self.deselect_all_btn.clicked.connect(lambda: self._set_all_files_checked(False))

        # Счётчик выбранных файлов справа на панели
        self.selected_count_lbl = QLabel("")
        self.selected_count_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")

        selection_row.addWidget(self.select_all_btn)
        selection_row.addWidget(self.deselect_all_btn)
        selection_row.addStretch()
        selection_row.addWidget(self.selected_count_lbl)
        root.addLayout(selection_row)

        # Remote files table
        self.files_table = QTableWidget(0, 3)
        self.files_table.setHorizontalHeaderLabels(["Файл", "Размер", "Изменён"])
        self.files_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.files_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.files_table.verticalHeader().setVisible(False)
        self.files_table.setAlternatingRowColors(True)
        # Обновляем счётчик выбранных файлов, когда пользователь кликает по чекбоксу в таблице
        self.files_table.itemChanged.connect(self._update_selected_count)
        hdr = self.files_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.files_table, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        # Bottom action buttons
        bottom = QHBoxLayout()
        bottom.addStretch()
        self.download_btn = QPushButton("Загрузить выбранные")
        self.download_btn.setObjectName("primaryBtn")
        self.download_btn.setEnabled(False)
        self.download_btn.clicked.connect(self._download_selected)
        self.cancel_btn = QPushButton("Отмена")
        self.cancel_btn.clicked.connect(self.reject)
        bottom.addWidget(self.download_btn)
        bottom.addWidget(self.cancel_btn)
        root.addLayout(bottom)

        self._update_auth_visibility()

    def _load_saved_fields(self) -> None:
        settings = QSettings("LaravelLogAnalyzer", "LaravelLogAnalyzer")
        self.host_edit.setText(str(settings.value("ssh/host", "")))
        self.port_spin.setValue(int(settings.value("ssh/port", 22)))
        self.user_edit.setText(str(settings.value("ssh/username", "root")))
        auth = str(settings.value("ssh/auth_method", "password"))
        idx = self.auth_combo.findData(auth)
        if idx != -1:
            self.auth_combo.setCurrentIndex(idx)
        self.key_path_edit.setText(str(settings.value("ssh/key_path", "")))
        self.remote_path_edit.setText(
            str(settings.value("ssh/remote_path", "/var/www/html/storage/logs"))
        )
        self.tail_mb_spin.setValue(int(settings.value("ssh/tail_mb", 5)))
        self._update_auth_visibility()

    def _save_non_sensitive_fields(self) -> None:
        settings = QSettings("LaravelLogAnalyzer", "LaravelLogAnalyzer")
        settings.setValue("ssh/host", self.host_edit.text().strip())
        settings.setValue("ssh/port", self.port_spin.value())
        settings.setValue("ssh/username", self.user_edit.text().strip())
        settings.setValue("ssh/auth_method", self.auth_combo.currentData())
        settings.setValue("ssh/key_path", self.key_path_edit.text().strip())
        settings.setValue("ssh/remote_path", self.remote_path_edit.text().strip())
        settings.setValue("ssh/tail_mb", self.tail_mb_spin.value())

    def _update_auth_visibility(self) -> None:
        is_key = self.auth_combo.currentData() == "key"
        self.password_label.setVisible(not is_key)
        self.password_edit.setVisible(not is_key)
        self.key_label.setVisible(is_key)
        self.key_path_edit.setVisible(is_key)
        self.browse_key_btn.setVisible(is_key)
        self.passphrase_label.setVisible(is_key)
        self.passphrase_edit.setVisible(is_key)

    def _browse_key(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите файл приватного SSH-ключа", str(Path.home() / ".ssh")
        )
        if path:
            self.key_path_edit.setText(path)

    def _current_config(self) -> SshConfig:
        return SshConfig(
            host=self.host_edit.text().strip(),
            port=self.port_spin.value(),
            username=self.user_edit.text().strip(),
            auth_method=str(self.auth_combo.currentData() or "password"),
            password=self.password_edit.text(),
            key_path=self.key_path_edit.text().strip(),
            key_passphrase=self.passphrase_edit.text(),
            remote_path=self.remote_path_edit.text().strip(),
            tail_mb=self.tail_mb_spin.value(),
        )

    def _set_busy(self, busy: bool) -> None:
        has_files = bool(self._remote_files)
        self.connect_btn.setEnabled(not busy)
        self.download_btn.setEnabled((not busy) and has_files)
        # Блокируем кнопки массового выбора во время сетевых операций или если список пуст
        self.select_all_btn.setEnabled((not busy) and has_files)
        self.deselect_all_btn.setEnabled((not busy) and has_files)
        self.progress_bar.setVisible(busy)
        if busy:
            self.progress_bar.setRange(0, 0)

    def _set_all_files_checked(self, checked: bool) -> None:
        """Массово устанавливает или снимает чекбоксы у всех файлов в таблице."""
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        # Временно отключаем сигналы таблицы, чтобы itemChanged не срабатывал на каждую строку
        self.files_table.blockSignals(True)
        try:
            for row in range(self.files_table.rowCount()):
                item = self.files_table.item(row, 0)  # Чекбокс хранится в 0-й колонке («Файл»)
                if item is not None:
                    item.setCheckState(state)
        finally:
            self.files_table.blockSignals(False)
        # Один раз обновляем счётчик выбранных файлов после изменения всех строк
        self._update_selected_count()

    def _update_selected_count(self, _item: Optional[QTableWidgetItem] = None) -> None:
        """Пересчитывает количество отмеченных файлов и обновляет подпись над таблицей."""
        total = self.files_table.rowCount()
        if total == 0:
            self.selected_count_lbl.setText("")
            return
        selected = 0
        for row in range(total):
            item = self.files_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                selected += 1
        self.selected_count_lbl.setText(f"Выбрано: {selected} из {total}")

    def _fetch_file_list(self) -> None:
        self._save_non_sensitive_fields()
        cfg = self._current_config()
        self.last_config = cfg
        self._set_busy(True)
        self.status_lbl.setText(f"Подключение к {cfg.host}:{cfg.port}…")

        self._list_worker = _SshListThread(cfg)
        self._list_worker.loaded.connect(self._on_list_loaded)
        self._list_worker.failed.connect(self._on_worker_failed)
        self._list_worker.host_key_unknown.connect(
            lambda err: self._on_host_key_unknown(err, self._fetch_file_list)
        )
        self._list_worker.start()

    def _on_list_loaded(self, files: list[RemoteLogFile]) -> None:
        self._remote_files = files
        self._set_busy(False)
        # Блокируем сигналы на время заполнения таблицы, чтобы не пересчитывать счётчик поштучно
        self.files_table.blockSignals(True)
        try:
            self.files_table.setRowCount(len(files))

            for row, f in enumerate(files):
                item_name = QTableWidgetItem(f.name)
                item_name.setFlags(
                    item_name.flags() | Qt.ItemFlag.ItemIsUserCheckable
                )
                # По умолчанию отмечаем только самый свежий файл (первая строка)
                item_name.setCheckState(
                    Qt.CheckState.Checked if row == 0 else Qt.CheckState.Unchecked
                )
                item_size = QTableWidgetItem(_format_size(f.size))
                item_size.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item_mtime = QTableWidgetItem(
                    f.mtime.strftime("%Y-%m-%d %H:%M:%S") if f.mtime else "—"
                )
                self.files_table.setItem(row, 0, item_name)
                self.files_table.setItem(row, 1, item_size)
                self.files_table.setItem(row, 2, item_mtime)
        finally:
            self.files_table.blockSignals(False)

        self._update_selected_count()

        if files:
            self.status_lbl.setText(f"Найдено .log файлов: {len(files)}")
            self.download_btn.setEnabled(True)
        else:
            self.status_lbl.setText("Файлы .log по указанному пути не найдены.")
            self.download_btn.setEnabled(False)

    def _download_selected(self) -> None:
        chosen: list[RemoteLogFile] = []
        for row, f in enumerate(self._remote_files):
            item = self.files_table.item(row, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                chosen.append(f)

        if not chosen:
            QMessageBox.information(
                self, "Файлы не выбраны", "Отметьте галочкой хотя бы один .log файл."
            )
            return

        cfg = self._current_config()
        self.last_config = cfg
        self.selected_remote_files = chosen
        dest_dir = ssh_download_dir()

        self._set_busy(True)
        self.progress_bar.setRange(0, len(chosen))
        self.progress_bar.setValue(0)
        self.status_lbl.setText("Скачивание выбранных логов…")

        self._dl_worker = _SshDownloadThread(cfg, chosen, dest_dir)
        self._dl_worker.progress.connect(self._on_download_progress)
        self._dl_worker.finished_download.connect(self._on_download_finished)
        self._dl_worker.failed.connect(self._on_worker_failed)
        self._dl_worker.host_key_unknown.connect(
            lambda err: self._on_host_key_unknown(err, self._download_selected)
        )
        self._dl_worker.start()

    def _on_download_progress(self, done: int, total: int, filename: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(done)
        self.status_lbl.setText(f"Скачивание: {filename} ({done}/{total})…")

    def _on_download_finished(self, paths: list[Path]) -> None:
        self._set_busy(False)
        self.downloaded_paths = paths
        self.accept()

    def _on_host_key_unknown(self, err: UnknownHostKeyError, retry) -> None:
        for worker in (self._list_worker, self._dl_worker):
            if worker is not None:
                worker.wait(3000)
        self._set_busy(False)
        if confirm_and_trust_host_key(self, err):
            retry()
        else:
            self.status_lbl.setText("Подключение отменено: ключ сервера не подтверждён")

    def _on_worker_failed(self, err: str) -> None:
        self._set_busy(False)
        self.status_lbl.setText("Ошибка подключения")
        QMessageBox.warning(self, "Ошибка SSH / SFTP", err)
