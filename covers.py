"""
Finds a cover image for every book and stores it as <book folder>/cover.jpg.

Sources, best first:
  1. The cover the EPUB declares in its manifest (at import, or via --originals).
  2. An image already extracted from the book that is clearly its cover.
  3. The first page of the PDF, unless it is a mostly blank title page.
  4. Apple Books, then Open Library, by ISBN and then by closely matching title. Only the
     ISBN or title/author is sent. Disable with LLMREADER_COVER_LOOKUP=0.

Books with no match get a typographic cover drawn by the library page.

CLI: python covers.py [--originals DIR]   (backfill every book in the library)
"""

import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from typing import Any, Iterable, List, Optional

COVER_NAME = "cover.jpg"
MISS_NAME = "cover.miss"  # marks a failed online lookup so it isn't repeated on every start
MISS_RETRY_SECONDS = 30 * 24 * 60 * 60
COVER_WIDTH = 480  # ~2x the widest library card
MIN_COVER_WIDTH = 200
MAX_IMAGE_PIXELS = 60_000_000  # refuse decompression bombs
MAX_RENDER_PIXELS = 2_500_000
MAX_TITLE_LENGTH = 300
HTTP_TIMEOUT = 8
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
MAX_ISBN_LOOKUPS = 4
FRONT_MATTER_CHARS = 60_000
PLACEHOLDER_AUTHORS = {"user", "unknown", "admin"}
MAX_WHITE_SHARE = 0.9  # PDF first pages with more white than this aren't covers

# PyMuPDF is not thread-safe, and imports and the backfill run on worker threads.
MUPDF_LOCK = threading.RLock()

_ISBN_RE = re.compile(r"ISBN(?:[-\s]?1[03])?[^0-9]{0,24}((?:97[89][-\s\u2010-\u2013]?)?(?:\d[-\s\u2010-\u2013]?){9}[\dXx])", re.I)
_IMG_SRC_RE = re.compile(r"<(?:img|image)\b[^>]*?(?:src|href)=[\"']([^\"']+)[\"']", re.I)
_LIBRARY_JUNK_RE = re.compile(r"z-library|\bz[ -]?lib(?:rary)?\b", re.I)
_COVER_NAME_RE = re.compile(r"(?<![a-z])cover(?![a-z])|^cover")


# --- Titles ---

def clean_title(title: str, source_file: str = "") -> str:
    """Readable title for books whose metadata is a filename ("Some_Book_z_library_sk")."""
    title = " ".join((title or "").split())[:MAX_TITLE_LENGTH]
    if re.search(r"\.(book|indd|docx?|qxd|pdf|epub)$", title, re.I) and source_file:
        title = os.path.splitext(source_file)[0]

    if " " in title:
        cleaned = re.sub(r"(?<=\w)_(?=\s)", ":", title)
    else:
        cleaned = title.replace("_", " ")
    junk = _LIBRARY_JUNK_RE.search(cleaned)
    if junk:
        cleaned = cleaned[:junk.start()].rstrip(" .([-")
        if " " not in title:
            # These filenames are cut at a fixed length: drop the partial word and what it leaves dangling.
            cleaned = re.sub(r"\s+[A-Za-z]{1,2}$", "", cleaned)
            cleaned = re.sub(r"\s+(the|a|an|of|and|to|in)$", "", cleaned, flags=re.I)
    if " " not in cleaned:
        words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", cleaned)
        # Two words is as likely a name (PostgreSQL, SuperFreakonomics) as a squashed title.
        cleaned = words if words.count(" ") >= 2 else cleaned
    return " ".join(cleaned.split()).strip(" .-") or title or "Untitled"


def clean_author(authors: Iterable[str]) -> str:
    """Join authors as "First Last", dropping mis-decoded or placeholder names."""
    names = []
    for author in authors:
        for name in (author or "").split(";"):
            name = re.sub(r"^([^\s,]+), (?!(?:inc|llc|ltd|jr|sr|phd|md)\b)([^,]+)$", r"\2 \1", " ".join(name.split()).strip(" ,"), flags=re.I)
            if name.isprintable() and re.search(r"[^\W\d_]{2}", name) and name.lower() not in PLACEHOLDER_AUTHORS:
                names.append(name)
    return ", ".join(names)


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.replace("'", "")).split())


# --- Storage ---

def cover_path(folder: str) -> str:
    return os.path.join(folder, COVER_NAME)


def _cover_jpeg(image: Any) -> Optional[bytes]:
    import pymupdf

    with MUPDF_LOCK:
        if isinstance(image, bytes):
            # Read the size without decoding. (pymupdf.image_profile fails on bytes in 1.27.)
            header = pymupdf.mupdf.fz_new_image_from_buffer(pymupdf.mupdf.fz_new_buffer_from_copied_data(image))
            if header.w() * header.h() > MAX_IMAGE_PIXELS:
                return None
            image = pymupdf.Pixmap(image)
        pix = image
        if pix.width < MIN_COVER_WIDTH or pix.height < MIN_COVER_WIDTH or pix.is_unicolor:
            return None
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)  # JPEG has no alpha
        if not pix.colorspace or pix.colorspace.n not in (1, 3):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)  # e.g. CMYK covers
        if pix.width > COVER_WIDTH:
            pix = pymupdf.Pixmap(pix, COVER_WIDTH, max(1, round(pix.height * COVER_WIDTH / pix.width)), None)
        return pix.tobytes("jpeg", jpg_quality=85)


def save_cover(image: Any, folder: str) -> bool:
    """Write image (encoded bytes or a Pixmap) as the book's cover. False if unusable."""
    try:
        data = _cover_jpeg(image)
    except Exception as e:
        print(f"Unusable cover image for {folder}: {e}")
        return False
    if not data:
        return False

    tmp_path = cover_path(folder) + ".tmp"
    with open(tmp_path, "wb") as f:
        f.write(data)
    os.replace(tmp_path, cover_path(folder))
    return True


# --- Local sources ---

def declared_epub_cover(epub_book: Any) -> Optional[bytes]:
    """The cover named by the EPUB manifest (EPUB 3 property or EPUB 2 <meta name="cover">)."""
    import ebooklib

    for item in epub_book.get_items_of_type(ebooklib.ITEM_COVER):
        if item.get_content():
            return item.get_content()
    for _, attrs in epub_book.get_metadata("OPF", "meta") or []:
        if (attrs or {}).get("name") != "cover":
            continue
        item = epub_book.get_item_with_id(attrs.get("content", ""))
        if item is not None and (item.media_type or "").startswith("image/"):
            return item.get_content()
    return None


def _book_image_candidates(book: Any) -> List[str]:
    """Extracted image filenames likely to be the cover, best first."""
    names = list(dict.fromkeys(os.path.basename(path) for path in book.images.values()))
    stems = {name: os.path.splitext(name)[0].lower() for name in names}
    isbns = {re.sub(r"\D", "", identifier) for identifier in book.metadata.identifiers} - {""}

    candidates = [n for n in names if stems[n] == "cover"]
    candidates += [n for n in names if _COVER_NAME_RE.search(stems[n]) and "back" not in stems[n]]
    # A leading section that is only an image is the cover page.
    if book.spine and len(book.spine[0].text) < 200:
        candidates += [os.path.basename(src) for src in _IMG_SRC_RE.findall(book.spine[0].content)[:1]]
    candidates += [n for n in names if stems[n] in isbns]
    return list(dict.fromkeys(candidates))


def _pdf_cover(pdf_path: str) -> Optional[Any]:
    """Render the first non-blank page, or None if it is just a title page."""
    import pymupdf

    with MUPDF_LOCK, pymupdf.open(pdf_path) as doc:
        for page_number in range(min(3, len(doc))):
            page = doc[page_number]
            width, height = page.rect.width, page.rect.height
            if not 0.3 < height / max(width, 1) < 3:
                return None
            zoom = min(COVER_WIDTH * 2 / width, (MAX_RENDER_PIXELS / (width * height)) ** 0.5)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            if pix.is_unicolor:
                continue
            gray = page.get_pixmap(matrix=pymupdf.Matrix(zoom / 4, zoom / 4), colorspace=pymupdf.csGRAY).samples
            white = sum(count for value, count in Counter(gray).items() if value > 240)
            return pix if white <= MAX_WHITE_SHARE * len(gray) else None
    return None


def ensure_local_cover(folder: str, book: Any, declared: Optional[bytes] = None) -> bool:
    """Create cover.jpg from the book's own files. Never raises: a cover is optional."""
    if os.path.exists(cover_path(folder)):
        return True
    try:
        if declared and save_cover(declared, folder):
            return True
        if book.source_file.lower().endswith(".pdf"):
            pdf_path = os.path.join(folder, os.path.basename(book.source_file))
            pix = _pdf_cover(pdf_path) if os.path.exists(pdf_path) else None
            return pix is not None and save_cover(pix, folder)
        for name in _book_image_candidates(book):
            path = os.path.join(folder, "images", name)
            if not os.path.exists(path):
                continue
            with open(path, "rb") as f:
                if save_cover(f.read(), folder):
                    return True
    except Exception as e:
        print(f"Local cover failed for {folder}: {e}")
    return False


# --- Online lookup ---

def lookup_enabled() -> bool:
    return os.environ.get("LLMREADER_COVER_LOOKUP", "1").strip().lower() not in {"0", "false", "no"}


def _fetch(url: str) -> bytes:
    """GET url. Raises on network errors, except 404 which is an ordinary miss (b"")."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; cover-lookup/1.0)"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return response.read(MAX_DOWNLOAD_BYTES)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return b""
        raise


def _fetch_json(url: str, **params: Any) -> dict:
    return json.loads(_fetch(f"{url}?{urllib.parse.urlencode(params)}") or b"{}")


def _valid_isbn(isbn: str) -> bool:
    if re.fullmatch(r"97[89]\d{10}", isbn):
        return sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(isbn)) % 10 == 0
    if re.fullmatch(r"\d{9}[\dX]", isbn):
        return sum((10 - i) * (10 if d == "X" else int(d)) for i, d in enumerate(isbn)) % 11 == 0
    return False


def find_isbns(book: Any) -> List[str]:
    """ISBNs from the metadata, then from the copyright page."""
    raw = [re.sub(r"^.*:", "", identifier) for identifier in book.metadata.identifiers]
    front = ""
    for chapter in book.spine:
        front += chapter.text[:FRONT_MATTER_CHARS - len(front)] + "\n"
        if len(front) >= FRONT_MATTER_CHARS:
            break
    raw += _ISBN_RE.findall(front)
    isbns = [re.sub(r"[^0-9X]", "", value.upper()) for value in raw]
    return [isbn for isbn in dict.fromkeys(isbns) if _valid_isbn(isbn)][:MAX_ISBN_LOOKUPS]


def _without_subtitle(title: str) -> str:
    return re.split(r"[:(]", title)[0].strip()


def _main_title(title: str) -> str:
    return re.sub(r"^(the|a|an) | (the|a|an)$", "", _normalize(_without_subtitle(title)))


def _same_book(title: str, author: str, found_title: str, found_author: str) -> bool:
    """Strict enough to reject "Summary of ..." books and other editions' namesakes."""
    if not author:
        # Filename titles run into the subtitle or author, so accept a long prefix.
        options = (_normalize(found_title), _normalize(_without_subtitle(found_title)))
        return any(len(o.split()) >= 4 and f"{_normalize(title)} ".startswith(f"{o} ") for o in options)
    if not _main_title(title) or _main_title(title) != _main_title(found_title):
        return False
    names = {word for word in _normalize(author).split() if len(word) > 2}
    return bool(names & set(_normalize(found_author).split()))


def _apple_artwork(result: dict) -> bytes:
    url = result.get("artworkUrl100", "")
    return _fetch(url.replace("100x100bb", "800x800bb")) if url.startswith("https://") else b""


def _apple_by_isbn(isbn: str) -> Iterable[bytes]:
    for result in _fetch_json("https://itunes.apple.com/lookup", isbn=isbn).get("results", [])[:1]:
        yield _apple_artwork(result)


def _open_library_by_isbn(isbn: str) -> Iterable[bytes]:
    yield _fetch(f"https://covers.openlibrary.org/b/isbn/{isbn}-L.jpg?default=false")


def _apple_by_title(title: str, author: str) -> Iterable[bytes]:
    term = f"{_without_subtitle(title)} {author}".strip()
    found = _fetch_json("https://itunes.apple.com/search", term=term, entity="ebook", limit=5)
    for result in found.get("results", []):
        if _same_book(title, author, result.get("trackName", ""), result.get("artistName", "")):
            yield _apple_artwork(result)


def _open_library_by_title(title: str, author: str) -> Iterable[bytes]:
    short_title = _without_subtitle(title)
    query = {"title": short_title, "author": author} if author else {"q": short_title}
    found = _fetch_json("https://openlibrary.org/search.json", **query, fields="title,author_name,cover_i", limit=5)
    for doc in found.get("docs", []):
        if doc.get("cover_i") and _same_book(title, author, doc.get("title", ""), " ".join(doc.get("author_name", []))):
            yield _fetch(f"https://covers.openlibrary.org/b/id/{int(doc['cover_i'])}-L.jpg?default=false")


def recently_missed(folder: str) -> bool:
    miss_path = os.path.join(folder, MISS_NAME)
    return os.path.exists(miss_path) and time.time() - os.path.getmtime(miss_path) < MISS_RETRY_SECONDS


def ensure_online_cover(folder: str, book: Any) -> bool:
    """Look the cover up online. Never raises; remembers misses but not network errors."""
    if os.path.exists(cover_path(folder)):
        return True
    if not lookup_enabled() or recently_missed(folder):
        return False

    title = clean_title(book.metadata.title, book.source_file)
    author = clean_author(book.metadata.authors)
    searches = [(source, (isbn,)) for isbn in find_isbns(book) for source in (_apple_by_isbn, _open_library_by_isbn)]
    searches += [(_apple_by_title, (title, author)), (_open_library_by_title, (title, author))]
    failed = False
    for search, args in searches:
        try:
            if any(data and save_cover(data, folder) for data in search(*args)):
                return True
        except Exception as e:
            failed = True
            print(f"Cover lookup {search.__name__} failed for {folder}: {e}")
    if not failed and os.path.isdir(folder):
        with open(os.path.join(folder, MISS_NAME), "w", encoding="utf-8"):
            pass
    return False


# --- Backfill CLI ---

def _cover_from_originals(folder: str, book: Any, originals: List[str]) -> bool:
    """Match a source file by name, ignoring punctuation and any "---<id>" suffix."""
    from ebooklib import epub

    def key(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", os.path.splitext(name)[0].split("---")[0].lower())

    extension = os.path.splitext(book.source_file)[1].lower()
    for path in originals:
        name = os.path.basename(path)
        if not name.lower().endswith(extension) or key(name) != key(book.source_file):
            continue
        try:
            image = _pdf_cover(path) if extension == ".pdf" else declared_epub_cover(epub.read_epub(path))
            if image and save_cover(image, folder):
                return True
        except Exception as e:
            print(f"Could not read {path}: {e}")
    return False


def main() -> None:
    import argparse
    import server

    parser = argparse.ArgumentParser(description="Add covers to books that don't have one.")
    parser.add_argument("--originals", action="append", default=[], metavar="DIR",
                        help="folder with the original EPUB/PDF files (searched recursively, repeatable)")
    args = parser.parse_args()
    originals = [os.path.join(root, name) for directory in args.originals
                 for root, _, names in os.walk(directory) for name in names]

    for book_id in sorted(server.list_book_folders()):
        folder = os.path.join(server.BOOKS_DIR, book_id)
        if os.path.exists(cover_path(folder)):
            continue
        book = server.load_book_cached(book_id)
        if not book:
            continue
        source = ("original" if _cover_from_originals(folder, book, originals)
                  else "book" if ensure_local_cover(folder, book)
                  else "online" if ensure_online_cover(folder, book)
                  else "none")
        print(f"{source:9} {book_id}")


if __name__ == "__main__":
    main()
