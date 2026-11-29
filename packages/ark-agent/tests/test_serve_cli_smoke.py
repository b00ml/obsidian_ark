"""One real `ark serve` CLI boot, kept on a genuine OS process.

Everything else runs the production assembly in-process (`start_serve`, the same
`ServerRuntime` the CLI runs); this single smoke proves the CLI entry itself -
`python -m ark_core serve` as a real child process - boots the same surface: it listens,
answers `/v1/plugins` with the bearer token, and its stdout (which is the service log)
carries the production `plugins:` startup line.
"""

import httpx


def test_the_real_cli_child_boots_and_serves_http(start_serve_subprocess):
    server = start_serve_subprocess(toml='\n[plugins]\nenabled = ["tasks"]\n')

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=30) as http:
        response = http.get("/v1/plugins")
        assert response.status_code == 200
        assert {p["name"] for p in response.json()["plugins"]} >= {"tasks"}

    text = server.log.read_text(encoding="utf-8", errors="replace")
    assert "plugins: discovered" in text, text
