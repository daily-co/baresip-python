#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""The tools, through an in-memory MCP client, against a fake binding."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from baresip import RegistrationError
from fakes import FakeBinding
from mcp import Client

from baresip_mcp.phone import Phone
from baresip_mcp.server import build_server
from baresip_mcp.settings import Settings

PASSWORD = "s3cret-Pa55"


def settings(**overrides) -> Settings:
    values = {
        "user": "1001",
        "password": PASSWORD,
        "domain": "pbx.example.com",
        "stun_server": None,
    }
    values.update(overrides)
    return Settings(**values)


@asynccontextmanager
async def connected(binding=None, **overrides):
    binding = binding or FakeBinding()
    phone = Phone(
        settings(**overrides),
        runtime_factory=binding.runtime_factory,
        ua_factory=binding.ua_factory,
    )
    async with Client(build_server(phone)) as client:
        yield client, binding, phone


async def call(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    if result.is_error:
        return {"error": " ".join(c.text for c in result.content)}
    return result.structured_content


async def test_tools_and_their_hints():
    async with connected() as (client, _, _):
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {
        "dial",
        "answer",
        "hangup",
        "send_dtmf",
        "play_tone",
        "play_wav",
        "record_wav",
        "transfer",
        "list_calls",
        "call_status",
        "wait_for_event",
    }
    assert tools["dial"].annotations.open_world_hint is True
    assert tools["list_calls"].annotations.read_only_hint is True
    assert tools["hangup"].annotations.destructive_hint is True


async def test_start_registers_with_a_refer_proof_agent():
    async with connected() as (_, binding, _):
        assert binding.ua.registered
        assert binding.transfer_policy == "reject"
        assert binding.account.extra_params == ()
    assert binding.runtime.closed


async def test_stun_is_on_unless_turned_off():
    binding = FakeBinding()
    async with connected(binding, stun_server="stun:stun.example.com:3478"):
        assert binding.account.extra_params == (
            "medianat=stun",
            "stunserver=stun:stun.example.com:3478",
        )


async def test_trunk_mode_does_not_register():
    async with connected(reg_interval=0) as (client, binding, _):
        assert not binding.ua.registered
        assert (await call(client, "dial", to="1002"))["connected"] is True


async def test_dial_echo_and_hear_the_tone_back():
    async with connected() as (client, binding, _):
        dialed = await call(client, "dial", to="9196", headers={"X-Test": "1"})
        assert dialed == {
            "call_id": "c1",
            "to": "sip:9196@pbx.example.com",
            "connected": True,
            "outcome": "answered",
        }
        assert binding.ua.calls[0].dial_headers == {"X-Test": "1"}
        played = await call(client, "play_tone", call_id="c1", frequency_hz=1004, seconds=0.5)
        tones = played["heard_meanwhile"]["tones"]
        assert len(tones) == 1 and abs(tones[0]["frequency_hz"] - 1004) <= 5
        assert abs(tones[0]["level_dbfs"] - -13) <= 1


async def test_dial_busy_is_an_outcome_not_an_error():
    async with connected() as (client, binding, _):
        binding.ua.next_outcome = "busy"
        dialed = await call(client, "dial", to="9486")
        assert dialed["connected"] is False and dialed["outcome"] == "busy"
        status = await call(client, "call_status", call_id="c1")
        assert status["state"] == "ended" and status["ended_because"] == "rejected"


async def test_allowlist_covers_dial_and_transfer():
    async with connected(allow=("+1555*", "sip:*@pbx.example.com")) as (client, binding, _):
        refused = await call(client, "dial", to="sip:x@elsewhere.example.org")
        assert "not allowed" in refused["error"]
        assert binding.ua.calls == []
        assert (await call(client, "dial", to="+15550001"))["connected"]
        refused = await call(client, "transfer", call_id="c1", target="sip:9@evil.example.org")
        assert "not allowed" in refused["error"]


async def test_call_limit():
    async with connected(max_calls=1) as (client, _, _):
        await call(client, "dial", to="1")
        assert "Already 1 calls" in (await call(client, "dial", to="2"))["error"]


async def test_dtmf_both_ways_and_digit_events():
    async with connected() as (client, binding, _):
        await call(client, "dial", to="ivr")
        assert (await call(client, "send_dtmf", call_id="c1", digits="12#"))["sent"] == "12#"
        assert binding.ua.calls[0].dtmf_sent == ["12#"]
        assert (
            "Digits must be"
            in (await call(client, "send_dtmf", call_id="c1", digits="1;2"))["error"]
        )
        binding.ua.calls[0].press("5")
        event = await call(client, "wait_for_event", timeout_s=1)
        assert event["event"] == "digit" and event["digit"] == "5"
        assert (await call(client, "call_status", call_id="c1"))["digits_received"] == "5"


async def test_incoming_call_answered_through_events():
    async with connected() as (client, binding, _):
        binding.ua.ring("sip:alice@example.com", {"X-Case": "7"})
        event = await call(client, "wait_for_event", timeout_s=1)
        assert event["event"] == "incoming" and event["peer"] == "sip:alice@example.com"
        assert event["headers"] == {"X-Case": "7"}
        answered = await call(client, "answer")
        assert answered["state"] == "connected" and answered["direction"] == "inbound"
        assert (await call(client, "wait_for_event", timeout_s=0.1))["timed_out"] is True
        binding.ua.calls[0].close(__import__("baresip").CloseCause.REMOTE_HANGUP)
        event = await call(client, "wait_for_event", call_id="c1", timeout_s=1)
        assert event["event"] == "ended" and event["cause"] == "remote_hangup"


async def test_answer_with_nothing_ringing():
    async with connected() as (client, _, _):
        assert "No call is ringing" in (await call(client, "answer"))["error"]


async def test_record_reply_until_silence(tmp_path):
    async with connected(recordings=tmp_path) as (client, binding, _):
        await call(client, "dial", to="bot")
        fake = binding.ua.calls[0]

        async def bot_replies():
            await asyncio.sleep(0.1)
            from baresip_mcp import audio

            fake.audio.rx += bytes(int(8000 * 2 * 0.3))  # a line is silent before a reply
            fake.audio.rx += audio.tone(440, 0.5, 8000)
            fake.audio.rx += bytes(8000 * 2 * 3)  # then silence

        task = asyncio.get_running_loop().create_task(bot_replies())
        result = await call(client, "record_wav", call_id="c1", seconds=10, stop_after_silence=0.5)
        await task
    assert result["stopped_because"] == "silence"
    assert 0.2 <= result["first_sound_s"] <= 0.5
    assert [round(t["frequency_hz"] / 10) for t in result["tones"]] == [44]
    assert result["path"].startswith(str(tmp_path))


async def test_play_wav_converts_the_file(tmp_path):
    from array import array

    from baresip_mcp import audio

    path = tmp_path / "prompt.wav"
    samples = array("h")
    samples.frombytes(audio.tone(600, 0.5, 16000))
    audio.write_wav(path, samples, 16000)
    async with connected() as (client, _, _):
        await call(client, "dial", to="echo")
        played = await call(client, "play_wav", call_id="c1", path=str(path))
        assert played["seconds"] == 0.5
        assert abs(played["heard_meanwhile"]["tones"][0]["frequency_hz"] - 600) <= 5
        assert (
            "No file"
            in (await call(client, "play_wav", call_id="c1", path=str(tmp_path / "missing.wav")))[
                "error"
            ]
        )


async def test_transfer_success_and_refusal():
    async with connected() as (client, binding, _):
        await call(client, "dial", to="a")
        refused = await call(client, "transfer", call_id="c1", target="refuse")
        assert refused["transferred"] is False and "603" in refused["reason"]
        done = await call(client, "transfer", call_id="c1", target="desk")
        assert done == {"call_id": "c1", "target": "sip:desk@pbx.example.com", "transferred": True}
        assert binding.ua.calls[0].transferred_to == "sip:desk@pbx.example.com"


async def test_time_limit_hangs_up():
    async with connected(max_call_s=1) as (client, _, _):
        await call(client, "dial", to="long")
        event = await call(client, "wait_for_event", timeout_s=3)
        assert event["event"] == "time_limit"
        assert (await call(client, "wait_for_event", timeout_s=3))["event"] == "ended"


async def test_unknown_call_and_tool_on_ended_call():
    async with connected() as (client, _, _):
        assert "No call 'c9'" in (await call(client, "hangup", call_id="c9"))["error"]
        await call(client, "dial", to="x")
        await call(client, "hangup", call_id="c1")
        assert "has ended" in (await call(client, "play_tone", call_id="c1"))["error"]


async def test_close_hangs_up_open_calls():
    async with connected() as (client, binding, _):
        await call(client, "dial", to="x")
    assert binding.ua.calls[0].close_cause.value == "local_hangup"


@pytest.mark.parametrize("phone_kwargs", ["settings_error", "start_error"])
async def test_a_phone_that_cannot_start_explains_in_every_tool(phone_kwargs):
    if phone_kwargs == "settings_error":
        phone = Phone(None, "Missing SIP_PASSWORD: set it in the MCP client's configuration")
    else:
        binding = FakeBinding(register_error=RegistrationError(f"403 for {PASSWORD}"))
        phone = Phone(
            settings(), runtime_factory=binding.runtime_factory, ua_factory=binding.ua_factory
        )
    async with Client(build_server(phone)) as client:
        dialed = await call(client, "dial", to="1002")
        listed = await call(client, "list_calls")
    text = dialed["error"] + str(listed)
    assert ("Missing SIP_PASSWORD" if phone_kwargs == "settings_error" else "403") in text
    assert PASSWORD not in text
    assert "phone_error" in listed


async def test_call_defining_headers_are_refused():
    async with connected() as (client, binding, _):
        refused = await call(client, "dial", to="1002", headers={"Route": "<sip:evil;lr>"})
        assert "Route header cannot be set" in refused["error"]
        smuggled = await call(
            client, "dial", to="1002", headers={"X-Foo": "a\r\nRoute: <sip:evil;lr>"}
        )
        assert "one-line value" in smuggled["error"]
        bad_name = await call(client, "dial", to="1002", headers={"X Foo": "a"})
        assert "one-line value" in bad_name["error"]
        assert binding.ua.calls == []


async def test_parallel_dials_respect_the_call_limit():
    async with connected(max_calls=1) as (client, _, _):
        results = await asyncio.gather(
            call(client, "dial", to="1"), call(client, "dial", to="2"), call(client, "dial", to="3")
        )
    assert sum(1 for r in results if r.get("connected")) == 1
    assert sum(1 for r in results if "Already 1 calls" in r.get("error", "")) == 2


async def test_one_player_at_a_time():
    async with connected() as (client, _, _):
        await call(client, "dial", to="echo")
        first, second = await asyncio.gather(
            call(client, "play_tone", call_id="c1", seconds=0.5),
            call(client, "play_tone", call_id="c1", seconds=0.5),
        )
    errors = [r for r in (first, second) if "error" in r]
    assert len(errors) == 1 and "already playing" in errors[0]["error"]


async def test_answer_twice_at_once_answers_once():
    async with connected() as (client, binding, _):
        binding.ua.ring()
        first, second = await asyncio.gather(
            call(client, "answer", call_id="c1"), call(client, "answer", call_id="c1")
        )
    assert sum(1 for r in (first, second) if r.get("state") == "connected") == 1


async def test_tone_outside_the_band_is_refused():
    async with connected() as (client, _, _):
        await call(client, "dial", to="echo")
        refused = await call(client, "play_tone", call_id="c1", frequency_hz=50)
        assert "between 200 and 3440" in refused["error"]


async def test_playing_into_a_call_that_takes_no_audio_gives_up(monkeypatch):
    from baresip_mcp import phone as phone_module

    monkeypatch.setattr(phone_module, "SEND_MARGIN_S", 0.2)
    async with connected() as (client, binding, _):
        await call(client, "dial", to="held")
        binding.ua.calls[0].audio.stalled = True
        refused = await call(client, "play_tone", call_id="c1", seconds=0.2)
        assert "stopped taking audio" in refused["error"]


async def test_binding_errors_come_back_with_their_reason():
    async with connected() as (client, _, _):
        failed = await call(client, "dial", to="sip:x@unreachable.example")
    assert "NoLocalAddressError: no local address" in failed["error"]


async def test_a_cancelled_dial_hangs_the_call_up():
    binding = FakeBinding()
    binding.ua.next_outcome = "ring"
    phone = Phone(
        settings(), runtime_factory=binding.runtime_factory, ua_factory=binding.ua_factory
    )
    await phone.start()
    task = asyncio.get_running_loop().create_task(phone.dial("1002", timeout=30))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.05)
    assert binding.ua.calls[0].close_cause.value == "local_hangup"
    await phone.close()


async def test_a_shared_recordings_folder_open_to_others_is_refused(tmp_path, monkeypatch):
    from baresip_mcp import settings as settings_module

    shared = tmp_path / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    monkeypatch.setattr(settings_module, "_default_recordings", lambda: shared)
    async with connected(recordings=shared) as (client, _, _):
        await call(client, "dial", to="bot")
        refused = await call(client, "record_wav", call_id="c1", seconds=0.5)
    assert "open to them" in refused["error"]
    assert list(shared.iterdir()) == []


async def test_recordings_never_share_a_name(tmp_path):
    async with connected(recordings=tmp_path) as (client, _, _):
        await call(client, "dial", to="bot")
        first, second = await asyncio.gather(
            call(client, "record_wav", call_id="c1", seconds=0.5),
            call(client, "record_wav", call_id="c1", seconds=0.5),
        )
    assert first["path"] != second["path"]
    assert len(list(tmp_path.iterdir())) == 2


async def test_waiting_for_a_call_says_what_callers_dial():
    async with connected() as (client, _, _):
        waited = await call(client, "wait_for_event", timeout_s=0)
    assert waited["timed_out"] and waited["callers_dial"].startswith("sip:")
