"""Dialog for configuring LLM provider, model, API key, and privacy redaction."""

from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import secret_store
from ..ai_analyzer import AI_PRESETS, AiConfig

_KEY_SECRET_NAME = "ai_api_key"


def load_ai_config() -> tuple[AiConfig, bool]:
    settings = QSettings("LaravelLogAnalyzer", "LaravelLogAnalyzer")
    provider = str(settings.value("ai/provider", "openai"))
    preset = AI_PRESETS.get(provider, AI_PRESETS["openai"])
    base_url = str(settings.value("ai/base_url", preset["base_url"]))
    model = str(settings.value("ai/model", preset["model"]))
    persist_key = str(settings.value("ai/persist_key", "false")).lower() == "true"
    redact = str(settings.value("ai/redact_sensitive", "true")).lower() != "false"

    # Migrate a key saved in plain text by version 1.0.0 into the OS vault.
    legacy_key = settings.value("ai/api_key", None)
    if legacy_key:
        if secret_store.set_secret(_KEY_SECRET_NAME, str(legacy_key)):
            settings.remove("ai/api_key")

    api_key = ""
    if persist_key:
        api_key = secret_store.get_secret(_KEY_SECRET_NAME) or str(legacy_key or "")
    return (
        AiConfig(
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            redact_sensitive=redact,
        ),
        persist_key,
    )


def save_ai_config(cfg: AiConfig, persist_key: bool) -> bool:
    """Save settings; the API key goes to the OS credential vault only.

    Returns False if the key had to be kept in memory only (no vault available).
    """
    settings = QSettings("LaravelLogAnalyzer", "LaravelLogAnalyzer")
    settings.setValue("ai/provider", cfg.provider)
    settings.setValue("ai/base_url", cfg.base_url)
    settings.setValue("ai/model", cfg.model)
    settings.setValue("ai/redact_sensitive", "true" if cfg.redact_sensitive else "false")
    settings.remove("ai/api_key")  # never keep it in QSettings / the registry
    stored = False
    if persist_key and cfg.api_key:
        stored = secret_store.set_secret(_KEY_SECRET_NAME, cfg.api_key)
    elif not persist_key:
        secret_store.delete_secret(_KEY_SECRET_NAME)
    settings.setValue("ai/persist_key", "true" if (persist_key and stored) else "false")
    return stored or not persist_key or not cfg.api_key


class AiSettingsDialog(QDialog):
    """Settings modal for AI Error Explainer."""

    def __init__(
        self,
        config: AiConfig,
        persist_key: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Настройки ИИ-анализа ошибок")
        self.setMinimumWidth(480)
        self._initial_config = config
        self._persist_key = persist_key
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        info = QLabel(
            "Выберите облачный провайдер или локальную Ollama (работает бесплатно и без API-ключа)."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #94a3b8;")
        root.addWidget(info)

        form = QFormLayout()
        form.setSpacing(8)

        self.provider_combo = QComboBox()
        for key, meta in AI_PRESETS.items():
            self.provider_combo.addItem(meta["label"], key)
        idx = self.provider_combo.findData(self._initial_config.provider)
        if idx != -1:
            self.provider_combo.setCurrentIndex(idx)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)

        self.base_url_edit = QLineEdit(self._initial_config.base_url)
        self.model_edit = QLineEdit(self._initial_config.model)

        key_row = QHBoxLayout()
        self.api_key_edit = QLineEdit(self._initial_config.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText(
            "Оставьте пустым для Ollama или переменной окружения"
        )
        self.show_key_btn = QPushButton("Показать")
        self.show_key_btn.setCheckable(True)
        self.show_key_btn.toggled.connect(
            lambda checked: self.api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        key_row.addWidget(self.api_key_edit, 1)
        key_row.addWidget(self.show_key_btn)

        form.addRow("Провайдер:", self.provider_combo)
        form.addRow("Base URL:", self.base_url_edit)
        form.addRow("Модель:", self.model_edit)
        form.addRow("API-ключ:", key_row)
        root.addLayout(form)

        if secret_store.is_available():
            self.persist_key_cb = QCheckBox(
                "Запомнить API-ключ (в защищённом хранилище Windows)"
            )
            self.persist_key_cb.setChecked(self._persist_key)
        else:
            self.persist_key_cb = QCheckBox(
                "Запомнить API-ключ (недоступно: установите пакет keyring)"
            )
            self.persist_key_cb.setChecked(False)
            self.persist_key_cb.setEnabled(False)
        root.addWidget(self.persist_key_cb)

        self.redact_cb = QCheckBox(
            "Обезличивать пароли, токены, email и IP перед отправкой в ИИ (рекомендуется)"
        )
        self.redact_cb.setChecked(self._initial_config.redact_sensitive)
        root.addWidget(self.redact_cb)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _on_provider_changed(self) -> None:
        key = self.provider_combo.currentData()
        preset = AI_PRESETS.get(key)
        if not preset:
            return
        self.base_url_edit.setText(preset["base_url"])
        self.model_edit.setText(preset["model"])

    def result_config(self) -> tuple[AiConfig, bool]:
        cfg = AiConfig(
            provider=str(self.provider_combo.currentData() or "openai"),
            base_url=self.base_url_edit.text().strip(),
            model=self.model_edit.text().strip(),
            api_key=self.api_key_edit.text().strip(),
            redact_sensitive=self.redact_cb.isChecked(),
        )
        return cfg, self.persist_key_cb.isChecked()
