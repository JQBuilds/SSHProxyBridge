import json
from pathlib import Path

import pytest

from bridge import Profile, ProfileStore, import_ssh_config, unique_imports


def test_profiles_round_trip_has_no_password_fields(tmp_path):
    store = ProfileStore(tmp_path)
    profile = Profile(host="example.org", username="alice").validate()
    store.save([profile])
    assert store.load() == [profile]
    assert "password" not in json.loads(store.path.read_text(encoding="utf-8"))[0]
    assert "secret" not in store.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("changes", [{"remote_port": 80}, {"port": 0}, {"proxy_port": 65536},
                                     {"host": ""}, {"username": "x\ny"}])
def test_invalid_settings(changes):
    p = Profile(host="example.org", username="alice")
    for name, value in changes.items(): setattr(p, name, value)
    with pytest.raises(ValueError): p.validate()


def test_import_does_not_silently_ignore_jump_host(tmp_path):
    config = tmp_path / "config"
    config.write_text("Host dev\n HostName 192.0.2.10\n User alice\n Port 2222\n"
                      "Host private\n HostName 10.0.0.1\n ProxyJump bastion\n"
                      "Host *\n ServerAliveInterval 30\n", encoding="utf-8")
    profiles, skipped = import_ssh_config(config)
    assert [(p.name, p.host, p.port) for p in profiles] == [("dev", "192.0.2.10", 2222)]
    assert skipped == ["private"]


def test_import_skips_saved_endpoint_and_aliases_without_changing_settings():
    existing = Profile(id="saved", name="custom", host="Example.org", username="alice",
                       remote_port=24567, vscode_proxy=True)
    duplicate = Profile(name="alias", host=" example.ORG ", username="alice")
    new = Profile(host="other.org", username="alice")
    alias = Profile(name="another alias", host="other.org", username="alice")
    added, duplicates = unique_imports([existing], [duplicate, new, alias])
    assert added == [new]
    assert duplicates == [duplicate, alias]
    assert existing.remote_port == 24567 and existing.vscode_proxy
    assert unique_imports([existing, new], [duplicate, new, alias])[0] == []


def test_import_keeps_different_ports_users_and_changed_hosts():
    existing = Profile(name="dev", host="example.org", username="alice")
    incoming = [Profile(name="dev", host="example.org", port=2222, username="alice"),
                Profile(name="dev", host="example.org", username="Alice"),
                Profile(name="dev", host="other.org", username="alice")]
    assert unique_imports([existing], incoming) == (incoming, [])
