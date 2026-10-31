def test_read_returns_whole_note(ark_server):
    text = ark_server.text("read", path="笔记/方舟计划.md")

    assert text == (ark_server.vault / "笔记/方舟计划.md").read_text(encoding="utf-8")
