"""Tests for Windows single-instance guard and non-sticky bring-to-front window raising."""

from __future__ import annotations

import os
import sys
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMainWindow

import music_toolbox.app as app_mod
from music_toolbox.single_instance import SingleInstanceGuard
from music_toolbox.ui.win_chrome import bring_window_to_front, is_window_topmost


def _get_app() -> QApplication:
    app = QApplication.instance()
    return app if isinstance(app, QApplication) else QApplication([])


def test_single_instance_mutex_exclusivity_and_release() -> None:
    if sys.platform != "win32":
        return

    key = f"MusicToolbox.UnitTest.{uuid.uuid4().hex}"
    g1 = SingleInstanceGuard(key)
    g2 = SingleInstanceGuard(key)
    g3 = SingleInstanceGuard(key)
    try:
        assert g1.acquire() is True
        assert g1.msg_id != 0
        assert g2.acquire() is False
        assert g2.msg_id == g1.msg_id

        g1.release()
        assert g3.acquire() is True
    finally:
        g3.release()
        g2.release()
        g1.release()


def test_app_main_exits_early_and_notifies_when_already_running(monkeypatch) -> None:
    events: list[str] = []

    class _FakeGuard:
        def acquire(self) -> bool:
            events.append("acquire")
            return False

        def notify_existing(self) -> bool:
            events.append("notify")
            return True

        def release(self, _app=None) -> None:
            events.append("release")

    def _fail_ctor(*_args, **_kwargs):
        raise AssertionError("MainWindow must not be constructed on duplicate launch")

    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setattr(app_mod, "SingleInstanceGuard", lambda: _FakeGuard())
    monkeypatch.setattr(app_mod, "MainWindow", _fail_ctor)

    rc = app_mod.main([])
    assert rc == 0
    assert events == ["acquire", "notify"]


def test_bring_window_to_front_restores_hidden_and_minimized_without_topmost() -> None:
    app = _get_app()
    win = QMainWindow()
    try:
        # Hidden -> visible without Always-on-Top
        win.hide()
        bring_window_to_front(win)
        app.processEvents()
        assert win.isVisible() is True
        assert is_window_topmost(win) is False

        # Minimized -> restored normal
        win.showMinimized()
        app.processEvents()
        bring_window_to_front(win)
        app.processEvents()
        assert win.isMinimized() is False
        assert is_window_topmost(win) is False

        # Maximized -> minimized -> stays maximized on restore
        win.showMaximized()
        win.setWindowState(win.windowState() | Qt.WindowState.WindowMinimized)
        bring_window_to_front(win)
        app.processEvents()
        assert win.isMinimized() is False
        assert bool(win.windowState() & Qt.WindowState.WindowMaximized) is True
        assert is_window_topmost(win) is False
    finally:
        win.close()
