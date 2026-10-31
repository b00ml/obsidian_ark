import subprocess
import sys

import pytest
from conftest import ArkServer, _free_port, _wait_until_listening, make_vault


def hits(ark_server, **arguments) -> list[dict]:
    """Call `search` and return its hits as plain dicts; fails the test if the tool errored."""
    result = ark_server.call("search", **arguments)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def test_search_returns_path_title_snippet_and_line(ark_server):
    found = hits(ark_server, query="黑暗森林")

    assert len(found) == 1
    assert found[0]["path"] == "笔记/读书/三体.md"
    assert found[0]["title"] == "三体"
    assert found[0]["line"] == 3
    assert "黑暗森林法则" in found[0]["snippet"]


def test_search_one_and_two_character_queries_find_chinese_notes(ark_server):
    two = hits(ark_server, query="森林")
    one = hits(ark_server, query="待")

    assert [h["path"] for h in two] == ["笔记/读书/三体.md"]
    assert [h["path"] for h in one] == ["收件箱.md"]
    assert one[0]["line"] == 3


def test_search_never_returns_files_under_ark(ark_server):
    memory = ark_server.vault / "ark" / "记忆.md"
    memory.parent.mkdir()
    memory.write_text("# 记忆\n\n用户偏好：黑暗森林主题\n", encoding="utf-8")

    found = hits(ark_server, query="黑暗森林")

    assert [h["path"] for h in found] == ["笔记/读书/三体.md"]


def test_search_finds_text_added_outside_ark(ark_server):
    assert hits(ark_server, query="方舟计划")  # index is warm before the external edit
    note = ark_server.vault / "笔记/方舟计划.md"
    note.write_text(note.read_text(encoding="utf-8") + "第五行：量子纠缠实验\n", encoding="utf-8")

    found = hits(ark_server, query="量子纠缠")

    assert [(h["path"], h["line"]) for h in found] == [("笔记/方舟计划.md", 7)]


def test_search_finds_new_notes_and_forgets_deleted_ones(ark_server):
    assert hits(ark_server, query="黑暗森林")
    (ark_server.vault / "笔记/读书/三体.md").unlink()
    (ark_server.vault / "新笔记.md").write_text("# 新\n\n黑暗森林再读\n", encoding="utf-8")

    found = hits(ark_server, query="黑暗森林")

    assert [h["path"] for h in found] == ["新笔记.md"]


class RestartableServer:
    """`ark serve` on a temp vault that the test can stop and start again."""

    def __init__(self, tmp_path):
        self.vault = make_vault(tmp_path)
        port = _free_port()
        (self.vault / "ark.toml").write_text(
            f'vault = "{self.vault.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{port}"\n',
            encoding="utf-8",
        )
        self.port = port
        self.log = tmp_path / "ark-serve.log"
        self.proc = None
        self.api = ArkServer(self.vault, port, token=None)

    def start(self):
        logfile = self.log.open("ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ark_core", "serve"],
            cwd=self.vault,
            stdout=logfile,
            stderr=subprocess.STDOUT,
        )
        logfile.close()
        _wait_until_listening(self.proc, self.port, self.log)

    def stop(self):
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc = None


@pytest.fixture
def restartable(tmp_path):
    server = RestartableServer(tmp_path)
    server.start()
    try:
        yield server
    finally:
        server.stop()


def test_search_rebuilds_everything_after_the_index_is_deleted(restartable):
    assert hits(restartable.api, query="黑暗森林")
    restartable.stop()
    (restartable.vault / ".ark" / "index.db").unlink()
    restartable.start()

    assert [h["path"] for h in hits(restartable.api, query="黑暗森林")] == ["笔记/读书/三体.md"]
    assert [h["path"] for h in hits(restartable.api, query="待")] == ["收件箱.md"]
    assert [h["path"] for h in hits(restartable.api, query="里程碑")] == ["笔记/方舟计划.md"]
    assert [h["path"] for h in hits(restartable.api, query="原始素材")] == ["raw/原文.md"]


def test_index_is_built_at_startup_under_dot_ark(restartable):
    assert (restartable.vault / ".ark" / "index.db").is_file()
