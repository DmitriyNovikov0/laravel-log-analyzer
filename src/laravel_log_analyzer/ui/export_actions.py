"""CSV / JSON export actions of the main window."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)

from ..exporter import export_csv, export_json


class ExportMixin:
    """Methods mixed into MainWindow (uses its widgets and state)."""

    def export_filtered_csv(self) -> None:
        if not self._filtered_entries:
            QMessageBox.information(self, "Экспорт CSV", "Нет записей для экспорта.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить CSV", "laravel_logs.csv", "CSV файлы (*.csv)"
        )
        if not path:
            return
        count = export_csv(self._filtered_entries, path)
        self.status_label.setText(f"Экспортировано {count} записей в {path}")

    def export_filtered_json(self) -> None:
        if not self._filtered_entries:
            QMessageBox.information(self, "Экспорт JSON", "Нет записей для экспорта.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить JSON", "laravel_logs.json", "JSON файлы (*.json)"
        )
        if not path:
            return
        count = export_json(self._filtered_entries, path)
        self.status_label.setText(f"Экспортировано {count} записей в {path}")
