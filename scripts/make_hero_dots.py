"""Turn the Home hero artwork into a small dot-matrix file the page draws on a canvas.

    python scripts/make_hero_dots.py

Reads frontend/src/assets/agentgate-hero-art.png (1600x900, about 0.9 MB) and writes
frontend/src/assets/hero-dots.bin (about 60 KB): the picture sampled on a grid, keeping only cells bright enough
to see. The page animates the dots into place, so the hero no longer loads the big PNG.

File format (little-endian):
    b"AGD1"  u16 cols  u16 rows  u32 count
    count x (u16 cell index = row * cols + col, u8 r, u8 g, u8 b)
Needs Pillow (a dev-only tool; the app itself does not use it).
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src" / "assets" / "agentgate-hero-art.png"
OUT = ROOT / "frontend" / "src" / "assets" / "hero-dots.bin"
STEP = 5  # source pixels per cell
MIN_LUMA = 18  # darker cells are dropped (they would be invisible on the page background)


def luma(r: int, g: int, b: int) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def encode(image: Image.Image, step: int = STEP, min_luma: float = MIN_LUMA) -> bytes:
    cols, rows = image.width // step, image.height // step
    small = image.convert("RGB").resize((cols, rows), Image.BOX)
    pixels = small.load()
    dots = []
    for row in range(rows):
        for col in range(cols):
            r, g, b = pixels[col, row]
            if luma(r, g, b) > min_luma:
                dots.append(struct.pack("<HBBB", row * cols + col, r, g, b))
    if cols * rows > 0xFFFF:
        raise ValueError("grid too large for 16-bit cell indexes; use a bigger step")
    return b"AGD1" + struct.pack("<HHI", cols, rows, len(dots)) + b"".join(dots)


def decode(data: bytes) -> tuple[int, int, list[tuple[int, int, int, int, int]]]:
    """(cols, rows, [(col, row, r, g, b)]): used by the test to check the format round-trips."""
    if data[:4] != b"AGD1":
        raise ValueError("not a hero dots file")
    cols, rows, count = struct.unpack_from("<HHI", data, 4)
    out = []
    for i in range(count):
        index, r, g, b = struct.unpack_from("<HBBB", data, 12 + i * 5)
        out.append((index % cols, index // cols, r, g, b))
    return cols, rows, out


def main() -> int:
    data = encode(Image.open(SRC))
    OUT.write_bytes(data)
    cols, rows, dots = decode(data)
    print(f"{OUT.relative_to(ROOT)}: {cols}x{rows} grid, {len(dots)} dots, {len(data) / 1024:.0f} KB "
          f"(source {SRC.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
