import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf
import pytest
from ebooklib import epub
from fastapi.testclient import TestClient

import covers
import server
from reader3 import Book, BookMetadata, ChapterContent, process_epub, process_pdf, save_to_pickle


def picture(width=600, height=900) -> pymupdf.Pixmap:
    page = pymupdf.open().new_page(width=width, height=height)
    page.draw_rect(page.rect, fill=(0.8, 0.2, 0.2))
    page.insert_text((60, 200), "COVER", fontsize=60)
    return page.get_pixmap()


def make_book(title="A Book", authors=(), text="", content="", images=None, identifiers=(), source="b.epub") -> Book:
    chapter = ChapterContent(id="c", href="c.html", title="c", content=content, text=text, order=0)
    metadata = BookMetadata(title=title, language="en", authors=list(authors), identifiers=list(identifiers))
    return Book(metadata=metadata, spine=[chapter], toc=[], images=images or {}, source_file=source, processed_at="")


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "BOOKS_DIR", tmp_path.as_posix())
    monkeypatch.setattr(server, "PROGRESS_FILE", str(tmp_path / "progress.json"))
    server.load_book_cached.cache_clear()
    client = TestClient(server.app)
    client.cookies.set(server.COOKIE_NAME, server.create_auth_cookie())
    yield client
    server.load_book_cached.cache_clear()


def write_epub(path: Path, with_cover=True, cover_name="front.png") -> Path:
    book = epub.EpubBook()
    book.set_title("Test")
    if with_cover:
        book.set_cover(f"img/{cover_name}", picture().tobytes("png"))
    chapter = epub.EpubHtml(title="One", file_name="one.xhtml")
    chapter.content = "<h1>One</h1><p>hello</p>"
    book.add_item(chapter)
    book.toc = [epub.Link("one.xhtml", "One", "one")]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = [chapter]
    epub.write_epub(str(path), book)
    return path


def test_epub_import_keeps_declared_cover(tmp_path):
    out = tmp_path / "t_data"
    book = process_epub(str(write_epub(tmp_path / "t.epub")), str(out))
    assert pymupdf.Pixmap(str(out / "cover.jpg")).width == covers.COVER_WIDTH
    # The cover is also extracted, so a cover page that shows it isn't broken.
    assert (out / book.images["front.png"]).exists()


def test_epub2_cover_metadata_is_used():
    book = epub.EpubBook()
    image = epub.EpubItem(uid="pic", file_name="front.png", media_type="image/png", content=b"data")
    book.add_item(image)
    book.metadata["http://www.idpf.org/2007/opf"] = {"meta": [(None, {"name": "cover", "content": "pic"})]}
    assert covers.declared_epub_cover(book) == b"data"


def test_extreme_pdf_pages_are_not_rendered(tmp_path):
    for width, height in ((20, 14400), (14400, 14400)):
        doc = pymupdf.open()
        doc.new_page(width=width, height=height).draw_rect((0, 0, width, height), fill=(0.1, 0.3, 0.6))
        doc.save(tmp_path / "p.pdf")
        pix = covers._pdf_cover(str(tmp_path / "p.pdf"))
        assert pix is None or pix.width * pix.height <= covers.MAX_RENDER_PIXELS * 1.01


def test_image_bombs_are_rejected_before_decoding(monkeypatch, tmp_path):
    data = picture().tobytes("png")
    monkeypatch.setattr(covers, "MAX_IMAGE_PIXELS", 1000)
    assert not covers.save_cover(data, str(tmp_path))


def test_pdf_import_uses_first_page_but_not_a_blank_title_page(tmp_path):
    for name, is_cover in (("good", True), ("plain", False)):
        doc = pymupdf.open()
        page = doc.new_page()
        if is_cover:
            page.draw_rect(page.rect, fill=(0.1, 0.3, 0.6))
        page.insert_text((60, 200), "Title", fontsize=40)
        doc.new_page().insert_text((60, 200), "body")
        doc.save(tmp_path / f"{name}.pdf")
        process_pdf(str(tmp_path / f"{name}.pdf"), str(tmp_path / f"{name}_data"))
        assert (tmp_path / f"{name}_data" / "cover.jpg").exists() is is_cover


@pytest.mark.parametrize("book", [
    make_book(images={"x/calibre_cover.png": "images/calibre_cover.png"}),
    make_book(images={"a.png": "images/a.png"}, content='<img src="images/a.png">'),
    make_book(images={"9781118282809.png": "images/9781118282809.png"}, identifiers=["URN:9781118282809"]),
])
def test_cover_found_among_extracted_images(tmp_path, book):
    (tmp_path / "images").mkdir()
    picture().save(str(tmp_path / next(iter(book.images.values()))))
    assert covers.ensure_local_cover(str(tmp_path), book)


def test_small_or_ordinary_images_are_not_covers(tmp_path):
    (tmp_path / "images").mkdir()
    picture(100, 40).save(str(tmp_path / "images" / "logo.png"))
    picture().save(str(tmp_path / "images" / "chart.png"))
    book = make_book(images={"logo.png": "images/logo.png", "chart.png": "images/chart.png"},
                     content='<img src="images/logo.png">')
    assert not covers.ensure_local_cover(str(tmp_path), book)


def test_isbns_come_from_metadata_then_text_and_are_validated():
    book = make_book(identifiers=["urn:isbn:9781119574200", "urn:uuid:273fd756-62f2-4858-8d67-99e08f24bba9"],
                     text="ISBN 978-0-470-13844-1 (cloth) ISBN 978-0-470-13844-9")
    assert covers.find_isbns(book) == ["9781119574200", "9780470138441"]


@pytest.mark.parametrize("text", ["ISBN-13: 978-0-470-13844-1", "ISBN 13 (pbk): 9780470138441", "ISBN 978 0 470 13844 1"])
def test_isbn_labels(text):
    assert covers.find_isbns(make_book(text=text)) == ["9780470138441"]


def test_one_failing_source_does_not_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setenv("LLMREADER_COVER_LOOKUP", "1")

    def fetch(url):
        if "apple" in url:
            raise OSError("rate limited")
        return picture().tobytes("png")

    monkeypatch.setattr(covers, "_fetch", fetch)
    assert covers.ensure_online_cover(str(tmp_path), make_book(identifiers=["9780470138441"]))


def test_startup_backfill_fills_existing_books(client, tmp_path):
    folder = tmp_path / "old_data"
    book = process_epub(str(write_epub(tmp_path / "old.epub", cover_name="cover.png")), str(folder))
    save_to_pickle(book, str(folder))
    (folder / "cover.jpg").unlink()
    server.fill_missing_covers()
    assert server.get_cover_url("old_data")


@pytest.mark.parametrize("title,author,found_title,found_author,expected", [
    ("Breakneck", "Dan Wang", "Breakneck: China's Quest", "Dan Wang", True),
    ("Pragmatic Programmer, The", "David Thomas", "The Pragmatic Programmer", "David Thomas", True),
    ("Breakneck", "Dan Wang", "Summary of Breakneck", "Dan Wang", False),
    ("Breakneck", "Dan Wang", "Breakneck", "Marc Cameron", False),
    ("How Countries Go Broke Ray Dalio", "", "How Countries Go Broke: The Big Cycle", "Ray Dalio", True),
    ("Report", "", "Report", "Someone", False),
])
def test_title_matching_is_strict(title, author, found_title, found_author, expected):
    assert covers._same_book(title, author, found_title, found_author) is expected


def test_online_lookup_remembers_misses_but_not_outages(tmp_path, monkeypatch):
    monkeypatch.setenv("LLMREADER_COVER_LOOKUP", "1")
    calls = []

    def fetch(url):
        calls.append(url)
        raise OSError("offline")

    monkeypatch.setattr(covers, "_fetch", fetch)
    book = make_book(title="Some Title", authors=["Ann Author"])
    assert not covers.ensure_online_cover(str(tmp_path), book)
    assert not (tmp_path / covers.MISS_NAME).exists()

    monkeypatch.setattr(covers, "_fetch", lambda url: calls.append(url) or b"")
    assert not covers.ensure_online_cover(str(tmp_path), book)
    count = len(calls)
    assert not covers.ensure_online_cover(str(tmp_path), book)
    assert len(calls) == count


def test_online_lookup_can_be_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("LLMREADER_COVER_LOOKUP", "0")
    monkeypatch.setattr(covers, "_fetch", lambda url: pytest.fail("network used"))
    assert not covers.ensure_online_cover(str(tmp_path), make_book(identifiers=["9781119574200"]))


def test_upload_shows_cover_and_fallback_in_library(client, tmp_path):
    for name, with_cover in (("with", True), ("without", False)):
        path = write_epub(tmp_path / f"src-{name}.epub", with_cover)
        with open(path, "rb") as f:
            assert client.post("/upload", files={"file": (f"{name}.epub", f)}).status_code == 200
    page = client.get("/").text
    url = server.get_cover_url("with_data")
    assert url in page
    assert page.count("cover no-image") == 1
    response = client.get(url)
    assert response.headers["content-type"] == "image/jpeg"
    assert "immutable" in response.headers["cache-control"]
    assert client.get("/read/without_data/cover.jpg").status_code == 404
    client.cookies.clear()
    assert client.get(url, follow_redirects=False).status_code == 302


@pytest.mark.parametrize("raw,source,expected", [
    ("The_Alchemy_of_Finance_Reading_the_Mi_z_library_sk_1lib_sk", "", "The Alchemy of Finance Reading"),
    ("Volatility_Trading_Second_Edition_E_z_library_sk", "", "Volatility Trading Second Edition"),
    ("OperatingSystemsThreeEasyPieces", "", "Operating Systems Three Easy Pieces"),
    ("ITM_03.book", "InsideTheMachine...Z-Library.pdf", "Inside The Machine"),
    ("Poor Charlie's Almanack_ The Wit", "", "Poor Charlie's Almanack: The Wit"),
    ("Accelerando", "", "Accelerando"),
    ("Vitamin C", "", "Vitamin C"),
    ("Learning_Go", "", "Learning Go"),
    ("VolumeII", "", "VolumeII"),
    ("PostgreSQL", "", "PostgreSQL"),
    ("SuperFreakonomics", "", "SuperFreakonomics"),
    ("Foo Bar (Z-Library)", "", "Foo Bar"),
    ("", "", "Untitled"),
])
def test_clean_title(raw, source, expected):
    assert covers.clean_title(raw, source) == expected


def test_clean_author():
    assert covers.clean_author(["Sinclair, Euan", "Alex  Petrov;"]) == "Euan Sinclair, Alex Petrov"
    assert covers.clean_author(["Thierry Foucault, Marco Pagano, and Ailsa Röell"]).startswith("Thierry Foucault, Marco")
    assert covers.clean_author(["Google, Inc."]) == "Google, Inc."
    assert covers.clean_author(["\x104<8=8AB@0B>@", "user", ""]) == ""
