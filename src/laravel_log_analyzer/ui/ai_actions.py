""" "Explain with AI" actions of the main window."""

from __future__ import annotations

from ..models import LogEntry
from .ai_dialog import AiSettingsDialog, save_ai_config
from .workers import AiExplainThread


class AiActionsMixin:
    """Methods mixed into MainWindow (uses its widgets and state)."""

    def open_ai_settings(self) -> bool:
        dlg = AiSettingsDialog(
            self._ai_config, persist_key=self._ai_persist_key, parent=self
        )
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._ai_config, self._ai_persist_key = dlg.result_config()
            key_saved = save_ai_config(self._ai_config, self._ai_persist_key)
            note = (
                ""
                if key_saved
                else " • ключ не сохранён: хранилище недоступно, он действует до закрытия программы"
            )
            self.status_label.setText(
                f"Настройки ИИ сохранены ({self._ai_config.provider}: {self._ai_config.model}){note}"
            )
            return True
        return False

    def _on_ai_explain_requested(self, entry: LogEntry, force_refresh: bool) -> None:
        if not force_refresh and entry.group_key in self._ai_cache:
            self.detail_panel.set_ai_result(
                self._ai_cache[entry.group_key], from_cache=True
            )
            self.detail_panel.tabs.setCurrentIndex(4)
            return

        # Ask for API key if needed (except local Ollama / custom)
        if (
            self._ai_config.provider not in ("ollama", "custom")
            and not self._ai_config.resolved_api_key()
        ):
            if not self.open_ai_settings():
                return

        if self._ai_worker is not None and self._ai_worker.isRunning():
            self.status_label.setText("Предыдущий запрос к ИИ ещё выполняется…")
            return

        self.detail_panel.set_ai_loading(self._ai_config.model)
        self.status_label.setText(f"Запрос к ИИ ({self._ai_config.model})…")

        self._ai_worker = AiExplainThread(entry, self._ai_config)
        self._ai_worker.finished_explain.connect(self._on_ai_explain_finished)
        self._ai_worker.failed.connect(self._on_ai_explain_failed)
        self._ai_worker.start()

    def _on_ai_explain_finished(self, group_key: str, markdown_text: str) -> None:
        self._ai_cache[group_key] = markdown_text
        self.detail_panel.set_ai_result(markdown_text, from_cache=False)
        self.status_label.setText("ИИ-анализ ошибки завершён")

    def _on_ai_explain_failed(self, err: str) -> None:
        self.detail_panel.set_ai_error(err)
        self.status_label.setText("Ошибка при обращении к ИИ")
