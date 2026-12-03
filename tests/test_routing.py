import json

import pytest

from bridge import Profile, ProfileStore
from routing import DEFAULT_DIRECT_DOMAINS, normalize_domains


def test_old_profiles_get_routing_defaults_without_losing_fields(tmp_path):
    store = ProfileStore(tmp_path)
    store.path.write_text(json.dumps([{"id": "old", "name": "学校", "host": "server",
                                       "username": "alice", "remote_port": 17891}]), encoding="utf-8")
    profile = store.load()[0]
    assert profile.smart_routing and ".modelscope.cn" in profile.routing_domains
    assert profile.remote_port == 17891 and profile.id == "old"
    profile.direct_domains = ".modelscope.cn, mirror.example.org"
    store.save([profile.validate()])
    assert store.load()[0] == profile
    profile.smart_routing = False
    assert profile.routing_domains == ""
    assert profile.direct_domains == ".modelscope.cn,.mirror.example.org"


def test_domain_rules_normalize_and_deduplicate():
    assert normalize_domains("MODELSCOPE.CN， .modelscope.cn\nmirror.example.org 192.168.31.1 ::1") == (
        ".modelscope.cn,.mirror.example.org,192.168.31.1,::1")
    assert normalize_domains(DEFAULT_DIRECT_DOMAINS) == DEFAULT_DIRECT_DOMAINS


@pytest.mark.parametrize("text", ["*", "*.cn", "https://modelscope.cn", "mirror.cn/path",
                                  "mirror.cn:443", "$(touch x)", "a;echo", "-bad.cn", "a..cn"])
def test_invalid_rules_are_rejected(text):
    with pytest.raises(ValueError):
        normalize_domains(text)
