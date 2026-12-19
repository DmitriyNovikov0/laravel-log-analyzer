"""SSH/SFTP actions of the main window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QMessageBox,
)

from ..remote_ssh import (
    UnknownHostKeyError,
)
from .session_temp import ssh_download_dir
from .ssh_dialog import SshConnectDialog, confirm_and_trust_host_key
from .workers import SshRefreshThread


class SshActionsMixin:
    """Methods mixed into MainWindow (uses its widgets and state)."""

    def open_ssh_dialog(self) -> None:
        dlg = SshConnectDialog(self)
        if dlg.exec() == dlg.DialogCode.Accepted and dlg.downloaded_paths:
            self._last_ssh_config = dlg.last_config
            self._last_ssh_files = list(dlg.selected_remote_files)
            self.ssh_refresh_btn.setVisible(
                bool(self._last_ssh_config and self._last_ssh_files)
            )
            self.load_paths(dlg.downloaded_paths)

    def refresh_ssh_logs(self) -> None:
        if not self._last_ssh_config or not self._last_ssh_files:
            self.open_ssh_dialog()
            return
        if (
            self._ssh_refresh_worker is not None
            and self._ssh_refresh_worker.isRunning()
        ):
            return

        dest_dir = ssh_download_dir()
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.status_label.setText(f"Обновление логов с {self._last_ssh_config.host}…")
        self._ssh_refresh_worker = SshRefreshThread(
            self._last_ssh_config, self._last_ssh_files, dest_dir
        )
        self._ssh_refresh_worker.finished_download.connect(self._on_ssh_refresh_done)
        self._ssh_refresh_worker.failed.connect(self._on_ssh_refresh_failed)
        self._ssh_refresh_worker.host_key_unknown.connect(self._on_ssh_refresh_host_key)
        self._ssh_refresh_worker.start()

    def _on_ssh_refresh_host_key(self, err: UnknownHostKeyError) -> None:
        if self._ssh_refresh_worker is not None:
            self._ssh_refresh_worker.wait(3000)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        if confirm_and_trust_host_key(self, err):
            self.refresh_ssh_logs()
        else:
            self.status_label.setText(
                "Обновление отменено: ключ сервера не подтверждён"
            )

    def _on_ssh_refresh_done(self, paths: list[Path]) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        if paths:
            self.load_paths(paths)

    def _on_ssh_refresh_failed(self, err: str) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        QMessageBox.warning(self, "Ошибка обновления SSH", err)
        self.status_label.setText("Не удалось обновить логи с сервера")
