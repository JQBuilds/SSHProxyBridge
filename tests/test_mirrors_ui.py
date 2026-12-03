import copy
import time

import pytest
from PySide6.QtWidgets import QApplication

from app import App
from bridge import ProfileStore
from mirrors_ui import MirrorDialog


SNAPSHOT = {'info': {'version': '3.12', 'python': '/home/demo/env/bin/python', 'prefix': '/home/demo/env'},
    'pip': {'installed': True, 'index': 'https://pypi.tuna.tsinghua.edu.cn/simple',
            'route': '直连（匹配 NO_PROXY）', 'extra': '', 'files': [], 'settings': {}, 'source': 'global.index-url'},
    'conda': {'channels': [], 'sources': {}, 'urls': []}, 'models': [], 'environment': {},
    'warnings': ['测试配置覆盖提示'], 'system': {'apt': [], 'docker': [], 'notes': []}, 'backups': [],
    'checked_at': '2026-10-21 20:00:00 +0800'}


class FakeClient:
    def __init__(self):
        self.bridge = type('Bridge', (), {'connected': True})()
        self.calls = []
    def call(self, operation, **args):
        self.calls.append((operation, args))
        if operation == 'discover': return {'environments': [{'python': '/home/demo/env/bin/python'}]}
        if operation == 'inspect': return copy.deepcopy(SNAPSHOT)
        if operation == 'preview': return {'id': 'a' * 32, 'target': '/home/demo/.config/pip/pip.conf',
                                         'changed': True, 'note': '将修改当前用户', 'diff': '- old\n+ new'}
        return {'message': '已保存并备份'}


def settle(qt, dialog):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        qt.processEvents()
        if not dialog.busy and dialog.snapshot:
            return
        time.sleep(.01)
    raise AssertionError('dialog did not finish')


@pytest.fixture
def dialog(tmp_path):
    qt = QApplication.instance() or QApplication([])
    parent = App(store=ProfileStore(tmp_path), auto_probe=False)
    client = FakeClient()
    view = MirrorDialog(parent, client)
    view.show()
    settle(qt, view)
    yield qt, view, client
    assert not view.busy
    view.close()
    parent.request_exit()
    qt.processEvents()


def test_environment_discovery_render_and_click_to_probe(dialog):
    qt, view, client = dialog
    assert view.environment.currentText() == '/home/demo/env/bin/python'
    assert view.sources.rowCount() == 1
    assert '直连' in view.sources.item(0, 2).text()
    view.select_source(0, 0)
    assert view.probe_url.text() == SNAPSHOT['pip']['index']
    assert [c[0] for c in client.calls[:2]] == ['discover', 'inspect']


def test_change_preview_invalidation_and_apply(dialog):
    qt, view, client = dialog
    assert not view.apply_button.isEnabled()
    view.preset.setCurrentIndex(1)
    view.preview_button.click()
    settle(qt, view)
    assert view.apply_button.isEnabled() and '+ new' in view.diff.toPlainText()
    view.addresses.setPlainText('https://custom.example/simple')
    assert not view.apply_button.isEnabled() and view.plan is None
    view.preview_button.click()
    settle(qt, view)
    view.apply_button.click()
    settle(qt, view)
    assert any(operation == 'apply' for operation, _ in client.calls)
    assert client.calls[-1][0] == 'inspect'


def test_conda_scope_monitor_and_disconnect_state(dialog):
    qt, view, client = dialog
    view.kind.setCurrentIndex(1)
    assert not view.scope.isEnabled()
    assert 'conda-forge' in view.addresses.toPlainText()
    view.auto_refresh.setChecked(True)
    assert view.timer.isActive() and view.timer.interval() == 300000
    client.bridge.connected = False
    view.bridge_event('state', 'disconnected')
    assert not view.timer.isActive() and not view.preview_button.isEnabled()
    assert '上一次' in view.status.text()


def test_exit_waits_for_mirror_operation_and_does_not_start_followup_refresh(dialog):
    qt, view, client = dialog
    view.busy = True
    view.auto_refresh.setChecked(True)
    calls = len(client.calls)
    view.request_close_when_idle()
    assert view.isVisible() and view.exit_requested and not view.timer.isActive()
    view.completed('apply', {'message': 'saved'}, '')
    qt.processEvents()
    assert not view.isVisible() and not view.busy
    assert len(client.calls) == calls
