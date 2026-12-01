#!/usr/bin/env python3
"""Touch Bar meter, drawn the way QuotaBar draws it.

The Touch Bar font is a fixed 15pt face and has no 5pt bar, so the meter is a
PNG: MTMR shows `{"title": ..., "image": {...}}` as an image next to the title.

Design borrowed from QuotaBar (MIT):
  * `Meter.swift` — segments of 5pt with a 2pt gap and a 1pt radius, 5pt tall;
    the continuous style is a capsule with a white-16% track.
  * `UsageRamp.swift` — the colour is a nine-stop ramp on the *used* share,
    green through olive and amber to red, flat below 50 and above 90.

Standard library only: the PNG is written by hand.
"""

from __future__ import annotations

import base64
import json
import struct
import zlib

SS = 4  # supersampling for smooth corners

# QuotaBar's UsageRamp stops, one per 5% of *used* quota.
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

TRACK = (255, 255, 255, 41)  # white at 16%, as QuotaBar's track


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return (int(hex_colour[0:2], 16), int(hex_colour[2:4], 16), int(hex_colour[4:6], 16))


def ramp_colour(used: float | None) -> tuple[int, int, int]:
    """QuotaBar's colour for the *used* percentage, interpolated between stops."""
    if used is None:
        return _rgb(STOPS[0][1])
    p = max(0.0, min(100.0, used))
    if p <= STOPS[0][0]:
        return _rgb(STOPS[0][1])
    if p >= STOPS[-1][0]:
        return _rgb(STOPS[-1][1])
    for (lo, lo_hex), (hi, hi_hex) in zip(STOPS, STOPS[1:]):
        if lo <= p <= hi:
            t = (p - lo) / (hi - lo)
            a, b = _rgb(lo_hex), _rgb(hi_hex)
            return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))
    return _rgb(STOPS[-1][1])


def _inside_round_rect(x: float, y: float, x0: float, y0: float,
                       x1: float, y1: float, r: float) -> bool:
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= r * r


def _encode_png(width: int, height: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixels[y * width + x])

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def _downsample(buf: list[tuple[int, int, int, int]], width: int, height: int
                ) -> list[tuple[int, int, int, int]]:
    big_w = width * SS
    out = []
    n = SS * SS
    for y in range(height):
        for x in range(width):
            ar = ag = ab = aa = 0.0
            for sy in range(SS):
                row = (y * SS + sy) * big_w
                for sx in range(SS):
                    r, g, b, a = buf[row + x * SS + sx]
                    f = a / 255.0
                    ar += r * f
                    ag += g * f
                    ab += b * f
                    aa += a
            if aa == 0:
                out.append((0, 0, 0, 0))
                continue
            alpha = aa / n
            scale = alpha / 255.0
            out.append((
                int(round(min(255, ar / n / scale))),
                int(round(min(255, ag / n / scale))),
                int(round(min(255, ab / n / scale))),
                int(round(alpha)),
            ))
    return out


def meter_png(remaining: float | None, style: str = "continuous", segments: int = 7,
              segment: float = 5, gap: float = 2, height: float = 8,
              radius: float = 1) -> bytes:
    """Render the meter for a *remaining* percentage."""
    segments = max(1, int(segments))
    width = segments * segment + (segments - 1) * gap
    w, h = int(round(width * SS)), int(round(height * SS))
    buf = [(0, 0, 0, 0)] * (w * h)
    fill = ramp_colour(100.0 - remaining if remaining is not None else None)
    ratio = 0.0 if remaining is None else max(0.0, min(100.0, remaining)) / 100.0

    if style == "continuous":
        # QuotaBar's capsule: the track is a full-width pill, the fill is its
        # own pill of max(3, ratio * width) points, so both ends stay round.
        fill_w = max(3.0, ratio * width) * SS
        for py in range(h):
            for px in range(w):
                if _inside_round_rect(px + 0.5, py + 0.5, 0, 0, w, h, h / 2):
                    buf[py * w + px] = TRACK
        if ratio > 0:
            r = h / 2
            for py in range(h):
                for px in range(int(min(fill_w, w))):
                    if _inside_round_rect(px + 0.5, py + 0.5, 0, 0, fill_w, h, r):
                        buf[py * w + px] = fill + (255,)
    else:
        lit = 0
        if ratio > 0:
            # Floor, like the text gauge: a segment lights up only when it is
            # fully available, so 93% does not read as a full bar.
            lit = max(1, int(segments * ratio))
        seg_w = segment * SS
        gap_w = gap * SS
        r = radius * SS
        for index in range(segments):
            x0 = index * (seg_w + gap_w)
            x1 = x0 + seg_w
            colour = fill + (255,) if index < lit else TRACK
            for py in range(h):
                for px in range(int(x0), int(x1)):
                    if _inside_round_rect(px + 0.5, py + 0.5, x0, 0, x1, h, r):
                        buf[py * w + px] = colour

    return _encode_png(int(round(width)), int(round(height)),
                       _downsample(buf, int(round(width)), int(round(height))))


def widget_payload(title: str, remaining: float | None, style: str = "continuous",
                   segments: int = 7, height: float = 8) -> str:
    """The JSON MTMR's shell widget understands: title plus meter image."""
    png = meter_png(remaining, style=style, segments=segments,
                    height=height)
    return json.dumps(
        {"title": title, "image": {"base64": base64.b64encode(png).decode("ascii")}},
        ensure_ascii=False,
        separators=(",", ":"),
    )
