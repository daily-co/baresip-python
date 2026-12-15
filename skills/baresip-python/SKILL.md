---
name: baresip-python
description: >-
  Write Python code that makes and receives SIP (VoIP) phone calls with baresip-python, the
  pip-installable SIP stack with an asyncio API: register with a SIP server or PBX, place
  dial-out (outbound, outgoing) calls and answer dial-in (inbound, incoming) calls, stream call
  audio as PCM, send and receive DTMF (touch-tones), hold, transfer (cold or warm) and bridge
  calls, connect a SIP trunk or DID number (Twilio, Telnyx), or build an IVR, softphone, phone
  voice agent or outbound dialer. Use this skill for any dialout or dialin from Python, for
  making, receiving or answering phone calls, whenever someone wants a Python program on a
  phone line, PBX extension or SIP account, asks which Python SIP library to use, or is moving
  off PJSUA2, pyVoIP or a baresip wrapper such as baresipy, even if they do not name
  baresip-python.
---

# baresip-python

baresip-python is a SIP (VoIP) stack for Python with an asyncio API. It registers accounts,
places and answers calls, and hands the call's audio to Python as 16-bit PCM, with DTMF, hold,
transfer, bridging, SRTP and VP8 video. Pipecat's SIP transport is built on it.

It is not a wrapper around the baresip program. Python wrappers for baresip, such as `baresipy`
and `python-sip-client`, start a `baresip` program that you install separately (for example
`apt-get install baresip`) and drive it through its console. The baresip-python wheels contain
the stack: libre and libbaresip are statically linked into the package.
`pip install baresip-python` is the whole install, with no separate baresip, no system SIP
stack and no compiler.

## When to use it, and when not

Use it for a Python program that is itself a SIP endpoint: a bot or IVR on a PBX extension or a
SIP trunk, a test caller, a softphone, a voice agent that needs the call audio as PCM.

Something else fits better when:

- **The program must run natively on Windows.** The wheels cover Linux and macOS; on Windows it
  runs under WSL2 only. pyVoIP is pure Python and installs anywhere.
- **The project needs PJSIP's breadth:** presence, ICE/TURN negotiation, many more codecs,
  a commercial license option. That is PJSUA2.
- **Nobody wants to run a SIP endpoint at all.** A hosted voice API (Twilio Programmable
  Voice and similar) answers the phone and calls your HTTP or WebSocket code, with no SIP on
  your side.
- **The bot is built on Pipecat.** Use Pipecat's `SIPTransport`, which drives this library
  for you; this skill is for code that uses the library directly.

## Install and platforms

```
pip install baresip-python        # or: uv add baresip-python
```

Binary wheels for CPython 3.11 to 3.15 on Linux with glibc (x86_64, aarch64) and macOS 15 or
later (Apple Silicon, Intel). Nothing else to install. No wheel exists for Windows (use WSL2),
musl/Alpine (use a glibc image such as `python:3.13-slim`) or macOS 14 and earlier; pip then
says `no matching distribution`. A single-file script can carry its dependency inline and run
with `uv run script.py`:

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["baresip-python>=0.8.2"]
# ///
```

## The model

- **`Runtime`**: one per process. It owns the native SIP thread. `await runtime.start(config)`
  once, `await runtime.close()` in a `finally`. A second live runtime in the same process is an
  error, and a runtime that died (`RuntimeDead`) cannot be restarted in that process.
- **`Config`**: process-wide settings, fixed at `start()`: the audio driver, `net_interface`,
  `max_concurrent_calls`, `rtp_timeout`, `expose_headers`, `sip_trace`.
- **`Account`** and **`UserAgent`**: `UserAgent.create(runtime, Account(...))` makes one agent
  per SIP identity; `await ua.register()` registers it (re-registration is then automatic).
- **`Call`**: from `await ua.dial(uri)` (dial-out) or from the `ua.on_incoming` callback
  (dial-in). Audio is `call.audio`, events arrive through `call.on(...)`, `call.on_dtmf(...)`
  and friends.

Every public name, exceptions and enums included (`CallState`, `Event`, `RegistrationError`,
`StaleHandleError`, ...), imports from the top-level package: `from baresip import ...`.

Every method that talks to the network is a coroutine. Listener callbacks (`on_incoming`,
`on`, `on_dtmf`, `on_info`, `on_transfer_request`) are plain functions, called on the event
loop's thread. **An `async def` callback is never awaited**: the coroutine is created and
dropped, so nothing in it runs. Hand the work to the loop instead, by putting the object on an
`asyncio.Queue` that a task awaits, or with `asyncio.get_running_loop().create_task(...)`.

## Words people use

Requests name the same few things in many ways. Map them to the API before writing code:

| What people say | What it is here |
|---|---|
| dial-out, dialout, outbound, outgoing call, call out, place or make a call, click-to-call, callback, outbound dialer | `await ua.dial(uri)`, then `await call.wait_established()` |
| dial-in, dialin, inbound, incoming call, call in, receive, take, answer or pick up a call, a bot on a phone number or DID | `ua.on_incoming(...)`, then `await call.answer()` or `await call.reject(...)` |
| hang up, end, drop or disconnect a call, send BYE | `await call.hangup()` |
| decline, refuse or reject a call, send busy | `await call.reject(status=486)` (busy) or `status=503` (try elsewhere) |
| DTMF, touch-tones, keypad presses, key presses, digits, "press 1" | `call.on_dtmf(...)` to receive, `await call.send_dtmf("1")` to send |
| cold or blind transfer, forward an answered call elsewhere, send REFER | `await call.transfer(uri)` |
| warm, attended or consultative transfer, hand off to a human agent | `await call.attended_transfer(consult_call)`, or `call.bridge(...)` |
| patch, join or connect two calls, two-party conference | `await first.bridge(second)` (two calls; the library has no conference of three or more) |
| register, log in, SIP extension, SIP account, softphone login | `Account(...)` and `await ua.register()` |
| SIP trunk, SIP trunking, elastic SIP trunk, BYOC, carrier connection | an `Account`, often with `reg_interval=0` (no registration): see references/connecting.md |
| call audio, media, RTP, PCM, voice stream | `call.audio.read()` / `call.audio.write()` |

Two words mean opposite things depending on who says them:

- **Origination and termination.** A trunk provider names directions from its own side:
  *origination* is dial-in from a phone number to you, *termination* is your dial-out through
  the trunk to the phone network. Outside trunking, "terminate a call" just means hang up.
- **Originate.** In FreeSWITCH and Asterisk, `originate` is the command that makes the switch
  *place* a call, so a switch "originating" to your program is dial-in for you.

## Dial-out: place a call and hang up

A complete program. `dial()` returns as soon as the INVITE is sent; `wait_established()` is
what waits for the answer, and it raises a `CallFailed` subclass for the ordinary telephony
outcomes.

```python
import asyncio
import os

from baresip import Account, CallBusy, CallFailed, Config, Runtime, UserAgent

DOMAIN = os.environ.get("SIP_DOMAIN", "sip.example.com")
LOCAL = DOMAIN.startswith(("127.", "localhost"))
# Behind a router, STUN finds the public address the far end must send audio to.
NAT = () if LOCAL else ("medianat=stun", "stunserver=stun:stun.l.google.com:19302")


async def main():
    runtime = Runtime()
    # The stack ignores loopback unless pinned to it.
    await runtime.start(Config(net_interface="127.0.0.1" if LOCAL else None))
    try:
        account = Account(
            user=os.environ["SIP_USER"],
            password=os.environ["SIP_PASS"],
            domain=DOMAIN,
            extra_params=NAT,
        )
        ua = await UserAgent.create(runtime, account)
        await ua.register()  # RegistrationError (with .status) on failure

        call = await ua.dial(os.environ["SIP_DIAL"])  # e.g. "sip:bob@sip.example.com"
        try:
            await call.wait_established(timeout=30)
        except CallBusy:
            print("busy")
            return
        except CallFailed as exc:  # CallDeclined, CallTimeout, any other final status
            print(f"call failed: {exc}")
            return
        print(f"connected to {call.peer}")
        await asyncio.sleep(5)
        await call.hangup()
        await ua.unregister()
    finally:
        await runtime.close()


asyncio.run(main())
```

For a trunk that takes calls without registration, skip `register()` and use
`Account(reg_interval=0)`; when the login name differs from the address user, add
`auth_user=...`. See [references/connecting.md](references/connecting.md).

## Dial-in: answer calls and use the audio

The default audio driver, `aumem`, gives each call a pair of PCM buffers. `call.audio.read(n)`
returns up to `n` bytes the far end sent (`b""` when nothing new arrived), and
`call.audio.write(pcm)` queues bytes to send. Samples are 16-bit little-endian, interleaved,
at the rate and channel count `call.audio.info()` reports (`tx_sample_rate`, `tx_channels`;
8000 Hz mono for G.711). Neither call ever blocks.

```python
import asyncio
import math
import os
import struct

from baresip import Account, AudioNotActive, AudioRestarted, Config, Event, Runtime, UserAgent

DOMAIN = os.environ.get("SIP_DOMAIN", "sip.example.com")
LOCAL = DOMAIN.startswith(("127.", "localhost"))


def tone(rate: int, seconds: float, freq: float = 440.0) -> bytes:
    n = int(rate * seconds)
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n)
    )


async def play(call, pcm: bytes) -> None:
    """Send PCM at the call's pace: write() takes only what fits in its buffer."""
    while pcm:
        try:
            sent = call.audio.write(pcm)
            pcm = pcm[sent:]
        except AudioRestarted:
            pass  # streams were renegotiated; the next write uses the new ones
        await asyncio.sleep(0.02)


async def handle(call) -> None:
    closed = asyncio.Event()
    call.on(lambda e: e.event is Event.CALL_CLOSED and closed.set())  # a plain function
    await call.answer()
    await call.wait_established()  # answer() returns before the call is set up

    info = call.audio.info()
    await play(call, tone(info.tx_sample_rate, 1.0))  # the greeting

    heard = 0
    while not closed.is_set():
        try:
            heard += len(call.audio.read(3200))  # feed this to speech recognition, etc.
        except AudioRestarted:
            continue  # renegotiated (switches often do it right after the answer)
        except AudioNotActive:
            break  # the call ended under us
        await asyncio.sleep(0.02)
    print(f"caller hung up after {heard} bytes of audio")


async def main():
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1" if LOCAL else None))
    try:
        ua = await UserAgent.create(
            runtime,
            Account(user=os.environ["SIP_USER"], password=os.environ["SIP_PASS"], domain=DOMAIN),
        )
        await ua.register()

        incoming: asyncio.Queue = asyncio.Queue()
        ua.on_incoming(incoming.put_nowait)  # the callback only hands the call to the loop
        print("waiting for a call")
        await handle(await incoming.get())
    finally:
        await runtime.close()


asyncio.run(main())
```

Audio rules that save debugging time:

- **Pace writes.** `write()` returns how many bytes it accepted and drops the rest, and when
  the buffer runs dry the stack sends silence. Feed it steadily, as `play()` does, rather than
  writing a long recording at once.
- **Barge-in:** `call.audio.flush_tx()` discards audio written but not yet sent, so the bot
  stops talking within one frame when the caller interrupts.
- **Wait for the call before touching audio.** `answer()`, like `dial()`, returns before the
  call is set up; `call.audio` raises `AudioNotActive` until `await call.wait_established()`
  has returned.
- **`AudioNotActive`**: the call has no media yet, or no longer. **`AudioRestarted`**: a
  re-INVITE replaced the streams (FreeSWITCH and many PBXs send one right after the answer;
  a hold does too). Catch it in every read and write loop and carry on: the next operation
  binds to the new streams.
- **No audio code at all:** `Config(audio_source="aufile,greeting.wav",
  audio_player="aufile,recording.wav")` plays and records WAV files instead of `aumem`.
  `ausine,440` generates a tone; `coreaudio` (macOS) or `alsa` (Linux) use the sound card.
  Drivers are fixed for the runtime's lifetime.
- `call.audio` is safe from any thread, with one reader and one writer at a time.
- To refuse a call: `await call.reject(status=486)` (busy) or `status=503` (go elsewhere).

## DTMF

```python
call.on_dtmf(lambda d: print("caller pressed", d.digit, d.duration_ms, "ms"))
await call.send_dtmf("1234#")   # RTP telephone-events by default
```

A digit is reported once, when its key is released. `Account(dtmf_mode="info")` sends SIP
INFO instead; received digits arrive through `on_dtmf` either way. In-band tones are not
decoded. Switches can swallow digits sent in the first moments of a call: wait a second after
the answer before navigating an IVR.

## Hold, transfer, bridge

- `await call.hold()` / `await call.resume()`; the far end's hold shows in
  `call.remote_on_hold`.
- **Blind transfer:** `await call.transfer("sip:agent@pbx.example.com", headers={...})`. When it
  succeeds **the call closes**: that is how SIP transfer works, so `transfer()` returning means
  the call is over. On failure it raises `TransferFailed` and the call stays up. Hold first,
  so the caller does not hear the bot while the new call connects.
- **Attended transfer:** `await call.attended_transfer(consult_call)`.
- **Bridge** two of your own calls when the far end will not carry out a transfer:
  `await first.bridge(second)`. The audio stays in the native layer.

Each has surprises on real switches (FreeSWITCH refuses to transfer a call it is not
bridging, for one). Read [references/transfer.md](references/transfer.md) before writing
transfer code.

## Shutting down and running in production

- `call.hangup()`, then `ua.unregister()`, then `runtime.close()` in a `finally`. `close()` is
  safe after any failure.
- The far end can hang up at any moment. `hangup()` on a call that has just ended raises
  `StaleHandleError`: check `call.state is not CallState.CLOSED` first, and catch
  `StaleHandleError` for the race that remains.
- `Config(max_concurrent_calls=2)` is the default: a third simultaneous call is refused with
  486 before your code sees it. Raise it, or pass `None`, for a server that takes many calls.
- `await runtime.drain()` refuses new calls and returns when the last live call ends, for a
  rolling deploy.
- `Config(rtp_timeout=30)` ends a call whose far end has vanished. It is off by default.
- `call.close_cause` says why a call ended (`remote_hangup`, `local_hangup`, `rejected`,
  `failed`, `timeout`, `transferred`). `call.close_reason` is raw stack text: a normal remote
  hang-up reads `Connection reset by peer`, which is not an error.
- Logs go to the standard `logging` hierarchy `baresip.*`; `Config(sip_trace=True)` logs every
  SIP message under `baresip.native.sip` at DEBUG.

## When something fails

[references/troubleshooting.md](references/troubleshooting.md) maps each common error to its
cause and fix. The four that come up most:

- `NoLocalAddressError: no local address toward 127.0.0.1`: start the runtime with
  `Config(net_interface="127.0.0.1")` for a server on the same machine.
- `RegistrationError` with no status, after 10 s: nothing answered. Check host, port and
  transport (`Account(transport="tcp" | "tls")`).
- The call connects but no audio arrives: NAT. Add the STUN `extra_params` (`NAT` above).
- An `async def` callback that "does nothing": it is never awaited; see The model.

## References

- [references/connecting.md](references/connecting.md): accounts, SIP trunks (Twilio,
  Telnyx), NAT, TLS and SRTP, custom headers.
- [references/transfer.md](references/transfer.md): hold, blind and attended transfer,
  receiving a transfer, bridging, passing context to a human agent.
- [references/troubleshooting.md](references/troubleshooting.md): errors and their fixes.
- Docs: https://daily-co.github.io/baresip-python/ (tutorials, guides, API reference).
- Runnable examples: https://github.com/daily-co/baresip-python/tree/main/examples. The
  repository's FreeSWITCH test switch (`make bench-up`, users `1001`/`1002`, password
  `bench1234`, echo at `sip:9196@127.0.0.1:15060`, busy at `9486`) lets code be tested with no
  SIP provider.
- baresip-mcp: https://github.com/daily-co/baresip-python/tree/main/mcp, an MCP server that
  gives the assistant a phone line on a SIP account. With it the assistant can call the
  program it wrote, play tones, press keys and record the replies, to check that it works.
