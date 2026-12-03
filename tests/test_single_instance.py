from single_instance import InstanceGuard
from test_desktop import qt, window


def test_second_launch_restores_existing_window_and_preserves_connection(window, qt, tmp_path, monkeypatch):
    primary = InstanceGuard(tmp_path)
    secondary = InstanceGuard(tmp_path)
    assert primary.acquire_or_activate()
    primary.activated.connect(window.restore_from_tray)
    window.state = "enabled"
    monkeypatch.setattr(window, "tray_available", lambda: True)
    monkeypatch.setattr(window, "notify_tray", lambda *_: None)
    window.showMinimized()
    qt.processEvents()
    assert window.isMinimized()
    try:
        assert not secondary.acquire_or_activate()
        qt.processEvents()
        assert window.isVisible() and not window.isMinimized()
        assert window.state == "enabled" and window.tick_timer.isActive()
        # A repeated launch also restores a window hidden in the tray.
        window.close()
        assert not window.isVisible()
        another = InstanceGuard(tmp_path)
        assert not another.acquire_or_activate()
        qt.processEvents()
        assert window.isVisible() and not window.isMinimized()
        assert window.state == "enabled"
    finally:
        primary.close()


def test_exiting_releases_lock_for_next_launch(qt, tmp_path):
    first = InstanceGuard(tmp_path)
    second = InstanceGuard(tmp_path)
    assert first.acquire_or_activate()
    first.close()
    try:
        assert second.acquire_or_activate()
    finally:
        second.close()


def test_guard_does_not_claim_a_running_instance_when_wakeup_fails(qt, tmp_path):
    first = InstanceGuard(tmp_path)
    second = InstanceGuard(tmp_path)
    assert first.acquire_or_activate()
    # Simulate a window whose startup has stalled before listening.
    first.server.close()
    try:
        import pytest
        with pytest.raises(RuntimeError, match="软件已在运行"):
            second.acquire_or_activate()
        assert not second.primary
        assert first.lock.isLocked()
    finally:
        first.close()
