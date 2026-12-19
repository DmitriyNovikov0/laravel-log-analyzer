"""Syntax highlighters for JSON context and PHP/Laravel stack traces."""

from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat


def _fmt(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Weight.Bold)
    if italic:
        f.setFontItalic(True)
    return f


class JsonHighlighter(QSyntaxHighlighter):
    """Lightweight syntax highlighter for formatted JSON."""

    KEY_RE = re.compile(r'"(?:\\.|[^"\\])*"(?=\s*:)')
    STR_RE = re.compile(r'(?<=:\s)"(?:\\.|[^"\\])*"|(?<=[\[,]\s)"(?:\\.|[^"\\])*"')
    NUM_RE = re.compile(r"\b-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")
    BOOL_RE = re.compile(r"\b(?:true|false|null)\b")

    def __init__(self, parent, dark: bool = True) -> None:
        super().__init__(parent)
        self.set_dark(dark)

    def set_dark(self, dark: bool) -> None:
        if dark:
            self._key_fmt = _fmt("#7dd3fc", bold=True)
            self._str_fmt = _fmt("#86efac")
            self._num_fmt = _fmt("#fca5a5")
            self._bool_fmt = _fmt("#c4b5fd", bold=True)
        else:
            self._key_fmt = _fmt("#0369a1", bold=True)
            self._str_fmt = _fmt("#15803d")
            self._num_fmt = _fmt("#b91c1c")
            self._bool_fmt = _fmt("#6d28d9", bold=True)
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for m in self.STR_RE.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._str_fmt)
        for m in self.KEY_RE.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._key_fmt)
        for m in self.NUM_RE.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._num_fmt)
        for m in self.BOOL_RE.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._bool_fmt)


class StackTraceHighlighter(QSyntaxHighlighter):
    """Highlights app frames brightly while dimming vendor/ frames."""

    IDX_RE = re.compile(r"^#\d+")
    LINE_RE = re.compile(r"\(\d+\):")
    CLASS_RE = re.compile(r"(?:[A-Z][A-Za-z0-9_]*\\)+[A-Za-z0-9_]+")

    def __init__(self, parent, dark: bool = True) -> None:
        super().__init__(parent)
        self.set_dark(dark)

    def set_dark(self, dark: bool) -> None:
        if dark:
            self._vendor_fmt = _fmt("#64748b")
            self._idx_fmt = _fmt("#818cf8", bold=True)
            self._app_file_fmt = _fmt("#fbbf24", bold=True)
            self._line_fmt = _fmt("#f472b6", bold=True)
            self._class_fmt = _fmt("#38bdf8")
        else:
            self._vendor_fmt = _fmt("#94a3b8")
            self._idx_fmt = _fmt("#4f46e5", bold=True)
            self._app_file_fmt = _fmt("#b45309", bold=True)
            self._line_fmt = _fmt("#be185d", bold=True)
            self._class_fmt = _fmt("#0284c7")
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        lower = text.replace("\\", "/").lower()
        is_vendor = "/vendor/" in lower or "[internal function]" in lower
        if is_vendor:
            self.setFormat(0, len(text), self._vendor_fmt)
            return

        m_idx = self.IDX_RE.match(text)
        if m_idx:
            self.setFormat(m_idx.start(), m_idx.end() - m_idx.start(), self._idx_fmt)

        m_line = self.LINE_RE.search(text)
        if m_line:
            start_path = m_idx.end() + 1 if m_idx else 0
            if m_line.start() > start_path:
                self.setFormat(start_path, m_line.start() - start_path, self._app_file_fmt)
            self.setFormat(m_line.start(), m_line.end() - m_line.start(), self._line_fmt)

        for m in self.CLASS_RE.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._class_fmt)
