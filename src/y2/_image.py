"""Just enough of PNG and JPEG to check an image before it is uploaded."""

import struct
from typing import NamedTuple


class Info(NamedTuple):
    width: int
    height: int
    alpha: bool


def read(data: bytes) -> Info | None:
    """What the image holds, or None if it is not a PNG or JPEG."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return _png(data)
        if data.startswith(b"\xff\xd8"):
            return _jpeg(data)
    except (struct.error, IndexError):
        pass
    return None


def _png(data: bytes) -> Info:
    width, height, _, color_type = struct.unpack(">IIBB", data[16:26])
    # Gray and RGB with an alpha channel. The other types can have a tRNS chunk.
    alpha = color_type in (4, 6)
    position = 8
    while not alpha:
        length, name = struct.unpack(">I4s", data[position : position + 8])
        if name in (b"IDAT", b"IEND"):
            break
        alpha = name == b"tRNS"
        position += length + 12
    return Info(width, height, alpha)


def _jpeg(data: bytes) -> Info | None:
    position = 2
    while data[position] == 0xFF:
        marker = data[position + 1]
        if marker == 0xFF:
            position += 1
            continue
        length = struct.unpack(">H", data[position + 2 : position + 4])[0]
        # The frame headers. The three left out are tables.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[position + 5 : position + 9])
            return Info(width, height, False)
        position += length + 2
    return None
