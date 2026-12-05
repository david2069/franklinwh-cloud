"""DEF-OPTDEVICE-HOSTNAME: the identity headers carry no host machine name.

The library sent ``platform.node()`` as ``optdevice`` on every request. A
machine name often holds the owner's name. Offline only.
"""
import platform
from unittest.mock import patch

from franklinwh_cloud.client import Client
from franklinwh_cloud.metrics import get_default_client_headers

HOST = "janes-macbook-pro.local"     # made-up host name


class _TokenFetcher:
    info = {}


def test_default_headers_have_no_host_name():
    with patch.object(platform, "node", return_value=HOST):
        h = get_default_client_headers()
    assert h["optdevice"] == "franklinwh-cloud"
    assert HOST not in " ".join(h.values())


def test_client_session_sends_no_host_name(tmp_path):
    with patch.object(platform, "node", return_value=HOST):
        c = Client(_TokenFetcher(), "99900000000000009999",
                   force_state_dir=str(tmp_path), heartbeat=False)
    assert c.session.headers["optdevice"] == "franklinwh-cloud"
    assert HOST not in " ".join(c.session.headers.values())
