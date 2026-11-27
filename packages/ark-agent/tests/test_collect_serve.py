"""Collect plugin contracts exercised through the real service: submit, dedup, refusal.

The collect plugin (issue 01) persists one pending 采集条目 per normalized web-article
link under `<data_dir>/collect/`; the Markdown file is the authority, the same as tasks.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx
import yaml
from conftest import work_commits

ENTRIES = "/v1/plugins/collect/entries"
COLLECT_DIR = "Ark 工作区/collect"


def start_collect(start_serve):
    return start_serve(toml='\n[plugins]\nenabled = ["collect"]\n')


def frontmatter(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end]))


def entry_stems(server):
    """The entries on disk, by the same rule the plugin lists them under.

    `scheduler.md` is the catch-up progress note, not an entry, and `categories.md` is the
    category definitions: the plugin skips both, so a helper that globbed every `.md` would
    disagree with the very list it is being used to check.
    """
    directory = server.vault / COLLECT_DIR
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.md") if p.name not in ("scheduler.md", "categories.md"))


def commit_count(server):
    """Work snapshots, not the schedule's own progress ticks (see `work_commits`)."""
    return work_commits(server.vault)


def test_submit_persists_an_entry_that_survives_reload(start_serve, save_manifest):
    """Issue 01 record shape, under issue 02's synchronous processing: this vault has no
    article extension, so the POST lands the entry as failed with that concrete reason -
    still persisted, reload-stable and side-effect-free (no note, no fake summary)."""
    server = start_collect(start_serve)
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        plugin = next(p for p in http.get("/v1/plugins").json()["plugins"] if p["name"] == "collect")
        assert plugin["state"] == "enabled"
        assert plugin["view"] == "/v1/plugins/collect/assets/view.js"
        before = commit_count(server)
        url = "https://example.com/posts/hello.html?utm_source=rss#top"
        response = http.post(ENTRIES, json={"url": url, "title": "Hello article"})
        assert response.status_code == 200
        result = response.json()
        assert result["created"] is True
        entry = result["entry"]
        assert entry["id"].startswith("c-")
        assert entry["url"] == url  # the submitted link is kept verbatim
        assert entry["title"] == "Hello article"
        assert entry["source"] == "article"
        assert entry["status"] == "failed"  # processed synchronously; no extension to fetch with
        assert "文章采集扩展未启用" in entry["error"]
        assert entry["note_path"] is None and entry["summary"] is None  # no fake summary
        assert entry["path"] == f"{COLLECT_DIR}/{entry['id']}.md"  # vault-relative, data_dir owned by the service
        assert datetime.fromisoformat(entry["created_at"]).utcoffset() is not None

        # the vault file is the authority: frontmatter mirrors the response, body empty
        note = (server.vault / COLLECT_DIR / f"{entry['id']}.md").read_text(encoding="utf-8")
        props = frontmatter(note)
        assert props["id"] == entry["id"] and props["url"] == url and props["title"] == "Hello article"
        assert props["source"] == "article" and props["status"] == "failed"
        assert props["error"] == entry["error"] and props["note_path"] is None
        assert props["created_at"] == entry["created_at"]
        assert note.split("---", 2)[2].strip() == ""

        listed = http.get(ENTRIES).json()
        assert [item["id"] for item in listed["entries"]] == [entry["id"]]
        assert listed["problems"] == []
        created_commit_delta = commit_count(server) - before
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        again = http.get(ENTRIES).json()
        assert [item["id"] for item in again["entries"]] == [entry["id"]]
        assert again["entries"][0]["status"] == "failed"
        assert again["entries"][0]["error"] == entry["error"]
        assert again["entries"][0]["url"] == url
        assert again["entries"][0]["path"] == entry["path"]
    assert entry_stems(server) == [entry["id"]]
    observations = {
        "catalog_view": plugin["view"], "created": result["created"], "status": entry["status"],
        "source": entry["source"], "url_kept_verbatim": entry["url"] == url,
        "no_fake_summary": entry["note_path"] is None and entry["summary"] is None,
        "file_matches_response": props["id"] == entry["id"],
        "list_is_the_one_entry": [item["id"] for item in listed["entries"]] == [entry["id"]],
        "problems": listed["problems"],
        "commit_delta_one_create": created_commit_delta,
        "reloaded_ids": [item["id"] for item in again["entries"]] == [entry["id"]],
        "reloaded_status": again["entries"][0]["status"],
        "files_after_reload": entry_stems(server),
    }
    assert save_manifest({key: value for key, value in observations.items()
                          if key not in ("list_is_the_one_entry", "problems")}) == {
        "catalog_view": "/v1/plugins/collect/assets/view.js", "created": True, "status": "failed",
        "source": "article", "url_kept_verbatim": True, "no_fake_summary": True,
        "file_matches_response": True, "commit_delta_one_create": 1, "reloaded_ids": True,
        "reloaded_status": "failed", "files_after_reload": None,  # replaced below: the id is generated
    } | {"files_after_reload": [entry["id"]]}
    assert observations["list_is_the_one_entry"] is True and observations["problems"] == []


def test_only_tracking_parameters_and_fragments_are_ignored_for_identity(start_serve, save_manifest):
    server = start_collect(start_serve)
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        first = http.post(ENTRIES, json={
            "url": "https://example.com/posts/hello?utm_source=rss&utm_medium=web&fbclid=AbC#section-2"}).json()
        assert first["created"] is True
        assert first["entry"]["url"] == \
            "https://example.com/posts/hello?utm_source=rss&utm_medium=web&fbclid=AbC#section-2"  # verbatim

        # tracking parameters in any order, a dropped fragment and an uppercase host
        # all hit the same record; the repeat creates nothing
        repeat = http.post(ENTRIES, json={
            "url": "HTTPS://EXAMPLE.com/posts/hello?fbclid=AbC&utm_campaign=x&utm_medium=web&utm_source=rss"}).json()
        dedup_same_id = repeat["created"] is False and repeat["entry"]["id"] == first["entry"]["id"]
        dedup_same_path = repeat["entry"]["path"] == first["entry"]["path"]

        # a parameter that can identify another article keeps the records apart
        page_two = http.post(ENTRIES, json={"url": "https://example.com/posts/hello?page=2"}).json()
        identity_separates = page_two["created"] is True and page_two["entry"]["id"] != first["entry"]["id"]

        # parameter order alone is not an identity difference
        listing = http.post(ENTRIES, json={"url": "https://example.com/list?a=1&page=2"}).json()
        reordered = http.post(ENTRIES, json={"url": "https://example.com/list?page=2&a=1"}).json()
        order_insensitive = reordered["created"] is False and reordered["entry"]["id"] == listing["entry"]["id"]

        entries = http.get(ENTRIES).json()["entries"]
        assert sorted(entry["id"] for entry in entries) == \
            sorted({first["entry"]["id"], page_two["entry"]["id"], listing["entry"]["id"]})
    assert entry_stems(server) == sorted({first["entry"]["id"], page_two["entry"]["id"], listing["entry"]["id"]})
    assert save_manifest({
        "dedup_hit_same_id": dedup_same_id, "dedup_hit_same_path": dedup_same_path,
        "identity_param_separates": identity_separates, "param_order_insensitive": order_insensitive,
        "verbatim_url_kept": first["entry"]["url"],
        "entry_count": len(entries),
        "file_count": len(entry_stems(server)),
    }) == {
        "dedup_hit_same_id": True, "dedup_hit_same_path": True,
        "identity_param_separates": True, "param_order_insensitive": True,
        "verbatim_url_kept": "https://example.com/posts/hello?utm_source=rss&utm_medium=web&fbclid=AbC#section-2",
        "entry_count": 3, "file_count": 3,
    }


def test_concurrent_submissions_of_one_source_create_exactly_one_record(start_serve, save_manifest):
    server = start_collect(start_serve)

    def submit(link):
        with httpx.Client(base_url=server.base, headers=server.headers) as client:
            return client.post(ENTRIES, json={"url": link}).json()

    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        first = http.post(ENTRIES, json={"url": "https://example.com/known/article"}).json()
        assert first["created"] is True
        commits_after_first = commit_count(server)

        # two concurrent duplicates of the known source: both locate the record, nothing new
        with ThreadPoolExecutor(max_workers=2) as pool:
            repeats = list(pool.map(submit, [
                "https://example.com/known/article?utm_source=mail#top",
                "https://example.com/known/article?utm_source=chat"]))

        # a true creation race on a brand-new source: exactly one submission creates
        with ThreadPoolExecutor(max_workers=2) as pool:
            race = list(pool.map(submit, [
                "https://example.com/race/article?utm_source=a",
                "https://example.com/race/article?utm_source=b"]))
        assert [result.get("error") for result in race] == [None, None]
        race_ids = {result["entry"]["id"] for result in race}

        listed = http.get(ENTRIES).json()
        problems = listed["problems"]
    repeats_ok = all(result["created"] is False and result["entry"]["id"] == first["entry"]["id"]
                     for result in repeats)
    assert repeats_ok
    assert sorted(result["created"] for result in race) == [False, True]
    assert len(race_ids) == 1
    assert entry_stems(server) == sorted([first["entry"]["id"], race_ids.pop()])
    assert commit_count(server) - commits_after_first == 1  # the race's one creation; duplicates wrote nothing
    assert problems == []
    assert save_manifest({
        "repeats_located_original": repeats_ok,
        "race_created_flags": sorted(result["created"] for result in race),
        "one_file_per_source": True, "commit_delta_of_races": 1, "problems": problems,
    }) == {
        "repeats_located_original": True, "race_created_flags": [False, True],
        "one_file_per_source": True, "commit_delta_of_races": 1, "problems": [],
    }


def test_unsupported_links_and_bad_input_are_refused_without_side_effects(start_serve, save_manifest):
    server = start_collect(start_serve)
    with httpx.Client(base_url=server.base, headers=server.headers) as http:
        kept = http.post(ENTRIES, json={"url": "https://example.com/kept/article"}).json()["entry"]
        commits_before = commit_count(server)
        # bili links are accepted input since issue 03 (they route to the bili pipeline and
        # are covered by test_collect_bili_serve.py); what stays here are genuinely
        # unusable links and bodies, refused before anything is written
        bad_links = {
            "not_a_link": "not a link",
            "wrong_scheme": "ftp://example.com/file.txt",
            "empty": "",
        }
        refusals = {}
        for name, link in bad_links.items():
            response = http.post(ENTRIES, json={"url": link})
            refusals[name] = [response.status_code, response.json().get("error")]
        blank_title = http.post(ENTRIES, json={"url": "https://example.com/ok", "title": "   "}).json()
        missing_url = http.post(ENTRIES, json={"title": "no link"}).json()
        bodyless = http.post(ENTRIES, content=b"not json",
                             headers={"Content-Type": "application/json"}).json()
        nonobject = http.post(ENTRIES, json=["a"]).json()
        listed = http.get(ENTRIES).json()
        commit_delta = commit_count(server) - commits_before
    link_message = "url must be a nonempty http(s) web link"
    assert refusals["not_a_link"] == [400, link_message]
    assert refusals["wrong_scheme"] == [400, link_message]
    assert refusals["empty"] == [400, link_message]
    assert blank_title["error"] == "title must be nonempty text or null"
    assert missing_url["error"] == link_message
    assert bodyless["error"] == "request body must be JSON"
    assert nonobject["error"] == "request body must be a JSON object"
    assert [entry["id"] for entry in listed["entries"]] == [kept["id"]]  # existing records unchanged
    assert listed["problems"] == []
    assert entry_stems(server) == [kept["id"]]  # no extra files, no half-written notes
    assert commit_delta == 0  # refusals leave no snapshots behind
    assert save_manifest({
        "refusal_codes": {name: code for name, (code, _) in refusals.items()},
        "existing_records_unchanged": True, "files_after_refusals": entry_stems(server),
        "commit_delta_of_refusals": commit_delta,
    }) == {
        "refusal_codes": {name: 400 for name in bad_links},
        "existing_records_unchanged": True, "files_after_refusals": [kept["id"]],
        "commit_delta_of_refusals": 0,
    }
