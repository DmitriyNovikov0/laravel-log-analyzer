"""Small reusable widgets."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QVBoxLayout,
)


class KpiCard(QFrame):
    """Compact metric summary card for the Analytics tab."""

    def __init__(self, title: str, accent: str = "#6366f1", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)

        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet(
            "font-size: 11px; color: #94a3b8; font-weight: 600;"
        )

        self.value_lbl = QLabel("0")
        self.value_lbl.setStyleSheet(
            f"font-size: 22px; font-weight: 700; color: {accent};"
        )

        self.sub_lbl = QLabel("")
        self.sub_lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")

        lay.addWidget(self.title_lbl)
        lay.addWidget(self.value_lbl)
        lay.addWidget(self.sub_lbl)

    def set_value(self, value: str, subtitle: str = "") -> None:
        self.value_lbl.setText(value)
        self.sub_lbl.setText(subtitle)
