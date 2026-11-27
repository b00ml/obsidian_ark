"""Every connection needs the Bearer token, and Host / Origin must be on the allow-list."""

import subprocess
import sys

from conftest import make_vault


def test_request_with_valid_token_is_accepted(ark_server):
    assert ark_server.post() == 200


def test_request_without_token_is_rejected(ark_server):
    assert ark_server.post({"Authorization": None}) == 401


def test_request_with_wrong_token_is_rejected(ark_server):
    assert ark_server.post({"Authorization": "Bearer not-the-token"}) == 401


def test_non_bearer_authorization_is_rejected(ark_server):
    assert ark_server.post({"Authorization": f"Basic {ark_server.token}"}) == 401


def test_token_never_appears_in_the_log(ark_server):
    ark_server.post()
    ark_server.post({"Authorization": f"Bearer {ark_server.token}x"})
    ark_server.text("read", path="收件箱.md")

    assert ark_server.token not in ark_server.log.read_text(encoding="utf-8", errors="replace")


def test_serve_refuses_to_start_without_a_token(tmp_path):
    vault = make_vault(tmp_path)
    (vault / "ark.toml").write_text('vault = "."\nreadonly = ["raw/"]\n', encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "ark_core", "serve"], cwd=vault, capture_output=True, text=True, encoding="utf-8", timeout=30
    )

    assert result.returncode != 0
    assert "ark init" in result.stderr


def test_unknown_host_is_rejected_even_with_a_valid_token(ark_server):
    assert ark_server.post({"Host": "evil.example.com"}) == 421
    assert ark_server.post({"Host": f"localhost.evil.com:{ark_server.port}"}) == 421


def test_localhost_names_are_allowed_hosts(ark_server):
    assert ark_server.post({"Host": f"localhost:{ark_server.port}"}) == 200
    assert ark_server.post({"Host": "127.0.0.1"}) == 200


def test_unknown_origin_is_rejected(ark_server):
    assert ark_server.post({"Origin": "http://evil.example.com"}) == 403
    assert ark_server.post({"Origin": "http://localhost.evil.com"}) == 403


def test_obsidian_and_local_origins_are_allowed(ark_server):
    assert ark_server.post({"Origin": "app://obsidian.md"}) == 200
    assert ark_server.post({"Origin": "http://localhost:5173"}) == 200
    assert ark_server.post({"Origin": "http://127.0.0.1:8650"}) == 200


def test_hosts_added_in_ark_toml_are_allowed(start_ark):
    server = start_ark('allowed_hosts = ["ark.tailnet.ts.net"]\n')

    assert server.post({"Host": "ark.tailnet.ts.net:8650"}) == 200
    assert server.post({"Host": "ark.tailnet.ts.net", "Origin": "https://ark.tailnet.ts.net"}) == 200
    assert server.post({"Host": "other.tailnet.ts.net"}) == 421
