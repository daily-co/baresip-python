#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Audio helpers: test tones, WAV files, and what a stretch of audio holds.

Everything works on signed 16-bit little-endian PCM, the format baresip-python
reads and writes, in pure Python: the standard library's ``audioop`` is gone
from Python 3.13, and a test tool does not need numpy.
"""

import math
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

# A frame of analysis, in seconds: one RTP packet's worth at the usual ptime.
FRAME_S = 0.02

# Frames quieter than this hold no sound worth reporting. Line noise and
# comfort noise sit well below it; speech and test tones well above.
SOUND_THRESHOLD_DBFS = -45.0

# A frame is a pure tone when this share of its energy sits at one
# frequency. Speech never comes close; a sine through G.711 stays above it.
TONE_PURITY = 0.8

# The lowest tone found: a 20 ms frame must hold three of its cycles.
MIN_TONE_HZ = 200

# The shortest tone reported, so a vowel that happens to be pure for a
# frame or two is not mistaken for one.
MIN_TONE_S = 0.1

FULL_SCALE = 32767


def max_tone_hz(sample_rate: int) -> int:
    """The highest tone a call at this rate carries and the analysis measures well.

    3440 Hz on an 8 kHz call, the top of the telephone band.
    """
    return int(sample_rate * 0.43)


def tone(
    frequency_hz: float,
    seconds: float,
    sample_rate: int,
    channels: int = 1,
    level_dbfs: float = -13.0,
) -> bytes:
    """Generate a sine wave as PCM.

    Args:
        frequency_hz: The tone's frequency.
        seconds: Its length.
        sample_rate: Samples per second of the PCM to produce.
        channels: Interleaved channels; every channel carries the tone.
        level_dbfs: The RMS level, in dB below full scale; the peak is 3 dB higher.

    Returns:
        The PCM, signed 16-bit little-endian.
    """
    amplitude = min(FULL_SCALE, FULL_SCALE * 10 ** (level_dbfs / 20) * math.sqrt(2))
    step = 2 * math.pi * frequency_hz / sample_rate
    n = int(seconds * sample_rate)
    out = array("h")
    for i in range(n):
        value = int(amplitude * math.sin(step * i))
        for _ in range(channels):
            out.append(value)
    return out.tobytes()


def _wav_format(f) -> tuple[int, int, int, int]:
    """Read a WAV header up to its sample data.

    Returns the format (channels, sample rate, bytes per sample) and the
    length of the sample data, with the file positioned at its start. Read
    here rather than with the ``wave`` module, which takes the extensible
    header of 24-bit and multichannel files only from Python 3.12 on.
    """
    if f.read(4) != b"RIFF" or (f.read(4), f.read(4))[1] != b"WAVE":
        raise ValueError("not a WAV file")
    fmt = None
    while True:
        head = f.read(8)
        if len(head) < 8:
            raise ValueError("no sample data")
        chunk, size = head[:4], int.from_bytes(head[4:], "little")
        if chunk == b"fmt ":
            body = f.read(size + size % 2)
            tag = int.from_bytes(body[0:2], "little")
            if tag == 0xFFFE and len(body) >= 26:  # extensible: the real tag leads the GUID
                tag = int.from_bytes(body[24:26], "little")
            if tag != 1:
                raise ValueError("not integer PCM (it may be compressed or floating point)")
            channels = int.from_bytes(body[2:4], "little")
            rate = int.from_bytes(body[4:8], "little")
            width = int.from_bytes(body[14:16], "little") // 8
            if not channels or not rate or width not in (1, 2, 3, 4):
                raise ValueError("an unsupported sample format")
            fmt = (channels, rate, width)
        elif chunk == b"data":
            if fmt is None:
                raise ValueError("sample data before the format")
            return (*fmt, size)
        else:
            f.seek(size + size % 2, 1)


def wav_seconds(path: Path) -> float:
    """How long a PCM WAV file plays, read from its header alone.

    Raises:
        ValueError: the file is not integer PCM WAV.
    """
    with open(path, "rb") as f:
        try:
            channels, rate, width, size = _wav_format(f)
        except ValueError as exc:
            raise ValueError(f"{path} is not a PCM WAV file: {exc}") from None
    return size / (channels * rate * width)


def read_wav(path: Path) -> tuple[array, int]:
    """Read a PCM WAV file as mono 16-bit samples.

    Args:
        path: The file. 8-, 16-, 24- or 32-bit integer PCM, any channel count.

    Returns:
        The samples, mixed down to one channel, and the file's sample rate.

    Raises:
        ValueError: the file is not integer PCM WAV.
    """
    with open(path, "rb") as f:
        try:
            channels, rate, width, size = _wav_format(f)
        except ValueError as exc:
            raise ValueError(f"{path} is not a PCM WAV file: {exc}") from None
        data = f.read(size)
    data = data[: len(data) - len(data) % (width * channels)]

    if width == 1:  # unsigned 8-bit
        samples = array("h", ((b - 128) << 8 for b in data))
    elif width == 2:
        samples = array("h")
        samples.frombytes(data)
    else:  # keep the top 16 bits
        samples = array(
            "h",
            (
                int.from_bytes(data[i + width - 2 : i + width], "little", signed=True)
                for i in range(0, len(data), width)
            ),
        )
    return to_mono(samples, channels), rate


def to_mono(samples: array, channels: int) -> array:
    """Mix interleaved samples down to one channel."""
    if channels == 1:
        return samples
    return array(
        "h", (sum(samples[i : i + channels]) // channels for i in range(0, len(samples), channels))
    )


def resample(samples: array, rate_in: int, rate_out: int) -> array:
    """Change the sample rate of mono samples by linear interpolation.

    Good enough for prompts and tones played into a phone call, whose
    codec band-limits far more than interpolation blurs.
    """
    if rate_in == rate_out or not samples:
        return samples
    n_out = int(len(samples) * rate_out / rate_in)
    ratio = rate_in / rate_out
    last = len(samples) - 1
    out = array("h", bytes(2 * n_out))
    for i in range(n_out):
        pos = i * ratio
        j = int(pos)
        frac = pos - j
        a = samples[j]
        b = samples[j + 1] if j < last else a
        out[i] = int(a + (b - a) * frac)
    return out


def to_channels(samples: array, channels: int) -> array:
    """Repeat mono samples across interleaved channels."""
    if channels == 1:
        return samples
    out = array("h")
    for s in samples:
        out.extend([s] * channels)
    return out


def write_wav(path: Path, samples: array, sample_rate: int) -> None:
    """Write mono 16-bit samples as a new WAV file; an existing file is never replaced."""
    with open(path, "xb") as f, wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(samples.tobytes())


def level_dbfs(samples) -> float:
    """The RMS level of samples in dB below full scale (-120 for silence)."""
    if not samples:
        return -120.0
    power = sum(s * s for s in samples) / len(samples)
    if power <= 0:
        return -120.0
    return max(-120.0, 10 * math.log10(power / (FULL_SCALE * FULL_SCALE)))


def _tone_frequency(frame, sample_rate: int) -> float | None:
    """The frequency of a frame that is one pure tone, else None.

    The zero crossings estimate the frequency; a Goertzel filter at that
    frequency then measures how much of the frame's energy it holds.
    """
    n = len(frame)
    crossings = []
    for i in range(1, n):
        a, b = frame[i - 1], frame[i]
        if a < 0 <= b:  # rising crossings only: one per cycle
            crossings.append(i - 1 + (-a / (b - a)))
    if len(crossings) < 3:
        return None
    frequency = (len(crossings) - 1) * sample_rate / (crossings[-1] - crossings[0])
    if frequency >= sample_rate / 2:
        return None

    w = 2 * math.pi * frequency / sample_rate
    coeff = 2 * math.cos(w)
    s1 = s2 = 0.0
    for x in frame:
        s1, s2 = x + coeff * s1 - s2, s1
    tone_power = (s1 * s1 + s2 * s2 - coeff * s1 * s2) * 2 / n
    total_power = sum(x * x for x in frame)
    if total_power <= 0 or tone_power / total_power < TONE_PURITY:
        return None
    return frequency


@dataclass(frozen=True)
class Tone:
    """A pure tone found in received audio.

    Parameters:
        frequency_hz: Its frequency, to within about 1%.
        level_dbfs: Its RMS level in dB below full scale.
        start_s: When it began, in seconds from the start of the audio.
        duration_s: How long it lasted.
    """

    frequency_hz: float
    level_dbfs: float
    start_s: float
    duration_s: float


@dataclass(frozen=True)
class Analysis:
    """What a stretch of received audio holds.

    Parameters:
        duration_s: The audio's length.
        sound_s: Seconds of it louder than line noise: speech, music or tones.
        first_sound_s: When sound first appeared, None if it never did.
        peak_level_dbfs: The loudest frame's RMS level.
        tones: The pure tones in it, in order.
    """

    duration_s: float
    sound_s: float
    first_sound_s: float | None
    peak_level_dbfs: float
    tones: list[Tone]

    def as_dict(self) -> dict:
        """The analysis as plain JSON-ready values, rounded for reading."""
        return {
            "duration_s": round(self.duration_s, 2),
            "sound_s": round(self.sound_s, 2),
            "first_sound_s": None if self.first_sound_s is None else round(self.first_sound_s, 2),
            "peak_level_dbfs": round(self.peak_level_dbfs, 1),
            "tones": [
                {
                    "frequency_hz": round(t.frequency_hz),
                    "level_dbfs": round(t.level_dbfs, 1),
                    "start_s": round(t.start_s, 2),
                    "duration_s": round(t.duration_s, 2),
                }
                for t in self.tones
            ],
        }


def analyze(samples: array, sample_rate: int) -> Analysis:
    """Measure the sound and find the pure tones in mono samples.

    Args:
        samples: Mono 16-bit samples.
        sample_rate: Their rate.

    Returns:
        The analysis.
    """
    size = max(1, int(sample_rate * FRAME_S))
    sound_frames = 0
    first_sound = None
    peak = -120.0
    tones: list[Tone] = []
    run: list[tuple[int, float, float]] = []  # (frame index, frequency, level)

    def close_run() -> None:
        if len(run) * FRAME_S >= MIN_TONE_S:
            tones.append(
                Tone(
                    frequency_hz=sum(f for _, f, _ in run) / len(run),
                    level_dbfs=sum(lv for _, _, lv in run) / len(run),
                    start_s=run[0][0] * FRAME_S,
                    duration_s=len(run) * FRAME_S,
                )
            )
        run.clear()

    n_frames = len(samples) // size
    for k in range(n_frames):
        frame = samples[k * size : (k + 1) * size]
        level = level_dbfs(frame)
        peak = max(peak, level)
        frequency = None
        if level >= SOUND_THRESHOLD_DBFS:
            sound_frames += 1
            if first_sound is None:
                first_sound = k * FRAME_S
            frequency = _tone_frequency(frame, sample_rate)
        if frequency is not None and (not run or abs(frequency - run[-1][1]) <= 0.03 * frequency):
            run.append((k, frequency, level))
            continue
        close_run()
        if frequency is not None:
            run.append((k, frequency, level))
    close_run()

    return Analysis(
        duration_s=len(samples) / sample_rate,
        sound_s=sound_frames * FRAME_S,
        first_sound_s=first_sound,
        peak_level_dbfs=peak,
        tones=tones,
    )
