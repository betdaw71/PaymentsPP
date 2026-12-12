"""Свои баннеры экранов обменника. Это не картинки чужого бота."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

# 5×7, только латиница для подписи на баннере.
_FONT = {
    "A": "01110 10001 10001 11111 10001 10001 10001",
    "B": "11110 10001 10001 11110 10001 10001 11110",
    "C": "01111 10000 10000 10000 10000 10000 01111",
    "E": "11111 10000 10000 11110 10000 10000 11111",
    "G": "01111 10000 10000 10111 10001 10001 01111",
    "H": "10001 10001 10001 11111 10001 10001 10001",
    "D": "11110 10001 10001 10001 10001 10001 11110",
    "F": "11111 10000 10000 11110 10000 10000 10000",
    "I": "11111 00100 00100 00100 00100 00100 11111",
    "K": "10001 10010 10100 11000 10100 10010 10001",
    "L": "10000 10000 10000 10000 10000 10000 11111",
    "M": "10001 11011 10101 10101 10001 10001 10001",
    "N": "10001 11001 10101 10011 10001 10001 10001",
    "U": "10001 10001 10001 10001 10001 10001 01110",
    "W": "10001 10001 10001 10101 10101 10101 01010",
    "O": "01110 10001 10001 10001 10001 10001 01110",
    "P": "11110 10001 10001 11110 10000 10000 10000",
    "Q": "01110 10001 10001 10001 10101 10010 01101",
    "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110",
    "T": "11111 00100 00100 00100 00100 00100 00100",
    "V": "10001 10001 10001 10001 10001 01010 00100",
    "X": "10001 10001 01010 00100 01010 10001 10001",
    "Y": "10001 10001 01010 00100 00100 00100 00100",
    " ": "00000 00000 00000 00000 00000 00000 00000",
}

BANNERS = {
    "start": ((16, 14, 10), (224, 180, 76), "RUBIX"),
    "exchange": ((10, 22, 16), (61, 220, 151), "RUBIX"),
    "contacts": ((12, 18, 32), (76, 141, 255), "CONTACTS"),
    "cabinet": ((22, 14, 32), (179, 136, 255), "CABINET"),
    "partners": ((10, 26, 24), (46, 196, 182), "PARTNERS"),
    "help": ((28, 18, 10), (255, 159, 67), "HELP"),
    "qr": ((14, 16, 24), (236, 240, 246), "QR PAY"),
    "vpn": ((10, 18, 22), (90, 210, 230), "VPN"),
    "payment": ((32, 12, 12), (255, 90, 90), "PAYMENT"),
}


def _png(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(
        b"IDAT", zlib.compress(bytes(raw), 9)
    ) + chunk(b"IEND", b"")


def _glyph(char: str, scale: int, color: tuple[int, int, int], canvas: bytearray, width: int, x: int, y: int) -> None:
    rows = _FONT.get(char, _FONT[" "]).split()
    for row_index, row in enumerate(rows):
        for col_index, bit in enumerate(row):
            if bit != "1":
                continue
            for dy in range(scale):
                for dx in range(scale):
                    px = x + col_index * scale + dx
                    py = y + row_index * scale + dy
                    if 0 <= px < width and 0 <= py < len(canvas) // (width * 3):
                        offset = (py * width + px) * 3
                        canvas[offset : offset + 3] = bytes(color)


def render_banner(key: str, width: int = 960, height: int = 420) -> bytes:
    background, accent, label = BANNERS[key]
    canvas = bytearray(background * width * height)
    for y in range(height):
        shift = int(18 * y / height)
        for x in range(width):
            offset = (y * width + x) * 3
            canvas[offset] = min(255, background[0] + shift)
            canvas[offset + 1] = min(255, background[1] + shift // 2)
            canvas[offset + 2] = min(255, background[2] + shift)
    stripe = 128
    for y in range(stripe, stripe + 6):
        for x in range(72, width - 72):
            offset = (y * width + x) * 3
            canvas[offset : offset + 3] = bytes(accent)
    scale = 8
    text_width = sum(6 * scale for _ in label)
    cursor = (width - text_width) // 2
    for char in label:
        _glyph(char, scale, (245, 245, 242), canvas, width, cursor, 168)
        cursor += 6 * scale
    return _png(width, height, bytes(canvas))


def write_banners(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for key in BANNERS:
        (directory / f"{key}.png").write_bytes(render_banner(key))


if __name__ == "__main__":
    raise SystemExit("Готовые баннеры Rubix уже лежат в этой папке. Скрипт их не перезаписывает.")
