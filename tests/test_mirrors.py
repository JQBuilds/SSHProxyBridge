import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

from mirrors import RemoteMirrors
from mirrors_worker import MirrorService, patch_pip, redact, validate_url


@pytest.fixture
def service(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.lower().endswith('_proxy') or key.startswith(('PIP_', 'CONDA')) or key == 'XDG_CONFIG_HOME':
            monkeypatch.delenv(key)
    item = MirrorService(home=tmp_path)
    item.info = lambda _: {'python': '/test/bin/python', 'prefix': str(tmp_path / 'env'),
        'base_prefix': '/usr', 'version': '3.12', 'packages': {'pip': '24', 'conda': None,
            'huggingface-hub': None, 'modelscope': '1.29', 'modelscope-hub': None}}
    return item


def preview(service, **updates):
    args = dict(kind='pip', scope='user', url='https://pypi.tuna.tsinghua.edu.cn/simple')
    args.update(updates)
    return service.preview(args)


def test_preview_apply_and_exact_restore_preserve_comments_and_other_keys(service):
    path = service.home / '.config/pip/pip.conf'
    path.parent.mkdir(parents=True)
    original = b'# keep\r\n[global]\r\n    index-url = https://old.example/simple\r\n    timeout = 9\r\n[install]\r\nno-cache-dir = false\r\n'
    path.write_bytes(original)
    plan = preview(service)
    assert path.read_bytes() == original and not service.history()
    assert 'timeout = 9' in plan['diff']
    applied = service.apply(plan['id'])
    changed = path.read_bytes()
    assert b'timeout = 9' in changed and b'# keep\r\n' in changed
    assert b'https://pypi.tuna.tsinghua.edu.cn/simple' in changed
    assert service.history()[0]['id'] == applied['backup_id']
    service.restore(applied['backup_id'])
    assert path.read_bytes() == original
    assert service.history()[0]['restored']


def test_restore_removes_file_that_did_not_exist(service):
    plan = preview(service)
    path = Path(plan['target'])
    result = service.apply(plan['id'])
    assert path.is_file()
    service.restore(result['backup_id'])
    assert not path.exists()


def test_conflicts_after_preview_and_after_apply_are_preserved(service):
    plan = preview(service)
    path = Path(plan['target'])
    path.parent.mkdir(parents=True)
    path.write_bytes(b'[global]\ntimeout = 7\n')
    with pytest.raises(ValueError, match='预览后'):
        service.apply(plan['id'])
    assert path.read_bytes() == b'[global]\ntimeout = 7\n'
    result = service.apply(preview(service)['id'])
    path.write_bytes(b'# manual change\n')
    with pytest.raises(ValueError, match='手动修改'):
        service.restore(result['backup_id'])
    assert path.read_bytes() == b'# manual change\n'


def test_concurrent_writers_are_rejected_without_modifying_configuration(service):
    plan = preview(service)
    with service.writing():
        with pytest.raises(ValueError, match='另一个'):
            service.apply(plan['id'])
    assert not Path(plan['target']).exists()
    assert service.apply(plan['id'])['backup_id']


def test_writes_refuse_system_paths_and_site_scope_requires_venv(service, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(service.home.parent / 'outside'))
    with pytest.raises(ValueError, match='用户目录'):
        preview(service)
    monkeypatch.delenv('XDG_CONFIG_HOME')
    service.info = lambda _: {'prefix': '/usr', 'base_prefix': '/usr'}
    with pytest.raises(ValueError, match='不是虚拟环境'):
        preview(service, scope='site')


def test_site_config_targets_selected_environment(service):
    plan = preview(service, scope='site')
    assert Path(plan['target']) == service.home / 'env/pip.conf'


def test_invalid_pip_configuration_is_never_overwritten(service):
    path = service.home / '.config/pip/pip.conf'
    path.parent.mkdir(parents=True)
    original = b'[global]\nindex-url=a\nindex-url=b\n'
    path.write_bytes(original)
    with pytest.raises(Exception): preview(service)
    assert path.read_bytes() == original


def test_pip_multiline_and_bom_values_preserve_adjacent_settings():
    raw = b'\xef\xbb\xbf[global]\nindex-url =\n    https://old.example/simple\ntimeout = 12\n'
    changed = patch_pip(raw, 'https://pypi.org/simple')
    assert changed.startswith(b'\xef\xbb\xbf')
    assert b'timeout = 12' in changed and b'old.example' not in changed


def test_credentials_are_redacted_in_preview_and_proxy_details(service):
    path = service.home / '.config/pip/pip.conf'
    path.parent.mkdir(parents=True)
    path.write_text('[global]\nindex-url=https://alice:super-secret@repo.example/simple?token=ABC\n'
                    'password = password-value\n', encoding='utf-8')
    plan = preview(service)
    assert 'super-secret' not in plan['diff'] and 'password-value' not in plan['diff'] and 'ABC' not in plan['diff']
    assert 'topsecret' not in redact('socks5://alice:topsecret@localhost:1080')


@pytest.mark.parametrize('url', ['http://mirror.example/simple', 'https://user:pw@mirror.example',
                                'https://mirror.example/?token=x', 'file:///etc/passwd', 'https://x\nattack'])
def test_new_source_urls_are_strict(url):
    with pytest.raises(ValueError): validate_url(url, https_only=True)


def test_conda_changes_use_conda_editor_and_preserve_unrelated_configuration(service, monkeypatch):
    import mirrors_worker
    target = service.home / '.condarc'
    target.write_text(json.dumps({'channels': ['old'], 'auto_activate_base': False}), encoding='utf-8')
    service.conda = lambda _: 'fake-conda'
    calls = []
    def fake_run(argv, **_):
        calls.append([str(x) for x in argv])
        file = Path(argv[argv.index('--file') + 1])
        value = json.loads(file.read_text() or '{}')
        if '--get' in argv: return json.dumps({'get': {'channels': value['channels']}})
        if '--remove-key' in argv: value.pop('channels')
        if '--append' in argv: value.setdefault('channels', []).append(argv[argv.index('--append') + 2])
        file.write_text(json.dumps(value), encoding='utf-8')
        return '{}'
    monkeypatch.setattr(mirrors_worker, 'run', fake_run)
    original = target.read_bytes()
    plan = preview(service, kind='conda', channels=['https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge'])
    assert target.read_bytes() == original
    applied = service.apply(plan['id'])
    current = json.loads(target.read_bytes())
    assert not current['auto_activate_base']
    assert current['channels'] == ['https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge']
    assert all('--file' in call and '--json' in call for call in calls)
    service.restore(applied['backup_id'])
    assert target.read_bytes() == original


def test_real_selected_python_pip_inspection_and_environment_overrides(service, monkeypatch):
    service.info = MirrorService.info.__get__(service)
    service.conda = lambda *_: ''
    service.system_sources = lambda: {'apt': [], 'docker': [], 'notes': []}
    monkeypatch.setenv('PIP_CONFIG_FILE', os.devnull)
    monkeypatch.setenv('PIP_INDEX_URL', 'https://alice:secret-pw@repo.example/simple')
    monkeypatch.setenv('https_proxy', 'http://alice:proxy-secret@127.0.0.1:17890')
    monkeypatch.setenv('no_proxy', '.modelscope.cn')
    result = service.inspect(sys.executable)
    assert result['info']['prefix'] == sys.prefix
    assert result['pip']['source'] == 'PIP_INDEX_URL 环境变量'
    assert 'secret-pw' not in json.dumps(result) and 'proxy-secret' not in json.dumps(result)
    assert result['models'][1]['route'] == '直连（匹配 NO_PROXY）'
    assert any('覆盖' in x for x in result['warnings'])


@pytest.mark.parametrize('structured', [False, True])
def test_conda_serialized_channel_objects_do_not_break_full_inspection(service, monkeypatch, structured):
    import mirrors_worker
    service.conda = lambda *_: 'fake-conda'
    service.system_sources = lambda: {'apt': [], 'docker': [], 'notes': []}
    def channel(location, name=''):
        return {'scheme': 'https', 'location': location, 'name': name,
                'auth': 'private-user:private-password', 'token': 'private-token',
                'platform': None, 'package_filename': None}
    effective = {'channels': ['defaults', 'conda-forge', 'conda-forge/label/main', 'bioconda'],
        'default_channels': [channel('repo.anaconda.com', 'pkgs/main')] if structured else ['https://repo.anaconda.com/pkgs/main'],
        'channel_alias': channel('conda.anaconda.org') if structured else 'https://conda.anaconda.org',
        'custom_channels': {'conda-forge': channel('mirrors.tuna.tsinghua.edu.cn', 'anaconda/cloud/conda-forge')
            if structured else 'https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud'}, 'proxy_servers': {}}
    def fake_run(argv, **_):
        if argv[0] != 'fake-conda': return ''
        if '--show-sources' in argv:
            return json.dumps({'/home/demo/.condarc': {'channels': effective['channels'],
                'custom_channels': effective['custom_channels']}})
        return json.dumps(effective)
    monkeypatch.setattr(mirrors_worker, 'run', fake_run)
    result = service.inspect(None)
    assert result['pip']['index'] == 'https://pypi.org/simple'
    assert len(result['models']) == 2
    assert [x['url'] for x in result['conda']['urls']] == [
        'https://repo.anaconda.com/pkgs/main',
        'https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge',
        'https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge/label/main',
        'https://conda.anaconda.org/bioconda']
    assert 'private-password' not in json.dumps(result) and 'private-token' not in json.dumps(result)


def test_unrecognized_conda_output_keeps_other_sources_visible(service, monkeypatch):
    import mirrors_worker
    service.conda = lambda *_: 'fake-conda'
    service.system_sources = lambda: {'apt': [], 'docker': [], 'notes': []}
    def fake_run(argv, **_):
        if argv[0] != 'fake-conda': return ''
        return json.dumps({'channels': ['conda-forge'], 'channel_alias': {'unexpected': 'format'}})
    monkeypatch.setattr(mirrors_worker, 'run', fake_run)
    result = service.inspect(None)
    assert result['pip']['installed'] and len(result['models']) == 2
    assert result['conda']['error'] and result['conda']['urls'] == []


@pytest.mark.parametrize('bad_part', ['effective', 'sources', 'channels'])
def test_bad_conda_sections_are_isolated_from_other_tools(service, monkeypatch, bad_part):
    import mirrors_worker
    service.conda = lambda *_: 'fake-conda'
    service.system_sources = lambda: {'apt': [], 'docker': [], 'notes': []}
    def fake_run(argv, **_):
        if argv[0] != 'fake-conda': return ''
        if '--show-sources' in argv:
            return '[]' if bad_part == 'sources' else '{}'
        return '[]' if bad_part == 'effective' else json.dumps({
            'channels': {'unexpected': True} if bad_part == 'channels' else ['https://repo.example/conda']})
    monkeypatch.setattr(mirrors_worker, 'run', fake_run)
    result = service.inspect(None)
    assert result['conda']['error']
    assert isinstance(result['conda']['sources'], dict)
    assert result['pip']['installed'] and len(result['models']) == 2


def test_conda_multichannel_expands_serialized_children_without_duplicating_name():
    from mirrors_worker import conda_channel_urls
    channel = {'scheme': 'https', 'location': 'mirror.example', 'name': 'cloud/conda-forge',
               'auth': 'private', 'token': 'secret'}
    assert conda_channel_urls({'name': 'local', 'channels': [channel]}, {}) == ['https://mirror.example/cloud/conda-forge']
    assert conda_channel_urls('conda-forge', {'custom_channels': {'conda-forge': 'https://mirror.example/cloud/conda-forge'}}) == ['https://mirror.example/cloud/conda-forge']


def test_actual_probe_obeys_proxy_bypass_force_modes_and_caps_download(service, monkeypatch):
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            seen.append(self.server.route)
            data = b'x' * (512 * 1024)
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            try: self.wfile.write(data)
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError): pass
    servers = [ThreadingHTTPServer(('127.0.0.1', 0), Handler) for _ in range(2)]
    for server, route in zip(servers, ('direct', 'proxy')):
        server.route = route
        threading.Thread(target=server.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%s/weights' % servers[0].server_port
    monkeypatch.setenv('http_proxy', 'http://127.0.0.1:%s' % servers[1].server_port)
    monkeypatch.setenv('no_proxy', '127.0.0.1')
    try:
        result = service.probe({'url': url, 'sample': True})
        assert result['bytes'] == 256 * 1024 and seen[-1] == 'direct'
        service.probe({'url': url, 'mode': 'proxy'})
        assert seen[-1] == 'proxy' and os.environ['no_proxy'] == '127.0.0.1'
        monkeypatch.setenv('no_proxy', '')
        service.probe({'url': url})
        assert seen[-1] == 'proxy'
        service.probe({'url': url, 'mode': 'direct'})
        assert seen[-1] == 'direct'
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def test_ssh_rpc_uploads_worker_and_ignores_startup_noise(tmp_path):
    from test_remote_files import Client, SFTP
    from bridge import Bridge
    fs = SFTP({})
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client, bridge.remote_base = Client(fs), '/home/alice/.config/ssh-proxy-bridge'
    calls = []
    bridge.command = lambda script, **_: calls.append(script) or ('banner\nSPB_MIRRORS_JSON:{"ok":true,"data":{"a":1}}' if 'bash -ic' in script else '')
    with patch.object(Bridge, 'connected', property(lambda _: True)):
        assert RemoteMirrors(bridge, Path(__file__).parents[1]).call('inspect', python="/tmp/path with spaces/python") == {'a': 1}
    assert 'bash -ic' in calls[-1]
    assert fs.files[bridge.remote_base + '/mirrors_worker.py'].startswith(b'"""Per-user')
