import json

import fake_bilibili as fb
from fake_bilibili import CREDENTIALS

SECRETS = list(CREDENTIALS.values())
ENV_FILE = "# knowledge-base .env\nBILI_SESSDATA=file-sess-1\nBILI_JCT='file-jct-2'\nBILI_BUVID3=file-buvid-3\nOTHER=x\n"


def cookies_sent(upstream) -> set[str]:
    return {r.headers["cookie"] for r in upstream.requests if "cookie" in r.headers and r.path.startswith("/x/")}


def test_credentials_from_the_environment_are_sent_as_cookies(bili, upstream):
    bili.text("bili_transcript", url=fb.BV_CC)

    assert cookies_sent(upstream) == {"SESSDATA=sess-secret-123; bili_jct=jct-secret-456; buvid3=buvid-secret-789"}


def test_env_file_supplies_the_credentials(start_bili, upstream):
    ext = start_bili(env_file_text=ENV_FILE)

    ext.text("bili_transcript", url=fb.BV_CC)

    assert cookies_sent(upstream) == {"SESSDATA=file-sess-1; bili_jct=file-jct-2; buvid3=file-buvid-3"}


def test_with_an_env_file_the_process_environment_is_not_used(start_bili, upstream):
    ext = start_bili(env=CREDENTIALS, env_file_text="OTHER=x\n")

    result = json.loads(ext.text("bili_transcript", url=fb.BV_CC))

    assert cookies_sent(upstream) == set()
    assert any("游客" in n for n in result["notes"])


def test_env_file_is_left_untouched(start_bili, tmp_path):
    ext = start_bili(env_file_text=ENV_FILE)

    ext.text("bili_transcript", url=fb.BV_CC)

    assert (tmp_path / "vault.env").read_text(encoding="utf-8") == ENV_FILE
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file() and p.suffix != ".log") == ["vault.env"]



def test_credentials_never_appear_in_tool_results_or_the_log(bili):
    outputs = [
        bili.text("bili_meta", url=fb.BV_CC),
        bili.text("bili_transcript", url=fb.BV_CC),
        bili.text("bili_transcript", url=fb.BV_NONE),
        bili.text("bili_transcript", url=fb.BV_MISMATCH),
        bili.call("bili_meta", url=fb.BV_GONE).content[0].text,
        bili.call("bili_meta", url="https://example.com/x").content[0].text,
    ]

    for secret in SECRETS:
        assert all(secret not in out for out in outputs)
        assert secret not in bili.log_text


def test_expired_login_result_and_log_do_not_leak_the_credentials(start_bili):
    ext = start_bili(env={**CREDENTIALS, "BILI_SESSDATA": "expired-sess-secret"})

    out = ext.text("bili_transcript", url=fb.BV_AI)

    assert "expired-sess-secret" not in out + ext.log_text
    assert CREDENTIALS["BILI_JCT"] not in out + ext.log_text
