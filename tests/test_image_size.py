"""Image sizes sent with a chapter, so its text doesn't move while they load."""
import struct

import pymupdf
import pytest

import server
from image_size import read_image_size


def picture(width, height, kind):
    return pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False).tobytes(kind)


def with_orientation(jpeg, value, order):
    tiff = (b"II" if order == "<" else b"MM") + struct.pack(order + "HI", 42, 8)
    tiff += struct.pack(order + "H", 2) + struct.pack(order + "HHII", 0x010F, 2, 1, 0)
    tiff += struct.pack(order + "HHIHH", 0x0112, 3, 1, value, 0) + struct.pack(order + "I", 0)
    exif = b"Exif\0\0" + tiff
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + jpeg[2:]


@pytest.mark.parametrize("data, size", [
    (picture(30, 20, "png"), (30, 20)),
    (picture(30, 20, "jpeg"), (30, 20)),
    (b"GIF89a" + struct.pack("<HH", 30, 20) + bytes(14), (30, 20)),
    (with_orientation(picture(30, 20, "jpeg"), 1, "<"), (30, 20)),
    (with_orientation(picture(30, 20, "jpeg"), 6, "<"), (20, 30)),
    (with_orientation(picture(30, 20, "jpeg"), 8, ">"), (20, 30)),
    (picture(30, 20, "png")[:18], None),
    (picture(30, 20, "jpeg")[:40], None),
    (b"\xff\xd8\xff\xe1\x00\x00", None),
    (b"\xff\xd8\xff\xe1\x00\x01" + bytes(50), None),
    (b"\xff\xd8" + b"\xff\xe1\x00\x02" * 5000, None),
    (b"GIF89a" + bytes(18), None),
    (b"<svg/>", None),
    (b"", None),
])
def test_size_is_read_from_the_header(tmp_path, data, size):
    path = tmp_path / "image"
    path.write_bytes(data)
    assert read_image_size(str(path)) == size


def test_a_replaced_image_is_read_again(tmp_path):
    path = tmp_path / "image"
    for size in ((30, 20), (300, 200)):
        path.write_bytes(picture(*size, "png"))
        assert read_image_size(str(path)) == size


def test_missing_images_have_no_size(tmp_path):
    assert read_image_size(str(tmp_path / "none.png")) is None


@pytest.mark.parametrize("tag, expected", [
    ('<img src="images/a.png">', '<img width="30" height="20" src="images/a.png">'),
    ('<img src="images/a.png" style="max-width: 9em"/>', '<img width="30" height="20" src="images/a.png" style="max-width: 9em"/>'),
    # Sized by the book: only the proportions, for the side it leaves open
    ('<img src="images/a.png" style="height:2em"/>', '<img src="images/a.png" style="aspect-ratio:auto 30/20;height:2em"/>'),
    ('<img width="50%" src="images/a.png">', '<img style="aspect-ratio:auto 30/20" width="50%" src="images/a.png">'),
    ('<img src="images/b%20%26&amp;.png">', '<img width="30" height="20" src="images/b%20%26&amp;.png">'),
    ('<img src="images/none.png">', '<img src="images/none.png">'),
    ('<img src="../../secret.png">', '<img src="../../secret.png">'),
    ("<img>", "<img>"),
])
def test_images_get_their_size(tmp_path, tag, expected):
    images = tmp_path / "book" / "images"
    images.mkdir(parents=True)
    for path in (images / "a.png", images / "b &&.png", tmp_path / "secret.png"):
        path.write_bytes(picture(30, 20, "png"))
    assert server.add_image_sizes(tag, str(images)) == expected
