"""Decoder and EXIF display axes without pixel transforms."""

import struct

from PIL import Image


def display_geometry(image: Image.Image) -> tuple[int, int, int | None]:
    # Some decoders (e.g. modern Pillow TIFF) already apply the orientation and
    # clear its tag when loading. Read the tag after decoding to avoid double swap.
    try:
        orientation = image.getexif().get(274)
    except (OSError, ValueError, SyntaxError, TypeError, IndexError, struct.error):
        orientation = None
    if type(orientation) is not int or orientation not in range(1, 9):
        orientation = None
    width, height = image.size
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    return width, height, orientation
