import json

import pytest

from bridge import Bridge, Profile
from test_remote_files import Client, SFTP
from vscode_proxy import KEYS, RemoteVSCodeProxy, _document, patch_settings


HOME = '/home/alice'
BASE = HOME + '/.config/ssh-proxy-bridge'
SETTINGS = HOME + '/.vscode-server/data/Machine/settings.json'
JOURNAL = BASE + '/vscode-proxy.json'


@pytest.fixture
def remote():
    fs = SFTP({BASE + '/proxy.sh': b'# installed\n'})
    return fs, RemoteVSCodeProxy(fs, HOME, BASE, 'first-owner')


def values(fs):
    return _document(fs.files[SETTINGS].decode('utf-8'))[0]


def test_jsonc_comments_nested_settings_and_bom_survive(remote):
    fs, manager = remote
    original = ('\ufeff{\r\n  // 保留中文与链接 https://example.com/a,b\r\n'
                '  "[python]": {"http.proxy": "nested",},\r\n'
                '  "editor.fontSize": 14, /* unchanged */\r\n'
                '  "http.proxy": "http://old-proxy:8080", // prior proxy\r\n}\r\n').encode('utf-8')
    fs.files[SETTINGS] = original
    manager.apply(17890)
    applied = fs.files[SETTINGS].decode('utf-8')
    assert values(fs)['http.proxy'] == 'http://127.0.0.1:17890'
    assert values(fs)['http.useLocalProxyConfiguration'] is False
    assert '"[python]": {"http.proxy": "nested",}' in applied
    assert '// prior proxy' in applied and '/* unchanged */' in applied
    assert applied.startswith('\ufeff') and '\r\n' in applied
    assert fs.files[SETTINGS + '.ssh-proxy-bridge.backup'] == original
    manager.restore()
    assert values(fs)['http.proxy'] == 'http://old-proxy:8080'
    assert 'http.useLocalProxyConfiguration' not in values(fs)
    assert values(fs)['editor.fontSize'] == 14
    assert JOURNAL not in fs.files


@pytest.mark.parametrize('text', ['{}', '{ /* empty */ }', '{"x": [1, {"s": ",}"},],}',
                                      '{"http.proxy":null}', '{"http.proxy":"old","x":true}',
                                      '{"x":1,"http.proxy":"old"}', '{"http.proxy":"old",}'])
def test_insert_and_remove_in_jsonc_layouts(text):
    before = _document(text)[0]
    updates = {'http.proxy': (True, 'http://127.0.0.1:17890'),
               'http.useLocalProxyConfiguration': (True, False)}
    applied = patch_settings(text, updates)
    restored = patch_settings(applied, {key: (key in before, before.get(key)) for key in KEYS})
    assert _document(restored)[0] == before


@pytest.mark.parametrize('text', ['{"x":', '{"x": 1 2}', '{"x": NaN}', '{"http.proxy":1,"http.proxy":2}',
                                      '{ /* unclosed', '[]', '{"http.proxy":"unterminated}'])
def test_invalid_settings_remain_untouched(remote, text):
    fs, manager = remote
    fs.files[SETTINGS] = text.encode()
    with pytest.raises(ValueError):
        manager.apply(17890)
    assert fs.files[SETTINGS] == text.encode()
    assert JOURNAL not in fs.files


def test_reconnect_recovers_first_baseline_and_manual_changes(remote):
    fs, first = remote
    fs.files[SETTINGS] = b'{"http.proxy":"http://original:8080","editor.fontSize":14}'
    first.apply(17890)
    # Simulate a crash, then an unrelated edit made in VS Code while disconnected.
    current = fs.files[SETTINGS].decode()
    fs.files[SETTINGS] = patch_settings(current, {'editor.fontSize': (True, 18)}).encode()
    second = RemoteVSCodeProxy(fs, HOME, BASE, 'second-owner')
    assert second.restore() is False  # one session cannot silently undo another
    second.apply(17891)
    assert values(fs)['http.proxy'] == 'http://127.0.0.1:17891'
    second.restore()
    assert values(fs)['http.proxy'] == 'http://original:8080'
    assert values(fs)['editor.fontSize'] == 18


def test_user_proxy_change_and_key_deletion_take_precedence(remote):
    fs, manager = remote
    fs.files[SETTINGS] = b'{"http.proxy":"old","http.useLocalProxyConfiguration":true}'
    manager.apply(17890)
    fs.files[SETTINGS] = patch_settings(fs.files[SETTINGS].decode(), {
        'http.proxy': (True, 'http://user-choice:3128'),
        'http.useLocalProxyConfiguration': (False, None),
    }).encode()
    manager.restore()
    assert values(fs) == {'http.proxy': 'http://user-choice:3128'}


def test_missing_settings_and_repeat_activation_leave_no_managed_keys(remote):
    fs, manager = remote
    manager.apply(17890)
    manager.apply(17890)
    manager.restore()
    assert values(fs) == {}
    assert JOURNAL not in fs.files


def test_failed_settings_write_keeps_recovery_journal(remote, monkeypatch):
    fs, manager = remote
    fs.files[SETTINGS] = b'{"http.proxy":"old"}'
    original_rename = fs.posix_rename
    def fail_settings(source, target):
        if target == SETTINGS:
            raise OSError('disk full')
        original_rename(source, target)
    monkeypatch.setattr(fs, 'posix_rename', fail_settings)
    with pytest.raises(OSError):
        manager.apply(17890)
    assert fs.files[SETTINGS] == b'{"http.proxy":"old"}'
    assert json.loads(fs.files[JOURNAL])['original']['http.proxy']['value'] == 'old'
    monkeypatch.setattr(fs, 'posix_rename', original_rename)
    manager.restore(force=True)
    assert JOURNAL not in fs.files


def test_bridge_disable_restores_settings_even_when_option_is_now_off(remote, tmp_path):
    fs, manager = remote
    fs.files[SETTINGS] = b'{"editor.fontSize":14}'
    manager.apply(17890)
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client = Client(fs)
    bridge.remote_base = BASE
    bridge.profile = Profile(host='server', username='alice', vscode_proxy=False)
    bridge.command = lambda *_: ''
    monkey_connected = property(lambda _: True)
    from unittest.mock import patch
    with patch.object(Bridge, 'connected', monkey_connected):
        bridge.disable()
    assert values(fs) == {'editor.fontSize': 14}


def test_invalid_rollback_settings_does_not_prevent_tunnel_cleanup(remote, tmp_path):
    fs, manager = remote
    manager.apply(17890)
    fs.files[SETTINGS] = b'{broken'
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client, bridge.remote_base = Client(fs), BASE
    bridge.enabled = True
    actions = []
    bridge.command = lambda *_: actions.append('lease-off')
    bridge._cancel_forward = lambda: actions.append('tunnel-off')
    from unittest.mock import patch
    with patch.object(Bridge, 'connected', property(lambda _: True)), pytest.raises(ValueError):
        bridge.disable()
    assert actions == ['lease-off', 'tunnel-off']
    assert not bridge.enabled and JOURNAL in fs.files


def test_enable_option_applies_settings_and_rolls_back_lease_on_error(remote, tmp_path, monkeypatch):
    fs, _ = remote
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client, bridge.remote_base = Client(fs), BASE
    bridge.profile = Profile(host='server', username='alice', vscode_proxy=True)
    actions = []
    class Transport:
        def request_port_forward(self, *_args, **_kwargs): actions.append('forward-on')
        def cancel_port_forward(self, *_args): actions.append('forward-off')
    bridge.client.get_transport = lambda: Transport()
    bridge._install = lambda: None
    bridge._verify_loopback_listener = lambda: None
    bridge._control = lambda operation: actions.append(operation)
    from contextlib import nullcontext
    from unittest.mock import patch
    monkeypatch.setattr('bridge.socket.create_connection', lambda *_args, **_kwargs: nullcontext())
    with patch.object(Bridge, 'connected', property(lambda _: True)):
        bridge.enable()
        assert bridge.enabled
        assert values(fs)['http.proxy'] == 'http://127.0.0.1:17890'
        bridge.enabled = False
        # Mimic a later activation encountering a malformed user settings file.
        fs.files[SETTINGS] = b'{broken'
        with pytest.raises(ValueError):
            bridge.enable()
    assert actions[-4:] == ['forward-on', 'on', 'off', 'forward-off']
    assert not bridge.enabled and not bridge.forwarding


def test_deleted_settings_file_is_not_recreated_by_restore(remote):
    fs, manager = remote
    manager.apply(17890)
    fs.remove(SETTINGS)
    manager.restore()
    assert SETTINGS not in fs.files and JOURNAL not in fs.files


def test_editor_bypass_merges_original_and_preserves_user_edits(remote):
    fs, manager = remote
    fs.files[SETTINGS] = b'{"http.noProxy":["corp.internal"],"editor.fontSize":14}'
    manager.apply(17890, '.modelscope.cn,.hf-mirror.com')
    bypass = values(fs)['http.noProxy']
    assert '.modelscope.cn' in bypass and 'corp.internal' in bypass
    manager.restore()
    assert values(fs) == {'http.noProxy': ['corp.internal'], 'editor.fontSize': 14}
    manager.apply(17890, '.modelscope.cn')
    fs.files[SETTINGS] = patch_settings(fs.files[SETTINGS].decode(), {
        'http.noProxy': (True, ['manual.example.org'])}).encode()
    manager.restore()
    assert values(fs)['http.noProxy'] == ['manual.example.org']


def test_legacy_two_key_recovery_journal_still_restores(remote):
    fs, manager = remote
    fs.files[SETTINGS] = b'{"http.proxy":"http://127.0.0.1:17890","http.useLocalProxyConfiguration":false}'
    expected = values(fs)
    fs.files[JOURNAL] = json.dumps({'version': 1, 'owner': 'old', 'expected': expected,
        'original': {key: {'present': False, 'value': None} for key in expected}}).encode()
    assert manager.restore(force=True)
    assert values(fs) == {} and JOURNAL not in fs.files


def test_repeated_apply_and_restore_does_not_accumulate_blank_lines(remote):
    fs, manager = remote
    fs.files[SETTINGS] = b'{\n  "editor.fontSize": 14\n}\n'
    for _ in range(10):
        manager.apply(17890, '.modelscope.cn')
        manager.restore()
    final_text = fs.files[SETTINGS].decode('utf-8')
    assert values(fs) == {'editor.fontSize': 14}
    assert len(final_text.splitlines()) <= 4


def test_antigravity_server_synced_only_when_directory_exists():
    fs = SFTP({BASE + '/proxy.sh': b'# installed\n'})
    ag = RemoteVSCodeProxy(
        fs, HOME, BASE, 'owner1',
        server_dir='.antigravity-server',
        journal_name='antigravity-proxy.json',
        require_server_dir=True,
    )
    assert ag.apply(17890, '.modelscope.cn') is False
    assert HOME + '/.antigravity-server/data/Machine/settings.json' not in fs.files

    # Once ~/.antigravity-server exists, apply and restore work identically to VS Code
    fs.directories.add(HOME + '/.antigravity-server')
    ag.apply(17890, '.modelscope.cn')
    ag_settings = HOME + '/.antigravity-server/data/Machine/settings.json'
    assert _document(fs.files[ag_settings].decode('utf-8'))[0]['http.proxy'] == 'http://127.0.0.1:17890'
    assert ag.restore() is True
    assert _document(fs.files[ag_settings].decode('utf-8'))[0] == {}
