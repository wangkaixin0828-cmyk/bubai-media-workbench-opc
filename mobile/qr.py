"""Create a PNG QR locally using a four-module quiet zone."""
from base64 import b64encode
from functools import lru_cache
from struct import pack
from zlib import compress, crc32
from .vendor.qrcodegen import QrCode


def chunk(name, data):
    return pack(">I", len(data)) + name + data + pack(">I", crc32(name + data))


@lru_cache(maxsize=12)
def png_uri(text):
    matrix = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    size = matrix.get_size()
    scale = 5
    width = (size + 8) * scale
    data = bytearray()
    for y in range(-4, size + 4):
        line = bytearray([0])
        for x in range(-4, size + 4):
            color = 0 if matrix.get_module(x, y) else 255
            line.extend(bytes([color]) * scale)
        data.extend(line * scale)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0))
           + chunk(b"IDAT", compress(bytes(data))) + chunk(b"IEND", b""))
    return "data:image/png;base64," + b64encode(png).decode("ascii")
