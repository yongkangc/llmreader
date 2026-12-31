"""Reads the displayed size of an image from its header. (covers.py uses MuPDF, as it decodes them.)"""

import os
import struct
from functools import lru_cache
from typing import BinaryIO, Optional, Tuple

Size = Tuple[int, int]

# JPEG start-of-frame markers, which hold the size (C4, C8 and CC in this range mean other things)
_JPEG_FRAMES = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_JPEG_MAX_SEGMENTS = 500


def read_image_size(path: str) -> Optional[Size]:
    """(width, height) of a PNG, GIF or JPEG, or None if it can't be told."""
    try:
        stat = os.stat(path)
    except (OSError, ValueError):
        return None
    return _read_size(path, stat.st_mtime_ns, stat.st_size)  # a re-imported book has the same paths


@lru_cache(maxsize=20_000)
def _read_size(path: str, mtime_ns: int, file_size: int) -> Optional[Size]:
    try:
        with open(path, "rb") as f:
            head = f.read(24)
            if head.startswith(b"\x89PNG\r\n\x1a\n"):
                size = struct.unpack(">II", head[16:24])
            elif head.startswith((b"GIF87a", b"GIF89a")):
                size = struct.unpack("<HH", head[6:10])
            elif head.startswith(b"\xff\xd8"):
                f.seek(2)
                size = _jpeg_size(f)
            else:
                return None
    except (OSError, struct.error, ValueError, IndexError):
        return None
    return size if size and all(size) else None


def _jpeg_size(f: BinaryIO) -> Optional[Size]:
    rotated = False
    for _ in range(_JPEG_MAX_SEGMENTS):
        start, marker, length = struct.unpack(">BBH", f.read(4))
        if start != 0xFF or marker in (0xD9, 0xDA) or length < 2:
            return None  # damaged, or the image data starts without a size
        data = f.read(length - 2)
        if marker in _JPEG_FRAMES:
            height, width = struct.unpack(">HH", data[1:5])
            return (height, width) if rotated else (width, height)
        if marker == 0xE1 and data.startswith(b"Exif\0\0"):
            rotated = _exif_orientation(data[6:]) >= 5
    return None


def _exif_orientation(tiff: bytes) -> int:
    """1-8; 5 and up turn the image on its side, as browsers then show it."""
    order = "<" if tiff[:2] == b"II" else ">"
    try:
        start = struct.unpack(order + "I", tiff[4:8])[0]
        for i in range(struct.unpack(order + "H", tiff[start:start + 2])[0]):
            entry = tiff[start + 2 + 12 * i:start + 14 + 12 * i]
            if struct.unpack(order + "H", entry[:2])[0] == 0x0112:
                return struct.unpack(order + "H", entry[8:10])[0]
    except struct.error:
        pass
    return 1
