import base64
import json
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "collector"))

import ring  # noqa: E402


def decode(png: bytes):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat = 8, b""
    width = height = 0
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos:pos + 4])
        kind = png[pos + 4:pos + 8]
        chunk = png[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height = struct.unpack(">II", chunk[:8])
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
    raw = zlib.decompress(idat)
    stride = width * 4
    return width, height, raw, stride


def pixels(png: bytes):
    width, height, raw, stride = decode(png)
    for y in range(height):
        base = y * (stride + 1) + 1
        for x in range(width):
            off = base + x * 4
            yield x, y, tuple(raw[off:off + 4])


class RampTests(unittest.TestCase):
    def test_full_ring_is_green(self) -> None:
        self.assertEqual(ring.ramp_colour(100), (0x34, 0xC7, 0x59))

    def test_empty_ring_is_red(self) -> None:
        self.assertEqual(ring.ramp_colour(0), (0xDC, 0x26, 0x26))

    def test_unknown_is_calm(self) -> None:
        self.assertEqual(ring.ramp_colour(None), (0xDC, 0x26, 0x26))

    def test_walks_through_amber(self) -> None:
        mid = ring.ramp_colour(25)
        self.assertGreater(mid[0], mid[2])


class RingTests(unittest.TestCase):
    def test_square_and_small_enough_for_mtmr(self) -> None:
        width, height, _, _ = decode(ring.ring_png(100))
        # MTMR pins the long side to 24pt, so the image must already be 24.
        self.assertEqual((width, height), (24, 24))

    def test_arc_shrinks_with_the_remaining_share(self) -> None:
        def lit(pct: float) -> int:
            return sum(1 for _, _, (_, _, _, a) in pixels(ring.ring_png(pct)) if a == 255)

        self.assertGreater(lit(100), lit(50))
        self.assertGreater(lit(50), lit(10))
        self.assertEqual(lit(0), 0)

    def test_hollow_centre(self) -> None:
        # A ring, not a disc: the middle stays transparent.
        width, _, _, _ = decode(ring.ring_png(100))
        centre = width // 2
        found = {(x, y): px for x, y, px in pixels(ring.ring_png(100))}
        self.assertEqual(found[(centre, centre)][3], 0)

    def test_payload_shape(self) -> None:
        payload = json.loads(ring.widget_payload("88%\u00a0", 88))
        self.assertEqual(payload["title"], "88%\u00a0")
        png = base64.b64decode(payload["image"]["base64"])
        self.assertEqual(decode(png)[:2], (24, 24))


if __name__ == "__main__":
    unittest.main(verbosity=2)
