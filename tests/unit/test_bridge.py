#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Two calls bridged: each far end hears the other, and Python is out of the path.

    caller  --first call-->  bot  --second call-->  target

All three are user agents of one runtime. The bot bridges its two calls;
the caller and the target are driven from the test to send a tone and to
measure what arrives.
"""

import asyncio

import pytest

native = pytest.importorskip("baresip._native")

from pcm_helpers import (
    COARSE_TIMERS,
    STRAY_FRAMES,
    carries,
    drain,
    heard,
    short_frames_keep_pace,
    steady_timers,
)

from baresip import AudioBridged, BridgeError, CallState, Event, StaleHandleError

ALL = ("opus/48000/2", "g722/16000/1", "pcmu", "pcma", "L16/44100/1")
G722, OPUS = "g722/16000/1", "opus/48000/2"

# A tone that arrived whole, and what counts as nothing.
HEARD, SILENT = 0.8, 200


class Legs:
    """The four ends of the two calls."""

    def __init__(self, caller, first, second, target):
        self.caller, self.first, self.second, self.target = caller, first, second, target


@pytest.fixture
async def legs(local_stack):
    agent, own, _ = local_stack

    async def connect(
        caller_codec="pcmu",
        target_codec="pcmu",
        encrypt_first=False,
        ptimes=None,
    ):
        """Set up both calls.

        ``ptimes`` is ``(first, second)``: the frame length of each call in
        milliseconds. Both ends of a call send frames of the length the
        side that placed it asks for: the caller for the first call, the
        bot for the second.
        """
        first_ptime, second_ptime = ptimes or (20, 20)
        enc = {"media_encryption": "srtp"} if encrypt_first else {}
        caller = await agent(
            "c", audio_codecs=(caller_codec,), extra_params=(f"ptime={first_ptime}",), **enc
        )
        bot = await agent("b", audio_codecs=ALL, **enc)
        # The bot's call to the target is never encrypted, so with
        # ``encrypt_first`` the two calls differ.
        bot_out = await agent("b2", audio_codecs=ALL, extra_params=(f"ptime={second_ptime}",))
        target = await agent("t", audio_codecs=(target_codec,))
        at_bot, at_target = asyncio.Queue(), asyncio.Queue()
        bot.on_incoming(at_bot.put_nowait)
        target.on_incoming(at_target.put_nowait)

        caller_call = await caller.dial(f"sip:b@{own}")
        first = await asyncio.wait_for(at_bot.get(), 5)
        await first.answer()
        await caller_call.wait_established()
        await first.wait_established()
        second = await bot_out.dial(f"sip:t@{own}")
        target_call = await asyncio.wait_for(at_target.get(), 5)
        await target_call.answer()
        await second.wait_established()
        await target_call.wait_established()
        return Legs(caller_call, first, second, target_call)

    return connect


def closed(call) -> asyncio.Future:
    future = asyncio.get_running_loop().create_future()
    call.on(lambda e: e.event is Event.CALL_CLOSED and not future.done() and future.set_result(0))
    return future


@pytest.mark.parametrize(
    ("caller_codec", "target_codec"),
    [
        ("pcmu", "pcmu"),
        (G722, "pcmu"),
        (OPUS, "pcmu"),
        (OPUS, G722),
        ("pcma", OPUS),
    ],
)
async def test_bridged_calls_hear_each_other(legs, caller_codec, target_codec):
    calls = await legs(caller_codec, target_codec)
    level, _ = await heard(calls.caller, calls.target, 440)
    assert level < SILENT, "the target heard the caller before the bridge"

    await calls.first.bridge(calls.second)

    _, share = await heard(calls.caller, calls.target, 440)
    assert share > HEARD
    _, share = await heard(calls.target, calls.caller, 1000)
    assert share > HEARD


async def test_one_call_encrypted_and_the_other_not(legs):
    calls = await legs(G722, "pcmu", encrypt_first=True)

    await calls.first.bridge(calls.second)

    _, share = await heard(calls.caller, calls.target, 440)
    assert share > HEARD
    _, share = await heard(calls.target, calls.caller, 1000)
    assert share > HEARD


@pytest.mark.parametrize(
    "ptimes",
    [
        pytest.param((10, 20), marks=short_frames_keep_pace),
        pytest.param((10, 30), marks=short_frames_keep_pace),
        (30, 20),
        pytest.param((40, 10), marks=short_frames_keep_pace),
        (20, 60),
    ],
)
async def test_calls_with_different_packet_lengths(legs, ptimes):
    # The bot receives frames of one length on a call and sends frames of
    # another on the other: a frame is never sent part audio, part silence.
    calls = await legs(ptimes=ptimes)
    for call in (calls.caller, calls.first):
        assert call.audio.info().tx_ptime_ms == ptimes[0]
    for call in (calls.second, calls.target):
        assert call.audio.info().tx_ptime_ms == ptimes[1]
    await calls.first.bridge(calls.second)
    await heard(calls.caller, calls.target, 440, seconds=0.5)  # the rings settle
    before = [c.audio.stats() for c in (calls.first, calls.second)]

    # A coarse-timer runner ticks the two sides unevenly, so the bridge emits
    # more silence and the far end hears a smaller share of the tone (measured
    # there: up to 11 silence frames and a 0.66 share where a real Mac holds 0
    # and ~1.0). These floors only guard against a leg that carries nothing;
    # the exact figures are at the runner's mercy.
    heard_floor = 0.5 if COARSE_TIMERS else HEARD
    silence_allowed = 20 if COARSE_TIMERS else 5

    _, share = await heard(calls.caller, calls.target, 440)
    assert share > heard_floor
    _, share = await heard(calls.target, calls.caller, 1000)
    assert share > heard_floor

    for call, was in zip((calls.first, calls.second), before, strict=True):
        now = call.audio.stats()
        assert now.tx_starved_frames == was.tx_starved_frames
        assert now.tx_silence_frames - was.tx_silence_frames <= silence_allowed
        # A long frame arrives as three of the other call's at once, which
        # a late tick can push over the bridge's limit: a frame or two.
        assert now.bridge_dropped_frames - was.bridge_dropped_frames <= max(STRAY_FRAMES, 5)


async def test_calls_whose_rates_cannot_be_converted_are_not_bridged(legs):
    # 44.1 kHz is no whole multiple of 8 kHz.
    calls = await legs("L16/44100/1", "pcmu")

    with pytest.raises(BridgeError, match="whole multiple"):
        await calls.first.bridge(calls.second)

    assert calls.first.bridged_with is None
    assert await carries(calls.caller, calls.first, 440), "the refused bridge took the bot's audio"


async def test_two_calls_at_the_same_unusual_rate_are_bridged(legs):
    calls = await legs("L16/44100/1", "L16/44100/1")

    await calls.first.bridge(calls.second)

    assert await carries(calls.caller, calls.target, 440)
    assert calls.first.audio.stats().bridge_frames > 50


async def test_the_application_hears_and_sends_nothing_while_bridged(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    drain(calls.first)
    drain(calls.second)

    await heard(calls.caller, calls.target, 440)

    assert calls.first.audio.read(1 << 16) == b""
    assert calls.second.audio.read(1 << 16) == b""
    with pytest.raises(AudioBridged):
        calls.first.audio.write(b"\0" * 320)
    with pytest.raises(AudioBridged):
        calls.second.audio.flush_tx()


async def test_audio_queued_before_the_bridge_is_discarded(legs):
    calls = await legs()
    info = calls.second.audio.info()
    queued = calls.second.audio.write(b"\1\0" * info.tx_sample_rate)  # a second of audio

    await calls.first.bridge(calls.second)
    await asyncio.sleep(0.2)

    assert calls.second.audio.stats().tx_flushed_bytes > queued // 2


async def test_each_call_names_the_one_it_is_bridged_with(legs):
    calls = await legs()
    assert calls.first.bridged_with is None

    await calls.first.bridge(calls.second)

    assert calls.first.bridged_with is calls.second
    assert calls.second.bridged_with is calls.first


async def test_a_bridge_counts_the_frames_it_carries(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)

    await heard(calls.caller, calls.target, 440)

    for call in (calls.first, calls.second):
        stats = call.audio.stats()
        assert stats.bridge_frames > 50  # more than a second of 20 ms frames
        assert stats.bridge_dropped_frames <= STRAY_FRAMES


async def test_a_held_call_is_silent_to_the_other_and_returns(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)

    await calls.caller.hold()
    await asyncio.sleep(1.0)
    level, _ = await heard(calls.caller, calls.target, 440)
    assert level < SILENT

    await calls.caller.resume()
    await asyncio.sleep(1.5)
    _, share = await heard(calls.caller, calls.target, 440)
    assert share > HEARD
    assert calls.first.bridged_with is calls.second


async def test_unbridge_gives_the_audio_back_to_the_application(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)

    await calls.second.unbridge()

    assert calls.first.bridged_with is None and calls.second.bridged_with is None
    _, share = await heard(calls.caller, calls.first, 440)
    assert share > HEARD, "the bot does not hear the caller again"
    level, _ = await heard(calls.caller, calls.target, 440)
    assert level < SILENT, "the target still hears the caller"
    _, share = await heard(calls.second, calls.target, 1000)
    assert share > HEARD, "the bot cannot speak to the target again"


async def test_unbridge_of_a_call_in_no_bridge_does_nothing(legs):
    calls = await legs()

    await calls.first.unbridge()

    assert calls.first.bridged_with is None


async def test_a_bridge_ends_when_one_call_closes(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    first_closed = closed(calls.first)

    await calls.caller.hangup()
    await asyncio.wait_for(first_closed, 5)

    assert calls.second.bridged_with is None
    assert calls.second.state is CallState.ESTABLISHED
    _, share = await heard(calls.target, calls.second, 1000)
    assert share > HEARD, "the bot does not hear the target after the caller left"


async def test_a_call_bridges_again_after_its_bridge_ended(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    await calls.first.unbridge()

    await calls.second.bridge(calls.first)

    _, share = await heard(calls.target, calls.caller, 1000)
    assert share > HEARD


async def test_a_call_cannot_be_bridged_with_itself(legs):
    calls = await legs()

    with pytest.raises(ValueError):
        await calls.first.bridge(calls.first)


async def test_a_bridged_call_cannot_be_bridged_again(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)

    with pytest.raises(BridgeError, match="already bridged"):
        await calls.first.bridge(calls.caller)
    with pytest.raises(BridgeError, match="already bridged"):
        await calls.target.bridge(calls.second)
    assert calls.first.bridged_with is calls.second


async def test_a_call_that_is_not_answered_cannot_be_bridged(local_stack, legs):
    agent, own, _ = local_stack
    calls = await legs()
    ringer = await agent("r")
    await agent("quiet")
    ringing = await ringer.dial(f"sip:quiet@{own}")
    await asyncio.sleep(0.3)

    with pytest.raises(BridgeError, match="established"):
        await calls.first.bridge(ringing)
    assert calls.first.bridged_with is None
    await ringing.hangup()


async def test_a_closed_call_cannot_be_bridged(legs):
    calls = await legs()
    gone = closed(calls.second)
    await calls.target.hangup()
    await asyncio.wait_for(gone, 5)

    with pytest.raises(StaleHandleError):
        await calls.first.bridge(calls.second)


async def skew(call, ppm: int, warn_secs: int = 2) -> None:
    """Run ``call``'s transmit clock fast by ``ppm`` (slow when negative), as
    a far end with another clock would, and warn about slips every
    ``warn_secs`` in place of every minute."""
    ev, _ = await call._runtime.cmd(
        native.lib.BP_CMD_TEST_BRIDGE, args=f"{call.handle} {ppm} {warn_secs}"
    )
    assert ev == native.lib.BP_EV_DONE


def bridge_warnings(call) -> list:
    got: list = []
    call.on_audio_warning(lambda w: got.append(w) if w.direction == "bridge" else None)
    return got


@steady_timers
async def test_a_bridge_between_equal_clocks_does_not_slip(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    await skew(calls.second, 0)
    warned = bridge_warnings(calls.first) + bridge_warnings(calls.second)
    await heard(calls.caller, calls.target, 440, seconds=0.5)  # the rings settle
    before = [c.audio.stats() for c in (calls.first, calls.second)]

    await heard(calls.caller, calls.target, 440, seconds=4.0)

    for call, was in zip((calls.first, calls.second), before, strict=True):
        now = call.audio.stats()
        assert now.bridge_dropped_frames == was.bridge_dropped_frames
        # A tick that comes a moment early finds nothing: a frame now and
        # then, which is not a slip and is not warned about.
        assert now.bridge_gap_frames - was.bridge_gap_frames <= 2
    assert not warned


async def test_a_call_that_sends_slower_than_the_other_delivers_drops_frames(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    warned = bridge_warnings(calls.first)
    await skew(calls.second, -50_000)  # the bot sends to the target 5% slow

    _, share = await heard(calls.caller, calls.target, 440, seconds=6.0)

    stats = calls.first.audio.stats()
    assert stats.bridge_dropped_frames >= 3, "no frame was dropped for the slower call"
    assert share > HEARD, "the audio between the slips is damaged"
    assert warned and "frame(s) dropped" in warned[0].message
    # The buffer between the calls stays at its limit: delay does not build up.
    info = calls.second.audio.info()
    limit = info.tx_sample_rate * info.tx_channels * 2 * 120 // 1000
    assert calls.second.audio.stats().tx_buffered <= limit + info.tx_sample_rate // 25 * 2


async def test_a_call_that_sends_faster_than_the_other_delivers_fills_gaps(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    warned = bridge_warnings(calls.second)
    await skew(calls.second, 50_000)  # the bot sends to the target 5% fast

    _, share = await heard(calls.caller, calls.target, 440, seconds=4.0)

    stats = calls.second.audio.stats()
    assert stats.bridge_gap_frames >= 3, "no gap was counted for the faster call"
    assert calls.first.audio.stats().bridge_dropped_frames <= STRAY_FRAMES
    assert share > HEARD, "the audio between the slips is damaged"
    assert warned and "silence inserted" in warned[0].message


@steady_timers
async def test_a_hold_is_not_counted_as_a_slip(legs):
    calls = await legs()
    await calls.first.bridge(calls.second)
    await skew(calls.second, 0)
    warned = bridge_warnings(calls.first) + bridge_warnings(calls.second)
    await heard(calls.caller, calls.target, 440, seconds=0.5)

    await calls.caller.hold()
    await asyncio.sleep(2.5)
    await calls.caller.resume()
    await asyncio.sleep(1.0)
    await heard(calls.caller, calls.target, 440, seconds=1.0)

    for call in (calls.first, calls.second):
        stats = call.audio.stats()
        assert stats.bridge_dropped_frames == 0
        assert stats.bridge_gap_frames <= 3  # at most the edge of the hold
    assert not warned or all("0 frame(s) dropped" in w.message for w in warned)
