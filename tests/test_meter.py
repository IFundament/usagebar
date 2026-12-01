import base64
import json
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "collector"))

import meter  # noqa: E402


def decode(png: bytes) -> tuple[int, int, bytes, int]:
    """Decode our own PNG: RGBA8, one filter-0 row per scanline."""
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
    def test_green_while_comfortable(self) -> None:
        self.assertEqual(meter.ramp_colour(0), (0x34, 0xC7, 0x59))
        self.assertEqual(meter.ramp_colour(50), (0x34, 0xC7, 0x59))

    def test_red_at_the_end(self) -> None:
        self.assertEqual(meter.ramp_colour(90), (0xDC, 0x26, 0x26))
        self.assertEqual(meter.ramp_colour(100), (0xDC, 0x26, 0x26))

    def test_walks_through_amber(self) -> None:
        mid = meter.ramp_colour(75)
        self.assertGreater(mid[0], mid[1])  # warmer than green
        self.assertGreater(mid[1], mid[2])

    def test_unknown_is_the_calm_end(self) -> None:
        self.assertEqual(meter.ramp_colour(None), (0x34, 0xC7, 0x59))


class MeterTests(unittest.TestCase):
    def test_shape(self) -> None:
        width, height, _, _ = decode(meter.meter_png(100))
        self.assertEqual((width, height), (47, 5))

    def test_full_meter_is_all_fill(self) -> None:
        fill = meter.ramp_colour(0)
        for _, _, (r, g, b, a) in pixels(meter.meter_png(100)):
            if a:
                self.assertEqual((r, g, b), fill)

    def test_empty_meter_is_all_track(self) -> None:
        for _, _, (r, g, b, a) in pixels(meter.meter_png(0)):
            if a:
                self.assertEqual((r, g, b), (255, 255, 255))

    def test_half_lights_three_of_seven_segments(self) -> None:
        fill = meter.ramp_colour(50)
        lit = set()
        for x, _, (r, g, b, a) in pixels(meter.meter_png(50, style="stepped")):
            if a == 255 and (r, g, b) == fill:
                lit.add(x)
        # three 5pt segments with 2pt gaps: 3*5 + 2*2 = 19 columns, corners shaved
        self.assertGreaterEqual(len(lit), 13)
        self.assertLessEqual(len(lit), 19)

    def test_continuous_style_is_one_capsule(self) -> None:
        width, height, _, _ = decode(meter.meter_png(60, style="continuous"))
        self.assertEqual((width, height), (47, 5))
        fill = meter.ramp_colour(40)
        columns = {x for x, _, (r, g, b, a) in pixels(
            meter.meter_png(60, style="continuous")) if a == 255 and (r, g, b) == fill}
        self.assertGreater(len(columns), 20)


class PayloadTests(unittest.TestCase):
    def test_json_has_title_and_image(self) -> None:
        payload = json.loads(meter.widget_payload("5h 88%", 88))
        self.assertEqual(payload["title"], "5h 88%")
        png = base64.b64decode(payload["image"]["base64"])
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")

    def test_colour_follows_what_is_left(self) -> None:
        # 88% left means 12% used: still green.
        png = meter.meter_png(88)
        colours = {px[:3] for _, _, px in pixels(png) if px[3] == 255}
        self.assertIn((0x34, 0xC7, 0x59), colours)


if __name__ == "__main__":
    unittest.main(verbosity=2)
