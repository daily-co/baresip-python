#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Tones, WAV files and the analysis of received audio."""

import math
import random
from array import array

import pytest

from baresip_mcp import audio


def samples_of(pcm: bytes) -> array:
    out = array("h")
    out.frombytes(pcm)
    return out


def ulaw_round_trip(samples: array) -> array:
    """Quantize to G.711 mu-law and back, as a PCMU call does to every sample.

    The bit inversion of the wire format is left out: it cancels on decode.
    """
    out = array("h")
    for s in samples:
        magnitude = min(abs(s), 32635) + 0x84
        exponent = max(0, magnitude.bit_length() - 8)
        mantissa = (magnitude >> (exponent + 3)) & 0x0F
        value = (((mantissa << 3) + 0x84) << exponent) - 0x84
        out.append(-value if s < 0 else value)
    return out


@pytest.mark.parametrize("rate", [8000, 16000, 48000])
def test_a_tone_is_found_at_its_frequency_and_level(rate):
    found = audio.analyze(samples_of(audio.tone(1004, 1.0, rate, level_dbfs=-13)), rate)
    assert len(found.tones) == 1
    tone = found.tones[0]
    assert abs(tone.frequency_hz - 1004) <= 3
    assert abs(tone.level_dbfs - -13) <= 0.5
    assert tone.duration_s >= 0.95
    assert found.first_sound_s == 0


def test_a_tone_survives_g711():
    samples = ulaw_round_trip(samples_of(audio.tone(1004, 1.0, 8000)))
    tones = audio.analyze(samples, 8000).tones
    assert len(tones) == 1 and abs(tones[0].frequency_hz - 1004) <= 3


def test_two_tones_in_a_row_are_two_tones():
    pcm = audio.tone(440, 0.5, 8000) + bytes(8000) + audio.tone(1400, 0.5, 8000)
    tones = audio.analyze(samples_of(pcm), 8000).tones
    assert [round(t.frequency_hz, -1) for t in tones] == [440, 1400]
    assert abs(tones[1].start_s - 1.0) <= 0.05


def test_noise_and_chords_are_sound_but_not_tones():
    rng = random.Random(1)
    noise = array("h", (rng.randint(-8000, 8000) for _ in range(8000)))
    chord = array(
        "h",
        (
            int(
                4000
                * (
                    math.sin(2 * math.pi * 300 * i / 8000)
                    + math.sin(2 * math.pi * 1100 * i / 8000)
                    + math.sin(2 * math.pi * 2300 * i / 8000)
                )
            )
            for i in range(8000)
        ),
    )
    for samples in (noise, chord):
        found = audio.analyze(samples, 8000)
        assert found.sound_s >= 0.9
        assert found.tones == []


def test_silence_and_line_noise_are_no_sound():
    rng = random.Random(2)
    hiss = array("h", (rng.randint(-60, 60) for _ in range(8000)))
    found = audio.analyze(hiss, 8000)
    assert found.sound_s == 0 and found.first_sound_s is None and found.tones == []
    assert audio.analyze(array("h"), 8000).duration_s == 0


def test_resample_keeps_the_frequency():
    up = audio.resample(samples_of(audio.tone(700, 0.5, 8000)), 8000, 48000)
    assert len(up) == 24000
    assert abs(audio.analyze(up, 48000).tones[0].frequency_hz - 700) <= 3


@pytest.mark.parametrize("width,channels", [(1, 1), (2, 2), (3, 1)])
def test_read_wav_of_any_integer_pcm(tmp_path, width, channels):
    import wave

    mono = samples_of(audio.tone(500, 0.2, 16000))
    path = tmp_path / "in.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(16000)
        frames = bytearray()
        for s in mono:
            if width == 1:
                one = bytes([(s >> 8) + 128])
            elif width == 2:
                one = s.to_bytes(2, "little", signed=True)
            else:
                one = (s << 8).to_bytes(3, "little", signed=True)
            frames += one * channels
        w.writeframes(bytes(frames))
    samples, rate = audio.read_wav(path)
    assert rate == 16000 and len(samples) == len(mono)
    assert abs(audio.analyze(samples, rate).tones[0].frequency_hz - 500) <= 3


def test_read_wav_refuses_other_files(tmp_path):
    path = tmp_path / "x.wav"
    path.write_bytes(b"not a wav")
    with pytest.raises(ValueError, match="not a PCM WAV"):
        audio.read_wav(path)


def test_frequency_estimates_across_the_telephone_band():
    for frequency in (200, 300, 1004, 2600, 3400):
        found = audio.analyze(samples_of(audio.tone(frequency, 0.5, 8000)), 8000).tones
        assert len(found) == 1 and abs(found[0].frequency_hz - frequency) <= 0.01 * frequency
    assert audio.max_tone_hz(8000) == 3440


def test_extensible_wav_is_read_on_every_python(tmp_path):
    """24-bit and multichannel files carry WAVE_FORMAT_EXTENSIBLE, which the wave
    module only reads from Python 3.12."""
    mono = samples_of(audio.tone(800, 0.25, 48000))
    data = b"".join((s << 8).to_bytes(3, "little", signed=True) * 2 for s in mono)
    fmt = (
        (0xFFFE).to_bytes(2, "little")
        + (2).to_bytes(2, "little")
        + (48000).to_bytes(4, "little")
        + (48000 * 6).to_bytes(4, "little")
        + (6).to_bytes(2, "little")
        + (24).to_bytes(2, "little")
        + (22).to_bytes(2, "little")
        + (24).to_bytes(2, "little")
        + (3).to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + bytes.fromhex("000000001000800000aa00389b71")
    )
    body = b"WAVE" + b"fmt " + len(fmt).to_bytes(4, "little") + fmt
    body += b"LIST" + (4).to_bytes(4, "little") + b"INFO"  # a chunk to skip
    body += b"data" + len(data).to_bytes(4, "little") + data
    path = tmp_path / "ext.wav"
    path.write_bytes(b"RIFF" + len(body).to_bytes(4, "little") + body)
    assert audio.wav_seconds(path) == 0.25
    samples, rate = audio.read_wav(path)
    assert rate == 48000 and len(samples) == len(mono)
    assert abs(audio.analyze(samples, rate).tones[0].frequency_hz - 800) <= 8


def test_float_wav_is_refused(tmp_path):
    fmt = (3).to_bytes(2, "little") + (1).to_bytes(2, "little") + (8000).to_bytes(4, "little")
    fmt += (32000).to_bytes(4, "little") + (4).to_bytes(2, "little") + (32).to_bytes(2, "little")
    body = b"WAVE" + b"fmt " + len(fmt).to_bytes(4, "little") + fmt + b"data" + bytes(4)
    path = tmp_path / "float.wav"
    path.write_bytes(b"RIFF" + len(body).to_bytes(4, "little") + body)
    with pytest.raises(ValueError, match="not integer PCM"):
        audio.wav_seconds(path)


def test_write_wav_never_replaces_a_file(tmp_path):
    path = tmp_path / "taken.wav"
    path.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        audio.write_wav(path, array("h", [0, 1]), 8000)
    assert path.read_bytes() == b"keep"
