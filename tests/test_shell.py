import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def shell(tmp_path):
    candidates = [Path("D:/Program Files/Git/bin/bash.exe"), Path("C:/Program Files/Git/bin/bash.exe")]
    bash = next((str(p) for p in candidates if p.is_file()), None)
    if bash is None and os.name != "nt": bash = shutil.which("bash")
    if not bash: pytest.skip("A Bash installation is required")
    base = tmp_path / ".config" / "ssh-proxy-bridge"
    base.mkdir(parents=True)
    for source, target in (("remote_hook.sh", "proxy.sh"), ("remote_control.sh", "control.sh")):
        (base / target).write_bytes((ROOT / source).read_bytes())
    env = os.environ.copy()
    for key in list(env):
        if key.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            del env[key]
    env["HOME"] = str(tmp_path)
    def run(script, interactive=False, check=True):
        result = subprocess.run([bash, "--noprofile", "--norc", *( ["-i"] if interactive else []), "-c", script],
                                env=env, text=True, capture_output=True, timeout=10)
        if check:
            assert result.returncode == 0, result.stdout + "\n" + result.stderr
        return result
    return run, base


def test_enable_disable_restores_original_and_unset_vars(shell):
    run, _ = shell
    result = run('''
export http_proxy='http://original.local:8080'
export NO_PROXY='corp.internal'
sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 17890
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
[[ $http_proxy == http://127.0.0.1:17890 ]] || exit 10
[[ $NO_PROXY == localhost,127.0.0.1,::1,corp.internal ]] || exit 11
sh "$HOME/.config/ssh-proxy-bridge/control.sh" off owner1
_spb_sync
[[ $http_proxy == http://original.local:8080 ]] || exit 12
[[ ! ${https_proxy+x} ]] || exit 13
[[ $NO_PROXY == corp.internal ]] || exit 14
''')
    assert not result.stderr


def test_expired_lease_and_manual_override(shell):
    run, _ = shell
    run('''
sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 17890
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
http_proxy=http://manual:9000
printf 'owner1 17890 1\\n' > "$HOME/.config/ssh-proxy-bridge/state"
_spb_sync
[[ $http_proxy == http://manual:9000 ]] || exit 1
[[ ! ${https_proxy+x} ]] || exit 2
''')


def test_scalar_prompt_hook_is_idempotent_and_preserves_status(shell):
    run, _ = shell
    run('''
PROMPT_COMMAND='echo user-prompt'
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
[[ $PROMPT_COMMAND == '_spb_prompt;echo user-prompt' ]] || exit 1
(exit 7); _spb_prompt; result=$?
[[ $result == 7 ]] || exit 2
''', interactive=True)


def test_array_prompt_hook_preserves_existing_commands(shell):
    run, _ = shell
    run('''
PROMPT_COMMAND=('echo one' 'echo two')
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
[[ ${#PROMPT_COMMAND[@]} == 3 ]] || exit 1
[[ ${PROMPT_COMMAND[0]} == _spb_prompt ]] || exit 2
[[ ${PROMPT_COMMAND[1]} == 'echo one' ]] || exit 3
''', interactive=True)


def test_lease_owner_and_forced_recovery(shell):
    run, base = shell
    run('sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 17890 "" 41235')
    assert (base / 'tunnel').is_file()
    assert '41235' in (base / 'tunnel').read_text(encoding='utf-8')
    busy = run('sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner2 17891', check=False)
    assert busy.returncode == 4
    run('sh "$HOME/.config/ssh-proxy-bridge/control.sh" off owner2; test -f "$HOME/.config/ssh-proxy-bridge/state"')
    run('sh "$HOME/.config/ssh-proxy-bridge/control.sh" off force; test ! -f "$HOME/.config/ssh-proxy-bridge/state" && test ! -f "$HOME/.config/ssh-proxy-bridge/tunnel"')
    assert run('sh "$HOME/.config/ssh-proxy-bridge/control.sh" refresh owner1 17890', check=False).returncode == 5


def test_values_are_not_evaluated_as_shell_code(shell):
    run, _ = shell
    run('''
export http_proxy='$(touch "$HOME/INJECTION")'
sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 17890
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
sh "$HOME/.config/ssh-proxy-bridge/control.sh" off owner1
_spb_sync
[[ $http_proxy == '$(touch "$HOME/INJECTION")' ]] || exit 1
[[ ! -f "$HOME/INJECTION" ]] || exit 2
''')


def test_routing_merges_both_cases_refreshes_and_restores(shell):
    run, _ = shell
    run('''
export no_proxy=lower.internal NO_PROXY=upper.internal
sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 17890 '.modelscope.cn,.hf-mirror.com'
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
expected='localhost,127.0.0.1,::1,.modelscope.cn,.hf-mirror.com,lower.internal,upper.internal'
[[ $no_proxy == "$expected" && $NO_PROXY == "$expected" ]] || exit 10
_spb_sync
[[ $no_proxy == "$expected" ]] || exit 11
sh "$HOME/.config/ssh-proxy-bridge/control.sh" refresh owner1 17890 '.mirror.example.org'
_spb_sync
[[ $no_proxy == 'localhost,127.0.0.1,::1,.mirror.example.org,lower.internal,upper.internal' ]] || exit 12
sh "$HOME/.config/ssh-proxy-bridge/control.sh" off owner1
_spb_sync
[[ $no_proxy == lower.internal && $NO_PROXY == upper.internal ]] || exit 13
''')


def test_expiry_preserves_manual_no_proxy_change(shell):
    run, _ = shell
    run('''
sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 17890 '.modelscope.cn'
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
export no_proxy=manual.internal
printf 'owner1 17890 1 .modelscope.cn\\n' > "$HOME/.config/ssh-proxy-bridge/state"
_spb_sync
[[ $no_proxy == manual.internal && ! ${NO_PROXY+x} ]] || exit 10
''')


def test_actual_curl_uses_direct_proxy_and_redirect_routes(shell):
    run, _ = shell
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            route = self.server.route
            seen.append((route, self.path))
            if route == 'direct' and self.path == '/redirect':
                self.send_response(302)
                self.send_header('Location', 'http://github.test/weights')
                self.end_headers()
                return
            body = route.encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_CONNECT(self):
            seen.append(('connect', self.path))
            self.send_error(502)
    servers = [ThreadingHTTPServer(('127.0.0.1', 0), Handler) for _ in range(2)]
    origin, proxy = servers
    for server, route in zip(servers, ('direct', 'proxy')):
        server.route = route
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = origin.server_port
        result = run(f'''
command -v curl >/dev/null || exit 77
sh "$HOME/.config/ssh-proxy-bridge/control.sh" on owner1 {proxy.server_port} '.modelscope.cn'
source "$HOME/.config/ssh-proxy-bridge/proxy.sh"
curl -q -fsS --max-time 5 --resolve modelscope.cn:{port}:127.0.0.1 http://modelscope.cn:{port}/
printf '\\n'
curl -q -fsS --max-time 5 --resolve cdn.modelscope.cn:{port}:127.0.0.1 http://cdn.modelscope.cn:{port}/
printf '\\n'
curl -q -fsS --max-time 5 http://modelscope.cn.example.org/weights
printf '\\n'
curl -q -fsSL --max-time 5 --resolve modelscope.cn:{port}:127.0.0.1 http://modelscope.cn:{port}/redirect
printf '\\n'
curl -q -sS --max-time 5 https://github.test/ >/dev/null 2>&1
test $? -ne 0
''', check=False)
        if result.returncode == 77:
            pytest.skip('curl is required for real HTTP routing checks')
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == ['direct', 'direct', 'proxy', 'proxy']
        assert ('connect', 'github.test:443') in seen
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
