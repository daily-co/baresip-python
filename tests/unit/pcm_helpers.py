#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Sending a tone into one call and measuring it on another, for unit tests."""

import asyncio
import contextlib
import math
import struct
import time

from baresip.errors import BaresipError


def tone(freq: float, rate: int, channels: int, samples: int, start: int = 0) -> bytes:
    """``samples`` frames of a sine at ``freq``, the same on every channel."""
    out = bytearray()
    for i in range(samples):
        value = int(12000 * math.sin(2 * math.pi * freq * (start + i) / rate))
        out += struct.pack("<h", value) * channels
    return bytes(out)


def share_at(pcm: bytes, rate: int, channels: int, freq: float) -> tuple[float, float]:
    """(level, share of the energy at ``freq``) of the first channel of ``pcm``.

    The share is near 1 for a clean tone at ``freq`` and near 0 for silence,
    noise or another frequency. It is the median over 50 ms pieces: a frame
    the jitter buffer dropped or repeated shifts the tone's phase, which
    would cancel a measurement taken over the whole stretch.
    """
    count = len(pcm) // (2 * channels)
    if count < rate // 10:
        return 0.0, 0.0
    samples = struct.unpack(f"<{count * channels}h", pcm[: count * channels * 2])[::channels]
    step = 2 * math.pi * freq / rate
    piece = rate // 20
    shares, total = [], 0.0
    for start in range(0, count - piece + 1, piece):
        part = samples[start : start + piece]
        energy = sum(x * x for x in part)
        total += energy
        if not energy:
            shares.append(0.0)
            continue
        re = sum(x * math.cos(step * i) for i, x in enumerate(part))
        im = sum(x * math.sin(step * i) for i, x in enumerate(part))
        shares.append(2 * (re * re + im * im) / (piece * energy))
    shares.sort()
    return math.sqrt(total / count), shares[len(shares) // 2]


def drain(call) -> None:
    with contextlib.suppress(BaresipError):
        call.audio.read(1 << 20)


async def heard(sender, listener, freq: float, seconds: float = 1.0) -> tuple[float, float]:
    """Send a tone on ``sender`` for ``seconds``; what ``listener`` receives of it."""
    out = sender.audio.info()
    rate, channels, frame = out.tx_sample_rate, out.tx_channels, out.tx_sample_rate // 50
    got = bytearray()
    position, tick = 0, time.monotonic()
    # Let the tone reach the listener before measuring: the first part of a
    # second holds whatever was in flight.
    for i in range(int((seconds + 0.5) * 50)):
        with contextlib.suppress(BaresipError):
            sender.audio.write(tone(freq, rate, channels, frame, position))
        position += frame
        if i == 25:
            drain(listener)
        elif i > 25:
            with contextlib.suppress(BaresipError):
                got += listener.audio.read(1 << 16)
        tick += 0.02
        await asyncio.sleep(max(0.0, tick - time.monotonic()))
    info = listener.audio.info()
    return share_at(bytes(got), info.rx_sample_rate, info.rx_channels, freq)
