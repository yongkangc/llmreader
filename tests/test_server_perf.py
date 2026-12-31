import re
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from fastapi.testclient import TestClient

import server
from reader3 import Book, BookMetadata, ChapterContent, TOCEntry, save_to_pickle


def make_book(folder: Path, sections, toc=None, images=None) -> None:
    spine = [
        ChapterContent(id=f"c{i}", href=f"ch{i}.html", title=f"Section {i + 1}",
                       content=f"<p>{text}</p>", text=text, order=i)
        for i, text in enumerate(sections)
    ]
    book = Book(
        metadata=BookMetadata(title="Test Book", language="en", authors=["A"]),
        spine=spine,
        toc=toc or [],
        images=images or {},
        source_file="t.epub",
        processed_at="2026-01-01T00:00:00",
    )
    folder.mkdir(parents=True, exist_ok=True)
    save_to_pickle(book, str(folder))


@pytest.fixture
def library(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "BOOKS_DIR", tmp_path.as_posix())
    monkeypatch.setattr(server, "HIGHLIGHTS_FILE", str(tmp_path / "highlights.json"))
    monkeypatch.setattr(server, "PROGRESS_FILE", str(tmp_path / "progress.json"))
    server.load_book_cached.cache_clear()
    server._BOOK_DERIVED.clear()
    client = TestClient(server.app)
    client.cookies.set(server.COOKIE_NAME, server.create_auth_cookie())
    yield client, tmp_path
    server.load_book_cached.cache_clear()
    server._BOOK_DERIVED.clear()


def test_progress_is_weighted_by_section_length(library):
    client, tmp = library
    make_book(tmp / "w_data", ["short " * 50, "long " * 5000])
    resp = client.put("/api/books/w_data/progress",
                      json={"chapter_index": 1, "scroll_percent": 0, "total_chapters": 2})
    # The short first section is ~1% of the text, not 50%.
    assert resp.json()["percent_complete"] < 5


@pytest.mark.parametrize("payload", [
    {"chapter_index": "x", "scroll_percent": 0, "total_chapters": 1},
    {"chapter_index": 0, "scroll_percent": 0, "total_chapters": "nope"},
    [1, 2, 3],
])
def test_progress_rejects_bad_input_with_400(library, payload):
    client, _ = library
    assert client.put("/api/books/x_data/progress", json=payload).status_code == 400


def test_progress_zero_total_chapters_does_not_crash(library):
    client, _ = library
    resp = client.put("/api/books/x_data/progress",
                      json={"chapter_index": 0, "scroll_percent": 0.5, "total_chapters": 0})
    assert resp.status_code == 200


def test_toc_titles_replace_section_placeholders(library):
    client, tmp = library
    toc = [TOCEntry(title="The Real Name", href="ch1.html", file_href="ch1.html", anchor="")]
    make_book(tmp / "t_data", ["alpha needle", "beta needle"], toc=toc)
    results = client.get("/api/books/t_data/search?q=needle").json()["results"]
    titles = {r["chapter_index"]: r["chapter_title"] for r in results}
    assert titles == {0: "Section 1", 1: "The Real Name"}


def test_search_caps_snippets_but_keeps_counts(library, monkeypatch):
    client, tmp = library
    monkeypatch.setattr(server, "MAX_SEARCH_SNIPPETS", 5)
    make_book(tmp / "s_data", ["the " * 20])
    data = client.get("/api/books/s_data/search?q=the").json()
    assert data["total"] == 20
    assert data["truncated"] is True
    assert len(data["results"][0]["matches"]) == 5


def test_export_for_book_without_highlights_is_empty(library):
    client, tmp = library
    (tmp / "highlights.json").write_text(json.dumps({"other_data": {"highlights": [{"id": "1", "text": "zebra quote"}]}}))
    resp = client.get("/api/highlights/export/markdown?book_id=missing_data")
    assert "No highlights yet" in resp.text
    assert "zebra" not in resp.text


def test_highlight_cache_sees_external_writes_and_returns_copies(library):
    _, tmp = library
    path = tmp / "highlights.json"
    path.write_text(json.dumps({"a": {"highlights": []}}))
    first = server.load_highlights()
    first["a"]["highlights"].append({"id": "mutated"})
    assert server.load_highlights() == {"a": {"highlights": []}}  # caller mutations don't leak

    path.write_text(json.dumps({"b": {"highlights": []}}))
    os.utime(path, ns=(1, 2_000_000_000_000_000_000))
    assert server.load_highlights() == {"b": {"highlights": []}}


def test_saved_highlights_are_served_without_reparsing(library, monkeypatch):
    server.save_highlights({"a": {"highlights": [{"id": "1", "chapter_index": 0}]}})
    monkeypatch.setattr(server.json, "load", lambda _: pytest.fail("re-read our own write"))
    assert server.load_highlights()["a"]["highlights"][0]["id"] == "1"
    assert server.read_book_highlights("a")[0]["id"] == "1"


def test_failed_highlight_save_keeps_serving_what_is_on_disk(library, monkeypatch):
    before = {"a": {"highlights": [{"id": "1"}]}}
    server.save_highlights(before)

    def fail(*_):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(server.os, "replace", fail)
        with pytest.raises(server.HTTPException):
            server.save_highlights({})
    assert server.load_highlights() == before


def test_book_highlights_can_be_limited_to_a_chapter(library):
    client, _ = library
    server.save_highlights({"b": {"highlights": [
        {"id": "1", "chapter_index": 0}, {"id": "2", "chapter_index": 1, "tags": [" X "]}, {"id": "3"},
    ]}})

    def ids(query=""):
        response = client.get(f"/api/books/b/highlights{query}")
        return [h["id"] for h in response.json()["highlights"]]

    assert ids() == ["1", "2", "3"]
    assert ids("?chapter_index=1") == ["2"]
    assert ids("?chapter_index=9") == []
    only = client.get("/api/books/b/highlights?chapter_index=1").json()["highlights"][0]
    assert (only["note"], only["tags"]) == ("", ["x"])

    client.put("/api/highlights/2", json={"note": "edited"})
    assert client.get("/api/books/b/highlights?chapter_index=1").json()["highlights"][0]["note"] == "edited"


def test_saving_progress_preserves_other_books_records(library):
    client, tmp = library
    make_book(tmp / "s_data", ["one"])
    others = {"a": [1], "b": None, "c": "x", "d": 5, "e": {"chapter_index": 2, "extra": True}}
    progress_file = Path(server.PROGRESS_FILE)
    progress_file.write_text(json.dumps(others))
    payload = {"chapter_index": 0, "scroll_percent": 0.5, "total_chapters": 1}
    assert client.get("/read/s_data/0").status_code == 200
    assert client.put("/api/books/s_data/progress", json=payload).status_code == 200
    assert client.put("/api/books/s_data/completed", json={"completed": True}).status_code == 200
    stored = json.loads(progress_file.read_text())
    assert stored.pop("s_data")["scroll_percent"] == 0.5
    assert stored == others


@pytest.mark.parametrize("stored, chapters", [
    (False, []), (True, []), ("0", []), (None, []), ([0], []), (0, [0]), (1, [1]), (1.0, [1]),
])
def test_only_numbers_are_chapter_indices(library, stored, chapters):
    # As compared in the browser before: false is not 0.
    client, tmp = library
    make_book(tmp / "i_data", ["one", "two"])
    created = client.post("/api/books/i_data/highlights", json={"text": "one", "chapter_index": stored, "note": "n"})
    assert created.status_code == 200
    listed = [i for i in range(2) if client.get(f"/api/books/i_data/highlights?chapter_index={i}").json()["highlights"]]
    assert listed == [i for i in range(2) if page_has_notes(client, f"/read/i_data/{i}")] == chapters
    assert len(client.get("/api/books/i_data/highlights").json()["highlights"]) == 1


def page_has_notes(client, url):
    page = client.get(url)
    assert page.status_code == 200
    return json.loads(re.search(r"^ *hasNotes: (.*),$", page.text, re.M).group(1))


def test_reader_page_tells_whether_its_chapter_has_notes(library):
    client, tmp = library
    make_book(tmp / "n_data", ["one", "two"])
    server.save_highlights({"n_data": {"highlights": [
        {"id": "1", "chapter_index": 0, "note": " \n"}, {"id": "2", "chapter_index": 1, "note": "secret"},
    ]}})
    assert [page_has_notes(client, f"/read/n_data/{i}") for i in range(2)] == [False, True]
    # Not the notes themselves, which may be outdated once the page is used.
    assert "secret" not in client.get("/read/n_data/1").text


@pytest.mark.parametrize("entry, ids", [
    ({"highlights": [None, 5, "x", [], {"id": "1", "chapter_index": 0}]}, ["1"]),
    ({"highlights": None}, []), ({"highlights": 5}, []), ({}, []), (None, []), ([], []),
])
def test_damaged_highlight_records_are_skipped(library, entry, ids):
    client, tmp = library
    make_book(tmp / "d_data", ["one"])
    server.save_highlights({"d_data": entry})
    assert page_has_notes(client, "/read/d_data/0") is False
    assert [h["id"] for h in client.get("/api/books/d_data/highlights").json()["highlights"]] == ids


@pytest.mark.parametrize("stored, text", [
    (123, "123"), (1.5, "1.5"), (None, ""), (True, ""), (["a"], ""), ({"a": 1}, ""), ("mine", "mine"),
])
def test_malformed_notes_already_stored_stay_readable(library, stored, text):
    client, tmp = library
    make_book(tmp / "m_data", ["one"])
    server.save_highlights({"m_data": {"highlights": [{"id": "1", "chapter_index": 0, "text": "one", "note": stored}]}})
    assert page_has_notes(client, "/read/m_data/0") is bool(text)
    assert client.get("/api/books/m_data/highlights").json()["highlights"][0]["note"] == text
    assert (f"Note: {text}\n" in server.export_to_obsidian_markdown()) is bool(text)


def test_sized_images_are_lazy_loaded_unsized_are_not():
    html = '<img src="a" width="1" height="2"><img src="b"><img loading="eager" width="1" height="1" src="c">'
    out = server.lazy_load_sized_images(html)
    assert out.count('loading="lazy"') == 1
    assert '<img src="b">' in out


@pytest.mark.parametrize("stored", ["[]", "null", "{"])
def test_a_damaged_progress_file_does_not_stop_chapters(library, stored):
    client, tmp = library
    make_book(tmp / "p_data", ["one"])
    (tmp / "progress.json").write_text(stored)
    assert client.get("/read/p_data/0").status_code == 200


def test_versioned_static_files_are_cached_for_good_others_are_not(library):
    client, _ = library
    current = client.get(f"/static/sw.js?v={server.templates.env.globals['asset_version']}")
    assert "immutable" in current.headers["Cache-Control"]
    for url in ("/static/sw.js", "/static/sw.js?v=old", "/sw.js"):
        assert "immutable" not in client.get(url).headers.get("Cache-Control", "")
    missing = client.get(f"/static/none.js?v={server.templates.env.globals['asset_version']}")
    assert missing.status_code == 404 and "Cache-Control" not in missing.headers


@pytest.mark.parametrize("saved, chapter, headers, placed", [
    ({"chapter_index": 1, "scroll_percent": 0.4}, 1, {}, 0.4),
    ({"chapter_index": 1, "scroll_percent": 0.4}, 1, {"X-Reader-Prefetch": "open"}, 0.4),
    ({"chapter_index": 1, "scroll_percent": 0.4}, 1, {"X-Reader-Prefetch": "turn"}, None),
    ({"chapter_index": 1, "scroll_percent": 0.4}, 0, {}, None),
    ({"chapter_index": 1, "scroll_percent": 0.005}, 1, {}, None),
    ({"chapter_index": 1, "scroll_percent": "0.4"}, 1, {}, None),
    ({"chapter_index": 1, "scroll_percent": float("nan")}, 1, {}, None),
    ({"chapter_index": 1, "scroll_percent": True}, 1, {}, None),
    ({"chapter_index": 1}, 1, {}, None),
    ("damaged", 1, {}, None),
])
def test_chapter_opens_at_the_saved_place(library, saved, chapter, headers, placed):
    client, tmp = library
    make_book(tmp / "p_data", ["one", "two"])
    server.save_progress({"p_data": saved})
    page = client.get(f"/read/p_data/{chapter}", headers=headers).text
    assert f"saved = {json.dumps(placed)};" in page
    assert ('class="placing"' in page) is (placed is not None)


def test_out_of_range_chapter_redirects_to_last(library):
    client, tmp = library
    make_book(tmp / "r_data", ["one", "two"])
    resp = client.get("/read/r_data/9", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("/read/r_data/1")


def test_api_docs_are_disabled(library):
    client, _ = library
    for path in ["/docs", "/redoc", "/openapi.json"]:
        assert client.get(path).status_code == 404
