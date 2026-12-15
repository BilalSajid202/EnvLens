"""Generate media/icon.png (128x128) with the standard library only: a lens over a check mark.

Run: python scripts/make-icon.py
"""

import math
import os
import struct
import zlib

SIZE, SS = 128, 4  # supersampling for anti-aliasing
BG = (31, 78, 140)  # deep blue
FG = (255, 255, 255)
ACCENT = (88, 214, 141)  # green check


def inside(x: float, y: float):
    """Colour at a point in [0,128) or None for transparent."""
    # Rounded-square background.
    r = 24
    cx, cy = min(max(x, r), SIZE - r), min(max(y, r), SIZE - r)
    if (x - cx) ** 2 + (y - cy) ** 2 > r * r:
        return None
    colour = BG
    # Lens ring.
    lx, ly, outer, inner = 54, 54, 34, 25
    d = math.hypot(x - lx, y - ly)
    if inner <= d <= outer:
        colour = FG
    # Handle (thick line from ring edge to bottom-right).
    hx0, hy0, hx1, hy1, w = 78, 78, 104, 104, 7.5
    t = max(0.0, min(1.0, ((x - hx0) * (hx1 - hx0) + (y - hy0) * (hy1 - hy0)) / ((hx1 - hx0) ** 2 + (hy1 - hy0) ** 2)))
    if math.hypot(x - (hx0 + t * (hx1 - hx0)), y - (hy0 + t * (hy1 - hy0))) <= w:
        colour = FG
    # Check mark inside the lens.
    for (ax, ay, bx, by) in ((40, 55, 50, 66), (50, 66, 69, 43)):
        t = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
        if math.hypot(x - (ax + t * (bx - ax)), y - (ay + t * (by - ay))) <= 4.2:
            colour = ACCENT
    return colour


def render() -> bytes:
    rows = []
    for py in range(SIZE):
        row = bytearray([0])
        for px in range(SIZE):
            acc = [0, 0, 0, 0]
            for sy in range(SS):
                for sx in range(SS):
                    c = inside(px + (sx + 0.5) / SS, py + (sy + 0.5) / SS)
                    if c:
                        acc[0] += c[0]
                        acc[1] += c[1]
                        acc[2] += c[2]
                        acc[3] += 255
            n = SS * SS
            alpha = acc[3] // n
            if alpha:
                covered = acc[3] // 255
                row += bytes([acc[0] // covered, acc[1] // covered, acc[2] // covered, alpha])
            else:
                row += bytes(4)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "media", "icon.png")
    with open(out, "wb") as fh:
        fh.write(render())
    print("wrote", out)
