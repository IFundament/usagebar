#!/usr/bin/env python3
"""24pt progress ring, the small cousin of QuotaBar's ProviderRing.

MTMR always resizes a data image so its long side becomes 24pt, which is
exactly why a ring works and a wide bar does not: it is square.

Colour follows QuotaBar's UsageRamp on the *used* share, so a nearly empty
ring is red rather than green. The arc is drawn for what is left.
"""

from __future__ import annotations

import base64
import json
import math
import struct
import zlib

SS = 4  # supersampling

STOPS = [
    (50, "34C759"),
    (55, "4FC447"),
    (60, "82B91F"),
    (65, "A8A81E"),
    (70, "BF961C"),
    (75, "D0801B"),
    (80, "DE6418"),
    (85, "E83A1A"),
    (90, "DC2626"),
]

TRACK = (255, 255, 255, 41)  # white at 16%


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return (int(hex_colour[0:2], 16), int(hex_colour[2:4], 16),
            int(hex_colour[4:6], 16))


def ramp_colour(remaining: float | None) -> tuple[int, int, int]:
    """QuotaBar's colour for the used share, given what is left."""
    used = 100.0 if remaining is None else 100.0 - remaining
    used = max(0.0, min(100.0, used))
    if used <= STOPS[0][0]:
        return _rgb(STOPS[0][1])
    if used >= STOPS[-1][0]:
        return _rgb(STOPS[-1][1])
    for (lo, lo_hex), (hi, hi_hex) in zip(STOPS, STOPS[1:]):
        if lo <= used <= hi:
            t = (used - lo) / (hi - lo)
            a, b = _rgb(lo_hex), _rgb(hi_hex)
            return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))
    return _rgb(STOPS[-1][1])


def _encode(w: int, h: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            raw.extend(pixels[y * w + x])

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def ring_png(remaining: float | None, size: int = 24, thickness: float = 3.0) -> bytes:
    """A ring whose arc is the remaining share, starting at twelve o'clock."""
    big = size * SS
    centre = big / 2
    r_out = centre - SS * 0.5
    r_in = r_out - thickness * SS
    sweep = 0.0 if remaining is None else max(0.0, min(100.0, remaining)) / 100 * 360
    fill = ramp_colour(remaining)
    pixels: list[tuple[int, int, int, int]] = []

    for y in range(size):
        for x in range(size):
            fr = fg = fb = fa = 0.0
            for sy in range(SS):
                for sx in range(SS):
                    dx = (x * SS + sx + 0.5) - centre
                    dy = (y * SS + sy + 0.5) - centre
                    dist = math.hypot(dx, dy)
                    if not (r_in <= dist <= r_out):
                        continue
                    angle = (math.degrees(math.atan2(dy, dx)) + 90) % 360
                    if angle <= sweep:
                        fr += fill[0]; fg += fill[1]; fb += fill[2]; fa += 255
                    else:
                        fr += TRACK[0]; fg += TRACK[1]; fb += TRACK[2]; fa += TRACK[3]
            n = SS * SS
            if fa == 0:
                pixels.append((0, 0, 0, 0))
                continue
            alpha = fa / n
            k = alpha / 255
            pixels.append((
                int(round(min(255, fr / n / k))),
                int(round(min(255, fg / n / k))),
                int(round(min(255, fb / n / k))),
                int(round(alpha)),
            ))

    return _encode(size, size, pixels)


def widget_payload(title: str, remaining: float | None, size: int = 24,
                   thickness: float = 3.0) -> str:
    """JSON MTMR understands: the ring as an image, the percentage as the title."""
    png = ring_png(remaining, size=size, thickness=thickness)
    return json.dumps(
        {"title": title, "image": {"base64": base64.b64encode(png).decode("ascii")}},
        ensure_ascii=False,
        separators=(",", ":"),
    )
