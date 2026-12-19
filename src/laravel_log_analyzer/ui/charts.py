"""Interactive custom QPainter charts for Laravel log analytics."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from ..models import LOG_LEVELS, TimeBucket, get_level_style


class TimelineChartWidget(QWidget):
    """Stacked bar chart displaying log volume over time broken down by severity."""

    def __init__(self, parent=None, dark: bool = True) -> None:
        super().__init__(parent)
        self._buckets: list[TimeBucket] = []
        self._dark = dark
        self._hovered_idx: int = -1
        self._bar_rects: list[QRectF] = []
        self.setMinimumHeight(240)
        self.setMouseTracking(True)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    def set_buckets(self, buckets: Sequence[TimeBucket]) -> None:
        self._buckets = list(buckets)
        self._hovered_idx = -1
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        hit = -1
        for i, rect in enumerate(self._bar_rects):
            if rect.left() <= pos.x() <= rect.right():
                hit = i
                break
        if hit != self._hovered_idx:
            self._hovered_idx = hit
            self.update()

        if 0 <= hit < len(self._buckets):
            b = self._buckets[hit]
            lines = [f"<b>{b.label}</b> — всего: <b>{b.total}</b>"]
            for lvl in LOG_LEVELS:
                cnt = b.counts.get(lvl, 0)
                if cnt > 0:
                    color, _, _ = get_level_style(lvl)
                    lines.append(
                        f'<span style="color:{color};">●</span> {lvl}: <b>{cnt}</b>'
                    )
            QToolTip.showText(event.globalPosition().toPoint(), "<br>".join(lines), self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        if self._hovered_idx != -1:
            self._hovered_idx = -1
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        bg = QColor("#1e293b" if self._dark else "#ffffff")
        grid_color = QColor("#334155" if self._dark else "#e2e8f0")
        text_color = QColor("#94a3b8" if self._dark else "#475569")
        hover_bg = QColor(99, 102, 241, 35)

        painter.fillRect(0, 0, w, h, bg)

        if not self._buckets:
            painter.setPen(text_color)
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Нет данных с временными метками для построения графика",
            )
            return

        left_pad = 48
        right_pad = 18
        top_pad = 22
        bottom_pad = 42
        plot_w = max(10, w - left_pad - right_pad)
        plot_h = max(10, h - top_pad - bottom_pad)

        max_val = max((b.total for b in self._buckets), default=1)
        max_val = max(max_val, 1)

        # Horizontal grid lines & Y axis labels
        small_font = QFont("Segoe UI", 8)
        painter.setFont(small_font)
        steps = 4
        for s in range(steps + 1):
            frac = s / steps
            y = top_pad + plot_h * (1.0 - frac)
            painter.setPen(QPen(grid_color, 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(left_pad, y), QPointF(left_pad + plot_w, y))
            val_label = str(int(round(max_val * frac)))
            painter.setPen(text_color)
            painter.drawText(
                QRectF(4, y - 9, left_pad - 10, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                val_label,
            )

        n = len(self._buckets)
        slot_w = plot_w / max(1, n)
        bar_w = max(3.0, min(36.0, slot_w * 0.72))
        self._bar_rects = []

        # Draw stacked bars (bottom to top: DEBUG -> INFO -> ... -> EMERGENCY so critical errors sit on top)
        draw_order = list(reversed(LOG_LEVELS))
        label_stride = max(1, int(75 / max(1.0, slot_w)))

        for i, bucket in enumerate(self._buckets):
            cx = left_pad + slot_w * (i + 0.5)
            bx = cx - bar_w / 2.0
            slot_rect = QRectF(left_pad + slot_w * i, top_pad, slot_w, plot_h)
            self._bar_rects.append(slot_rect)

            if i == self._hovered_idx:
                painter.fillRect(slot_rect, hover_bg)

            cur_y = top_pad + plot_h
            for lvl in draw_order:
                cnt = bucket.counts.get(lvl, 0)
                if cnt <= 0:
                    continue
                seg_h = (cnt / max_val) * plot_h
                seg_h = max(1.5, seg_h)
                cur_y -= seg_h
                color_hex, _, _ = get_level_style(lvl)
                painter.fillRect(QRectF(bx, cur_y, bar_w, seg_h), QColor(color_hex))

            # X-axis labels (thinned to avoid overlap)
            if i % label_stride == 0 or i == n - 1:
                painter.setPen(text_color)
                lbl_rect = QRectF(cx - 38, top_pad + plot_h + 6, 76, 26)
                painter.drawText(
                    lbl_rect,
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    bucket.label,
                )

        # Axes border
        painter.setPen(QPen(grid_color, 1))
        painter.drawLine(
            QPointF(left_pad, top_pad + plot_h),
            QPointF(left_pad + plot_w, top_pad + plot_h),
        )


class HorizontalBarListWidget(QWidget):
    """Compact horizontal bar chart for top exceptions / environments / files."""

    def __init__(self, title: str = "", parent=None, dark: bool = True) -> None:
        super().__init__(parent)
        self._title = title
        self._items: list[tuple[str, int, str]] = []  # (label, count, hex_color)
        self._dark = dark
        self.setMinimumHeight(180)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        self.update()

    def set_items(self, items: Sequence[tuple[str, int, str]]) -> None:
        self._items = list(items)[:10]
        self.setMinimumHeight(max(160, 44 + len(self._items) * 28))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()
        bg = QColor("#1e293b" if self._dark else "#ffffff")
        track_bg = QColor("#0f172a" if self._dark else "#f1f5f9")
        text_color = QColor("#f1f5f9" if self._dark else "#0f172a")
        muted = QColor("#94a3b8" if self._dark else "#64748b")

        painter.fillRect(0, 0, w, h, bg)

        title_font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(text_color)
        painter.drawText(QRectF(12, 8, w - 24, 24), Qt.AlignmentFlag.AlignLeft, self._title)

        if not self._items:
            painter.setFont(QFont("Segoe UI", 9))
            painter.setPen(muted)
            painter.drawText(
                QRectF(12, 40, w - 24, h - 50),
                Qt.AlignmentFlag.AlignCenter,
                "Нет данных",
            )
            return

        max_val = max((c for _, c, _ in self._items), default=1)
        max_val = max(max_val, 1)

        label_font = QFont("Segoe UI", 9)
        count_font = QFont("Cascadia Code", 9, QFont.Weight.Bold)

        y = 38
        row_h = 26
        for label, count, color_hex in self._items:
            short_label = label if len(label) <= 46 else "…" + label[-45:]
            bar_x = 12
            bar_w = max(40, w - 24)
            bar_h = 20

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track_bg)
            painter.drawRoundedRect(QRectF(bar_x, y, bar_w, bar_h), 4, 4)

            fill_w = max(4.0, (count / max_val) * bar_w)
            fill_color = QColor(color_hex)
            fill_color.setAlpha(65 if self._dark else 55)
            painter.setBrush(fill_color)
            painter.drawRoundedRect(QRectF(bar_x, y, fill_w, bar_h), 4, 4)

            # Accent left strip
            painter.setBrush(QColor(color_hex))
            painter.drawRoundedRect(QRectF(bar_x, y, 4, bar_h), 2, 2)

            painter.setFont(label_font)
            painter.setPen(text_color)
            painter.drawText(
                QRectF(bar_x + 10, y, bar_w - 70, bar_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                short_label,
            )

            painter.setFont(count_font)
            painter.setPen(QColor(color_hex))
            painter.drawText(
                QRectF(bar_x + bar_w - 58, y, 52, bar_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                str(count),
            )
            y += row_h
