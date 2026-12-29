"""Generate the app's vector-like download icon as a Windows ICO with no extra packages."""
import math
import struct
import zlib
from pathlib import Path


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(size):
    rows = bytearray()
    for row in range(size):
        rows.append(0)
        for col in range(size):
            color = [0, 0, 0, 0]
            for iy in range(4):
                for ix in range(4):
                    x = abs((col + (ix + .5) / 4) * 32 / size - 16)
                    y = (row + (iy + .5) / 4) * 32 / size
                    radius = math.hypot(max(0, x - 8), max(0, abs(y - 16) - 8))
                    if radius > 7.5:
                        continue
                    white = (x <= 1.6 and 5.5 < y < 18) or (x < 7.7 and 17.6 < y + x < 21.8) or (x < 8.6 and 23 < y < 25.7)
                    rgba = (255, 255, 255, 255) if white else (0, int(164 - y * 1.3), int(151 - y * 1.3), 255)
                    for channel, value in enumerate(rgba):
                        color[channel] += value
            if color[3]:
                rows.extend(round(c * 255 / color[3]) for c in color[:3])
                rows.append(round(color[3] / 16))
            else:
                rows.extend(bytes(4))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    sizes = (16, 24, 32, 48, 64, 128, 256)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    data = b""
    for n in sizes:
        image = png(n)
        header += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(image), 6 + len(sizes) * 16 + len(data))
        data += image
    Path("build").mkdir(exist_ok=True)
    Path("build/hf.ico").write_bytes(header + data)
