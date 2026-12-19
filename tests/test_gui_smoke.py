"""Headless (offscreen) GUI smoke test for MainWindow."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from laravel_log_analyzer.ui.main_window import MainWindow


def _write_test_log(path: Path) -> Path:
    lines = []
    for i in range(15):
        lines.append(
            f"[2026-04-12 10:{i:02d}:00] production.ERROR: SQLSTATE[42S02]: Table missing for order {i} "
            '{"userId": 1, "exception": "[object] (Illuminate\\\\Database\\\\QueryException(code: 42S02): '
            'Missing at /var/www/app/Models/Order.php:55)\\n[stacktrace]\\n'
            '#0 /var/www/app/Models/Order.php(55): Builder->get()\\n#1 {main}"}'
        )
        lines.append(
            f"[2026-04-12 10:{i:02d}:20] production.WARNING: Payment timeout on order {i} "
            '{"duration_ms": 3000}'
        )
        lines.append(
            f"[2026-04-12 10:{i:02d}:40] local.INFO: Order #{i} processed "
            '{"ok": true}'
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_main_window_end_to_end(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    log_path = _write_test_log(tmp_path / "laravel.log")

    win = MainWindow()
    win.show()
    win.load_paths([log_path])
    # Wait for background loader thread to finish and process queued Qt signals
    assert win._loader is not None
    win._loader.wait(5000)
    app.processEvents()

    assert win.log_model.rowCount() == 45
    assert win.group_model.rowCount() > 0

    # Test filter: Only errors
    win._select_only_errors()
    app.processEvents()
    err_count = win.log_model.rowCount()
    assert 0 < err_count < 45

    # Test regex search
    win.regex_btn.setChecked(True)
    win.search_input.setText("SQLSTATE|timeout")
    win._apply_filters()
    app.processEvents()
    assert win.log_model.rowCount() > 0

    # Test reset filters & group double click drill-down
    win.reset_filters()
    app.processEvents()
    assert win.log_model.rowCount() == 45

    first_group_idx = win.group_model.index(0, 0)
    expected_group_count = win.group_model.group_at(0).count
    win._on_group_double_clicked(first_group_idx)
    app.processEvents()
    assert win.log_model.rowCount() == expected_group_count
    assert win.group_chip_frame.isVisible()

    # Clear group filter & test Live monitoring append
    win._clear_group_filter()
    win.live_btn.setChecked(True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("[2026-04-12 23:59:59] production.CRITICAL: Live appended alert\n")
    win._poll_live_files()
    app.processEvents()
    assert win.log_model.rowCount() == 46

    # Toggle theme & paint analytics tab
    win.toggle_theme()
    win.main_tabs.setCurrentIndex(2)
    win.repaint()
    app.processEvents()

    # Verify AI Settings and SSH dialogs instantiate cleanly
    from laravel_log_analyzer.ui.ai_dialog import AiSettingsDialog
    from laravel_log_analyzer.ui.ssh_dialog import SshConnectDialog

    ai_dlg = AiSettingsDialog(win._ai_config, parent=win)
    cfg, _ = ai_dlg.result_config()
    assert cfg.model
    ai_dlg.close()

    ssh_dlg = SshConnectDialog(parent=win)
    assert ssh_dlg.port_spin.value() >= 1
    assert not ssh_dlg.select_all_btn.isEnabled()
    assert not ssh_dlg.deselect_all_btn.isEnabled()

    from laravel_log_analyzer.remote_ssh import RemoteLogFile

    ssh_dlg._on_list_loaded(
        [
            RemoteLogFile("laravel-2.log", "/logs/laravel-2.log", 2048, None),
            RemoteLogFile("laravel-1.log", "/logs/laravel-1.log", 1024, None),
        ]
    )
    assert ssh_dlg.select_all_btn.isEnabled()
    assert ssh_dlg.selected_count_lbl.text() == "Выбрано: 1 из 2"

    ssh_dlg.select_all_btn.click()
    assert ssh_dlg.selected_count_lbl.text() == "Выбрано: 2 из 2"

    ssh_dlg.deselect_all_btn.click()
    assert ssh_dlg.selected_count_lbl.text() == "Выбрано: 0 из 2"
    ssh_dlg.close()

    # Verify AI result display on DetailPanel
    win.detail_panel.set_ai_result("### 1. Причина\nТестовый разбор")
    assert "Тестовый разбор" in win.detail_panel.ai_browser.toPlainText()

    win.set_live_monitoring(False)
    win.close()


def test_live_mode_completes_split_record_and_rotation(tmp_path: Path) -> None:
    import time

    app = QApplication.instance() or QApplication([])
    log_path = tmp_path / "live.log"
    log_path.write_text("[2026-04-12 10:00:00] local.INFO: Boot\n", encoding="utf-8")
    past = time.time() - 10
    os.utime(log_path, (past, past))

    win = MainWindow()
    win.load_paths([log_path])
    win._loader.wait(5000)
    app.processEvents()
    win.live_btn.setChecked(True)
    assert win.log_model.rowCount() == 1

    # Header + first frame written; the rest of the trace comes later.
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("[2026-04-12 10:00:01] local.ERROR: Boom\n#0 /var/www/app/A.php(10): a()\n")
    win._poll_live_files()
    app.processEvents()
    assert win.log_model.rowCount() == 2  # shown immediately (provisional)

    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("#1 /var/www/app/B.php(20): b()\n#2 {main}\n")
    os.utime(log_path, (past, past))
    win._poll_live_files()
    app.processEvents()
    assert win.log_model.rowCount() == 2  # replaced, not duplicated
    boom = win.log_model.entry_at(1)
    assert boom.message == "Boom" and len(boom.stack_trace) == 3

    # Settled file + plain append -> fast path, groups refreshed later by timer.
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("[2026-04-12 10:00:02] local.WARNING: Slow\n")
    os.utime(log_path, (past, past))
    win._poll_live_files()
    app.processEvents()
    assert win.log_model.rowCount() == 3
    assert win._analytics_timer.isActive()
    win._analytics_timer.timeout.emit()
    assert win.group_model.rowCount() == 3

    # Rotation: file truncated and rewritten.
    log_path.write_text("[2026-04-12 11:00:00] local.ERROR: Rotated\n", encoding="utf-8")
    os.utime(log_path, (past, past))
    win._poll_live_files()
    app.processEvents()
    assert win.log_model.rowCount() == 1
    assert win.log_model.entry_at(0).message == "Rotated"
    win.close()
